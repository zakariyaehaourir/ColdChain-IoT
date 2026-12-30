"""CC-19 — self-service profile & notification channels."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Profile
from core.services.operator_access import OperatorAccessService

User = get_user_model()


class ProfileViewTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="strong-pass-123",
        )
        self.operator = User.objects.create_user(
            username="operator",
            email="operator@example.com",
            password="strong-pass-123",
        )
        self.operator.profile.phone = "0600000000"
        self.operator.profile.save(update_fields=["phone"])

    def _login_operator_via_link(self):
        path = OperatorAccessService().build_path(self.operator)
        response = self.client.get(path)
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_anonymous_is_redirected_to_operator_picker(self):
        response = self.client.get("/profile/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/?next=/profile/")

    def test_admin_sees_own_profile_form(self):
        self.client.force_login(self.admin)

        response = self.client.get("/profile/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "profile.html")
        self.assertContains(response, "Coordonnées et canaux de notification")
        self.assertContains(response, "admin@example.com")

    def test_operator_session_can_open_profile(self):
        self._login_operator_via_link()

        response = self.client.get("/profile/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "operator@example.com")
        self.assertContains(response, "0600000000")

    def test_update_persists_contact_and_channels(self):
        self.client.force_login(self.operator)

        response = self.client.post(
            "/profile/",
            {
                "phone": "+212612345678",
                "ntfy_topic": "coldchain-operator",
                # receives_email unchecked -> False
            },
            follow=True,
        )

        self.assertRedirects(response, "/profile/")
        self.assertContains(response, "Profil mis à jour.")
        self.operator.profile.refresh_from_db()
        self.assertEqual(self.operator.profile.phone, "+212612345678")
        self.assertEqual(self.operator.profile.ntfy_topic, "coldchain-operator")
        self.assertFalse(self.operator.profile.receives_email)

    def test_operator_updates_only_own_profile(self):
        self._login_operator_via_link()
        admin_phone_before = self.admin.profile.phone

        self.client.post(
            "/profile/",
            {"phone": "0699999999", "ntfy_topic": "", "receives_email": "on"},
        )

        self.operator.profile.refresh_from_db()
        self.admin.profile.refresh_from_db()
        self.assertEqual(self.operator.profile.phone, "0699999999")
        self.assertEqual(self.admin.profile.phone, admin_phone_before)

    def test_role_cannot_be_changed_via_profile_form(self):
        self.client.force_login(self.operator)

        self.client.post(
            "/profile/",
            {
                "phone": "0600000000",
                "ntfy_topic": "",
                "receives_email": "on",
                "role": Profile.Role.ADMIN,
            },
        )

        self.operator.profile.refresh_from_db()
        self.assertEqual(self.operator.profile.role, Profile.Role.OPERATOR)

    def test_invalid_phone_is_rejected_and_not_saved(self):
        self.client.force_login(self.operator)

        response = self.client.post(
            "/profile/",
            {"phone": "0" * 31, "ntfy_topic": "x", "receives_email": "on"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.operator.profile.refresh_from_db()
        self.assertEqual(self.operator.profile.phone, "0600000000")
        self.assertEqual(self.operator.profile.ntfy_topic, "")

    def test_profile_link_visible_in_navigation_for_actor(self):
        self.client.force_login(self.admin)

        response = self.client.get("/app/")

        self.assertContains(response, "/profile/")
        self.assertContains(response, "Profil")
