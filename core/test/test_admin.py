"""CC-17 — Django admin configuration, device keys, threshold audit log."""

from django.contrib import admin as django_admin
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase
from django.urls import reverse

from core.admin import DeviceAdmin
from core.models import Device, EscalationChain, EventLog, Fridge
from core.services.device_keys import ApiKeyService

User = get_user_model()


class AdminConfigurationTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="strong-pass-123",
        )
        self.operator = User.objects.create_user(
            username="operator",
            email="operator@example.com",
            password="strong-pass-123",
        )
        self.fridge = Fridge.objects.create(
            name="Frigo Admin",
            location="Lab A",
            temp_min=2.0,
            temp_max=8.0,
            max_excursion_h=10.0,
            offline_after_min=45,
            confirm_after=1,
        )
        self.device = Device.objects.create(device_id="NODE-1", fridge=self.fridge)
        EscalationChain.objects.create(fridge=self.fridge, level=1, user=self.operator)
        self.log_entry = EventLog.objects.create(
            actor=self.admin_user,
            type="fridge_thresholds_changed",
            object_type="fridge",
            object_id=str(self.fridge.pk),
            details={"fridge": self.fridge.name},
        )

    def test_admin_changelists_are_accessible_to_staff(self):
        self.client.force_login(self.admin_user)

        for name in (
            "admin:core_fridge_changelist",
            "admin:core_device_changelist",
            "admin:core_escalationchain_changelist",
            "admin:core_profile_changelist",
            "admin:core_eventlog_changelist",
            "admin:auth_user_changelist",
        ):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)

    def test_non_staff_operator_cannot_open_admin(self):
        self.client.force_login(self.operator)

        response = self.client.get(reverse("admin:core_fridge_changelist"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])

    def test_user_change_page_shows_profile_inline(self):
        self.client.force_login(self.admin_user)

        response = self.client.get(
            reverse("admin:auth_user_change", args=[self.operator.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "profile-0-role")

    def test_eventlog_is_readonly_in_admin(self):
        self.client.force_login(self.admin_user)
        changelist = self.client.get(reverse("admin:core_eventlog_changelist"))
        self.assertContains(changelist, "fridge_thresholds_changed")

        add_response = self.client.get(reverse("admin:core_eventlog_add"))
        self.assertEqual(add_response.status_code, 403)

        # Detail page opens read-only (view permission) but cannot modify.
        change_response = self.client.get(
            reverse("admin:core_eventlog_change", args=[self.log_entry.pk])
        )
        self.assertEqual(change_response.status_code, 200)
        self.client.post(
            reverse("admin:core_eventlog_change", args=[self.log_entry.pk]),
            {"type": "modified"},
        )
        self.log_entry.refresh_from_db()
        self.assertEqual(self.log_entry.type, "fridge_thresholds_changed")

        post_response = self.client.post(
            reverse("admin:core_eventlog_add"),
            {"type": "x", "object_type": "y", "object_id": "1", "details": "{}"},
        )
        self.assertEqual(post_response.status_code, 403)
        self.assertFalse(EventLog.objects.filter(type="x").exists())

    def test_threshold_change_is_audit_logged(self):
        self.client.force_login(self.admin_user)
        EventLog.objects.filter(type="fridge_thresholds_changed").delete()

        url = reverse("admin:core_fridge_change", args=[self.fridge.pk])
        response = self.client.post(
            url,
            {
                "name": "Frigo Admin",
                "location": "Lab A",
                "temp_min": "3.0",
                "temp_max": "8.0",
                "hum_min": "",
                "hum_max": "",
                "max_excursion_h": "10.0",
                "offline_after_min": "45",
                "confirm_after": "1",
                "is_active": "on",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.fridge.refresh_from_db()
        self.assertEqual(self.fridge.temp_min, 3.0)

        log = EventLog.objects.get(type="fridge_thresholds_changed")
        self.assertEqual(log.actor, self.admin_user)
        self.assertEqual(log.object_type, "fridge")
        self.assertEqual(log.object_id, str(self.fridge.pk))
        self.assertEqual(
            log.details["changes"], {"temp_min": {"old": 2.0, "new": 3.0}}
        )

    def test_no_threshold_change_no_new_log_entry(self):
        self.client.force_login(self.admin_user)

        url = reverse("admin:core_fridge_change", args=[self.fridge.pk])
        self.client.post(
            url,
            {
                "name": "Frigo Admin renommé",
                "location": "Lab A",
                "temp_min": "2.0",
                "temp_max": "8.0",
                "hum_min": "",
                "hum_max": "",
                "max_excursion_h": "10.0",
                "offline_after_min": "45",
                "confirm_after": "1",
                "is_active": "on",
            },
        )

        self.fridge.refresh_from_db()
        self.assertEqual(self.fridge.name, "Frigo Admin renommé")
        # Only the pre-existing entry from setUp.
        self.assertEqual(
            EventLog.objects.filter(type="fridge_thresholds_changed").count(), 1
        )

    def test_generate_api_key_stores_only_hash(self):
        device_admin = DeviceAdmin(Device, django_admin.site)

        raw_key = device_admin.generate_api_key(self.device)

        self.device.refresh_from_db()
        self.assertNotEqual(self.device.api_key_hash, raw_key)
        self.assertEqual(len(self.device.api_key_hash), 64)
        self.assertTrue(ApiKeyService().verify(raw_key, self.device.api_key_hash))

    def test_generate_api_key_action_displays_key_once(self):
        device_admin = DeviceAdmin(Device, django_admin.site)
        request = RequestFactory().post("/admin/core/device/")
        request.session = {}
        request._messages = FallbackStorage(request)
        request.user = self.admin_user

        device_admin.generate_api_key_action(
            request, Device.objects.filter(pk=self.device.pk)
        )

        queued = [str(message) for message in request._messages]
        self.assertEqual(len(queued), 1)
        self.assertIn("NODE-1", queued[0])
        # The displayed key (after the colon) verifies against the stored hash.
        displayed = queued[0].split(" : ", 1)[1].split(" — ", 1)[0]
        self.device.refresh_from_db()
        self.assertTrue(ApiKeyService().verify(displayed, self.device.api_key_hash))

    def test_generated_key_works_for_ingestion(self):
        raw_key = DeviceAdmin(Device, django_admin.site).generate_api_key(self.device)

        response = self.client.post(
            "/api/measurements/",
            content_type="application/json",
            data='{"device_id": "NODE-1", "temperature": 4.2, "humidity": 55.0}',
            HTTP_X_DEVICE_KEY=raw_key,
        )

        self.assertEqual(response.status_code, 201)
