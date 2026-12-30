from collections.abc import Callable
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from core.Exceptions import AckNotAllowedError
from core.models import EventLog, Incident, IncidentEvent
from core.permissions import can_acknowledge


class IncidentAcknowledgementService:
    """Records an operator's receipt ("Je prends en charge") on an incident.

    Acknowledgement is only a trace: it never changes ``next_alert_at``,
    ``current_level`` or the reminder schedule.
    """

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or timezone.now

    def is_allowed(self, incident: Incident, user) -> bool:
        return can_acknowledge(user, incident)

    def acknowledge(
        self,
        incident: Incident,
        user,
        now: datetime | None = None,
    ) -> Incident:
        at = now or self._clock()
        with transaction.atomic():
            incident = Incident.objects.select_for_update().get(pk=incident.pk)
            if not incident.is_active:
                raise AckNotAllowedError("Cet incident est déjà terminé.")
            if not self.is_allowed(incident, user):
                raise AckNotAllowedError(
                    "Seuls un membre de la chaîne d'escalade ou un administrateur "
                    "peut acquitter cet incident."
                )
            if incident.acked_at is not None:
                return incident
            incident.acked_by = user
            incident.acked_at = at
            incident.save(update_fields=["acked_by", "acked_at", "updated_at"])

            display_name = user.get_full_name() or user.username
            IncidentEvent.objects.create(
                incident=incident,
                kind=IncidentEvent.Kind.ACK,
                author=user,
                body=f"{display_name} a pris en charge l'incident.",
                metadata={
                    "user_id": user.pk,
                    "username": user.username,
                },
                created_at=at,
            )
            EventLog.objects.create(
                created_at=at,
                actor=user,
                type="incident_acked",
                object_type="incident",
                object_id=str(incident.pk),
                details={
                    "fridge": incident.fridge.name,
                    "user": user.username,
                },
            )
        return incident


def acknowledge_incident(
    incident: Incident,
    user,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
) -> Incident:
    """Convenience entry point for acknowledging an incident."""
    return IncidentAcknowledgementService(clock=clock).acknowledge(
        incident,
        user,
        now=now,
    )
