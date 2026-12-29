from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings

from core.channels import (
    ChannelNotFoundError,
    ChannelRegistry,
    EmailChannel,
    InAppChannel,
    NotificationChannel,
    TelegramChannel,
)
from core.dto import DeliveryResult, NotificationRequest
from core.models import (
    Device,
    Fridge,
    Incident,
    IncidentEvent,
    Measurement,
    Notification,
)
from core.services.alert_engine import AlertEngine
from core.services.dispatcher import NotificationDispatcher
from core.services.incidents import IncidentService

User = get_user_model()
T0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class CapturingChannel(NotificationChannel):
    name = "capture"
    requests: list[NotificationRequest] = []

    def send(self, request: NotificationRequest) -> DeliveryResult:
        type(self).requests.append(request)
        return DeliveryResult.ok("captured")


class BoomChannel(NotificationChannel):
    name = "boom"

    def send(self, request: NotificationRequest) -> DeliveryResult:
        raise RuntimeError("boom")


class InvalidResultChannel(NotificationChannel):
    name = "invalid"

    def send(self, request: NotificationRequest) -> DeliveryResult:
        return None


def make_request(**overrides):
    values = {
        "notification_id": 1,
        "incident_id": 1,
        "incident_type": "temp",
        "incident_type_label": "Température",
        "level": 1,
        "fridge_name": "Frigo A",
        "fridge_location": "Labo 1",
        "temp_min": 2.0,
        "temp_max": 8.0,
        "temperature": 9.5,
        "recipient_id": 1,
        "recipient_name": "Alice Martin",
        "recipient_email": "alice@example.com",
        "message": "Température hors plage (2–8 °C) : 9.5 °C.",
        "occurred_at": T0,
    }
    values.update(overrides)
    return NotificationRequest(**values)


class ChannelContractTests(TestCase):
    def test_notification_channel_is_abstract(self):
        with self.assertRaises(TypeError):
            NotificationChannel()

    def test_default_channels_are_registered_and_implement_interface(self):
        registry = ChannelRegistry()

        self.assertEqual(
            registry.names(),
            ("email", "telegram", "in_app", "ntfy"),
        )
        for name in registry.names():
            self.assertIsInstance(registry.get(name), NotificationChannel)
        self.assertTrue(registry.has("email"))
        self.assertFalse(registry.has("pigeon"))

    def test_unknown_channel_is_rejected(self):
        with self.assertRaises(ChannelNotFoundError):
            ChannelRegistry().get("pigeon")

    def test_registry_rejects_invalid_plugin_paths(self):
        cases = {
            "missing": "core.channels.does_not_exist.MissingChannel",
            "not_channel": "core.channels.base.NotificationChannel",
            "wrong_name": "core.channels.email.TelegramChannel",
        }
        for name, path in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ImproperlyConfigured):
                    ChannelRegistry({name: path})

    def test_delivery_result_helpers(self):
        self.assertEqual(DeliveryResult.ok("ok"), DeliveryResult(True, "ok"))
        self.assertEqual(
            DeliveryResult.failure("nope"),
            DeliveryResult(False, "nope"),
        )


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="alerts@example.com",
)
class EmailChannelTests(TestCase):
    def test_missing_recipient_email_is_recorded_as_failure(self):
        result = EmailChannel().send(make_request(recipient_email=None))

        self.assertFalse(result.success)
        self.assertIn("adresse e-mail", result.detail)
        self.assertEqual(mail.outbox, [])

    @patch("core.channels.email.EmailMultiAlternatives.send")
    def test_smtp_error_is_returned_as_failure(self, send):
        send.side_effect = RuntimeError("SMTP down")

        result = EmailChannel().send(make_request())

        self.assertFalse(result.success)
        self.assertIn("SMTP down", result.detail)


class TelegramChannelTests(TestCase):
    @override_settings(TELEGRAM_BOT_TOKEN="token-123", TELEGRAM_CHAT_ID=42)
    @patch("core.channels.telegram.requests.post")
    def test_sends_html_message_through_bot_api(self, post):
        response = MagicMock()
        post.return_value = response

        result = TelegramChannel().send(make_request())

        self.assertTrue(result.success)
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertIn("bot token-123".replace(" ", ""), args[0])
        self.assertEqual(kwargs["json"]["chat_id"], 42)
        self.assertEqual(kwargs["json"]["parse_mode"], "HTML")
        text = kwargs["json"]["text"]
        self.assertIn("Frigo A", text)
        self.assertIn("N1", text)
        self.assertIn("9.5 °C", text)
        self.assertIn("Alice Martin", text)

    @override_settings(TELEGRAM_BOT_TOKEN="token-123", TELEGRAM_CHAT_ID=42)
    @patch("core.channels.telegram.requests.post")
    def test_telegram_error_is_returned_as_failure(self, post):
        import requests

        post.side_effect = requests.exceptions.RequestException("network down")

        result = TelegramChannel().send(make_request())

        self.assertFalse(result.success)
        self.assertIn("network down", result.detail)

    @override_settings(TELEGRAM_BOT_TOKEN="", TELEGRAM_CHAT_ID=None)
    @patch("core.channels.telegram.requests.post")
    def test_missing_telegram_configuration_fails_without_http_call(self, post):
        result = TelegramChannel().send(make_request())

        self.assertFalse(result.success)
        self.assertIn("Configuration Telegram", result.detail)
        post.assert_not_called()


class InAppChannelTests(TestCase):
    def setUp(self):
        fridge = Fridge.objects.create(name="Frigo A")
        self.incident = Incident.objects.create(
            fridge=fridge,
            type=Incident.Type.TEMP,
            started_at=T0,
            next_alert_at=T0,
        )

    def test_adds_notification_event_to_incident_timeline(self):
        result = InAppChannel().send(make_request(notification_id=7))

        self.assertTrue(result.success)
        event = self.incident.events.get()
        self.assertEqual(event.kind, IncidentEvent.Kind.NOTIFICATION_SENT)
        self.assertEqual(event.body, "Température hors plage (2–8 °C) : 9.5 °C.")
        self.assertEqual(event.created_at, T0)
        self.assertEqual(event.metadata["notification_id"], 7)
        self.assertEqual(event.metadata["recipient_name"], "Alice Martin")
        self.assertEqual(event.metadata["level"], 1)
        self.assertEqual(event.metadata["channel"], "in_app")

    def test_missing_incident_is_returned_as_failure(self):
        result = InAppChannel().send(make_request(incident_id=999))

        self.assertFalse(result.success)
        self.assertIn("Incident introuvable", result.detail)


class DispatcherTestCase(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(
            name="Frigo A",
            location="Labo 1",
            temp_min=2.0,
            temp_max=8.0,
        )
        self.device = Device.objects.create(device_id="DEV-A", fridge=self.fridge)
        self.incident = Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.TEMP,
            started_at=T0,
            next_alert_at=T0,
        )
        Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=9.5,
            humidity=50.0,
            sensor_ok=True,
            received_at=T0,
        )
        self.user = User.objects.create_user(
            username="alice",
            email="alice@example.com",
            password="x",
            first_name="Alice",
            last_name="Martin",
        )


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="alerts@example.com",
    NOTIFICATION_CHANNELS={
        "email": "core.channels.email.EmailChannel",
        "in_app": "core.channels.in_app.InAppChannel",
    },
)
class DispatcherOutboxTests(DispatcherTestCase):
    def test_enqueue_creates_pending_notification_per_recipient_and_channel(self):
        dispatcher = NotificationDispatcher(clock=lambda: T0)

        created = dispatcher.enqueue_for_recipients(
            self.incident,
            [self.user],
            level=1,
            created_at=T0,
        )

        self.assertEqual(len(created), 2)
        self.assertEqual(
            set(Notification.objects.values_list("channel", "status")),
            {
                ("email", Notification.Status.PENDING),
                ("in_app", Notification.Status.PENDING),
            },
        )
        self.assertTrue(all(row.created_at == T0 for row in created))

    def test_email_opt_out_skips_email_channel(self):
        self.user.profile.receives_email = False
        self.user.profile.save(update_fields=["receives_email"])
        dispatcher = NotificationDispatcher()

        created = dispatcher.enqueue_for_recipients(
            self.incident,
            [self.user],
            level=2,
        )

        self.assertEqual([row.channel for row in created], ["in_app"])

    def test_enqueue_rejects_unknown_channel_name(self):
        dispatcher = NotificationDispatcher()

        with self.assertRaises(ChannelNotFoundError):
            dispatcher.enqueue_for_recipients(
                self.incident,
                [self.user],
                level=1,
                channel_names=["pigeon"],
            )
        with self.assertRaises(ChannelNotFoundError):
            dispatcher.enqueue(
                incident=self.incident,
                user=self.user,
                level=1,
                channel="pigeon",
            )

    def test_dispatch_sends_pending_rows_and_marks_them_sent(self):
        dispatcher = NotificationDispatcher(clock=lambda: T0, max_attempts=3)
        dispatcher.enqueue_for_recipients(
            self.incident,
            [self.user],
            level=1,
            created_at=T0,
        )

        summary = dispatcher.dispatch_pending(now=T0 + timedelta(seconds=5))

        self.assertEqual(summary.processed, 2)
        self.assertEqual(summary.sent, 2)
        self.assertEqual(summary.failed, 0)
        rows = list(Notification.objects.order_by("channel"))
        self.assertTrue(all(row.status == Notification.Status.SENT for row in rows))
        self.assertTrue(
            all(row.sent_at == T0 + timedelta(seconds=5) for row in rows)
        )
        self.assertTrue(all(row.attempts == 1 for row in rows))
        self.assertTrue(all(row.error == "" for row in rows))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["alice@example.com"])
        self.assertEqual(
            self.incident.events.filter(kind=IncidentEvent.Kind.NOTIFICATION_SENT).count(),
            1,
        )

        second = dispatcher.dispatch_pending(now=T0 + timedelta(seconds=10))
        self.assertEqual(second.processed, 0)
        self.assertEqual(len(mail.outbox), 1)

    def test_unknown_outbox_channel_is_recorded_as_failure(self):
        notification = Notification.objects.create(
            incident=self.incident,
            user=self.user,
            level=1,
            channel="pigeon",
        )

        summary = NotificationDispatcher(clock=lambda: T0).dispatch_pending(now=T0)

        self.assertEqual(summary.failed, 1)
        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.Status.FAILED)
        self.assertIn("inconnu", notification.error)
        self.assertEqual(notification.attempts, 1)

    def test_limit_caps_rows_processed_per_pass(self):
        dispatcher = NotificationDispatcher(clock=lambda: T0)
        dispatcher.enqueue_for_recipients(
            self.incident,
            [self.user],
            level=1,
            created_at=T0,
        )

        first = dispatcher.dispatch_pending(now=T0, limit=1)
        second = dispatcher.dispatch_pending(now=T0, limit=10)

        self.assertEqual(first.processed, 1)
        self.assertEqual(second.processed, 1)
        self.assertEqual(
            Notification.objects.filter(status=Notification.Status.SENT).count(),
            2,
        )

    def test_invalid_max_attempts_is_rejected(self):
        with self.assertRaises(ValueError):
            NotificationDispatcher(max_attempts=0)


class DispatcherFailureTests(DispatcherTestCase):
    def test_failed_delivery_is_recorded_and_retried_until_success(self):
        no_email_user = User.objects.create_user(
            username="nomail",
            email="",
            password="x",
        )
        dispatcher = NotificationDispatcher(
            registry=ChannelRegistry(
                {"email": "core.channels.email.EmailChannel"}
            ),
            clock=lambda: T0,
            max_attempts=3,
        )
        notification = dispatcher.enqueue(
            incident=self.incident,
            user=no_email_user,
            level=1,
            channel="email",
            created_at=T0,
        )

        first = dispatcher.dispatch_pending(now=T0)

        self.assertEqual(first.failed, 1)
        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.Status.FAILED)
        self.assertEqual(notification.attempts, 1)
        self.assertIsNone(notification.sent_at)
        self.assertIn("adresse e-mail", notification.error)

        notification.user = self.user
        notification.save(update_fields=["user"])

        second = dispatcher.dispatch_pending(now=T0 + timedelta(minutes=1))

        self.assertEqual(second.sent, 1)
        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.Status.SENT)
        self.assertEqual(notification.attempts, 2)
        self.assertEqual(notification.error, "")
        self.assertEqual(notification.sent_at, T0 + timedelta(minutes=1))

    def test_failed_delivery_stops_retrying_after_max_attempts(self):
        no_email_user = User.objects.create_user(
            username="nomail",
            email="",
            password="x",
        )
        dispatcher = NotificationDispatcher(
            registry=ChannelRegistry(
                {"email": "core.channels.email.EmailChannel"}
            ),
            clock=lambda: T0,
            max_attempts=2,
        )
        notification = dispatcher.enqueue(
            incident=self.incident,
            user=no_email_user,
            level=1,
            channel="email",
            created_at=T0,
        )

        dispatcher.dispatch_pending(now=T0)
        dispatcher.dispatch_pending(now=T0 + timedelta(minutes=1))
        exhausted = dispatcher.dispatch_pending(now=T0 + timedelta(minutes=2))

        self.assertEqual(exhausted.processed, 0)
        notification.refresh_from_db()
        self.assertEqual(notification.attempts, 2)
        self.assertEqual(notification.status, Notification.Status.FAILED)

    def test_unexpected_channel_exception_is_recorded_as_failure(self):
        dispatcher = NotificationDispatcher(
            registry=ChannelRegistry(
                {"boom": "core.test.test_notifications.BoomChannel"}
            ),
            clock=lambda: T0,
        )
        notification = dispatcher.enqueue(
            incident=self.incident,
            user=self.user,
            level=1,
            channel="boom",
            created_at=T0,
        )

        summary = dispatcher.dispatch_pending(now=T0)

        self.assertEqual(summary.failed, 1)
        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.Status.FAILED)
        self.assertIn("boom", notification.error)

    def test_channel_returning_wrong_type_is_recorded_as_failure(self):
        dispatcher = NotificationDispatcher(
            registry=ChannelRegistry(
                {"invalid": "core.test.test_notifications.InvalidResultChannel"}
            ),
            clock=lambda: T0,
        )
        notification = dispatcher.enqueue(
            incident=self.incident,
            user=self.user,
            level=1,
            channel="invalid",
            created_at=T0,
        )

        dispatcher.dispatch_pending(now=T0)

        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.Status.FAILED)
        self.assertIn("DeliveryResult", notification.error)


class DispatcherRequestTests(DispatcherTestCase):
    def setUp(self):
        super().setUp()
        CapturingChannel.requests = []

    def test_builds_recipient_incident_and_measurement_request(self):
        dispatcher = NotificationDispatcher(
            registry=ChannelRegistry(
                {"capture": "core.test.test_notifications.CapturingChannel"}
            ),
            clock=lambda: T0,
        )
        dispatcher.enqueue(
            incident=self.incident,
            user=self.user,
            level=2,
            channel="capture",
            created_at=T0,
        )

        dispatcher.dispatch_pending(now=T0 + timedelta(seconds=3))

        self.assertEqual(len(CapturingChannel.requests), 1)
        request = CapturingChannel.requests[0]
        self.assertEqual(request.incident_id, self.incident.pk)
        self.assertEqual(request.incident_type, Incident.Type.TEMP)
        self.assertEqual(request.incident_type_label, "Température")
        self.assertEqual(request.level, 2)
        self.assertEqual(request.fridge_name, "Frigo A")
        self.assertEqual(request.fridge_location, "Labo 1")
        self.assertEqual(request.temp_min, 2.0)
        self.assertEqual(request.temp_max, 8.0)
        self.assertEqual(request.temperature, 9.5)
        self.assertEqual(request.recipient_id, self.user.pk)
        self.assertEqual(request.recipient_name, "Alice Martin")
        self.assertEqual(request.recipient_email, "alice@example.com")
        self.assertIn("Température hors plage", request.message)
        self.assertIn("9.5 °C", request.message)
        self.assertEqual(request.occurred_at, T0 + timedelta(seconds=3))

    def test_plugin_channel_is_loaded_from_settings_without_code_change(self):
        with self.settings(
            NOTIFICATION_CHANNELS={
                "capture": "core.test.test_notifications.CapturingChannel"
            }
        ):
            dispatcher = NotificationDispatcher(clock=lambda: T0)
            dispatcher.enqueue(
                incident=self.incident,
                user=self.user,
                level=1,
                channel="capture",
                created_at=T0,
            )
            summary = dispatcher.dispatch_pending(now=T0)

        self.assertEqual(summary.sent, 1)
        self.assertEqual(len(CapturingChannel.requests), 1)

    def test_alert_engine_tick_dispatches_pending_notifications(self):
        CapturingChannel.requests = []
        dispatcher = NotificationDispatcher(
            registry=ChannelRegistry(
                {"capture": "core.test.test_notifications.CapturingChannel"}
            ),
            clock=lambda: T0,
        )
        notification = dispatcher.enqueue(
            incident=self.incident,
            user=self.user,
            level=1,
            channel="capture",
            created_at=T0,
        )
        engine = AlertEngine(
            incident_service=IncidentService(clock=lambda: T0),
            dispatcher=dispatcher,
            clock=lambda: T0,
        )

        result = engine.tick(now=T0)

        self.assertEqual(result.notifications_processed, 1)
        self.assertEqual(result.notifications_sent, 1)
        self.assertEqual(result.notifications_failed, 0)
        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.Status.SENT)
        self.assertEqual(len(CapturingChannel.requests), 1)

    def test_offline_incident_message_does_not_include_temperature(self):
        offline_fridge = Fridge.objects.create(name="Frigo B")
        offline = Incident.objects.create(
            fridge=offline_fridge,
            type=Incident.Type.OFFLINE,
            started_at=T0 + timedelta(hours=1),
            next_alert_at=T0 + timedelta(hours=1),
        )
        dispatcher = NotificationDispatcher(clock=lambda: T0)

        request = dispatcher.build_request(
            Notification(
                pk=1,
                incident=offline,
                user=self.user,
                level=1,
                channel="email",
            ),
            occurred_at=T0,
        )

        self.assertIsNone(request.temperature)
        self.assertIn("Aucune mesure depuis plus de 45 minutes", request.message)
