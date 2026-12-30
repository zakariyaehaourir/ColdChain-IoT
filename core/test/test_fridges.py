from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import Device, EscalationChain, Fridge, Measurement

User = get_user_model()


def make_fridge_with_operator(name="Frigo Test", location="Lab A"):
    fridge = Fridge.objects.create(name=name, location=location, temp_min=2, temp_max=8)
    device = Device.objects.create(
        device_id=f"NODE-{fridge.pk}", fridge=fridge
    )
    return fridge, device


class FridgeModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="operator",
            email="operator@example.com",
            password="strong-pass-123",
        )
        self.fridge, self.device = make_fridge_with_operator()

    def test_fridge_str(self):
        self.assertIn("Frigo Test", str(self.fridge))

    def test_fridge_default_range(self):
        self.assertEqual(self.fridge.temp_min, 2)
        self.assertEqual(self.fridge.temp_max, 8)

    def test_fridge_with_measurements(self):
        Measurement.objects.create(
            fridge=self.fridge, device=self.device, temperature=4.5, humidity=60.0
        )
        Measurement.objects.create(
            fridge=self.fridge, device=self.device, temperature=6.0, humidity=55.0
        )

        self.assertEqual(self.fridge.measurements.count(), 2)


class FridgeDetailViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="operator",
            email="operator@example.com",
            password="strong-pass-123",
        )
        self.fridge, self.device = make_fridge_with_operator(
            name="Frigo Detail", location="Lab B"
        )
        EscalationChain.objects.create(fridge=self.fridge, level=1, user=self.user)
        self.client.force_login(self.user)
        now = timezone.now()
        for i in range(5):
            Measurement.objects.create(
                fridge=self.fridge,
                device=self.device,
                temperature=round(2 + i * 1.2, 1),
                humidity=50 + i * 2,
                received_at=now,
            )

    def test_fridge_detail_view(self):
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "fridge_detail.html")
        self.assertContains(response, "Frigo Detail")
        self.assertContains(response, "Lab B")

    def test_fridge_detail_view_graph_data_in_context(self):
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("temp_data", response.context)
        self.assertIn("hum_data", response.context)
        self.assertEqual(len(response.context["temp_data"]), 5)

    def test_fridge_detail_view_statistics(self):
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Température moy.")
        self.assertContains(response, "Température min")
        self.assertContains(response, "Température max")

    def test_fridge_detail_view_period_filters(self):
        for period in ("24h", "7j", "30j"):
            response = self.client.get(f"/fridges/{self.fridge.pk}/?period={period}")
            self.assertEqual(response.status_code, 200)

    def test_fridge_series_api(self):
        response = self.client.get(f"/api/fridges/{self.fridge.pk}/series/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 5)

    def test_fridge_series_api_with_dates(self):
        from datetime import timedelta

        end = timezone.now()
        start = end - timedelta(days=7)
        response = self.client.get(
            f"/api/fridges/{self.fridge.pk}/series/",
            {"from": start.isoformat(), "to": end.isoformat()},
        )
        self.assertEqual(response.status_code, 200)

    def test_fridge_series_api_unknown_fridge_404(self):
        response = self.client.get("/api/fridges/999999/series/")
        self.assertEqual(response.status_code, 404)

    def test_fridge_access_denied_for_other_user(self):
        other_fridge, _device = make_fridge_with_operator(
            name="Other Frigo", location="Lab C"
        )
        response = self.client.get(f"/fridges/{other_fridge.pk}/")
        self.assertEqual(response.status_code, 403)

        response = self.client.get(f"/api/fridges/{other_fridge.pk}/series/")
        self.assertEqual(response.status_code, 403)


class FridgePermissionTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_user(
            username="admin",
            email="admin@example.com",
            password="admin-pass-123",
            is_staff=True,
            is_superuser=True,
        )
        self.regular_user = User.objects.create_user(
            username="operator",
            email="operator2@example.com",
            password="pass-123",
        )
        self.fridge, self.device = make_fridge_with_operator(
            name="Secure Frigo", location="Lab D"
        )
        EscalationChain.objects.create(
            fridge=self.fridge, level=1, user=self.regular_user
        )

    def test_admin_can_access_any_fridge(self):
        self.client.force_login(self.admin_user)
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)

    def test_operator_can_access_own_fridges(self):
        self.client.force_login(self.regular_user)
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)
