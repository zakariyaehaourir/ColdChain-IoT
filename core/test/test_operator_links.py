"""Entry flow: accounts created in /admin/ log in with username/email + password.

Anonymous visitors go to /login/. Signed personal links remain available as
an additional password-less path, and administrators can list/copy them.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import EscalationChain, Fridge

User = get_user_model()


class OperatorLinksFlowTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="strong-pass-123",
        )
        self.operator = User.objects.create_user(
            username="op1",
            email="op1@example.com",
            password="strong-pass-123",
        )
        # Signal-created profile defaults to OPERATOR for non-superusers.
        self.fridge = Fridge.objects.create(name="Frigo Lab")
        EscalationChain.objects.create(fridge=self.fridge, level=1, user=self.operator)

    def test_anonymous_is_redirected_to_login(self):
        response = self.client.get("/app/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/login/?next=/app/")

    def test_root_redirects_anonymous_to_login(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/login/?next=/")

    def test_root_redirects_logged_actor_to_dashboard(self):
        self.client.force_login(self.admin)

        response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/app/")

    def test_login_with_operator_credentials_opens_dashboard(self):
        response = self.client.post(
            "/login/",
            {
                "username": "op1",
                "password": "strong-pass-123",
                "next": "/app/",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/app/")
        self.assertIn("_auth_user_id", self.client.session)

        dashboard = self.client.get("/app/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Frigo Lab")
        self.assertContains(dashboard, "Température")
        self.assertContains(dashboard, "Humidité")
        self.assertContains(dashboard, "Dernière synchro")

    def test_login_with_email_also_works(self):
        response = self.client.post(
            "/login/",
            {
                "username": "op1@example.com",
                "password": "strong-pass-123",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/app/")
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_page_is_the_entry_point(self):
        response = self.client.get("/login/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "login.html")
        self.assertContains(response, "Se connecter")

    def test_french_profile_alias(self):
        self.client.force_login(self.admin)

        response = self.client.get("/profil/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "profile.html")

    def test_operator_links_page_lists_operator_link_for_admin(self):
        self.client.force_login(self.admin)

        response = self.client.get("/operator-links/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "operator_links.html")
        self.assertContains(response, "op1")
        self.assertContains(response, "/access/")
        self.assertContains(response, "Frigo Lab")

    def test_operator_links_page_forbidden_for_operator_session(self):
        from core.services.operator_access import OperatorAccessService

        path = OperatorAccessService().build_path(self.operator)
        self.client.get(path)  # opens operator session, no Django login

        response = self.client.get("/operator-links/")

        self.assertEqual(response.status_code, 403)

    def test_operator_link_opens_dashboard_without_login(self):
        self.client.force_login(self.admin)
        page = self.client.get("/operator-links/")
        link = page.context["rows"][0]["link"]
        # build_url is absolute (http://localhost:8000/access/<token>/):
        # keep only the path for the test client.
        link_path = "/" + link.split("/", 3)[3]

        self.client.logout()
        opened = self.client.get(link_path)
        self.assertEqual(opened.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

        dashboard = self.client.get("/app/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Frigo Lab")
