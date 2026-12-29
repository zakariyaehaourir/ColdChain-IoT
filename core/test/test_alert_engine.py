from datetime import UTC, datetime, timedelta
from io import StringIO
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.models import Device, Fridge, Incident, Measurement
from core.services.alert_engine import AlertEngine, TickResult
from core.services.incidents import IncidentService

T0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class MutableClock:
    def __init__(self, moment=T0):
        self.now = moment

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)
        return self.now


class AlertEngineTests(TestCase):
    def setUp(self):
        self.clock = MutableClock()
        self.incident_service = IncidentService(clock=self.clock)
        self.engine = AlertEngine(
            incident_service=self.incident_service,
            clock=self.clock,
        )
        self.fridge = Fridge.objects.create(name="Frigo A", offline_after_min=45)
        self.device = Device.objects.create(
            device_id="DEV-A",
            fridge=self.fridge,
            status=Device.Status.ONLINE,
            last_seen=T0,
        )
        self.measurement = Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=4.0,
            humidity=50.0,
            received_at=T0,
        )

    def test_tick_before_offline_delay_opens_nothing(self):
        result = self.engine.tick(now=T0 + timedelta(minutes=44))

        self.assertEqual(result.opened_count, 0)
        self.assertEqual(result.offline_opened, ())
        self.assertEqual(Incident.objects.count(), 0)

    def test_tick_after_offline_delay_opens_offline_incident(self):
        at = T0 + timedelta(minutes=45)

        result = self.engine.tick(now=at)

        self.assertEqual(result.at, at)
        self.assertEqual(result.opened_count, 1)
        incident = Incident.objects.get()
        self.assertEqual(incident.type, Incident.Type.OFFLINE)
        self.assertEqual(incident.started_at, at)
        self.assertEqual(incident.pk, result.offline_opened[0])
        self.device.refresh_from_db()
        self.assertEqual(self.device.status, Device.Status.OFFLINE)

    def test_two_ticks_are_idempotent(self):
        at = T0 + timedelta(minutes=45)

        first = self.engine.tick(now=at)
        second = self.engine.tick(now=at + timedelta(minutes=1))

        self.assertEqual(first.opened_count, 1)
        self.assertEqual(second.opened_count, 0)
        self.assertEqual(Incident.objects.count(), 1)

    def test_new_measurement_closes_incident_and_restarts_delay(self):
        self.engine.tick(now=T0 + timedelta(minutes=45))
        incident = Incident.objects.get()
        recovery_at = T0 + timedelta(minutes=50)

        self.incident_service.evaluate_measurement(
            Measurement.objects.create(
                fridge=self.fridge,
                device=self.device,
                temperature=4.0,
                humidity=50.0,
                received_at=recovery_at,
            ),
            now=recovery_at,
        )
        incident.refresh_from_db()
        self.assertEqual(incident.ended_at, recovery_at)
        self.device.status = Device.Status.ONLINE
        self.device.last_seen = recovery_at
        self.device.save(update_fields=["status", "last_seen"])

        before_next = self.engine.tick(now=recovery_at + timedelta(minutes=44))
        after_next = self.engine.tick(now=recovery_at + timedelta(minutes=45))

        self.assertEqual(before_next.opened_count, 0)
        self.assertEqual(after_next.opened_count, 1)
        self.assertEqual(
            Incident.objects.filter(fridge=self.fridge, ended_at__isnull=True).count(),
            1,
        )

    def test_fridge_without_measurement_is_never_offline(self):
        other_fridge = Fridge.objects.create(name="Frigo B")
        other_device = Device.objects.create(device_id="DEV-B", fridge=other_fridge)

        self.engine.tick(now=T0 + timedelta(hours=10))

        self.assertEqual(Incident.objects.filter(fridge=other_fridge).count(), 0)
        other_device.refresh_from_db()
        self.assertEqual(other_device.status, Device.Status.UNKNOWN)

    def test_inactive_fridge_is_ignored(self):
        self.fridge.is_active = False
        self.fridge.save(update_fields=["is_active"])

        result = self.engine.tick(now=T0 + timedelta(hours=10))

        self.assertEqual(result.opened_count, 0)


class RunAlertEngineCommandTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A", offline_after_min=45)
        self.device = Device.objects.create(device_id="DEV-A", fridge=self.fridge)
        Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=4.0,
            humidity=50.0,
            received_at=datetime.now(UTC) - timedelta(hours=2),
        )

    def test_once_runs_a_single_idempotent_tick(self):
        call_command("run_alert_engine", "--once")
        call_command("run_alert_engine", "--once")

        incidents = Incident.objects.filter(type=Incident.Type.OFFLINE)
        self.assertEqual(incidents.count(), 1)
        self.device.refresh_from_db()
        self.assertEqual(self.device.status, Device.Status.OFFLINE)

    @patch("core.management.commands.run_alert_engine.AlertEngine")
    def test_once_writes_tick_summary(self, engine_class):
        engine = Mock()
        engine.tick.return_value = TickResult(at=T0, offline_opened=(1,))
        engine_class.return_value = engine

        stdout = StringIO()
        call_command("run_alert_engine", "--once", stdout=stdout)

        engine.tick.assert_called_once_with()
        self.assertIn("1 incident(s) hors ligne ouvert(s)", stdout.getvalue())

    @patch("core.management.commands.run_alert_engine.time.sleep")
    @patch("core.management.commands.run_alert_engine.AlertEngine")
    def test_loop_runs_until_interrupted(self, engine_class, sleep):
        engine = Mock()
        engine.tick.return_value = TickResult(at=T0)
        engine_class.return_value = engine
        sleep.side_effect = [None, KeyboardInterrupt]

        stdout = StringIO()
        call_command("run_alert_engine", "--interval", "5", stdout=stdout)

        self.assertEqual(engine.tick.call_count, 2)
        self.assertEqual(sleep.call_args_list[0].args, (5,))
        self.assertIn("Arrêt du moteur d'alertes", stdout.getvalue())

    def test_interval_defaults_to_setting(self):
        with patch("core.management.commands.run_alert_engine.AlertEngine") as engine_class:
            engine = Mock()
            engine.tick.return_value = TickResult(at=T0)
            engine_class.return_value = engine
            with patch("core.management.commands.run_alert_engine.time.sleep") as sleep:
                sleep.side_effect = KeyboardInterrupt

                with self.settings(ALERT_ENGINE_INTERVAL_SECONDS=42):
                    call_command("run_alert_engine")

        self.assertEqual(sleep.call_args_list[0].args, (42,))

    def test_invalid_interval_is_rejected(self):
        with self.assertRaises(CommandError):
            call_command("run_alert_engine", "--interval", "0")
