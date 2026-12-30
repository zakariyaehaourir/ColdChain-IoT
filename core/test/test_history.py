"""CC-16 — paginated, filtered, role-scoped measurement history + CSV."""

from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import Device, EscalationChain, Fridge, Measurement

User = get_user_model()


def aware(year, month, day, hour=8):
    return timezone.make_aware(datetime(year, month, day, hour))


class HistoryViewTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="admin",
            email="admin@example.com",
            password="strong-pass-123",
            is_staff=True,
            is_superuser=True,
        )
        self.operator = User.objects.create_user(
            username="operator",
            email="operator@example.com",
            password="strong-pass-123",
        )

        self.fridge_a = Fridge.objects.create(name="Frigo A", location="Lab A")
        self.fridge_b = Fridge.objects.create(name="Frigo B secret", location="Lab B")
        self.device_a = Device.objects.create(device_id="NODE-A", fridge=self.fridge_a)
        self.device_b = Device.objects.create(device_id="NODE-B", fridge=self.fridge_b)

        # Operator is only on fridge A's chain (N1).
        EscalationChain.objects.create(fridge=self.fridge_a, level=1, user=self.operator)

        self.a_early = self._measure(self.fridge_a, self.device_a, 3.0, 55.0, aware(2026, 1, 1))
        self.b_mid = self._measure(self.fridge_b, self.device_b, 9.9, 80.0, aware(2026, 1, 2, 10))
        self.a_late = self._measure(self.fridge_a, self.device_a, 4.5, 62.0, aware(2026, 1, 3))

    def _measure(self, fridge, device, temp, hum, received_at):
        return Measurement.objects.create(
            fridge=fridge,
            device=device,
            temperature=temp,
            humidity=hum,
            received_at=received_at,
        )

    # -- access / scope ---------------------------------------------------

    def test_anonymous_is_redirected_to_operator_picker(self):
        response = self.client.get("/history/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/?next=/history/")

    def test_empty_state_when_no_measurements(self):
        Measurement.objects.all().delete()
        self.client.force_login(self.admin)

        response = self.client.get("/history/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "history.html")
        self.assertContains(response, "Aucune mesure disponible.")

    def test_admin_sees_all_measurements_reverse_chronological(self):
        self.client.force_login(self.admin)

        response = self.client.get("/history/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Historique des mesures")
        self.assertContains(response, "Fil d’Ariane")
        measurements = list(response.context["measurements"])
        self.assertEqual(
            measurements,
            [self.a_late, self.b_mid, self.a_early],
        )

    def test_operator_only_sees_chained_fridge(self):
        self.client.force_login(self.operator)

        response = self.client.get("/history/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(response.context["measurements"]),
            [self.a_late, self.a_early],
        )
        self.assertNotContains(response, "Frigo B secret")

    def test_operator_cannot_leak_other_fridge_via_filter(self):
        self.client.force_login(self.operator)

        response = self.client.get(f"/history/?fridge={self.fridge_b.pk}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["measurements"]), [])
        self.assertContains(response, "Aucune mesure disponible.")
        self.assertNotContains(response, "NODE-B")

    # -- filters ----------------------------------------------------------

    def test_filter_by_fridge(self):
        self.client.force_login(self.admin)

        response = self.client.get(f"/history/?fridge={self.fridge_a.pk}")

        self.assertEqual(
            list(response.context["measurements"]),
            [self.a_late, self.a_early],
        )
        # Filter options only list accessible fridges.
        self.assertContains(response, "Frigo A")

    def test_filter_by_date_range_includes_whole_days(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            "/history/?date_from=2026-01-02&date_to=2026-01-02"
        )

        self.assertEqual(list(response.context["measurements"]), [self.b_mid])

    def test_filter_by_datetime_bounds(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            "/history/?date_from=2026-01-01T09:00:00&date_to=2026-01-03T09:00:00"
        )

        self.assertEqual(
            list(response.context["measurements"]),
            [self.a_late, self.b_mid],
        )

    def test_invalid_filter_values_are_ignored(self):
        self.client.force_login(self.admin)

        response = self.client.get("/history/?fridge=abc&date_from=not-a-date")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["measurements"]), 3)

    # -- pagination -------------------------------------------------------

    def test_pagination(self):
        Measurement.objects.all().delete()
        start = aware(2026, 2, 1)
        for index in range(27):
            self._measure(
                self.fridge_a,
                self.device_a,
                4.0,
                50.0,
                start + timedelta(minutes=index),
            )
        self.client.force_login(self.admin)

        page_one = self.client.get("/history/")
        self.assertEqual(page_one.context["total_count"], 27)
        self.assertEqual(len(page_one.context["measurements"]), 25)
        self.assertTrue(page_one.context["page_obj"].has_next())
        self.assertContains(page_one, "Page 1 sur 2")

        page_two = self.client.get("/history/?page=2")
        self.assertEqual(page_two.context["page_obj"].number, 2)
        self.assertEqual(len(page_two.context["measurements"]), 2)
        self.assertTrue(page_two.context["page_obj"].has_previous())

    # -- CSV export (same filters / scope) --------------------------------

    def test_csv_export_uses_same_filters(self):
        self.client.force_login(self.admin)

        response = self.client.get(f"/history/?format=csv&fridge={self.fridge_a.pk}")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/csv"))
        self.assertIn("historique-mesures.csv", response["Content-Disposition"])
        body = response.content.decode("utf-8")
        self.assertIn("date_heure,frigo,noeud,temperature_c,humidite_pct,capteur_ok", body)
        self.assertIn("NODE-A", body)
        self.assertIn("4.5", body)
        self.assertNotIn("NODE-B", body)
        self.assertNotIn("Frigo B secret", body)

    def test_csv_export_respects_role_scope(self):
        self.client.force_login(self.operator)

        response = self.client.get(f"/history/?format=csv&fridge={self.fridge_b.pk}")

        body = response.content.decode("utf-8")
        lines = [line for line in body.splitlines() if line]
        self.assertEqual(len(lines), 1)  # header only, no leaked rows
        self.assertNotIn("Frigo B secret", body)

    def test_csv_export_date_filter(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            "/history/?format=csv&date_from=2026-01-02&date_to=2026-01-02"
        )

        body = response.content.decode("utf-8")
        self.assertIn("NODE-B", body)
        self.assertNotIn("NODE-A", body)
