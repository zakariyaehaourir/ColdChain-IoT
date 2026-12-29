from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

from core.services.dispatcher import NotificationDispatcher
from core.services.escalation import EscalationService
from core.services.incidents import IncidentService


@dataclass(frozen=True)
class TickResult:
    """Outcome of one alert engine tick."""

    at: datetime
    offline_opened: tuple[int, ...] = ()
    escalation_cycles: int = 0
    thresholds_triggered: int = 0
    notifications_enqueued: int = 0
    notifications_processed: int = 0
    notifications_sent: int = 0
    notifications_failed: int = 0

    @property
    def opened_count(self) -> int:
        return len(self.offline_opened)


class AlertEngine:
    """Periodic engine tick: incidents, escalation and outbox delivery.

    Order of one tick: detect silent fridges, schedule escalation/threshold
    notifications for due incidents, then deliver the outbox. Each step is
    idempotent, so running two ticks without new data never duplicates an
    incident, an escalation cycle, a threshold alert or a SENT notification.
    """

    def __init__(
        self,
        incident_service: IncidentService | None = None,
        dispatcher: NotificationDispatcher | None = None,
        escalation_service: EscalationService | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._clock = clock or timezone.now
        self._incident_service = incident_service or IncidentService(clock=self._clock)
        self._dispatcher = dispatcher or NotificationDispatcher(clock=self._clock)
        self._escalation_service = escalation_service or EscalationService(
            dispatcher=self._dispatcher,
            clock=self._clock,
        )

    def tick(self, now: datetime | None = None) -> TickResult:
        at = now or self._clock()
        offline_opened = self._incident_service.detect_offline(now=at)
        escalation = self._escalation_service.process_due(now=at)
        dispatched = self._dispatcher.dispatch_pending(now=at)
        return TickResult(
            at=at,
            offline_opened=tuple(incident.pk for incident in offline_opened),
            escalation_cycles=escalation.reminders,
            thresholds_triggered=escalation.thresholds,
            notifications_enqueued=escalation.notifications_enqueued,
            notifications_processed=dispatched.processed,
            notifications_sent=dispatched.sent,
            notifications_failed=dispatched.failed,
        )
