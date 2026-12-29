import logging
from email.mime.image import MIMEImage
from pathlib import Path

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import strip_tags

from core.channels.base import NotificationChannel
from core.dto import DeliveryResult, NotificationRequest

logger = logging.getLogger(__name__)


class EmailChannel(NotificationChannel):
    name = "email"

    def send(self, request: NotificationRequest) -> DeliveryResult:
        if not request.recipient_email:
            return DeliveryResult.failure("Aucune adresse e-mail pour le destinataire.")

        try:
            self._send(request)
        except Exception as exc:  # delivery failures must be recorded, not raised
            logger.error("Failed to send email notification: %s", exc)
            return DeliveryResult.failure(f"Email Dispatch Error: {exc}")
        return DeliveryResult.ok(f"Email envoyé à {request.recipient_email}.")

    def _send(self, request: NotificationRequest) -> None:
        threshold = (
            request.temp_max
            if request.temp_max is not None
            else settings.CRITICAL_TEMPERATURE_THRESHOLD
        )
        timestamp = request.occurred_at or timezone.localtime()
        context = {
            "temperature": request.temperature if request.temperature is not None else "—",
            "threshold": round(float(threshold), 1),
            "timestamp": timestamp,
            "device_name": request.fridge_name,
            "location": request.fridge_location,
            "recipient_name": request.recipient_name,
            "ack_url": request.ack_url,
            "dashboard_url": getattr(settings, "DASHBOARD_URL", ""),
            "settings_url": getattr(settings, "ALERT_SETTINGS_URL", ""),
        }
        html_message = render_to_string("temperature_alert.html", context)
        message = EmailMultiAlternatives(
            subject=self._subject(request),
            body=strip_tags(html_message),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[request.recipient_email],
        )
        message.attach_alternative(html_message, "text/html")

        banner_path = (
            Path(settings.BASE_DIR)
            / "core"
            / "static"
            / "core"
            / "img"
            / "banner-1200x320.png"
        )
        banner = MIMEImage(banner_path.read_bytes(), _subtype="png")
        banner.add_header("Content-ID", "<coldchain-banner>")
        banner.add_header(
            "Content-Disposition",
            "inline",
            filename="coldchain-banner.png",
        )
        message.attach(banner)
        message.send(fail_silently=False)

    @staticmethod
    def _subject(request: NotificationRequest) -> str:
        return (
            f"[ColdChain] N{request.level} — {request.incident_type_label}"
            f" — {request.fridge_name}"
        )
