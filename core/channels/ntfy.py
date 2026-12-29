import logging
import re

import requests
from django.conf import settings

from core.channels.base import NotificationChannel
from core.dto import DeliveryResult, NotificationRequest
from core.models import Profile

logger = logging.getLogger(__name__)

TOPIC_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class NtfyChannel(NotificationChannel):
    """ntfy plugin channel using the HTTP JSON publish API.

    Registered through ``settings.NOTIFICATION_CHANNELS``; neither the
    dispatcher nor the alert engine needs to know this channel exists. The
    recipient's topic comes from ``Profile.ntfy_topic`` and the signed
    acknowledgement link is exposed as an ntfy action button.
    """

    name = "ntfy"

    def send(self, request: NotificationRequest) -> DeliveryResult:
        topic = self._resolve_topic(request)
        if not topic:
            return DeliveryResult.failure(
                "Aucun topic ntfy configuré pour le destinataire."
            )
        if not TOPIC_PATTERN.match(topic):
            return DeliveryResult.failure("Topic ntfy invalide.")

        base_url = getattr(settings, "NTFY_BASE_URL", "https://ntfy.sh").strip()
        if not base_url:
            return DeliveryResult.failure("URL ntfy manquante dans la configuration.")
        base_url = base_url.rstrip("/")

        headers = {}
        access_token = getattr(settings, "NTFY_ACCESS_TOKEN", "")
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"

        try:
            response = requests.post(
                base_url,
                json=self._payload(request, topic),
                headers=headers,
                timeout=5,
            )
            response.raise_for_status()
        except requests.exceptions.RequestException as exc:
            detail = exc.response.text if exc.response is not None else str(exc)
            logger.error("Failed to send ntfy notification: %s", detail)
            return DeliveryResult.failure(f"ntfy Dispatch Error: {detail}")
        return DeliveryResult.ok(f"Notification ntfy envoyée ({topic}).")

    @staticmethod
    def _resolve_topic(request: NotificationRequest) -> str:
        if request.recipient_id is None:
            return ""
        topic = (
            Profile.objects.filter(user_id=request.recipient_id)
            .values_list("ntfy_topic", flat=True)
            .first()
        )
        return (topic or "").strip()

    def _payload(
        self,
        request: NotificationRequest,
        topic: str,
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "topic": topic,
            "title": self._title(request),
            "message": self._message(request),
            "priority": self._priority(request),
            "tags": ["warning"],
        }
        if request.ack_url:
            payload["actions"] = [
                {
                    "action": "view",
                    "label": "Je prends en charge",
                    "url": request.ack_url,
                    "clear": True,
                }
            ]
        return payload

    @staticmethod
    def _title(request: NotificationRequest) -> str:
        return (
            f"[ColdChain] N{request.level} - {request.incident_type_label}"
            f" - {request.fridge_name}"
        )

    @staticmethod
    def _message(request: NotificationRequest) -> str:
        lines: list[str] = []
        if request.message:
            lines.append(request.message)
        if request.fridge_location:
            lines.append(f"Emplacement : {request.fridge_location}")
        return "\n".join(lines) or request.incident_type_label

    @staticmethod
    def _priority(request: NotificationRequest) -> int:
        if request.level >= 3:
            return 5
        if request.level == 2:
            return 4
        return 3
