from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.urls import reverse
from django.utils import timezone

from core.Exceptions import InvalidAccessTokenError

ACCESS_TOKEN_SALT = "coldchain.operator-access"
DEFAULT_MAX_AGE_SECONDS = 7 * 24 * 3600
DEFAULT_BASE_URL = "http://localhost:8000"
SESSION_KEY = "coldchain_operator_id"


@dataclass(frozen=True)
class AccessToken:
    """Decoded content of a signed operator access link."""

    user_id: int


class OperatorAccessService:
    """Signed personal access links kept as an optional password-less path.

    Operators normally log in with the username/email and password created by
    an administrator in /admin/. A personal signed link can still open a
    scoped operator session directly when one is issued.
    """

    def __init__(
        self,
        max_age_seconds: int | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_age_seconds is None:
            max_age_seconds = getattr(
                settings,
                "OPERATOR_LINK_MAX_AGE_SECONDS",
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
        user,
        now: datetime | None = None,
    ) -> str:
        at = now or self._clock()
        payload = {"u": user.pk, "ts": int(at.timestamp())}
        return signing.dumps(payload, salt=ACCESS_TOKEN_SALT, compress=True)

    def parse_token(
        self,
        token: str,
        now: datetime | None = None,
    ) -> AccessToken:
        if not isinstance(token, str) or not token:
            raise InvalidAccessTokenError("Lien d'accès opérateur invalide.")
        try:
            data = signing.loads(token, salt=ACCESS_TOKEN_SALT)
        except signing.BadSignature as exc:
            raise InvalidAccessTokenError(
                "Lien d'accès opérateur invalide."
            ) from exc
        if not isinstance(data, dict):
            raise InvalidAccessTokenError("Lien d'accès opérateur invalide.")
        user_id = data.get("u")
        timestamp = data.get("ts")
        if not self._is_int(user_id) or not self._is_int(timestamp):
            raise InvalidAccessTokenError("Lien d'accès opérateur invalide.")

        at = now or self._clock()
        age = at.timestamp() - timestamp
        if age > self._max_age_seconds or age < -300:
            raise InvalidAccessTokenError("Lien d'accès opérateur expiré.")
        return AccessToken(user_id=user_id)

    def build_path(
        self,
        user,
        now: datetime | None = None,
    ) -> str:
        token = self.make_token(user, now=now)
        return reverse("operator-access", kwargs={"token": token})

    def build_url(
        self,
        user,
        now: datetime | None = None,
        base_url: str | None = None,
    ) -> str:
        base = (
            base_url
            or getattr(settings, "APP_BASE_URL", "")
            or DEFAULT_BASE_URL
        ).rstrip("/")
        return f"{base}{self.build_path(user, now=now)}"

    @staticmethod
    def _is_int(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)


def open_operator_session(request, user) -> None:
    """Mark the request session as an operator session for ``user``."""
    request.session.cycle_key()
    request.session[SESSION_KEY] = user.pk
    service = OperatorAccessService()
    request.session.set_expiry(service.max_age_seconds)


def clear_operator_session(request) -> None:
    if SESSION_KEY in request.session:
        del request.session[SESSION_KEY]


def get_session_operator(request):
    """Return the active operator user from the signed session, if any."""
    if request is None:
        return None
    session = getattr(request, "session", None)
    if session is None:
        return None
    user_id = session.get(SESSION_KEY)
    if not user_id:
        return None
    User = get_user_model()
    return User.objects.filter(pk=user_id, is_active=True).first()
