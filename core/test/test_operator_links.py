"""Entry-flow repair: operators have no account — admin sends a signed link.

Covers the reported dead end: anonymous visits to /app/ must show how to
proceed, administrators get a page listing/ copying operator links, and
opening such a link really opens the dashboard session.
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

    def test_anonymous_is_redirected_to_direct_operator_picker(self):
        response = self.client.get("/app/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/?next=/app/")

    def test_root_shows_picker_to_anonymous(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "operator_picker.html")
        self.assertContains(response, "op1")

    def test_root_redirects_logged_actor_to_dashboard(self):
        self.client.force_login(self.admin)

        response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/app/")

    def test_picking_operator_opens_dashboard_directly(self):
        response = self.client.post(
            "/",
            {"operator_id": str(self.operator.pk), "next": "/app/"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/app/")
        self.assertNotIn("_auth_user_id", self.client.session)

        dashboard = self.client.get("/app/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Frigo Lab")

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
