from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from core.models import Device, EventLog, Fridge, Incident, IncidentEvent, Measurement
from core.services.incidents.excursion import ExcursionCalculator
from core.services.incidents.rules import IncidentRule, default_rules


class IncidentService:
    """Opens, attaches and resolves incidents according to the configured rules.

    Dependencies (rules, clock, excursion calculator) are injected through the
    constructor. All timestamps come from the injected clock so tests are
    deterministic.
    """

    def __init__(
        self,
        rules: Sequence[IncidentRule] | None = None,
        clock: Callable[[], datetime] | None = None,
        excursion_calculator: ExcursionCalculator | None = None,
    ) -> None:
        self._rules = tuple(rules) if rules is not None else default_rules()
        self._clock = clock or timezone.now
        self._excursion_calculator = excursion_calculator or ExcursionCalculator()

    @property
    def rules(self) -> tuple[IncidentRule, ...]:
        return self._rules

    def evaluate_measurement(
        self,
        measurement: Measurement,
        now: datetime | None = None,
    ) -> Incident | None:
        """Process a new measurement: open, attach to, or close an incident.

        Returns the active incident for the fridge after evaluation, or ``None``.
        """
        now = now or self._clock()
        fridge = measurement.fridge

        active = self._get_active_incident(fridge)
        if active is not None:
            rule = self._rule_for(active.type)
            if rule is None or not rule.is_resolved_by(fridge, measurement):
                return active
            self._close_incident(active, now, measurement)
            # The same measurement may immediately start another incident
            # (e.g. OFFLINE ends and an out-of-range TEMP incident opens).

        for rule in self._rules:
            if rule.is_time_based:
                continue
            if not rule.triggers_on_measurement(fridge, measurement):
                continue
            if self._is_confirmed(fridge, rule):
                return self._open_incident(fridge, rule, now, measurement)
        return None

    def detect_offline(
        self,
        now: datetime | None = None,
    ) -> list[Incident]:
        """Open OFFLINE incidents for silent fridges (called by the worker)."""
        now = now or self._clock()
        time_rules = [rule for rule in self._rules if rule.is_time_based]
        if not time_rules:
            return []

        opened: list[Incident] = []
        for fridge in Fridge.objects.filter(is_active=True):
            if self._get_active_incident(fridge) is not None:
                continue
            last_measurement_at = (
                Measurement.objects.filter(fridge=fridge)
                .order_by("-received_at")
                .values_list("received_at", flat=True)
                .first()
            )
            for rule in time_rules:
                if rule.triggers_at(fridge, last_measurement_at, now):
                    incident = self._open_incident(
                        fridge,
                        rule,
                        now,
                        measurement=None,
                        last_measurement_at=last_measurement_at,
                    )
                    Device.objects.filter(fridge=fridge).update(
                        status=Device.Status.OFFLINE
                    )
                    opened.append(incident)
                    break
        return opened

    def excursion_duration(
        self,
        incident: Incident,
        now: datetime | None = None,
    ) -> timedelta:
        return self._excursion_calculator.duration(incident, now or self._clock())

    def _get_active_incident(self, fridge: Fridge) -> Incident | None:
        return Incident.objects.filter(fridge=fridge, ended_at__isnull=True).first()

    def _rule_for(self, incident_type: str) -> IncidentRule | None:
        return next(
            (rule for rule in self._rules if rule.incident_type == incident_type),
            None,
        )

    def _is_confirmed(self, fridge: Fridge, rule: IncidentRule) -> bool:
        required = fridge.confirm_after
        if required <= 1:
            return True
        recent = list(
            Measurement.objects.filter(fridge=fridge).order_by("-received_at", "-id")[
                :required
            ]
        )
        if len(recent) < required:
            return False
        return all(rule.triggers_on_measurement(fridge, m) for m in recent)

    def _open_incident(
        self,
        fridge: Fridge,
        rule: IncidentRule,
        now: datetime,
        measurement: Measurement | None,
        last_measurement_at: datetime | None = None,
    ) -> Incident:
        with transaction.atomic():
            incident = Incident.objects.create(
                fridge=fridge,
                type=rule.incident_type,
                started_at=now,
                current_level=1,
                next_alert_at=now,
            )
            metadata: dict[str, object] = {"type": incident.type}
            if measurement is not None:
                metadata.update(
                    {
                        "measurement_id": measurement.pk,
                        "temperature": measurement.temperature,
                        "humidity": measurement.humidity,
                        "sensor_ok": measurement.sensor_ok,
                    }
                )
            if last_measurement_at is not None:
                metadata["last_measurement_at"] = last_measurement_at.isoformat()
            IncidentEvent.objects.create(
                incident=incident,
                kind=IncidentEvent.Kind.OPENED,
                body=self._opening_message(incident, fridge),
                metadata=metadata,
                created_at=now,
            )
            self._log_event(
                "incident_opened",
                incident,
                {"type": incident.type, "fridge": fridge.name},
                now=now,
            )
        return incident

    def _close_incident(
        self,
        incident: Incident,
        now: datetime,
        measurement: Measurement,
    ) -> None:
        with transaction.atomic():
            incident.ended_at = now
            incident.next_alert_at = None
            if incident.closed_at is None:
                incident.closed_at = now
            incident.save(
                update_fields=["ended_at", "closed_at", "next_alert_at", "updated_at"],
            )

            if incident.type == Incident.Type.OFFLINE:
                kind = IncidentEvent.Kind.ENDED
                body = "Mesure reçue, nœud de nouveau en ligne."
            elif incident.type == Incident.Type.SENSOR:
                kind = IncidentEvent.Kind.BACK_IN_RANGE
                body = "Capteur de nouveau valide."
            else:
                kind = IncidentEvent.Kind.BACK_IN_RANGE
                body = "Retour dans la plage autorisée."

            IncidentEvent.objects.create(
                incident=incident,
                kind=kind,
                body=body,
                metadata={
                    "measurement_id": measurement.pk,
                    "temperature": measurement.temperature,
                    "humidity": measurement.humidity,
                    "sensor_ok": measurement.sensor_ok,
                },
                created_at=now,
            )
            self._log_event(
                "incident_ended",
                incident,
                {"type": incident.type, "fridge": incident.fridge.name},
                now=now,
            )

    @staticmethod
    def _opening_message(incident: Incident, fridge: Fridge) -> str:
        if incident.type == Incident.Type.TEMP:
            return (
                f"Température hors plage "
                f"({fridge.temp_min:g}–{fridge.temp_max:g} °C)."
            )
        if incident.type == Incident.Type.HUMIDITY:
            return "Humidité hors plage."
        if incident.type == Incident.Type.SENSOR:
            return "Capteur défaillant (sensor_ok=false)."
        return (
            f"Aucune mesure depuis plus de {fridge.offline_after_min} minutes."
        )

    def _log_event(
        self,
        event_type: str,
        incident: Incident,
        details: dict[str, object],
        now: datetime,
    ) -> None:
        EventLog.objects.create(
            created_at=now,
            type=event_type,
            object_type="incident",
            object_id=str(incident.pk),
            details=details,
        )
