from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from core.models import EscalationChain, EventLog, Incident, IncidentEvent, Notification
from core.services.dispatcher import NotificationDispatcher
from core.services.escalation.policy import (
    DirectionEscalationPolicy,
    EscalationPlan,
    EscalationPolicy,
    ThresholdDue,
)


@dataclass(frozen=True)
class EscalationSummary:
    """Outcome of one escalation pass over active incidents."""

    at: datetime
    incidents_processed: int = 0
    reminders: int = 0
    thresholds: int = 0
    notifications_enqueued: int = 0


class EscalationService:
    """Schedules reminders, cumulative levels and excursion threshold alerts.

    Decisions are delegated to an injected ``EscalationPolicy``; notifications
    are written to the outbox through the injected ``NotificationDispatcher``.
    """

    def __init__(
        self,
        dispatcher: NotificationDispatcher | None = None,
        policy: EscalationPolicy | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._clock = clock or timezone.now
        self._dispatcher = dispatcher or NotificationDispatcher(clock=self._clock)
        self._policy = policy or DirectionEscalationPolicy()

    @property
    def policy(self) -> EscalationPolicy:
        return self._policy

    def process_due(self, now: datetime | None = None) -> EscalationSummary:
        at = now or self._clock()
        active_incidents = (
            Incident.objects.filter(ended_at__isnull=True)
            .select_related("fridge")
            .order_by("started_at", "id")
        )
        incidents_processed = reminders = thresholds = enqueued = 0

        for incident in active_incidents:
            plan = self._policy.plan(incident, at)
            if not plan.reminder_due and not plan.thresholds:
                continue
            incidents_processed += 1
            with transaction.atomic():
                incident = (
                    Incident.objects.select_for_update().select_related("fridge")
                    .filter(pk=incident.pk, ended_at__isnull=True).first()
                )
                if incident is None:
                    continue
                plan = self._policy.plan(incident, at)
                created, did_remind, did_threshold = self._apply_plan(
                    incident,
                    plan,
                    at,
                )
            enqueued += created
            reminders += int(did_remind)
            thresholds += did_threshold

        return EscalationSummary(
            at=at,
            incidents_processed=incidents_processed,
            reminders=reminders,
            thresholds=thresholds,
            notifications_enqueued=enqueued,
        )

    def _apply_plan(
        self,
        incident: Incident,
        plan: EscalationPlan,
        at: datetime,
    ) -> tuple[int, bool, int]:
        enqueued = 0
        did_remind = False
        thresholds_done = 0
        update_fields: list[str] = []

        direction_configured = self._policy.max_level == 4 and EscalationChain.objects.filter(
            fridge_id=incident.fridge_id, level=4, user__is_active=True,
        ).exists()
        max_level = 4 if direction_configured else min(self._policy.max_level, 3)
        target_level = min(plan.target_level, max_level)
        threshold_alerts = plan.thresholds
        if plan.reminder_due:
            did_remind = True
            if not threshold_alerts:
                enqueued += self._notify_levels(incident, target_level, at)
            previous_level = incident.current_level
            if target_level > previous_level:
                incident.current_level = target_level
                update_fields.append("current_level")
                self._record_escalation(incident, target_level, at)
            incident.next_alert_at = plan.next_alert_at
            update_fields.append("next_alert_at")

        if threshold_alerts:
            # All levels are alerted once for the threshold batch; when a
            # regular reminder falls on the same tick it is covered by this
            # round and does not send a duplicate.
            enqueued += self._notify_levels(
                incident,
                max_level,
                at,
            )
            if incident.current_level < max_level:
                incident.current_level = max_level
                update_fields.append("current_level")
            for threshold in threshold_alerts:
                thresholds_done += 1
                setattr(incident, threshold.field_name, at)
                update_fields.append(threshold.field_name)
                if threshold.compromised:
                    incident.compromised_at = at
                    update_fields.append("compromised_at")
                self._record_threshold(incident, threshold, at)

        if update_fields:
            update_fields.append("updated_at")
            incident.save(update_fields=list(dict.fromkeys(update_fields)))
        return enqueued, did_remind, thresholds_done

    def _notify_levels(self, incident: Incident, max_level: int, at: datetime) -> int:
        entries = list(
            EscalationChain.objects.filter(
                fridge=incident.fridge,
                level__lte=max_level,
                user__is_active=True,
            )
            .select_related("user__profile")
            .order_by("level", "user_id")
        )
        created = 0
        for chain_level in range(1, max_level + 1):
            users = [entry.user for entry in entries if entry.level == chain_level]
            if not users:
                continue
            notifications = self._dispatcher.enqueue_for_recipients(
                incident,
                users,
                level=chain_level,
                created_at=at,
            )
            created += len(notifications)
        return created

    @staticmethod
    def _record_escalation(incident: Incident, level: int, at: datetime) -> None:
        levels = " + ".join(f"N{index}" for index in range(1, level + 1))
        IncidentEvent.objects.create(
            incident=incident,
            kind=IncidentEvent.Kind.ESCALATED,
            body=f"Escalade au niveau N{level} : {levels} notifiés.",
            metadata={"level": level},
            created_at=at,
        )
        EventLog.objects.create(
            created_at=at,
            type="incident_escalated",
            object_type="incident",
            object_id=str(incident.pk),
            details={"level": level, "fridge": incident.fridge.name},
        )

    @staticmethod
    def _record_threshold(
        incident: Incident,
        threshold: ThresholdDue,
        at: datetime,
    ) -> None:
        if threshold.compromised:
            body = (
                f"Seuil d'excursion de {threshold.hours} h atteint — "
                "réactifs compromis, alerte envoyée à tous les niveaux."
            )
        else:
            body = (
                f"Seuil d'excursion de {threshold.hours} h atteint — "
                "alerte envoyée à tous les niveaux."
            )
        IncidentEvent.objects.create(
            incident=incident,
            kind=threshold.kind,
            body=body,
            metadata={
                "threshold_hours": threshold.hours,
                "compromised": threshold.compromised,
                "excursion_seconds": int((at - incident.started_at).total_seconds()),
            },
            created_at=at,
        )
        EventLog.objects.create(
            created_at=at,
            type="incident_threshold_reached",
            object_type="incident",
            object_id=str(incident.pk),
            details={
                "threshold_hours": threshold.hours,
                "compromised": threshold.compromised,
                "fridge": incident.fridge.name,
            },
        )

    @staticmethod
    def counts_by_operator(incident: Incident) -> list[dict[str, object]]:
        """Alert rounds per operator and chain level (all channels merged).

        Every channel row created during one escalation cycle shares the same
        ``created_at``, so counting distinct timestamps yields the number of
        times an operator was alerted (e.g. N1 x3, N2 x2, N3 x1 after 3 cycles).
        """
        rows = (
            Notification.objects.filter(incident=incident)
            .values("user_id", "user__username", "level")
            .annotate(rounds=Count("created_at", distinct=True))
            .order_by("level", "user__username")
        )
        return [
            {
                "user_id": row["user_id"],
                "username": row["user__username"],
                "level": row["level"],
                "count": row["rounds"],
            }
            for row in rows
        ]
