"""Dashboard read model and direct login flow (two cards + sync age)."""

from datetime import UTC, datetime, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import (
    Device,
    EscalationChain,
    Fridge,
    Incident,
    Measurement,
    Profile,
)
from core.services.dashboard import DashboardService

User = get_user_model()
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


class DashboardEntryTests(TestCase):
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
        self.fridge = Fridge.objects.create(name="Frigo Lab", location="Salle A")
        self.device = Device.objects.create(device_id="DEV-1", fridge=self.fridge)
        EscalationChain.objects.create(
            fridge=self.fridge, level=1, user=self.operator
        )
        Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=4.2,
            humidity=55.5,
            received_at=timezone.now() - timedelta(minutes=5),
        )

    def test_anonymous_dashboard_redirects_to_login(self):
        response = self.client.get("/app/")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/login/?next=/app/"))

    def test_root_redirects_anonymous_to_login(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/login/?next=/")

    def test_login_lands_on_dashboard_with_measurements_and_sync_age(self):
        response = self.client.post(
            "/login/",
            {
                "username": "op1",
                "password": "strong-pass-123",
                "next": "/app/",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dashboard.html")
        self.assertContains(response, "Température")
        self.assertContains(response, "Humidité")
        self.assertContains(response, "4,2")
        self.assertContains(response, "55,5")
        card = response.context["cards"][0]
        self.assertEqual(card.temperature, 4.2)
        self.assertEqual(card.humidity, 55.5)
        self.assertContains(response, "Dernière synchro")
        self.assertContains(response, "data-sync-age")
        self.assertContains(response, "Il y a")

    def test_operator_only_sees_chained_fridges(self):
        other = Fridge.objects.create(name="Frigo Secret")
        self.client.force_login(self.operator)

        response = self.client.get("/app/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Frigo Lab")
        self.assertNotContains(response, "Frigo Secret")
        self.assertNotIn(other, [card.fridge for card in response.context["cards"]])
        fragment = self.client.get("/app/", {"fragment": "metrics", "fridge": other.pk})
        self.assertEqual(fragment.context["selected"].fridge, self.fridge)
        self.assertEqual(
            [series["name"] for series in fragment.context["chart_data"]["series"]],
            [self.fridge.name],
        )

    def test_admin_created_operator_can_log_in(self):
        created = User.objects.create_user(
            username="op2",
            email="op2@example.com",
            password="strong-pass-123",
        )
        self.assertEqual(created.profile.role, Profile.Role.OPERATOR)

        response = self.client.post(
            "/login/",
            {"username": "op2", "password": "strong-pass-123"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/app/")

    def test_logout_clears_session(self):
        self.client.force_login(self.operator)

        response = self.client.post("/logout/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/login/")
        self.assertEqual(self.client.get("/app/").status_code, 302)


class DashboardServiceTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="strong-pass-123",
        )
        self.fridge = Fridge.objects.create(
            name="Frigo Lab",
            temp_min=2.0,
            temp_max=8.0,
            hum_min=40.0,
            hum_max=70.0,
            offline_after_min=45,
            max_excursion_h=10.0,
        )
        self.device = Device.objects.create(device_id="DEV-1", fridge=self.fridge)

    def _measure(self, **kwargs):
        defaults = {
            "fridge": self.fridge,
            "device": self.device,
            "temperature": 4.0,
            "humidity": 55.0,
            "received_at": NOW - timedelta(minutes=5),
        }
        defaults.update(kwargs)
        return Measurement.objects.create(**defaults)

    def _card(self):
        return DashboardService(clock=lambda: NOW).cards_for(self.admin)[0]

    def test_normal_card_has_temperature_humidity_and_sync_age(self):
        self._measure()
        card = self._card()

        self.assertEqual(card.temperature, 4.0)
        self.assertEqual(card.humidity, 55.0)
        self.assertEqual(card.status, "normal")
        self.assertEqual(card.sync_age, "5 min")

    def test_no_measurement_card_is_graceful(self):
        card = self._card()

        self.assertIsNone(card.temperature)
        self.assertIsNone(card.humidity)
        self.assertEqual(card.status, "no_data")
        self.assertEqual(card.sync_age, "")

    def test_sensor_fault_card_is_alert(self):
        self._measure(sensor_ok=False)
        card = self._card()

        self.assertEqual(card.status, "sensor")
        self.assertIsNone(card.temperature)

    def test_offline_card_uses_threshold_age(self):
        self._measure(received_at=NOW - timedelta(minutes=60))
        card = self._card()

        self.assertEqual(card.status, "offline")
        self.assertEqual(card.sync_age, "1 h")

    def test_out_of_range_temperature_is_alert(self):
        self._measure(temperature=11.0)
        card = self._card()

        self.assertEqual(card.status, "alert")
        self.assertIn("Hors plage", card.temperature_label)

    def test_humidity_never_changes_status(self):
        self._measure(humidity=99.0)
        card = self._card()

        self.assertEqual(card.status, "normal")
        self.assertIsNone(card.active_incident)

    def test_temp_incident_shows_excursion_countdown(self):
        self._measure(temperature=11.0)
        Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.TEMP,
            started_at=NOW - timedelta(hours=2),
        )
        card = self._card()

        self.assertIsNotNone(card.active_incident)
        self.assertFalse(card.excursion_expired)
        self.assertEqual(card.excursion_remaining, "8 h")

    def test_temp_incident_expired_after_max_excursion(self):
        self._measure(temperature=11.0)
        Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.TEMP,
            started_at=NOW - timedelta(hours=11),
        )
        card = self._card()

        self.assertTrue(card.excursion_expired)
        self.assertIsNone(card.excursion_remaining)

    def test_closed_incident_is_not_shown_as_active(self):
        self._measure(temperature=11.0)
        Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.TEMP,
            started_at=NOW - timedelta(hours=3),
            ended_at=NOW - timedelta(hours=2),
        )
        active = Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.SENSOR,
            started_at=NOW - timedelta(minutes=10),
        )
        card = self._card()

        self.assertEqual(card.active_incident, active)

    def test_cards_sorted_most_recent_measurement_first(self):
        other = Fridge.objects.create(name="Frigo B")
        other_device = Device.objects.create(device_id="DEV-2", fridge=other)
        Measurement.objects.create(
            fridge=other,
            device=other_device,
            temperature=3.0,
            humidity=50.0,
            received_at=NOW - timedelta(minutes=1),
        )
        self._measure()
        cards = DashboardService(clock=lambda: NOW).cards_for(self.admin)

        self.assertEqual([card.fridge.name for card in cards], ["Frigo B", "Frigo Lab"])
