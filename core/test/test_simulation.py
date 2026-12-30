"""CC-20 — simulate_measurements end-to-end scenario."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from core.models import (
    Device,
    EscalationChain,
    Fridge,
    Incident,
    Measurement,
    Notification,
)

User = get_user_model()


@override_settings(
    NOTIFICATION_CHANNELS={"in_app": "core.channels.in_app.InAppChannel"}
)
class SimulateMeasurementsTests(TestCase):
    def setUp(self):
        self.users = {}
        for level, username in ((1, "op1"), (2, "op2"), (3, "op3")):
            self.users[level] = User.objects.create_user(
                username=username,
                email=f"{username}@example.com",
                password="strong-pass-123",
            )
        self.fridge = Fridge.objects.create(
            name="Frigo Simulation", temp_min=2.0, temp_max=8.0
        )
        self.device = Device.objects.create(
            device_id="SIM-01", fridge=self.fridge
        )
        for level, user in self.users.items():
            EscalationChain.objects.create(fridge=self.fridge, level=level, user=user)

    def test_full_scenario_normal_outage_escalation_back_in_range(self):
        out = StringIO()

        call_command(
            "simulate_measurements",
            device_id="SIM-01",
            interval=0,
            stdout=out,
        )

        self.assertIn("Scénario terminé", out.getvalue())

        # Measurements: normal, out-of-range, back in range.
        self.assertEqual(Measurement.objects.filter(fridge=self.fridge).count(), 3)

        # One TEMP incident, opened by the out-of-range measure and ended
        # by the return in range.
        incident = Incident.objects.get(fridge=self.fridge)
        self.assertEqual(incident.type, Incident.Type.TEMP)
        self.assertIsNotNone(incident.ended_at)
        self.assertEqual(incident.current_level, 3)

        # Escalation notifications (in-app only): N1 at T0, N1+N2 at +20min,
        # N1+N2+N3 at +40min => 6 rows, all SENT, cumulative recipients.
        notifications = Notification.objects.filter(incident=incident)
        self.assertEqual(notifications.count(), 6)
        self.assertTrue(
            notifications.filter(status=Notification.Status.SENT).exists()
        )
        # Notification.level is the recipient's chain level: cumulative
        # reminders give counters N1x3, N2x2, N3x1 over the 3 ticks.
        recipients_by_level = {
            level: {
                n.user_id
                for n in notifications.filter(level=level)
            }
            for level in (1, 2, 3)
        }
        counts_by_level = {
            level: notifications.filter(level=level).count() for level in (1, 2, 3)
        }
        self.assertEqual(recipients_by_level[1], {self.users[1].pk})
        self.assertEqual(recipients_by_level[2], {self.users[2].pk})
        self.assertEqual(recipients_by_level[3], {self.users[3].pk})
        self.assertEqual(counts_by_level, {1: 3, 2: 2, 3: 1})

    def test_refuses_to_simulate_with_active_incident(self):
        Incident.objects.create(
            fridge=self.fridge, type=Incident.Type.TEMP, current_level=1
        )

        with self.assertRaises(CommandError):
            call_command("simulate_measurements", device_id="SIM-01", interval=0)

    def test_unknown_device_is_an_error(self):
        with self.assertRaises(CommandError):
            call_command("simulate_measurements", device_id="UNKNOWN", interval=0)
