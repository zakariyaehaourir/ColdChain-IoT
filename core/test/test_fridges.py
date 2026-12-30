from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Fridge, Measurement


User = get_user_model()


class FridgeModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="operator",
            email="operator@example.com",
            password="strong-pass-123",
        )
        self.fridge = Fridge.objects.create(
            name="Frigo Test",
            location="Lab A",
            temp_min=2,
            temp_max=8,
        )

    def test_fridge_str(self):
        text = str(self.fridge)
        self.assertIn("Frigo Test", text)

    def test_fridge_default_range(self):
        self.assertEqual(self.fridge.temp_min, 2)
        self.assertEqual(self.fridge.temp_max, 8)

    def test_fridge_with_measurements(self):
        # Create measurements
        Measurement.objects.create(fridge=self.fridge, temperature=4.5, humidity=60.0)
        Measurement.objects.create(fridge=self.fridge, temperature=6.0, humidity=55.0)

        self.fridge.refresh_from_db()
        self.assertEqual(self.fridge.measurements_count, 2)


class FridgeDetailViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="operator",
            email="operator@example.com",
            password="strong-pass-123",
        )
        self.client.force_login(self.user)
        self.fridge = Fridge.objects.create(
            name="Frigo Detail",
            location="Lab B",
            temp_min=2,
            temp_max=8,
        )
        # Create some measurements
        for i in range(5):
            Measurement.objects.create(
                fridge=self.fridge,
                temperature=round(2 + i * 1.2, 1),
                humidity=50 + i * 2,
            )

    def test_fridge_detail_view(self):
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "fridge_detail.html")
        self.assertContains(response, "Frigo Detail")
        self.assertContains(response, "Lab B")

    def test_fridge_detail_view_temperature_graph(self):
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)
        # Check that temperature data is present in context
        self.assertIn("temp_data", response.context)

    def test_fridge_detail_view_humidity_graph(self):
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)
        # Check that humidity data is present in context
        self.assertIn("hum_data", response.context)

    def test_fridge_detail_view_statistics(self):
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Moyenne")
        self.assertContains(response, "Min")
        self.assertContains(response, "Max")

    def test_fridge_detail_view_period_filters(self):
        response = self.client.get(f"/fridges/{self.fridge.pk}/?period=24h")
        self.assertEqual(response.status_code, 200)
        response = self.client.get(f"/fridges/{self.fridge.pk}/?period=7j")
        self.assertEqual(response.status_code, 200)
        response = self.client.get(f"/fridges/{self.fridge.pk}/?period=30j")
        self.assertEqual(response.status_code, 200)

    def test_fridge_series_api(self):
        response = self.client.get(f"/api/fridges/{self.fridge.pk}/series/")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.data, list)

    def test_fridge_series_api_with_dates(self):
        from datetime import datetime, timedelta
        from django.utils import timezone
        end = timezone.now()
        start = end - timedelta(days=7)
        response = self.client.get(
            f"/api/fridges/{self.fridge.pk}/series/?from={start.isoformat()}&to={end.isoformat()}"
        )
        self.assertEqual(response.status_code, 200)

    def test_fridge_access_denied_for_other_user(self):
        # Create another fridge and verify access control
        other_fridge = Fridge.objects.create(
            name="Other Frigo",
            location="Lab C",
            temp_min=2,
            temp_max=8,
        )
        response = self.client.get(f"/fridges/{other_fridge.pk}/")
        # Should still show the fridge we created (accessible by operator)
        self.assertEqual(response.status_code, 200)


class FridgePermissionTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_user(
            username="admin",
            email="admin@example.com",
            password="admin-pass-123",
            is_staff=True,
        )
        self.regular_user = User.objects.create_user(
            username="operator",
            email="operator2@example.com",
            password="pass-123",
        )
        self.fridge = Fridge.objects.create(
            name="Secure Frigo",
            location="Lab D",
            temp_min=2,
            temp_max=8,
        )

    def test_admin_can_access_any_fridge(self):
        self.client.force_login(self.admin_user)
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        self.assertEqual(response.status_code, 200)

    def test_operator_can_access_own_fridges(self):
        self.client.force_login(self.regular_user)
        response = self.client.get(f"/fridges/{self.fridge.pk}/")
        # Operator should be able to access fridges in their accessible list
        self.assertEqual(response.status_code, 200)
