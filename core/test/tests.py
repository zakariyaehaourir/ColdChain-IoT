from unittest.mock import patch

from django.test import TestCase, override_settings

from core.api import SensorListCreateView
from core.models import FridgeSensor


@override_settings(CRITICAL_TEMPERATURE_THRESHOLD=25.0)
class SensorThresholdSignalTests(TestCase):
    @patch("core.api.high_temperature_detected.send")
    def test_post_emits_signal_when_temperature_exceeds_threshold(self, signal_send):
        response = self.client.post(
            "/sensors/",
            {"temp": 25.1, "hum": 60.0},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(FridgeSensor.objects.count(), 1)
        signal_send.assert_called_once_with(
            sender=SensorListCreateView,
            temperature=25.1,
        )

    @patch("core.api.high_temperature_detected.send")
    def test_post_does_not_emit_signal_at_or_below_threshold(self, signal_send):
        for temperature in (25.0, 24.9):
            with self.subTest(temperature=temperature):
                response = self.client.post(
                    "/sensors/",
                    {"temp": temperature, "hum": 60.0},
                    content_type="application/json",
                )

                self.assertEqual(response.status_code, 201)

        self.assertEqual(FridgeSensor.objects.count(), 2)
        signal_send.assert_not_called()


class FridgeSensorModelTests(TestCase):
    def test_str_uses_measurement_timestamp(self):
        sensor = FridgeSensor.objects.create(temp=4.5, hum=60.0)

        text = str(sensor)

        self.assertIn("Temp: 4.5 °C", text)
        self.assertNotIn("None", text)


class HomeViewTests(TestCase):
    def test_home_view_renders_index_template(self):
        FridgeSensor.objects.create(temp=4.5, hum=62.0)

        response = self.client.get("/app/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "index.html")
        self.assertContains(response, "Tableau de bord")
        self.assertContains(response, "Température")
        self.assertContains(response, "Humidité")
        self.assertContains(response, "4,5")
        self.assertContains(response, "62,0")
        self.assertContains(response, 'id="latest-age"')
        self.assertContains(response, 'class="sensor-card sensor-card--latest"')
        self.assertContains(response, 'href="/history/"')

    def test_home_view_shows_empty_state_when_there_are_no_sensors(self):
        response = self.client.get("/app/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Aucune mesure disponible.")

    def test_history_view_shows_all_measurements_in_reverse_chronological_order(self):
        older_sensor = FridgeSensor.objects.create(temp=3.0, hum=55.0)
        newer_sensor = FridgeSensor.objects.create(temp=4.5, hum=62.0)

        response = self.client.get("/history/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "history.html")
        self.assertContains(response, "Historique des mesures")
        self.assertContains(response, 'aria-label="Fil d’Ariane"')
        self.assertContains(response, "55,0")
        self.assertContains(response, "62,0")
        self.assertLess(
            response.content.index(b"4,5"),
            response.content.index(b"3,0"),
        )

    def test_history_view_shows_empty_state_when_there_are_no_sensors(self):
        response = self.client.get("/history/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Aucune mesure disponible.")
