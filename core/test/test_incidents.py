from datetime import UTC, datetime, timedelta

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import (
    Device,
    EventLog,
    Fridge,
    Incident,
    IncidentEvent,
    Measurement,
)
from core.services.device_keys import ApiKeyService
from core.services.incidents import (
    ExcursionCalculator,
    HumidityRule,
    IncidentService,
    OfflineRule,
    SensorRule,
    TemperatureRule,
)
from core.services.ingestion import MeasurementIngestionService

T0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class MutableClock:
    def __init__(self, moment=T0):
        self.now = moment

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)
        return self.now


class TemperatureRuleTests(TestCase):
    def setUp(self):
        self.fridge = Fridge(name="Frigo", temp_min=2.0, temp_max=8.0)
        self.rule = TemperatureRule()

    def measurement(self, temperature=4.0, sensor_ok=True):
        return Measurement(
            fridge=self.fridge,
            temperature=temperature,
            humidity=50.0,
            sensor_ok=sensor_ok,
        )

    def test_triggers_outside_range(self):
        self.assertTrue(self.rule.triggers_on_measurement(self.fridge, self.measurement(1.9)))
        self.assertTrue(self.rule.triggers_on_measurement(self.fridge, self.measurement(8.1)))

    def test_does_not_trigger_at_bounds_or_without_value(self):
        self.assertFalse(self.rule.triggers_on_measurement(self.fridge, self.measurement(2.0)))
        self.assertFalse(self.rule.triggers_on_measurement(self.fridge, self.measurement(8.0)))
        self.assertFalse(self.rule.triggers_on_measurement(self.fridge, self.measurement(None)))
        self.assertFalse(
            self.rule.triggers_on_measurement(
                self.fridge, self.measurement(12.0, sensor_ok=False)
            )
        )

    def test_resolves_only_with_valid_measurement_in_range(self):
        self.assertTrue(self.rule.is_resolved_by(self.fridge, self.measurement(2.0)))
        self.assertTrue(self.rule.is_resolved_by(self.fridge, self.measurement(8.0)))
        self.assertFalse(self.rule.is_resolved_by(self.fridge, self.measurement(9.0)))
        self.assertFalse(self.rule.is_resolved_by(self.fridge, self.measurement(None)))
        self.assertFalse(
            self.rule.is_resolved_by(self.fridge, self.measurement(4.0, sensor_ok=False))
        )


class HumidityRuleTests(TestCase):
    def setUp(self):
        self.rule = HumidityRule()

    def measurement(self, humidity):
        return Measurement(humidity=humidity, sensor_ok=True)

    def test_does_not_trigger_when_bounds_are_not_configured(self):
        fridge = Fridge(name="Sans seuils humidité")

        self.assertFalse(
            self.rule.triggers_on_measurement(fridge, self.measurement(99.0))
        )

    def test_triggers_outside_configured_bounds(self):
        fridge = Fridge(name="Frigo", hum_min=30.0, hum_max=70.0)

        self.assertTrue(self.rule.triggers_on_measurement(fridge, self.measurement(29.9)))
        self.assertTrue(self.rule.triggers_on_measurement(fridge, self.measurement(70.1)))
        self.assertFalse(self.rule.triggers_on_measurement(fridge, self.measurement(30.0)))
        self.assertFalse(self.rule.triggers_on_measurement(fridge, self.measurement(70.0)))
        self.assertFalse(self.rule.triggers_on_measurement(fridge, self.measurement(None)))

    def test_supports_one_sided_bound(self):
        fridge = Fridge(name="Frigo", hum_max=60.0)

        self.assertTrue(self.rule.triggers_on_measurement(fridge, self.measurement(61.0)))
        self.assertFalse(self.rule.triggers_on_measurement(fridge, self.measurement(10.0)))

    def test_resolves_when_back_in_range(self):
        fridge = Fridge(name="Frigo", hum_min=30.0, hum_max=70.0)

        self.assertTrue(self.rule.is_resolved_by(fridge, self.measurement(50.0)))
        self.assertFalse(self.rule.is_resolved_by(fridge, self.measurement(80.0)))
        self.assertFalse(self.rule.is_resolved_by(fridge, self.measurement(None)))


class SensorRuleTests(TestCase):
    def test_triggers_when_sensor_not_ok(self):
        rule = SensorRule()
        fridge = Fridge(name="Frigo")

        self.assertTrue(
            rule.triggers_on_measurement(fridge, Measurement(sensor_ok=False))
        )
        self.assertFalse(
            rule.triggers_on_measurement(fridge, Measurement(sensor_ok=True))
        )
        self.assertTrue(rule.is_resolved_by(fridge, Measurement(sensor_ok=True)))
        self.assertFalse(rule.is_resolved_by(fridge, Measurement(sensor_ok=False)))


class OfflineRuleTests(TestCase):
    def test_triggers_after_offline_delay(self):
        rule = OfflineRule()
        fridge = Fridge(name="Frigo", offline_after_min=45)
        last_seen = T0

        self.assertFalse(rule.triggers_at(fridge, last_seen, T0 + timedelta(minutes=44)))
        self.assertTrue(rule.triggers_at(fridge, last_seen, T0 + timedelta(minutes=45)))
        self.assertFalse(rule.triggers_at(fridge, None, T0 + timedelta(hours=5)))
        self.assertTrue(rule.is_time_based)

    def test_any_measurement_resolves_offline(self):
        rule = OfflineRule()
        fridge = Fridge(name="Frigo")

        self.assertTrue(rule.is_resolved_by(fridge, Measurement(sensor_ok=False)))


class IncidentServiceTestCase(TestCase):
    def setUp(self):
        self.clock = MutableClock()
        self.service = IncidentService(clock=self.clock)
        self.fridge = Fridge.objects.create(
            name="Frigo A",
            temp_min=2.0,
            temp_max=8.0,
            hum_min=30.0,
            hum_max=70.0,
            offline_after_min=45,
        )
        self.device = Device.objects.create(device_id="DEV-A", fridge=self.fridge)

    def make_measurement(
        self,
        fridge=None,
        device=None,
        temperature=4.0,
        humidity=50.0,
        sensor_ok=True,
        received_at=None,
    ):
        return Measurement.objects.create(
            fridge=fridge or self.fridge,
            device=device or self.device,
            temperature=temperature,
            humidity=humidity,
            sensor_ok=sensor_ok,
            received_at=received_at or self.clock.now,
        )

    def evaluate(self, **kwargs):
        measurement = self.make_measurement(**kwargs)
        return self.service.evaluate_measurement(measurement, now=self.clock.now)


class IncidentOpeningTests(IncidentServiceTestCase):
    def test_in_range_measurement_does_not_open_incident(self):
        incident = self.evaluate(temperature=4.0, humidity=50.0)

        self.assertIsNone(incident)
        self.assertEqual(Incident.objects.count(), 0)

    def test_high_temperature_opens_temp_incident_with_timeline_and_audit(self):
        measurement = self.make_measurement(temperature=9.5, humidity=50.0)

        incident = self.service.evaluate_measurement(measurement, now=self.clock.now)

        self.assertIsNotNone(incident)
        self.assertEqual(incident.fridge, self.fridge)
        self.assertEqual(incident.type, Incident.Type.TEMP)
        self.assertEqual(incident.started_at, T0)
        self.assertEqual(incident.current_level, 1)
        self.assertEqual(incident.next_alert_at, T0)
        self.assertIsNone(incident.ended_at)

        event = incident.events.get()
        self.assertEqual(event.kind, IncidentEvent.Kind.OPENED)
        self.assertEqual(event.created_at, T0)
        self.assertIn("Température hors plage", event.body)
        self.assertEqual(event.metadata["measurement_id"], measurement.pk)
        self.assertEqual(event.metadata["temperature"], 9.5)
        self.assertTrue(
            EventLog.objects.filter(
                type="incident_opened", object_type="incident", object_id=str(incident.pk)
            ).exists()
        )

    def test_low_temperature_opens_temp_incident(self):
        incident = self.evaluate(temperature=1.0)

        self.assertEqual(incident.type, Incident.Type.TEMP)

    def test_humidity_out_of_range_opens_humidity_incident(self):
        incident = self.evaluate(temperature=4.0, humidity=85.0)

        self.assertEqual(incident.type, Incident.Type.HUMIDITY)

    def test_humidity_not_monitored_when_bounds_are_unset(self):
        fridge = Fridge.objects.create(name="Frigo B")
        device = Device.objects.create(device_id="DEV-B", fridge=fridge)

        incident = self.evaluate(fridge=fridge, device=device, temperature=4.0, humidity=99.0)

        self.assertIsNone(incident)

    def test_sensor_not_ok_has_priority_and_opens_sensor_incident(self):
        incident = self.evaluate(temperature=20.0, humidity=95.0, sensor_ok=False)

        self.assertEqual(incident.type, Incident.Type.SENSOR)
        self.assertIn("Capteur défaillant", incident.events.get().body)

    def test_confirm_after_two_requires_two_consecutive_violations(self):
        self.fridge.confirm_after = 2
        self.fridge.save(update_fields=["confirm_after"])

        self.assertIsNone(self.evaluate(temperature=9.0))
        self.assertEqual(Incident.objects.count(), 0)

        self.clock.advance(minutes=1)
        incident = self.evaluate(temperature=9.5)

        self.assertIsNotNone(incident)
        self.assertEqual(incident.type, Incident.Type.TEMP)
        self.assertEqual(incident.started_at, self.clock.now)

    def test_confirm_after_two_resets_when_sequence_is_broken(self):
        self.fridge.confirm_after = 2
        self.fridge.save(update_fields=["confirm_after"])

        self.assertIsNone(self.evaluate(temperature=9.0))
        self.clock.advance(minutes=1)
        self.assertIsNone(self.evaluate(temperature=4.0))
        self.clock.advance(minutes=1)
        self.assertIsNone(self.evaluate(temperature=9.0))

        self.assertEqual(Incident.objects.count(), 0)

    def test_confirm_after_two_also_applies_to_sensor_rule(self):
        self.fridge.confirm_after = 2
        self.fridge.save(update_fields=["confirm_after"])

        self.assertIsNone(self.evaluate(sensor_ok=False))
        self.clock.advance(minutes=1)
        self.assertIsNone(self.evaluate(sensor_ok=True))
        self.clock.advance(minutes=1)
        self.assertIsNone(self.evaluate(sensor_ok=False))

        self.clock.advance(minutes=1)
        incident = self.evaluate(sensor_ok=False)

        self.assertIsNotNone(incident)
        self.assertEqual(incident.type, Incident.Type.SENSOR)


class IncidentAttachmentTests(IncidentServiceTestCase):
    def test_subsequent_out_of_range_measurements_attach_to_active_incident(self):
        first = self.evaluate(temperature=9.0)
        self.clock.advance(minutes=1)
        second = self.evaluate(temperature=10.0)
        self.clock.advance(minutes=1)
        third = self.evaluate(temperature=11.0)

        self.assertEqual(second.pk, first.pk)
        self.assertEqual(third.pk, first.pk)
        self.assertEqual(Incident.objects.count(), 1)
        self.assertEqual(third.started_at, T0)
        self.assertEqual(first.events.count(), 1)

    def test_measurement_with_sensor_fault_does_not_close_temp_incident(self):
        temp_incident = self.evaluate(temperature=9.0)
        self.clock.advance(minutes=1)

        active = self.evaluate(temperature=None, humidity=None, sensor_ok=False)

        self.assertEqual(active.pk, temp_incident.pk)
        self.assertEqual(Incident.objects.count(), 1)


class IncidentRecoveryTests(IncidentServiceTestCase):
    def test_back_in_range_closes_temp_incident(self):
        incident = self.evaluate(temperature=9.0)
        self.clock.advance(minutes=15)
        recovery_time = self.clock.now

        active = self.evaluate(temperature=4.0)

        self.assertIsNone(active)
        incident.refresh_from_db()
        self.assertEqual(incident.ended_at, recovery_time)
        self.assertIsNone(incident.next_alert_at)
        event = incident.events.order_by("created_at", "id").last()
        self.assertEqual(event.kind, IncidentEvent.Kind.BACK_IN_RANGE)
        self.assertEqual(event.created_at, recovery_time)
        self.assertIn("Retour dans la plage", event.body)
        self.assertTrue(
            EventLog.objects.filter(
                type="incident_ended", object_id=str(incident.pk)
            ).exists()
        )

    def test_new_out_of_range_measurement_after_recovery_opens_new_incident(self):
        first = self.evaluate(temperature=9.0)
        self.clock.advance(minutes=5)
        self.evaluate(temperature=4.0)
        self.clock.advance(minutes=5)
        second = self.evaluate(temperature=9.5)

        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(Incident.objects.count(), 2)
        self.assertEqual(Incident.objects.filter(ended_at__isnull=True).count(), 1)
        self.assertEqual(
            list(Incident.objects.order_by("started_at").values_list("ended_at", flat=True))[0],
            T0 + timedelta(minutes=5),
        )

    def test_valid_sensor_reading_closes_sensor_incident(self):
        incident = self.evaluate(sensor_ok=False)
        self.clock.advance(minutes=2)

        self.assertIsNone(self.evaluate(temperature=4.0, sensor_ok=True))

        incident.refresh_from_db()
        self.assertEqual(incident.ended_at, T0 + timedelta(minutes=2))
        self.assertEqual(
            incident.events.last().kind, IncidentEvent.Kind.BACK_IN_RANGE
        )


class OfflineDetectionTests(IncidentServiceTestCase):
    def test_detect_offline_opens_incident_after_delay(self):
        self.make_measurement(received_at=T0)

        self.assertEqual(self.service.detect_offline(now=T0 + timedelta(minutes=44)), [])
        self.clock.now = T0 + timedelta(minutes=45)
        opened = self.service.detect_offline()

        self.assertEqual(len(opened), 1)
        incident = opened[0]
        self.assertEqual(incident.type, Incident.Type.OFFLINE)
        self.assertEqual(incident.started_at, T0 + timedelta(minutes=45))
        self.assertIn("Aucune mesure depuis plus de 45 minutes", incident.events.get().body)
        self.assertEqual(incident.events.get().metadata["last_measurement_at"], T0.isoformat())

    def test_detect_offline_is_idempotent_while_incident_active(self):
        self.make_measurement(received_at=T0)
        self.service.detect_offline(now=T0 + timedelta(minutes=46))

        second_run = self.service.detect_offline(now=T0 + timedelta(minutes=90))

        self.assertEqual(second_run, [])
        self.assertEqual(Incident.objects.filter(type=Incident.Type.OFFLINE).count(), 1)

    def test_fridge_without_any_measurement_is_not_offline(self):
        self.assertEqual(self.service.detect_offline(now=T0 + timedelta(hours=2)), [])

    def test_inactive_fridge_is_ignored(self):
        self.make_measurement(received_at=T0)
        self.fridge.is_active = False
        self.fridge.save(update_fields=["is_active"])

        self.assertEqual(self.service.detect_offline(now=T0 + timedelta(hours=2)), [])

    def test_fridge_with_active_incident_does_not_open_offline(self):
        self.evaluate(temperature=9.0)

        opened = self.service.detect_offline(now=T0 + timedelta(hours=2))

        self.assertEqual(opened, [])
        self.assertEqual(Incident.objects.count(), 1)

    def test_next_measurement_closes_offline_incident(self):
        self.make_measurement(received_at=T0)
        incident = self.service.detect_offline(now=T0 + timedelta(minutes=50))[0]
        self.clock.now = T0 + timedelta(minutes=55)

        active = self.evaluate(temperature=4.0, received_at=self.clock.now)

        self.assertIsNone(active)
        incident.refresh_from_db()
        self.assertEqual(incident.ended_at, T0 + timedelta(minutes=55))
        event = incident.events.last()
        self.assertEqual(event.kind, IncidentEvent.Kind.ENDED)
        self.assertIn("de nouveau en ligne", event.body)

    def test_out_of_range_measurement_closes_offline_and_opens_temp_incident(self):
        self.make_measurement(received_at=T0)
        offline = self.service.detect_offline(now=T0 + timedelta(minutes=50))[0]
        self.clock.now = T0 + timedelta(minutes=51)

        active = self.evaluate(temperature=9.5, received_at=self.clock.now)

        self.assertIsNotNone(active)
        self.assertNotEqual(active.pk, offline.pk)
        self.assertEqual(active.type, Incident.Type.TEMP)
        offline.refresh_from_db()
        self.assertEqual(offline.ended_at, self.clock.now)


class ExcursionTests(IncidentServiceTestCase):
    def test_temp_active_excursion_uses_injected_clock(self):
        incident = self.evaluate(temperature=9.0)
        self.clock.advance(hours=2, minutes=30)

        duration = self.service.excursion_duration(incident)

        self.assertEqual(duration, timedelta(hours=2, minutes=30))

    def test_ended_excursion_is_fixed(self):
        incident = self.evaluate(temperature=9.0)
        self.clock.advance(hours=1)
        self.evaluate(temperature=4.0)
        self.clock.advance(hours=4)
        incident.refresh_from_db()

        self.assertEqual(
            self.service.excursion_duration(incident),
            timedelta(hours=1),
        )

    def test_humidity_excursion_is_counted(self):
        incident = self.evaluate(temperature=4.0, humidity=80.0)
        self.clock.advance(minutes=30)

        self.assertEqual(
            self.service.excursion_duration(incident),
            timedelta(minutes=30),
        )

    def test_offline_and_sensor_incidents_are_not_counted(self):
        sensor_incident = self.evaluate(sensor_ok=False)
        self.clock.advance(hours=6)
        self.assertEqual(self.service.excursion_duration(sensor_incident), timedelta(0))

        self.evaluate(temperature=4.0)
        self.make_measurement(received_at=self.clock.now)
        offline_incident = self.service.detect_offline(
            now=self.clock.now + timedelta(minutes=60)
        )[0]
        self.assertEqual(
            self.service.excursion_duration(
                offline_incident, now=self.clock.now + timedelta(hours=5)
            ),
            timedelta(0),
        )
        self.assertFalse(ExcursionCalculator().is_counted(offline_incident))


class IngestionIncidentIntegrationTests(TestCase):
    def setUp(self):
        self.clock = MutableClock()
        self.fridge = Fridge.objects.create(name="Frigo A", temp_min=2.0, temp_max=8.0)
        api_key_service = ApiKeyService()
        self.raw_key, key_hash = api_key_service.issue()
        self.device = Device.objects.create(
            device_id="DEV-A",
            fridge=self.fridge,
            api_key_hash=key_hash,
        )
        self.service = MeasurementIngestionService(
            api_key_service=api_key_service,
            clock=self.clock,
        )

    def ingest(self, temperature):
        return self.service.ingest_from_device(
            {"device_id": "DEV-A", "temperature": temperature, "humidity": 50.0},
            self.raw_key,
        )

    def test_ingestion_opens_and_closes_incidents_immediately(self):
        self.ingest(4.0)
        self.assertEqual(Incident.objects.count(), 0)

        self.clock.advance(minutes=1)
        self.ingest(9.0)
        incident = Incident.objects.get()
        self.assertEqual(incident.type, Incident.Type.TEMP)
        self.assertTrue(incident.is_active)

        self.clock.advance(minutes=3)
        self.ingest(4.5)
        incident.refresh_from_db()
        self.assertEqual(incident.ended_at, self.clock.now)

    def test_http_ingestion_opens_incident(self):
        client = APIClient()
        response = client.post(
            "/api/measurements/",
            {"device_id": "DEV-A", "temperature": 9.0, "humidity": 50.0},
            format="json",
            HTTP_X_DEVICE_KEY=self.raw_key,
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Incident.objects.filter(type=Incident.Type.TEMP).count(), 1)


class LegacyEndpointRemovalTests(TestCase):
    def test_old_sensors_endpoint_is_removed(self):
        response = self.client.get("/sensors/")
        post_response = self.client.post(
            "/sensors/",
            {"temp": 9.0, "hum": 60.0},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(post_response.status_code, 404)
