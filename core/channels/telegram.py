import logging

import requests
from django.conf import settings
from django.utils.html import escape

from core.channels.base import NotificationChannel
from core.dto import DeliveryResult, NotificationRequest

logger = logging.getLogger(__name__)


class TelegramChannel(NotificationChannel):
    name = "telegram"

    def send(self, request: NotificationRequest) -> DeliveryResult:
        token = getattr(settings, "TELEGRAM_BOT_TOKEN", "")
        chat_id = request.telegram_chat_id or getattr(settings, "TELEGRAM_CHAT_ID", None)
        if not token or not chat_id:
            return DeliveryResult.failure("Configuration Telegram manquante (token ou chat_id).")

        try:
            response = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": self._format_message(request),
                    "parse_mode": "HTML",
                },
                timeout=5,
            )
            response.raise_for_status()
        except requests.exceptions.RequestException as exc:
            detail = exc.response.text if exc.response is not None else str(exc)
            logger.error("Failed to send Telegram notification: %s", detail)
            return DeliveryResult.failure(f"Telegram Dispatch Error: {detail}")
        return DeliveryResult.ok("Notification Telegram envoyée.")

    @staticmethod
    def _format_message(request: NotificationRequest) -> str:
        lines = [
            f"<b>Alerte {escape(request.incident_type_label)}</b> (N{request.level})",
            f"Frigo : <b>{escape(request.fridge_name)}</b>",
        ]
        if request.temperature is not None:
            temperature_line = f"Température : <b>{request.temperature:g} °C</b>"
            if request.temp_min is not None and request.temp_max is not None:
                temperature_line += (
                    f" (plage {request.temp_min:g}–{request.temp_max:g} °C)"
                )
            lines.append(temperature_line)
        if request.recipient_name:
            lines.append(f"Destinataire : {escape(request.recipient_name)}")
        if request.message:
            lines.append(escape(request.message))
        if request.ack_url:
            lines.append(
                f'<a href="{escape(request.ack_url)}">Je prends en charge</a>'
            )
        return "\n".join(lines)
