from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import FridgeSensor

User = get_user_model()


class FridgeSensorModelTests(TestCase):
    def test_str_uses_measurement_timestamp(self):
        sensor = FridgeSensor.objects.create(temp=4.5, hum=60.0)

        text = str(sensor)

        self.assertIn("Temp: 4.5 °C", text)
        self.assertNotIn("None", text)


class HomeViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="viewer",
            email="viewer@example.com",
            password="strong-pass-123",
        )
        self.client.force_login(self.user)

    def test_home_view_renders_dashboard_template(self):
        # CC-12 : /app/ affiche maintenant le dashboard multi-frigos
        response = self.client.get("/app/")
        self.assertEqual(response.status_code, 200)
        # Rend dashboard.html, pas index.html (ancien template remplacé par CC-12)
        self.assertTemplateUsed(response, "dashboard.html")
        # Affiche le titre du tableau de bord
        self.assertContains(response, "Tableau de bord")
        # Contient la grille de cartes frigos
        self.assertContains(response, "grid gap-6")
        # Affiche le nom de l'acteur (opérateur ou admin)
        self.assertContains(response, "Opérateur")
        # L'acteur vu dans la navbar
        self.assertContains(response, "viewer")

    def test_home_view_shows_empty_state_when_no_fridges(self):
        # Sans frigo en BDD, le dashboard montre un état vide
        response = self.client.get("/app/")
        self.assertEqual(response.status_code, 200)
        # Affiche le message d'état vide
        self.assertContains(response, "Aucun frigo accessible")


class HistoryViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="viewer",
            email="viewer@example.com",
            password="strong-pass-123",
        )
        self.client.force_login(self.user)

    def test_history_view_shows_all_measurements_in_reverse_chronological_order(self):
        FridgeSensor.objects.create(temp=3.0, hum=55.0)
        FridgeSensor.objects.create(temp=4.5, hum=62.0)

        response = self.client.get("/history/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "history.html")
        self.assertContains(response, "Historique des mesures")
        self.assertContains(response, "Fil d’Ariane")
        self.assertContains(response, "55,0")
        self.assertContains(response, "62,0")
        self.assertLess(
            response.content.index(b"4,5"),
            response.content.index(b"3,0"),
        )

    def test_history_view_shows_empty_state_when_there_are_no_sensors(self):
        response = self.client.get("/history/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "history.html")
        self.assertContains(response, "Aucune mesure disponible.")

