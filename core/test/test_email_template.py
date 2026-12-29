from datetime import UTC, datetime

from django.core import mail
from django.test import TestCase, override_settings

from core.channels.email import EmailChannel
from core.dto import NotificationRequest


def make_email_request():
    return NotificationRequest(
        notification_id=1,
        incident_id=1,
        incident_type="temp",
        incident_type_label="Température",
        level=1,
        fridge_name="ColdChain sensor",
        fridge_location="",
        temp_min=2.0,
        temp_max=None,
        temperature=36.5,
        recipient_id=1,
        recipient_name="",
        recipient_email="operator@example.com",
        message="Température hors plage (2–8 °C) : 36,5 °C.",
        occurred_at=datetime(2026, 12, 29, 10, 0, tzinfo=UTC),
    )


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="alerts@example.com",
    CRITICAL_TEMPERATURE_THRESHOLD=30.0,
)
class EmailAlertTemplateTests(TestCase):
    def test_channel_sends_rendered_html_and_plain_text_alternative(self):
        result = EmailChannel().send(make_email_request())

        self.assertTrue(result.success)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(
            message.subject,
            "[ColdChain] N1 — Température — ColdChain sensor",
        )
        self.assertEqual(message.from_email, "alerts@example.com")
        self.assertEqual(message.to, ["operator@example.com"])
        self.assertIn("36,5°C", message.body)
        self.assertEqual(len(message.alternatives), 1)

        html_message, content_type = message.alternatives[0]
        self.assertEqual(content_type, "text/html")
        self.assertIn("36,5°C", html_message)
        self.assertIn("30,0°C", html_message)
        self.assertIn('src="cid:coldchain-banner"', html_message)
        self.assertEqual(len(message.attachments), 1)
        self.assertEqual(message.attachments[0].get_content_type(), "image/png")
        self.assertEqual(
            message.attachments[0].get("Content-ID"),
            "<coldchain-banner>",
        )
        self.assertNotIn("{{", html_message)
        self.assertNotIn("tailwind_css", html_message)

    def test_dashboard_uses_web_logo_and_favicon(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(
            username="viewer",
            email="viewer@example.com",
            password="strong-pass-123",
        )
        self.client.force_login(user)
        response = self.client.get("/app/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "core/img/coldchain-logo-horizontal-light-bg.svg")
        self.assertContains(response, 'href="/static/core/img/favicon.svg"')
