from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase, override_settings

from core.auth_backends import EmailBackend
from core.Exceptions import InvalidAccessTokenError
from core.models import (
    Device,
    EscalationChain,
    Fridge,
    Incident,
    Measurement,
    Profile,
)
from core.permissions import (
    accessible_fridges,
    can_acknowledge,
    can_close_incident,
    can_view_fridge,
    is_admin,
)
from core.services.operator_access import (
    SESSION_KEY,
    OperatorAccessService,
)

User = get_user_model()
T0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class AdminAuthenticationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="strong-pass-123",
        )
        self.operator = User.objects.create_user(
            username="alice",
            email="alice@example.com",
            password="strong-pass-123",
        )

    def test_admin_area_requires_admin_login(self):
        response = self.client.get("/admin/")

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])

    def test_admin_can_login_with_username_or_email(self):
        for identifier in ("admin", "admin@example.com"):
            with self.subTest(identifier=identifier):
                response = self.client.post(
                    "/admin/login/?next=/admin/",
                    {
                        "username": identifier,
                        "password": "strong-pass-123",
                    },
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    int(self.client.session["_auth_user_id"]),
                    self.admin.pk,
                )
                self.client.session.flush()

    def test_non_staff_operator_cannot_login_to_admin(self):
        response = self.client.post(
            "/admin/login/?next=/admin/",
            {
                "username": "alice@example.com",
                "password": "strong-pass-123",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_no_operator_login_or_logout_routes(self):
        self.assertEqual(self.client.get("/login/").status_code, 404)
        self.assertEqual(self.client.post("/logout/").status_code, 404)

    def test_admin_session_can_open_operator_pages(self):
        self.client.force_login(self.admin)

        response = self.client.get("/app/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Administration")
        self.assertContains(response, "Administrateur")

    def test_email_backend_direct_contract(self):
        backend = EmailBackend()

        self.assertEqual(
            backend.authenticate(
                None,
                username="alice@example.com",
                password="strong-pass-123",
            ),
            self.operator,
        )
        self.assertEqual(
            backend.authenticate(
                None,
                email="ALICE@EXAMPLE.COM",
                password="strong-pass-123",
            ),
            self.operator,
        )
        self.assertIsNone(
            backend.authenticate(
                None,
                username="alice@example.com",
                password="bad",
            )
        )
        self.assertEqual(
            authenticate(
                username="alice@example.com",
                password="strong-pass-123",
            ),
            self.operator,
        )


class OperatorAccessLinkTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="strong-pass-123",
        )
        self.user = User.objects.create_user(
            username="alice",
            email="alice@example.com",
            first_name="Alice",
            password="unused-password",
        )
        self.user.profile.ntfy_topic = "ops-alice"
        self.user.profile.save(update_fields=["ntfy_topic"])
        self.other = User.objects.create_user(
            username="bob",
            email="bob@example.com",
            password="unused-password",
        )

    def test_anonymous_cannot_access_app_or_history(self):
        # Anonymous users must not access /app/ or /history/ without a signed operator link
        for path in ("/app/", "/history/"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 403)
            self.assertTemplateUsed(response, "403.html")
            # The 403 page must include the message about using a personal link
            content = response.content.decode("utf-8")
            # Check for the phrase (HTML entity &#x27; for apostrophe may prevent direct match)
            self.assertIn("Utilisez votre lien d", content)

        # After opening a valid operator access link, pages are accessible
        self.client.get(OperatorAccessService().build_path(self.user))
        for path in ("/app/", "/history/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
        page = self.client.get("/app/")
        self.assertContains(page, "Alice")
        self.assertContains(page, "Opérateur")
        self.assertNotContains(page, "Administration")

    def test_admin_session_can_open_operator_pages(self):
        self.client.force_login(self.admin)

        response = self.client.get("/app/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Administration")
        self.assertContains(response, "Administrateur")

    def test_token_roundtrip_and_url(self):
        service = OperatorAccessService(clock=lambda: T0)
        token = service.make_token(self.user, now=T0)

        parsed = service.parse_token(token, now=T0 + timedelta(hours=2))

        self.assertEqual(parsed.user_id, self.user.pk)
        path = service.build_path(self.user, now=T0)
        self.assertTrue(path.startswith(f"/access/{token}/"))
        url = service.build_url(
            self.user,
            now=T0,
            base_url="https://coldchain.example/",
        )
        self.assertTrue(url.startswith("https://coldchain.example/access/"))

    @override_settings(OPERATOR_LINK_MAX_AGE_SECONDS=60)
    def test_expired_token_is_rejected(self):
        service = OperatorAccessService(clock=lambda: T0)
        token = service.make_token(self.user, now=T0)

        with self.assertRaises(InvalidAccessTokenError):
            service.parse_token(token, now=T0 + timedelta(seconds=61))

    def test_tampered_and_malformed_tokens_are_rejected(self):
        service = OperatorAccessService(clock=lambda: T0)
        token = service.make_token(self.user, now=T0)

        for candidate in ("", "not-a-token", token[:-1] + "x"):
            with self.subTest(candidate=candidate):
                with self.assertRaises(InvalidAccessTokenError):
                    service.parse_token(candidate, now=T0)
        with self.assertRaises(ValueError):
            OperatorAccessService(max_age_seconds=0)

    def test_access_link_opens_operator_session_without_password(self):
        service = OperatorAccessService()
        path = service.build_path(self.user)

        response = self.client.get(path)

        self.assertRedirects(response, "/app/", fetch_redirect_response=False)
        self.assertEqual(self.client.session[SESSION_KEY], self.user.pk)
        self.assertNotIn("_auth_user_id", self.client.session)

        page = self.client.get("/app/")
        self.assertContains(page, "Alice")
        self.assertContains(page, "Opérateur")
        self.assertNotContains(page, "Administration")

    def test_access_link_honours_safe_next_only(self):
        service = OperatorAccessService()
        path = service.build_path(self.user)

        response = self.client.get(f"{path}?next=/history/")
        self.assertRedirects(response, "/history/", fetch_redirect_response=False)

        response = self.client.get(f"{path}?next=https://evil.example/")
        self.assertRedirects(response, "/app/", fetch_redirect_response=False)

    def test_invalid_expired_or_inactive_links_are_forbidden(self):
        service = OperatorAccessService()
        token = service.make_token(self.user)
        tampered = f"/access/{token[:-1]}Z/"

        for path in (tampered, "/access/not-a-token/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 403)
                self.assertTemplateUsed(response, "403.html")
                self.assertNotIn(SESSION_KEY, self.client.session)

        old = datetime.now(UTC) - timedelta(seconds=120)
        with override_settings(OPERATOR_LINK_MAX_AGE_SECONDS=60):
            token = OperatorAccessService(clock=lambda: old).make_token(
                self.user,
                now=old,
            )
            response = self.client.get(f"/access/{token}/")
        self.assertEqual(response.status_code, 403)

        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        response = self.client.get(service.build_path(self.user))
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_access_endpoint_is_get_only(self):
        service = OperatorAccessService()
        response = self.client.post(service.build_path(self.user))
        self.assertEqual(response.status_code, 405)

    def test_operator_session_can_acknowledge_a_chained_incident(self):
        fridge = Fridge.objects.create(
            name="Frigo A",
            temp_min=2.0,
            temp_max=8.0,
        )
        device = Device.objects.create(device_id="DEV-A", fridge=fridge)
        EscalationChain.objects.create(
            fridge=fridge,
            level=EscalationChain.Level.N1,
            user=self.user,
        )
        measurement = Measurement.objects.create(
            fridge=fridge,
            device=device,
            temperature=9.0,
            humidity=50.0,
            sensor_ok=True,
            received_at=T0,
        )
        from core.services.incidents import IncidentService

        incident = IncidentService(clock=lambda: T0).evaluate_measurement(
            measurement,
            now=T0,
        )
        self.client.get(OperatorAccessService().build_path(self.user))

        response = self.client.post(
            f"/incidents/{incident.pk}/ack/",
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["acked_by"], "alice")
        incident.refresh_from_db()
        self.assertEqual(incident.acked_by, self.user)

    def test_operator_session_without_chain_gets_403_page(self):
        fridge = Fridge.objects.create(name="Frigo A")
        incident = Incident.objects.create(
            fridge=fridge,
            type=Incident.Type.TEMP,
        )
        self.client.get(OperatorAccessService().build_path(self.other))

        response = self.client.post(f"/incidents/{incident.pk}/ack/")

        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, "403.html")
        self.assertContains(response, "Accès refusé", status_code=403)
        incident.refresh_from_db()
        self.assertIsNone(incident.acked_at)

    def test_page_uses_403_template_for_anonymous_html_ack(self):
        fridge = Fridge.objects.create(name="Frigo A")
        incident = Incident.objects.create(
            fridge=fridge,
            type=Incident.Type.TEMP,
        )

        response = self.client.post(f"/incidents/{incident.pk}/ack/")

        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, "403.html")


class PermissionHelperTests(TestCase):
    def setUp(self):
        self.fridge_a = Fridge.objects.create(name="Frigo A")
        self.fridge_b = Fridge.objects.create(name="Frigo B")
        self.incident_a = Incident.objects.create(
            fridge=self.fridge_a,
            type=Incident.Type.TEMP,
        )
        self.incident_b = Incident.objects.create(
            fridge=self.fridge_b,
            type=Incident.Type.TEMP,
        )

        self.superuser = User.objects.create_superuser(
            username="root",
            email="root@example.com",
        )
        self.role_admin = User.objects.create_user(
            username="manager",
            email="manager@example.com",
        )
        self.role_admin.profile.role = Profile.Role.ADMIN
        self.role_admin.profile.save(update_fields=["role"])
        self.n1 = User.objects.create_user(username="n1", email="n1@example.com")
        self.n2 = User.objects.create_user(username="n2", email="n2@example.com")
        self.n3 = User.objects.create_user(username="n3", email="n3@example.com")
        self.outsider = User.objects.create_user(
            username="outsider",
            email="outsider@example.com",
        )
        self.multi = User.objects.create_user(
            username="multi",
            email="multi@example.com",
        )

        for level, user in (
            (EscalationChain.Level.N1, self.n1),
            (EscalationChain.Level.N2, self.n2),
            (EscalationChain.Level.N3, self.n3),
        ):
            EscalationChain.objects.create(
                fridge=self.fridge_a,
                level=level,
                user=user,
            )
        EscalationChain.objects.create(
            fridge=self.fridge_b,
            level=EscalationChain.Level.N1,
            user=self.outsider,
        )
        # A user can appear on two levels of the same fridge.
        EscalationChain.objects.create(
            fridge=self.fridge_a,
            level=EscalationChain.Level.N1,
            user=self.multi,
        )
        EscalationChain.objects.create(
            fridge=self.fridge_a,
            level=EscalationChain.Level.N2,
            user=self.multi,
        )

    def test_is_admin(self):
        self.assertTrue(is_admin(self.superuser))
        self.assertTrue(is_admin(self.role_admin))
        self.assertFalse(is_admin(self.n1))
        self.assertFalse(is_admin(AnonymousUser()))
        self.assertFalse(is_admin(None))

    def test_view_and_ack_permissions_follow_chain_or_admin(self):
        cases = [
            (self.superuser, self.fridge_a, True),
            (self.role_admin, self.fridge_b, True),
            (self.n1, self.fridge_a, True),
            (self.n2, self.fridge_a, True),
            (self.n1, self.fridge_b, False),
            (self.outsider, self.fridge_b, True),
            (self.outsider, self.fridge_a, False),
            (AnonymousUser(), self.fridge_a, False),
            (None, self.fridge_a, False),
        ]
        for user, fridge, expected in cases:
            with self.subTest(user=getattr(user, "username", user), fridge=fridge):
                self.assertEqual(can_view_fridge(user, fridge), expected)

        self.assertTrue(can_acknowledge(self.role_admin, self.incident_a))
        self.assertTrue(can_acknowledge(self.n1, self.incident_a))
        self.assertFalse(can_acknowledge(self.n1, self.incident_b))
        self.assertFalse(can_acknowledge(AnonymousUser(), self.incident_a))

    def test_only_n2_n3_or_admin_can_close_incident(self):
        cases = [
            (self.n1, self.incident_a, False),
            (self.n2, self.incident_a, True),
            (self.n3, self.incident_a, True),
            (self.outsider, self.incident_b, False),
            (self.role_admin, self.incident_b, True),
            (self.superuser, self.incident_a, True),
            (AnonymousUser(), self.incident_a, False),
        ]
        for user, incident, expected in cases:
            with self.subTest(user=getattr(user, "username", user)):
                self.assertEqual(
                    can_close_incident(user, incident),
                    expected,
                )

    def test_accessible_fridges_is_scoped_and_distinct(self):
        self.assertEqual(
            set(accessible_fridges(self.superuser)),
            {self.fridge_a, self.fridge_b},
        )
        self.assertEqual(
            set(accessible_fridges(self.role_admin)),
            {self.fridge_a, self.fridge_b},
        )
        self.assertEqual(list(accessible_fridges(self.n1)), [self.fridge_a])
        self.assertEqual(list(accessible_fridges(self.multi)), [self.fridge_a])
        self.assertEqual(list(accessible_fridges(self.outsider)), [self.fridge_b])
        self.assertEqual(list(accessible_fridges(AnonymousUser())), [])
        self.assertEqual(list(accessible_fridges(None)), [])

    def test_missing_profile_does_not_break_is_admin(self):
        self.n1.profile.delete()

        self.assertFalse(is_admin(self.n1))
        self.assertTrue(can_view_fridge(self.n1, self.fridge_a))

    def test_operator_access_token_service_keeps_admin_rule(self):
        token = OperatorAccessService().make_token(self.n1)
        parsed = OperatorAccessService().parse_token(token)
        self.assertEqual(parsed.user_id, self.n1.pk)
        self.assertTrue(urlparse(f"/access/{token}/").path.startswith("/access/"))
