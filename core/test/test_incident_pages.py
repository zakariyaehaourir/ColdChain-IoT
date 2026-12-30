"""Repair of CC-13/CC-14 audit findings: incident pages must render,
be role-scoped, support timeline polling and administrative closure.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    EscalationChain,
    EventLog,
    Fridge,
    Incident,
    IncidentEvent,
)

User = get_user_model()


class IncidentPagesTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="strong-pass-123",
        )
        self.n1 = User.objects.create_user(
            username="n1op", email="n1@example.com", password="strong-pass-123"
        )
        self.n2 = User.objects.create_user(
            username="n2op", email="n2@example.com", password="strong-pass-123"
        )
        self.outsider = User.objects.create_user(
            username="outsider",
            email="outsider@example.com",
            password="strong-pass-123",
        )

        self.fridge_a = Fridge.objects.create(name="Frigo A")
        self.fridge_b = Fridge.objects.create(name="Frigo B secret")
        EscalationChain.objects.create(fridge=self.fridge_a, level=1, user=self.n1)
        EscalationChain.objects.create(fridge=self.fridge_a, level=2, user=self.n2)

        now = timezone.now()
        self.incident_a = Incident.objects.create(
            fridge=self.fridge_a,
            type=Incident.Type.TEMP,
            started_at=now,
            current_level=2,
        )
        self.incident_b = Incident.objects.create(
            fridge=self.fridge_b,
            type=Incident.Type.TEMP,
            started_at=now,
            current_level=1,
        )
        self.event = IncidentEvent.objects.create(
            incident=self.incident_a,
            kind=IncidentEvent.Kind.OPENED,
            body="Incident ouvert",
            created_at=now,
        )

    # -- list page ---------------------------------------------------------

    def test_list_renders_and_is_role_scoped(self):
        self.client.force_login(self.n1)

        response = self.client.get("/incidents/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "incidents_list.html")
        self.assertContains(response, "Frigo A")
        self.assertNotContains(response, "Frigo B secret")

    def test_list_outsider_sees_no_incident(self):
        self.client.force_login(self.outsider)

        response = self.client.get("/incidents/")

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Frigo A")
        self.assertContains(response, "Aucun incident")

    def test_list_filter_by_fridge(self):
        self.client.force_login(self.admin)

        response = self.client.get(f"/incidents/?fridge={self.fridge_a.pk}")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Frigo A")
        # Admin sees Frigo B in the filter dropdown, but not as a result row.
        self.assertEqual(list(response.context["page_obj"]), [self.incident_a])

    def test_list_anonymous_redirected_to_operator_picker(self):
        response = self.client.get("/incidents/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/?next=/incidents/")

    # -- detail page ---------------------------------------------------------

    def test_detail_renders_with_ack_button_and_counters(self):
        self.client.force_login(self.n1)

        response = self.client.get(f"/incidents/{self.incident_a.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "incident_detail.html")
        self.assertContains(response, "Frigo A")
        self.assertContains(response, "Je prends en charge")
        self.assertContains(response, "Incident ouvert")

    def test_detail_outsider_forbidden(self):
        self.client.force_login(self.outsider)

        response = self.client.get(f"/incidents/{self.incident_a.pk}/")

        self.assertEqual(response.status_code, 403)

    def test_post_message_creates_timeline_event(self):
        self.client.force_login(self.n1)

        response = self.client.post(
            f"/incidents/{self.incident_a.pk}/",
            {"message": "Je vérifie le capteur."},
        )

        self.assertRedirects(
            response, f"/incidents/{self.incident_a.pk}/", fetch_redirect_response=False
        )
        event = IncidentEvent.objects.get(
            incident=self.incident_a, kind=IncidentEvent.Kind.MESSAGE
        )
        self.assertEqual(event.author, self.n1)
        self.assertEqual(event.body, "Je vérifie le capteur.")

    # -- timeline polling endpoint ------------------------------------------

    def test_timeline_returns_only_events_after_id(self):
        self.client.force_login(self.n1)
        newer = IncidentEvent.objects.create(
            incident=self.incident_a,
            kind=IncidentEvent.Kind.MESSAGE,
            author=self.n1,
            body="Nouveau message",
        )

        response = self.client.get(
            f"/incidents/{self.incident_a.pk}/timeline/?after={self.event.pk}",
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([e["id"] for e in payload["new_events"]], [newer.pk])
        self.assertEqual(payload["new_events"][0]["body"], "Nouveau message")

    def test_timeline_outsider_forbidden(self):
        self.client.force_login(self.outsider)

        response = self.client.get(
            f"/incidents/{self.incident_a.pk}/timeline/?after=0",
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 403)

    # -- administrative closure ----------------------------------------------

    def test_n1_cannot_close_but_n2_can_with_comment(self):
        close_url = f"/incidents/{self.incident_a.pk}/close/"

        self.client.force_login(self.n1)
        forbidden = self.client.post(close_url, {"comment": "Tentative N1"})
        self.assertEqual(forbidden.status_code, 403)
        self.incident_a.refresh_from_db()
        self.assertIsNone(self.incident_a.closed_at)

        self.client.force_login(self.n2)
        response = self.client.post(close_url, {"comment": "Produits transférés."})

        self.assertRedirects(
            response, f"/incidents/{self.incident_a.pk}/", fetch_redirect_response=False
        )
        self.incident_a.refresh_from_db()
        self.assertIsNotNone(self.incident_a.closed_at)
        self.assertEqual(self.incident_a.closed_by, self.n2)
        self.assertEqual(self.incident_a.close_comment, "Produits transférés.")
        # Closure is only a trace: the incident is not ended by it.
        self.assertIsNone(self.incident_a.ended_at)

        self.assertTrue(
            IncidentEvent.objects.filter(
                incident=self.incident_a, kind=IncidentEvent.Kind.CLOSED
            ).exists()
        )
        self.assertTrue(
            EventLog.objects.filter(
                type="incident_closed", actor=self.n2
            ).exists()
        )

    def test_close_requires_comment(self):
        self.client.force_login(self.n2)

        response = self.client.post(
            f"/incidents/{self.incident_a.pk}/close/", {"comment": "   "}
        )

        self.assertEqual(response.status_code, 403)
        self.incident_a.refresh_from_db()
        self.assertIsNone(self.incident_a.closed_at)

    def test_detail_shows_close_form_only_for_n2_or_admin(self):
        self.client.force_login(self.n1)
        n1_page = self.client.get(f"/incidents/{self.incident_a.pk}/")
        self.assertContains(n1_page, "Clôture réservée")

        self.client.force_login(self.n2)
        n2_page = self.client.get(f"/incidents/{self.incident_a.pk}/")
        self.assertContains(n2_page, "Clôturer avec ce commentaire")

    def test_reverse_urls_exist(self):
        self.assertEqual(
            reverse("incident-close", kwargs={"pk": 1}), "/incidents/1/close/"
        )
        self.assertEqual(
            reverse("incident-timeline", kwargs={"pk": 1}), "/incidents/1/timeline/"
        )
