from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.core import signing
from django.urls import reverse
from django.utils import timezone

from core.Exceptions import InvalidAckTokenError

ACK_TOKEN_SALT = "coldchain.incident-ack"
DEFAULT_MAX_AGE_SECONDS = 7 * 24 * 3600
DEFAULT_BASE_URL = "http://localhost:8000"


@dataclass(frozen=True)
class AckToken:
    """Decoded content of a signed acknowledgement link."""

    incident_id: int
    user_id: int | None = None


class AckLinkService:
    """Builds and verifies signed, recipient-bound acknowledgement links.

    The token embeds the incident and recipient ids plus an issue timestamp and
    is signed with ``SECRET_KEY``; it cannot be forged or altered. A link is
    single-use in practice: the first acknowledgement wins, and once the
    incident has an ``acked_at`` the link only displays the existing receipt
    without allowing another acknowledgement.
    """

    def __init__(
        self,
        max_age_seconds: int | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_age_seconds is None:
            max_age_seconds = getattr(
                settings,
                "ACK_LINK_MAX_AGE_SECONDS",
                DEFAULT_MAX_AGE_SECONDS,
            )
        if max_age_seconds <= 0:
            raise ValueError("max_age_seconds must be at least 1.")
        self._max_age_seconds = int(max_age_seconds)
        self._clock = clock or timezone.now

    @property
    def max_age_seconds(self) -> int:
        return self._max_age_seconds

    def make_token(
        self,
        incident,
        user=None,
        now: datetime | None = None,
    ) -> str:
        at = now or self._clock()
        payload = {
            "i": incident.pk,
            "u": user.pk if user is not None else None,
            "ts": int(at.timestamp()),
        }
        return signing.dumps(payload, salt=ACK_TOKEN_SALT, compress=True)

    def parse_token(
        self,
        token: str,
        now: datetime | None = None,
    ) -> AckToken:
        if not isinstance(token, str) or not token:
            raise InvalidAckTokenError("Lien d'acquittement invalide.")
        try:
            data = signing.loads(token, salt=ACK_TOKEN_SALT)
        except signing.BadSignature as exc:
            raise InvalidAckTokenError("Lien d'acquittement invalide.") from exc
        if not isinstance(data, dict):
            raise InvalidAckTokenError("Lien d'acquittement invalide.")

        incident_id = data.get("i")
        user_id = data.get("u")
        timestamp = data.get("ts")
        if not self._is_int(incident_id) or not self._is_int(timestamp):
            raise InvalidAckTokenError("Lien d'acquittement invalide.")
        if user_id is not None and not self._is_int(user_id):
            raise InvalidAckTokenError("Lien d'acquittement invalide.")

        at = now or self._clock()
        age = at.timestamp() - timestamp
        if age > self._max_age_seconds or age < -300:
            raise InvalidAckTokenError("Lien d'acquittement expiré.")
        return AckToken(incident_id=incident_id, user_id=user_id)

    def build_path(
        self,
        incident,
        user=None,
        now: datetime | None = None,
    ) -> str:
        token = self.make_token(incident, user=user, now=now)
        return reverse("incident-ack-link", kwargs={"token": token})

    def build_url(
        self,
        incident,
        user=None,
        now: datetime | None = None,
        base_url: str | None = None,
    ) -> str:
        base = (
            base_url
            or getattr(settings, "APP_BASE_URL", "")
            or DEFAULT_BASE_URL
        ).rstrip("/")
        return f"{base}{self.build_path(incident, user=user, now=now)}"

    @staticmethod
    def _is_int(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)
