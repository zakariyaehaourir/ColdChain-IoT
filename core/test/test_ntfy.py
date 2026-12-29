from datetime import UTC, datetime
from unittest.mock import Mock, patch
from urllib.parse import urlparse

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.channels import ChannelRegistry, NotificationChannel
from core.channels.ntfy import NtfyChannel
from core.dto import NotificationRequest
from core.models import (
    Device,
    EscalationChain,
    Fridge,
    Incident,
    Measurement,
    Notification,
    Profile,
)
from core.services.dispatcher import NotificationDispatcher

User = get_user_model()
T0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


def make_ntfy_request(recipient_id=1, **overrides):
    values = {
        "notification_id": 1,
        "incident_id": 1,
        "incident_type": "temp",
        "incident_type_label": "Température",
        "level": 1,
        "fridge_name": "Frigo A",
        "fridge_location": "Labo",
        "temp_min": 2.0,
        "temp_max": 8.0,
        "temperature": 9.5,
        "recipient_id": recipient_id,
        "recipient_name": "Alice Martin",
        "message": "Température hors plage (2-8 °C) : 9,5 °C.",
        "ack_url": "https://coldchain.example/ack/token/",
        "occurred_at": T0,
    }
    values.update(overrides)
    return NotificationRequest(**values)


@override_settings(NTFY_BASE_URL="https://ntfy.sh", NTFY_ACCESS_TOKEN="")
class NtfyChannelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="alice",
            email="alice@example.com",
        )
        self.user.profile.ntfy_topic = "ops-alice"
        self.user.profile.save(update_fields=["ntfy_topic"])

    def test_ntfy_is_registered_by_settings_as_a_plugin(self):
        registry = ChannelRegistry()

        self.assertTrue(registry.has("ntfy"))
        channel = registry.get("ntfy")
        self.assertIsInstance(channel, NtfyChannel)
        self.assertIsInstance(channel, NotificationChannel)

    @patch("core.channels.ntfy.requests.post")
    def test_send_publishes_json_with_ack_action(self, post):
        post.return_value = Mock()
        request = make_ntfy_request(recipient_id=self.user.pk, level=2)

        result = NtfyChannel().send(request)

        self.assertTrue(result.success)
        self.assertIn("ops-alice", result.detail)
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://ntfy.sh")
        self.assertEqual(kwargs["timeout"], 5)
        self.assertEqual(kwargs["headers"], {})
        payload = kwargs["json"]
        self.assertEqual(payload["topic"], "ops-alice")
        self.assertEqual(
            payload["title"],
            "[ColdChain] N2 - Température - Frigo A",
        )
        self.assertIn("Température hors plage", payload["message"])
        self.assertIn("Emplacement : Labo", payload["message"])
        self.assertEqual(payload["priority"], 4)
        self.assertEqual(payload["tags"], ["warning"])
        self.assertEqual(
            payload["actions"],
            [
                {
                    "action": "view",
                    "label": "Je prends en charge",
                    "url": "https://coldchain.example/ack/token/",
                    "clear": True,
                }
            ],
        )
        post.return_value.raise_for_status.assert_called_once()

    @patch("core.channels.ntfy.requests.post")
    def test_level_three_uses_max_priority_and_without_ack_url_has_no_action(
        self,
        post,
    ):
        post.return_value = Mock()
        request = make_ntfy_request(
            recipient_id=self.user.pk,
            level=3,
            ack_url="",
        )

        result = NtfyChannel().send(request)

        self.assertTrue(result.success)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["priority"], 5)
        self.assertNotIn("actions", payload)

    @patch("core.channels.ntfy.requests.post")
    @override_settings(
        NTFY_BASE_URL="https://ntfy.example.com/",
        NTFY_ACCESS_TOKEN="secret-token",
    )
    def test_custom_server_and_access_token(self, post):
        post.return_value = Mock()

        result = NtfyChannel().send(make_ntfy_request(self.user.pk))

        self.assertTrue(result.success)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://ntfy.example.com")
        self.assertEqual(
            kwargs["headers"],
            {"Authorization": "Bearer secret-token"},
        )

    @patch("core.channels.ntfy.requests.post")
    def test_missing_or_invalid_topic_returns_failure_without_request(self, post):
        missing = User.objects.create_user(username="bob")
        request = make_ntfy_request(recipient_id=missing.pk)

        result = NtfyChannel().send(request)

        self.assertFalse(result.success)
        self.assertIn("Aucun topic ntfy", result.detail)
        post.assert_not_called()

        missing.profile.ntfy_topic = "bad topic/../x"
        missing.profile.save(update_fields=["ntfy_topic"])
        result = NtfyChannel().send(make_ntfy_request(missing.pk))
        self.assertFalse(result.success)
        self.assertIn("invalide", result.detail)
        post.assert_not_called()

    @patch("core.channels.ntfy.requests.post")
    def test_http_error_is_returned_as_failure(self, post):
        response = Mock()
        response.text = "forbidden"
        error = requests.exceptions.HTTPError("403", response=response)
        post.return_value.raise_for_status.side_effect = error

        result = NtfyChannel().send(make_ntfy_request(self.user.pk))

        self.assertFalse(result.success)
        self.assertIn("ntfy Dispatch Error", result.detail)
        self.assertIn("forbidden", result.detail)

    @patch("core.channels.ntfy.requests.post")
    def test_network_error_is_returned_as_failure(self, post):
        post.side_effect = requests.exceptions.ConnectionError("network down")

        result = NtfyChannel().send(make_ntfy_request(self.user.pk))

        self.assertFalse(result.success)
        self.assertIn("network down", result.detail)


@override_settings(NTFY_BASE_URL="https://ntfy.sh", NTFY_ACCESS_TOKEN="")
class NtfyOutboxIntegrationTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(
            name="Frigo A",
            location="Labo",
            temp_min=2.0,
            temp_max=8.0,
        )
        self.device = Device.objects.create(
            device_id="DEV-A",
            fridge=self.fridge,
        )
        self.user = User.objects.create_user(
            username="alice",
            email="alice@example.com",
        )
        self.user.profile.ntfy_topic = "ops-alice"
        self.user.profile.save(update_fields=["ntfy_topic"])
        EscalationChain.objects.create(
            fridge=self.fridge,
            level=EscalationChain.Level.N1,
            user=self.user,
        )
        self.incident = Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.TEMP,
            started_at=T0,
            next_alert_at=T0,
        )
        Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=9.0,
            humidity=50.0,
            sensor_ok=True,
            received_at=T0,
        )
        self.dispatcher = NotificationDispatcher(
            registry=ChannelRegistry(
                {"ntfy": "core.channels.ntfy.NtfyChannel"}
            ),
            clock=lambda: T0,
        )

    @patch("core.channels.ntfy.requests.post")
    def test_success_is_recorded_sent_in_outbox_with_signed_action_link(self, post):
        post.return_value = Mock()
        row = self.dispatcher.enqueue(
            incident=self.incident,
            user=self.user,
            level=1,
            channel="ntfy",
            created_at=T0,
        )

        summary = self.dispatcher.dispatch_pending(now=T0)

        self.assertEqual(summary.sent, 1)
        row.refresh_from_db()
        self.assertEqual(row.status, Notification.Status.SENT)
        self.assertEqual(row.error, "")
        self.assertEqual(row.attempts, 1)
        self.assertEqual(row.sent_at, T0)

        action_url = post.call_args.kwargs["json"]["actions"][0]["url"]
        path = urlparse(action_url).path
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Je prends en charge")
        self.assertRedirects(
            self.client.post(path),
            path,
            fetch_redirect_response=False,
        )
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.user)

    @patch("core.channels.ntfy.requests.post")
    def test_failure_is_recorded_failed_in_outbox_with_error(self, post):
        post.side_effect = requests.exceptions.ConnectionError("down")
        row = self.dispatcher.enqueue(
            incident=self.incident,
            user=self.user,
            level=1,
            channel="ntfy",
            created_at=T0,
        )

        summary = self.dispatcher.dispatch_pending(now=T0)

        self.assertEqual(summary.failed, 1)
        row.refresh_from_db()
        self.assertEqual(row.status, Notification.Status.FAILED)
        self.assertIn("down", row.error)
        self.assertIsNone(row.sent_at)
        self.assertEqual(row.attempts, 1)

    @patch("core.channels.ntfy.requests.post")
    def test_missing_topic_is_recorded_failed_in_outbox(self, post):
        Profile.objects.filter(user=self.user).update(ntfy_topic="")
        row = self.dispatcher.enqueue(
            incident=self.incident,
            user=self.user,
            level=1,
            channel="ntfy",
            created_at=T0,
        )

        summary = self.dispatcher.dispatch_pending(now=T0)

        self.assertEqual(summary.failed, 1)
        row.refresh_from_db()
        self.assertEqual(row.status, Notification.Status.FAILED)
        self.assertIn("Aucun topic ntfy", row.error)
        post.assert_not_called()
