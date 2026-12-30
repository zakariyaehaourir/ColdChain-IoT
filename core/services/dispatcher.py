from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from core.channels import ChannelNotFoundError, ChannelRegistry
from core.dto import DeliveryResult, NotificationRequest
from core.models import Incident, Notification, Profile
from core.services.ack_links import AckLinkService

User = get_user_model()


@dataclass(frozen=True)
class DispatchSummary:
    """Outcome of one outbox dispatch pass."""

    at: datetime
    processed: int = 0
    sent: int = 0
    failed: int = 0


class NotificationDispatcher:
    """Outbox writer and delivery runner.

    Rows are created in ``Notification`` with status ``PENDING``. Delivery is
    attempted later by ``dispatch_pending`` (called by the alert engine worker),
    so a slow or failing channel never blocks ingestion or incident handling.
    Failed rows are retried until ``max_attempts`` is reached.
    """

    def __init__(
        self,
        registry: ChannelRegistry | None = None,
        clock: Callable[[], datetime] | None = None,
        max_attempts: int | None = None,
    ) -> None:
        self._registry = registry or ChannelRegistry()
        self._clock = clock or timezone.now
        if max_attempts is None:
            max_attempts = getattr(settings, "NOTIFICATION_MAX_ATTEMPTS", 5)
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1.")
        self._max_attempts = max_attempts

    @property
    def registry(self) -> ChannelRegistry:
        return self._registry

    @property
    def max_attempts(self) -> int:
        return self._max_attempts

    def enqueue(
        self,
        *,
        incident: Incident,
        user: User | None,
        level: int,
        channel: str,
        created_at: datetime | None = None,
    ) -> Notification:
        if not self._registry.has(channel):
            raise ChannelNotFoundError(f"Canal de notification inconnu : '{channel}'.")
        return Notification.objects.create(
            incident=incident,
            user=user,
            level=level,
            channel=channel,
            status=Notification.Status.PENDING,
            created_at=created_at or self._clock(),
        )

    def enqueue_for_recipients(
        self,
        incident: Incident,
        recipients: Iterable[User],
        level: int,
        channel_names: Sequence[str] | None = None,
        created_at: datetime | None = None,
    ) -> list[Notification]:
        """Create one PENDING notification per recipient and channel."""
        names = (
            tuple(channel_names)
            if channel_names is not None
            else self._registry.names()
        )
        for name in names:
            if not self._registry.has(name):
                raise ChannelNotFoundError(
                    f"Canal de notification inconnu : '{name}'."
                )

        at = created_at or self._clock()
        created: list[Notification] = []
        for user in recipients:
            for name in names:
                if name == Notification.Channel.EMAIL and not self._receives_email(user):
                    continue
                created.append(
                    self.enqueue(
                        incident=incident,
                        user=user,
                        level=level,
                        channel=name,
                        created_at=at,
                    )
                )
        return created

    def dispatch_pending(
        self,
        now: datetime | None = None,
        limit: int | None = None,
    ) -> DispatchSummary:
        """Attempt delivery of PENDING and retryable FAILED notifications."""
        at = now or self._clock()
        queryset = (
            Notification.objects.filter(
                status__in=[Notification.Status.PENDING, Notification.Status.FAILED],
                attempts__lt=self._max_attempts,
                incident__ended_at__isnull=True,
            )
            .select_related("incident__fridge", "user__profile")
            .order_by("created_at", "id")
        )
        if limit is not None:
            queryset = queryset[:limit]

        processed = sent = failed = 0
        for notification in queryset:
            result = self._attempt(notification, at)
            processed += 1
            if result.success:
                sent += 1
            else:
                failed += 1
        return DispatchSummary(at=at, processed=processed, sent=sent, failed=failed)

    def build_request(
        self,
        notification: Notification,
        occurred_at: datetime | None = None,
    ) -> NotificationRequest:
        incident = notification.incident
        fridge = incident.fridge
        user = notification.user
        temperature = self._current_temperature(incident)
        recipient_name = ""
        recipient_email = None
        ack_url = ""
        if user is not None:
            recipient_name = user.get_full_name() or user.username
            if self._receives_email(user) and user.email:
                recipient_email = user.email
            ack_url = AckLinkService(clock=self._clock).build_url(
                incident,
                user,
                now=occurred_at or self._clock(),
            )
        return NotificationRequest(
            notification_id=notification.pk,
            incident_id=incident.pk,
            incident_type=incident.type,
            incident_type_label=incident.get_type_display(),
            level=notification.level,
            fridge_name=fridge.name,
            fridge_location=fridge.location,
            temp_min=fridge.temp_min,
            temp_max=fridge.temp_max,
            temperature=temperature,
            recipient_id=user.pk if user is not None else None,
            recipient_name=recipient_name,
            recipient_email=recipient_email,
            message=self._message(incident, temperature),
            ack_url=ack_url,
            occurred_at=occurred_at or self._clock(),
        )

    def _attempt(
        self,
        notification: Notification,
        at: datetime,
    ) -> DeliveryResult:
        notification.attempts = (notification.attempts or 0) + 1
        try:
            channel = self._registry.get(notification.channel)
        except ChannelNotFoundError as exc:
            result = DeliveryResult.failure(str(exc))
        else:
            request = self.build_request(notification, occurred_at=at)
            try:
                result = channel.send(request)
            except Exception as exc:  # a channel must never crash the worker
                result = DeliveryResult.failure(
                    f"Erreur inattendue du canal '{notification.channel}' : {exc}"
                )
            if not isinstance(result, DeliveryResult):
                result = DeliveryResult.failure(
                    f"Le canal '{notification.channel}' n'a pas retourné de DeliveryResult."
                )

        if result.success:
            notification.status = Notification.Status.SENT
            notification.sent_at = at
            notification.error = ""
        else:
            notification.status = Notification.Status.FAILED
            notification.sent_at = None
            notification.error = result.detail or "Échec d'envoi sans détail."
        notification.save(update_fields=["status", "sent_at", "error", "attempts"])
        return result

    @staticmethod
    def _receives_email(user: User) -> bool:
        profile = getattr(user, "profile", None)
        if isinstance(profile, Profile):
            return profile.receives_email
        return True

    @staticmethod
    def _current_temperature(incident: Incident) -> float | None:
        if incident.type != Incident.Type.TEMP:
            return None
        latest = incident.fridge.measurements.order_by("-received_at", "-id").first()
        if latest is None or not latest.sensor_ok:
            return None
        return latest.temperature

    @staticmethod
    def _message(incident: Incident, temperature: float | None) -> str:
        fridge = incident.fridge
        if incident.type == Incident.Type.TEMP:
            bounds = f"{fridge.temp_min:g}–{fridge.temp_max:g} °C"
            if temperature is not None:
                return f"Température hors plage ({bounds}) : {temperature:g} °C."
            return f"Température hors plage ({bounds})."
        if incident.type == Incident.Type.SENSOR:
            return "Capteur défaillant (sensor_ok=false)."
        if incident.type == Incident.Type.OFFLINE:
            return (
                f"Aucune mesure depuis plus de {fridge.offline_after_min} minutes."
            )
        return f"Incident {incident.get_type_display()} en cours."
