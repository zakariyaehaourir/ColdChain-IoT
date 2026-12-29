from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

from core.services.dispatcher import NotificationDispatcher
from core.services.incidents import IncidentService


@dataclass(frozen=True)
class TickResult:
    """Outcome of one alert engine tick."""

    at: datetime
    offline_opened: tuple[int, ...] = ()
    notifications_processed: int = 0
    notifications_sent: int = 0
    notifications_failed: int = 0

    @property
    def opened_count(self) -> int:
        return len(self.offline_opened)


class AlertEngine:
    """Periodic engine tick: time-based incidents and outbox delivery.

    The engine is idempotent: running two ticks without new data opens at most
    one incident per fridge and never resends a SENT notification. Escalation
    scheduling plugs into ``tick`` without changing the worker command.
    """

    def __init__(
        self,
        incident_service: IncidentService | None = None,
        dispatcher: NotificationDispatcher | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._clock = clock or timezone.now
        self._incident_service = incident_service or IncidentService(clock=self._clock)
        self._dispatcher = dispatcher or NotificationDispatcher(clock=self._clock)

    def tick(self, now: datetime | None = None) -> TickResult:
        at = now or self._clock()
        offline_opened = self._incident_service.detect_offline(now=at)
        dispatched = self._dispatcher.dispatch_pending(now=at)
        return TickResult(
            at=at,
            offline_opened=tuple(incident.pk for incident in offline_opened),
            notifications_processed=dispatched.processed,
            notifications_sent=dispatched.sent,
            notifications_failed=dispatched.failed,
        )
