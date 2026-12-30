from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta

from core.models import Incident, IncidentEvent


@dataclass(frozen=True)
class ThresholdDue:
    """One excursion threshold that must alert every escalation level."""

    hours: int
    kind: str
    field_name: str
    compromised: bool = False


THRESHOLD_SPECS: tuple[ThresholdDue, ...] = (
    ThresholdDue(
        hours=5,
        kind=IncidentEvent.Kind.THRESHOLD_5H,
        field_name="alerted_5h_at",
    ),
    ThresholdDue(
        hours=8,
        kind=IncidentEvent.Kind.THRESHOLD_8H,
        field_name="alerted_8h_at",
    ),
    ThresholdDue(
        hours=10,
        kind=IncidentEvent.Kind.THRESHOLD_10H,
        field_name="alerted_10h_at",
        compromised=True,
    ),
)


@dataclass(frozen=True)
class EscalationPlan:
    """Pure decision for one incident at a given instant."""

    reminder_due: bool
    target_level: int
    next_alert_at: datetime | None
    thresholds: tuple[ThresholdDue, ...] = ()


class EscalationPolicy(ABC):
    """Strategy interface computing escalation deadlines and levels."""

    interval: timedelta
    max_level: int

    @abstractmethod
    def target_level(self, incident: Incident, now: datetime) -> int:
        """Escalation level that applies at ``now``."""

    @abstractmethod
    def next_alert_at(self, incident: Incident, now: datetime) -> datetime:
        """Next reminder deadline after ``now``."""

    @abstractmethod
    def due_thresholds(
        self,
        incident: Incident,
        now: datetime,
    ) -> tuple[ThresholdDue, ...]:
        """Excursion thresholds reached and not alerted yet."""

    def reminder_due(self, incident: Incident, now: datetime) -> bool:
        return incident.next_alert_at is not None and incident.next_alert_at <= now

    def plan(self, incident: Incident, now: datetime) -> EscalationPlan:
        reminder_due = self.reminder_due(incident, now)
        if reminder_due:
            target_level = max(incident.current_level, self.target_level(incident, now))
            next_alert_at = self.next_alert_at(incident, now)
        else:
            target_level = incident.current_level
            next_alert_at = incident.next_alert_at

        thresholds: tuple[ThresholdDue, ...] = ()
        if incident.ended_at is None:
            thresholds = self.due_thresholds(incident, now)
        return EscalationPlan(
            reminder_due=reminder_due,
            target_level=target_level,
            next_alert_at=next_alert_at,
            thresholds=thresholds,
        )


class ThreeLevelEscalationPolicy(EscalationPolicy):
    """Cumulative escalation through the three operator levels."""

    interval = timedelta(minutes=20)
    max_level = 3
    excursion_alert_types = frozenset({Incident.Type.TEMP})

    def target_level(self, incident: Incident, now: datetime) -> int:
        elapsed = now - incident.started_at
        if elapsed < timedelta(0):
            return 1
        cycles = int(elapsed // self.interval)
        return min(self.max_level, cycles + 1)

    def next_alert_at(self, incident: Incident, now: datetime) -> datetime:
        elapsed = now - incident.started_at
        if elapsed < timedelta(0):
            cycles = 0
        else:
            cycles = int(elapsed // self.interval)
        return incident.started_at + self.interval * (cycles + 1)

    def due_thresholds(
        self,
        incident: Incident,
        now: datetime,
    ) -> tuple[ThresholdDue, ...]:
        if incident.type not in self.excursion_alert_types:
            return ()
        excursion = now - incident.started_at
        if excursion < timedelta(0):
            return ()
        due: list[ThresholdDue] = []
        for spec in THRESHOLD_SPECS:
            if excursion < timedelta(hours=spec.hours):
                continue
            if getattr(incident, spec.field_name) is not None:
                continue
            due.append(spec)
        return tuple(due)


class DirectionEscalationPolicy(ThreeLevelEscalationPolicy):
    """Add direction after the N3 round, at +60 min."""

    max_level = 4
