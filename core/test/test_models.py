from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from core.models import (
    Device,
    EscalationChain,
    Fridge,
    Incident,
    IncidentEvent,
    Measurement,
    Notification,
    Profile,
)

User = get_user_model()


class ProfileTests(TestCase):
    def test_profile_is_created_for_new_user_with_operator_role(self):
        user = User.objects.create_user(username="operator", password="x")

        self.assertEqual(user.profile.role, Profile.Role.OPERATOR)
        self.assertTrue(user.profile.receives_email)

    def test_profile_is_admin_for_new_superuser(self):
        user = User.objects.create_superuser(
            username="root",
            email="root@example.com",
            password="x",
        )

        self.assertEqual(user.profile.role, Profile.Role.ADMIN)


class FridgeConstraintTests(TestCase):
    def test_temperature_range_must_be_valid(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Fridge.objects.create(name="Bad", temp_min=8.0, temp_max=2.0)

    def test_humidity_range_must_be_valid_when_both_bounds_are_set(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Fridge.objects.create(name="Bad hum", hum_min=80.0, hum_max=20.0)

    def test_humidity_bounds_are_optional(self):
        fridge = Fridge.objects.create(name="Frigo A", hum_min=30.0)

        self.assertIsNone(fridge.hum_max)

    def test_confirm_after_must_be_at_least_one(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Fridge.objects.create(name="Bad confirm", confirm_after=0)


class EscalationChainTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")
        self.user = User.objects.create_user(username="op1", password="x")

    def test_same_user_cannot_be_registered_twice_at_same_level(self):
        EscalationChain.objects.create(
            fridge=self.fridge,
            level=EscalationChain.Level.N1,
            user=self.user,
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            EscalationChain.objects.create(
                fridge=self.fridge,
                level=EscalationChain.Level.N1,
                user=self.user,
            )

    def test_level_must_be_between_one_and_three(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            EscalationChain.objects.create(fridge=self.fridge, level=4, user=self.user)

    def test_user_can_be_n1_on_one_fridge_and_n2_on_another(self):
        other_fridge = Fridge.objects.create(name="Frigo B")

        EscalationChain.objects.create(
            fridge=self.fridge,
            level=EscalationChain.Level.N1,
            user=self.user,
        )
        EscalationChain.objects.create(
            fridge=other_fridge,
            level=EscalationChain.Level.N2,
            user=self.user,
        )

        self.assertEqual(self.user.escalation_entries.count(), 2)


class DeviceAndMeasurementTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")
        self.device = Device.objects.create(device_id="FRIGO-A-01", fridge=self.fridge)

    def test_device_id_is_unique(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Device.objects.create(device_id="FRIGO-A-01", fridge=self.fridge)

    def test_measurement_is_linked_to_fridge_and_device(self):
        measurement = Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=4.5,
            humidity=60.0,
        )

        self.assertTrue(measurement.sensor_ok)
        self.assertIsNotNone(measurement.received_at)
        self.assertEqual(self.fridge.measurements.get(), measurement)
        self.assertEqual(self.device.measurements.get(), measurement)


class IncidentConstraintTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")

    def test_only_one_open_incident_per_fridge(self):
        Incident.objects.create(fridge=self.fridge, type=Incident.Type.TEMP)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Incident.objects.create(fridge=self.fridge, type=Incident.Type.HUMIDITY)

    def test_another_fridge_can_have_its_own_open_incident(self):
        other_fridge = Fridge.objects.create(name="Frigo B")
        Incident.objects.create(fridge=self.fridge, type=Incident.Type.TEMP)
        second = Incident.objects.create(fridge=other_fridge, type=Incident.Type.TEMP)

        self.assertTrue(second.is_active)

    def test_multiple_ended_incidents_are_allowed_for_same_fridge(self):
        now = timezone.now()
        for _ in range(2):
            Incident.objects.create(
                fridge=self.fridge,
                type=Incident.Type.TEMP,
                started_at=now - timedelta(minutes=5),
                ended_at=now,
            )

        self.assertEqual(self.fridge.incidents.count(), 2)

    def test_incident_cannot_end_before_it_starts(self):
        now = timezone.now()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Incident.objects.create(
                fridge=self.fridge,
                type=Incident.Type.TEMP,
                started_at=now,
                ended_at=now - timedelta(minutes=1),
            )

    def test_level_must_be_between_one_and_three(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Incident.objects.create(
                fridge=self.fridge,
                type=Incident.Type.TEMP,
                current_level=4,
            )


class IncidentTimelineTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")
        self.incident = Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.TEMP,
        )
        self.user = User.objects.create_user(username="op1", password="x")

    def test_timeline_mixes_system_events_and_operator_messages_in_order(self):
        IncidentEvent.objects.create(
            incident=self.incident,
            kind=IncidentEvent.Kind.OPENED,
        )
        IncidentEvent.objects.create(
            incident=self.incident,
            kind=IncidentEvent.Kind.MESSAGE,
            author=self.user,
            body="Je regarde le frigo.",
        )

        events = list(self.incident.events.all())

        self.assertEqual(len(events), 2)
        self.assertIsNone(events[0].author)
        self.assertEqual(events[1].author, self.user)
        self.assertEqual(events[1].body, "Je regarde le frigo.")

    def test_notification_level_must_be_between_one_and_three(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Notification.objects.create(
                incident=self.incident,
                user=self.user,
                level=0,
                channel=Notification.Channel.EMAIL,
            )
