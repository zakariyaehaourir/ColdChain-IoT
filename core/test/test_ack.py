from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from core.channels.telegram import TelegramChannel
from core.dto import NotificationRequest
from core.Exceptions import InvalidAckTokenError
from core.models import (
    Device,
    EscalationChain,
    EventLog,
    Fridge,
    Incident,
    IncidentEvent,
    Measurement,
    Notification,
)
from core.services.ack_links import AckLinkService
from core.services.dispatcher import NotificationDispatcher
from core.services.incidents import IncidentService

User = get_user_model()
T0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class AckLinkServiceTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")
        self.incident = Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.TEMP,
            started_at=T0,
            next_alert_at=T0,
        )
        self.user = User.objects.create_user(username="alice", email="a@example.com")

    def test_token_roundtrip_and_path(self):
        service = AckLinkService(clock=lambda: T0)
        token = service.make_token(self.incident, self.user, now=T0)

        parsed = service.parse_token(token, now=T0 + timedelta(minutes=5))

        self.assertEqual(parsed.incident_id, self.incident.pk)
        self.assertEqual(parsed.user_id, self.user.pk)
        path = service.build_path(self.incident, self.user, now=T0)
        self.assertTrue(path.startswith(f"/ack/{token}/"))

    def test_token_without_user_and_absolute_url(self):
        service = AckLinkService(clock=lambda: T0)
        token = service.make_token(self.incident, now=T0)

        parsed = service.parse_token(token, now=T0)

        self.assertIsNone(parsed.user_id)
        url = service.build_url(
            self.incident,
            now=T0,
            base_url="https://coldchain.example.com/",
        )
        self.assertTrue(url.startswith("https://coldchain.example.com/ack/"))
        self.assertTrue(url.endswith("/"))

    @override_settings(ACK_LINK_MAX_AGE_SECONDS=60)
    def test_expired_token_is_rejected(self):
        service = AckLinkService(clock=lambda: T0)
        token = service.make_token(self.incident, self.user, now=T0)

        with self.assertRaises(InvalidAckTokenError):
            service.parse_token(token, now=T0 + timedelta(seconds=61))

    def test_tampered_and_malformed_tokens_are_rejected(self):
        service = AckLinkService(clock=lambda: T0)
        token = service.make_token(self.incident, self.user, now=T0)

        for candidate in ("", "not-a-token", token[:-1] + "x"):
            with self.subTest(candidate=candidate):
                with self.assertRaises(InvalidAckTokenError):
                    service.parse_token(candidate, now=T0)

    def test_max_age_must_be_positive(self):
        with self.assertRaises(ValueError):
            AckLinkService(max_age_seconds=0)


class AckTestCase(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(
            name="Frigo A",
            location="Labo",
            temp_min=2.0,
            temp_max=8.0,
        )
        self.device = Device.objects.create(device_id="DEV-A", fridge=self.fridge)
        self.n1 = User.objects.create_user(
            username="alice",
            email="alice@example.com",
            first_name="Alice",
        )
        self.n2 = User.objects.create_user(
            username="bob",
            email="bob@example.com",
        )
        self.outsider = User.objects.create_user(
            username="dave",
            email="dave@example.com",
        )
        self.admin = User.objects.create_superuser(
            username="root",
            email="root@example.com",
        )
        EscalationChain.objects.create(
            fridge=self.fridge,
            level=EscalationChain.Level.N1,
            user=self.n1,
        )
        EscalationChain.objects.create(
            fridge=self.fridge,
            level=EscalationChain.Level.N2,
            user=self.n2,
        )
        measurement = Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=9.0,
            humidity=50.0,
            sensor_ok=True,
            received_at=T0,
        )
        self.incident = IncidentService(clock=lambda: T0).evaluate_measurement(
            measurement,
            now=T0,
        )

    def ack_url(self, user=None):
        return f"/incidents/{self.incident.pk}/ack/"

    def post_ack(self, user=None, data=None, **extra):
        if user is not None:
            self.client.force_login(user)
        return self.client.post(
            self.ack_url(),
            data or {},
            HTTP_ACCEPT="application/json",
            **extra,
        )


class IncidentAckEndpointTests(AckTestCase):
    def test_chain_member_acknowledges_via_post(self):
        response = self.post_ack(self.n1)

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["acknowledged"])
        self.assertFalse(payload["already_acknowledged"])
        self.assertEqual(payload["incident_id"], self.incident.pk)
        self.assertEqual(payload["acked_by"], "alice")
        self.assertTrue(payload["acked_at"])

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.n1)
        self.assertIsNotNone(self.incident.acked_at)
        self.assertEqual(
            self.incident.events.filter(kind=IncidentEvent.Kind.ACK).count(),
            1,
        )
        self.assertEqual(
            EventLog.objects.filter(type="incident_acked").count(),
            1,
        )

    def test_admin_profile_and_superuser_can_acknowledge(self):
        role_admin = User.objects.create_user(
            username="manager",
            email="manager@example.com",
        )
        role_admin.profile.role = role_admin.profile.Role.ADMIN
        role_admin.profile.save()

        for user in (role_admin, self.admin):
            with self.subTest(user=user.username):
                incident = Incident.objects.create(
                    fridge=Fridge.objects.create(name=f"Frigo {user.username}"),
                    type=Incident.Type.SENSOR,
                    started_at=T0 + timedelta(hours=1),
                )
                self.client.force_login(user)
                response = self.client.post(
                    f"/incidents/{incident.pk}/ack/",
                    HTTP_ACCEPT="application/json",
                )
                self.assertEqual(response.status_code, 200)
                incident.refresh_from_db()
                self.assertEqual(incident.acked_by, user)

    def test_outsider_is_forbidden_and_nothing_changes(self):
        response = self.post_ack(self.outsider)

        self.assertEqual(response.status_code, 403)
        self.assertIn("detail", response.json())
        self.incident.refresh_from_db()
        self.assertIsNone(self.incident.acked_at)
        self.assertFalse(
            self.incident.events.filter(kind=IncidentEvent.Kind.ACK).exists()
        )

    def test_anonymous_is_forbidden(self):
        response = self.client.post(
            self.ack_url(),
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 403)
        self.incident.refresh_from_db()
        self.assertIsNone(self.incident.acked_at)

    def test_acknowledgement_is_idempotent_and_first_wins(self):
        first = self.post_ack(self.n1)
        self.assertEqual(first.status_code, 200)

        self.client.logout()
        second = self.post_ack(self.n2)

        self.assertEqual(second.status_code, 200)
        payload = second.json()
        self.assertTrue(payload["acknowledged"])
        self.assertTrue(payload["already_acknowledged"])
        self.assertEqual(payload["acked_by"], "alice")
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.n1)
        self.assertEqual(
            self.incident.events.filter(kind=IncidentEvent.Kind.ACK).count(),
            1,
        )

    def test_form_post_redirects_to_safe_next_or_home(self):
        response = self.client.post(
            self.ack_url(),
            {"next": "/app/"},
        )
        self.assertNotEqual(response.status_code, 200)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/login/?next="))

        self.client.force_login(self.n2)
        fridge_b = Fridge.objects.create(name="Frigo B")
        EscalationChain.objects.create(
            fridge=fridge_b,
            level=EscalationChain.Level.N1,
            user=self.n2,
        )
        incident = Incident.objects.create(
            fridge=fridge_b,
            type=Incident.Type.TEMP,
            started_at=T0,
        )
        response = self.client.post(
            f"/incidents/{incident.pk}/ack/",
            {"next": "/history/"},
        )
        self.assertRedirects(response, "/history/", fetch_redirect_response=False)

        fridge_c = Fridge.objects.create(name="Frigo C")
        EscalationChain.objects.create(
            fridge=fridge_c,
            level=EscalationChain.Level.N1,
            user=self.n2,
        )
        other = Incident.objects.create(
            fridge=fridge_c,
            type=Incident.Type.TEMP,
            started_at=T0,
        )
        response = self.client.post(
            f"/incidents/{other.pk}/ack/",
            {"next": "https://evil.example/"},
        )
        self.assertRedirects(response, "/app/", fetch_redirect_response=False)

    def test_get_is_not_allowed_and_unknown_incident_is_404(self):
        response = self.client.get(self.ack_url())
        self.assertEqual(response.status_code, 405)
        self.client.force_login(self.n1)
        response = self.client.post("/incidents/999999/ack/")
        self.assertEqual(response.status_code, 404)


class MobileAckLinkPageTests(AckTestCase):
    def setUp(self):
        super().setUp()
        self.links = AckLinkService()

    def path_for(self, user=None):
        token = self.links.make_token(self.incident, user=user)
        return f"/ack/{token}/"

    def test_get_shows_incident_and_ack_button(self):
        response = self.client.get(self.path_for(self.n1))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Frigo A")
        self.assertContains(response, "Labo")
        self.assertContains(response, "Je prends en charge")
        self.assertContains(response, "csrfmiddlewaretoken")
        self.incident.refresh_from_db()
        self.assertIsNone(self.incident.acked_at)

    def test_post_acknowledges_as_token_recipient_without_login(self):
        path = self.path_for(self.n1)

        response = self.client.post(path)

        self.assertRedirects(
            response,
            path,
            fetch_redirect_response=False,
        )
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.n1)
        self.assertEqual(
            self.incident.events.filter(kind=IncidentEvent.Kind.ACK).count(),
            1,
        )

        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Incident déjà pris en charge")
        self.assertContains(page, "Alice")
        self.assertNotContains(page, "csrfmiddlewaretoken")

    def test_link_is_single_use_first_ack_wins(self):
        first_path = self.path_for(self.n1)
        second_path = self.path_for(self.n2)
        self.client.post(first_path)
        self.incident.refresh_from_db()
        first_acked_at = self.incident.acked_at

        response = self.client.post(second_path)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Incident déjà pris en charge")
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.n1)
        self.assertEqual(self.incident.acked_at, first_acked_at)
        self.assertEqual(
            self.incident.events.filter(kind=IncidentEvent.Kind.ACK).count(),
            1,
        )

    def test_outsider_token_cannot_acknowledge(self):
        path = self.path_for(self.outsider)

        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Ce lien ne permet pas d'acquitter")
        self.assertNotContains(page, "csrfmiddlewaretoken")

        response = self.client.post(path)

        self.assertEqual(response.status_code, 403)
        self.incident.refresh_from_db()
        self.assertIsNone(self.incident.acked_at)

    def test_token_without_user_uses_authenticated_chain_member(self):
        path = self.path_for()
        self.assertEqual(self.client.post(path).status_code, 403)

        self.client.force_login(self.n2)
        response = self.client.post(path)

        self.assertRedirects(response, path, fetch_redirect_response=False)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.n2)

    def test_invalid_tampered_and_expired_tokens_show_invalid_page(self):
        path = self.path_for(self.n1)
        token = path.split("/")[2]
        tampered = f"/ack/{token[:-1]}Z/"
        response = self.client.get(tampered)
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Lien invalide", status_code=400)

        response = self.client.post(tampered)
        self.assertEqual(response.status_code, 400)
        self.incident.refresh_from_db()
        self.assertIsNone(self.incident.acked_at)

        old = timezone.now() - timedelta(seconds=120)
        with override_settings(ACK_LINK_MAX_AGE_SECONDS=60):
            service = AckLinkService()
            token = service.make_token(self.incident, self.n1, now=old)
            response = self.client.get(f"/ack/{token}/")
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "expiré", status_code=400)


class NotificationAckLinkTests(AckTestCase):
    def test_build_request_contains_signed_link_for_recipient(self):
        dispatcher = NotificationDispatcher(clock=lambda: T0)

        notification = Notification.objects.create(
            incident=self.incident,
            user=self.n1,
            level=1,
            channel="email",
            created_at=T0,
        )
        request = dispatcher.build_request(
            notification,
            occurred_at=T0,
        )

        self.assertIn("/ack/", request.ack_url)
        path = urlparse(request.ack_url).path
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Frigo A")
        page = self.client.post(path)
        self.assertRedirects(page, path, fetch_redirect_response=False)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.n1)

    def test_telegram_message_includes_ack_link(self):
        request = NotificationRequest(
            notification_id=1,
            incident_id=self.incident.pk,
            incident_type="temp",
            incident_type_label="Température",
            level=1,
            fridge_name="Frigo A",
            message="Température hors plage.",
            ack_url="https://coldchain.example/ack/token/?a=1&b=2",
        )

        text = TelegramChannel._format_message(request)

        self.assertIn("Je prends en charge", text)
        self.assertIn(
            'href="https://coldchain.example/ack/token/?a=1&amp;b=2"',
            text,
        )

    def test_email_renders_ack_button(self):
        from django.core import mail

        from core.channels.email import EmailChannel

        request = NotificationRequest(
            notification_id=1,
            incident_id=self.incident.pk,
            incident_type="temp",
            incident_type_label="Température",
            level=1,
            fridge_name="Frigo A",
            temp_max=8.0,
            temperature=9.0,
            recipient_email="alice@example.com",
            ack_url="https://coldchain.example/ack/token/",
            occurred_at=T0,
        )
        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            DEFAULT_FROM_EMAIL="alerts@example.com",
        ):
            result = EmailChannel().send(request)

        self.assertTrue(result.success)
        html_message = mail.outbox[0].alternatives[0][0]
        self.assertIn("Je prends en charge", html_message)
        self.assertIn("https://coldchain.example/ack/token/", html_message)
