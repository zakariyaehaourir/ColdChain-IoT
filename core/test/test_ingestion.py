from datetime import UTC, datetime

from django.test import TestCase
from rest_framework.test import APIClient

from core.dto import MeasurementInput, MeasurementPayloadParser
from core.Exceptions import (
    DeviceNotFoundError,
    InvalidDeviceKeyError,
    PayloadValidationError,
)
from core.models import Device, Fridge, Measurement
from core.services.device_keys import ApiKeyService
from core.services.ingestion import MeasurementIngestionService


class ApiKeyServiceTests(TestCase):
    def test_verify_accepts_matching_key_and_rejects_others(self):
        service = ApiKeyService()
        raw_key, key_hash = service.issue()

        self.assertTrue(service.verify(raw_key, key_hash))
        self.assertFalse(service.verify("wrong-key", key_hash))
        self.assertFalse(service.verify(None, key_hash))
        self.assertFalse(service.verify(raw_key, ""))
        self.assertNotEqual(raw_key, key_hash)


class MeasurementPayloadParserTests(TestCase):
    def test_parses_canonical_and_legacy_field_names(self):
        parser = MeasurementPayloadParser()

        canonical = parser.parse(
            b'{"device_id": "D1", "temperature": 4.5, "humidity": 60, "firmware": "1.2"}'
        )
        legacy = parser.parse(b'{"temp": 7.5, "hum": 61}')

        self.assertEqual(
            canonical,
            MeasurementInput(
                device_id="D1",
                temperature=4.5,
                humidity=60.0,
                sensor_ok=True,
                firmware="1.2",
            ),
        )
        self.assertEqual(legacy.temperature, 7.5)
        self.assertEqual(legacy.humidity, 61.0)
        self.assertIsNone(legacy.device_id)
        self.assertTrue(legacy.sensor_ok)

    def test_sensor_not_ok_accepts_missing_measurements(self):
        parsed = MeasurementPayloadParser().parse(b'{"sensor_ok": false}')

        self.assertFalse(parsed.sensor_ok)
        self.assertIsNone(parsed.temperature)
        self.assertIsNone(parsed.humidity)

    def test_rejects_invalid_payloads(self):
        parser = MeasurementPayloadParser()
        invalid_payloads = [
            b"not-json",
            b"[]",
            b"\xff\xfe",
            b'{"temp": 7}',
            b'{"temp": "7", "hum": 61}',
            b'{"temp": true, "hum": 61}',
            b'{"temp": NaN, "hum": 61}',
            b'{"temp": 5, "hum": 61, "sensor_ok": "yes"}',
            b'{"temp": 5, "hum": 61, "device_id": 12}',
            b'{"temp": 5, "hum": 61, "firmware": "' + b"x" * 51 + b'"}',
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(PayloadValidationError):
                    parser.parse(payload)


class MeasurementIngestionServiceTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")
        self.other_fridge = Fridge.objects.create(name="Frigo B")
        self.api_key_service = ApiKeyService()
        self.raw_key, self.key_hash = self.api_key_service.issue()
        self.device = Device.objects.create(
            device_id="DEV-A",
            fridge=self.fridge,
            api_key_hash=self.key_hash,
        )
        self.clock_moment = datetime(2026, 12, 29, 10, 30, tzinfo=UTC)
        self.service = MeasurementIngestionService(
            api_key_service=self.api_key_service,
            clock=lambda: self.clock_moment,
        )

    def test_ingest_from_device_stores_measurement_and_updates_device(self):
        measurement = self.service.ingest_from_device(
            {
                "device_id": "DEV-A",
                "temperature": 4.5,
                "humidity": 60.0,
                "firmware": "v2.1",
            },
            self.raw_key,
        )

        self.assertEqual(measurement.fridge, self.fridge)
        self.assertEqual(measurement.device, self.device)
        self.assertEqual(measurement.temperature, 4.5)
        self.assertEqual(measurement.humidity, 60.0)
        self.assertEqual(measurement.received_at, self.clock_moment)
        self.device.refresh_from_db()
        self.assertEqual(self.device.last_seen, self.clock_moment)
        self.assertEqual(self.device.status, Device.Status.ONLINE)
        self.assertEqual(self.device.firmware, "v2.1")

    def test_ingest_from_device_accepts_sensor_not_ok(self):
        measurement = self.service.ingest_from_device(
            {"device_id": "DEV-A", "sensor_ok": False},
            self.raw_key,
        )

        self.assertFalse(measurement.sensor_ok)
        self.assertIsNone(measurement.temperature)
        self.assertIsNone(measurement.humidity)

    def test_ingest_from_device_rejects_invalid_or_missing_key(self):
        payload = {"device_id": "DEV-A", "temperature": 4.5, "humidity": 60.0}

        for key in ("wrong-key", None, ""):
            with self.subTest(key=key):
                with self.assertRaises(InvalidDeviceKeyError):
                    self.service.ingest_from_device(payload, key)
        self.assertEqual(Measurement.objects.count(), 0)

    def test_ingest_from_device_rejects_unknown_device(self):
        with self.assertRaises(DeviceNotFoundError):
            self.service.ingest_from_device(
                {"device_id": "UNKNOWN", "temperature": 4.5, "humidity": 60.0},
                self.raw_key,
            )

    def test_ingest_from_device_requires_device_id(self):
        with self.assertRaises(PayloadValidationError):
            self.service.ingest_from_device(
                {"temperature": 4.5, "humidity": 60.0},
                self.raw_key,
            )

    def test_ingest_from_mqtt_uses_payload_device_id_when_present(self):
        other_device = Device.objects.create(
            device_id="DEV-B",
            fridge=self.other_fridge,
        )

        measurement = self.service.ingest_from_mqtt(
            b'{"temp": 3.5, "hum": 55, "device_id": "DEV-B"}',
            default_device_id="DEV-A",
        )

        self.assertEqual(measurement.device, other_device)
        self.assertEqual(measurement.fridge, self.other_fridge)

    def test_ingest_from_mqtt_falls_back_to_default_device(self):
        measurement = self.service.ingest_from_mqtt(
            b'{"temp": 3.5, "hum": 55}',
            default_device_id="DEV-A",
        )

        self.assertEqual(measurement.device, self.device)
        self.assertEqual(measurement.fridge, self.fridge)

    def test_ingest_from_mqtt_rejects_unknown_default_device(self):
        with self.assertRaises(DeviceNotFoundError):
            self.service.ingest_from_mqtt(b'{"temp": 3.5, "hum": 55}', "NOPE")


class MeasurementIngestEndpointTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")
        api_key_service = ApiKeyService()
        self.raw_key, key_hash = api_key_service.issue()
        self.device = Device.objects.create(
            device_id="DEV-A",
            fridge=self.fridge,
            api_key_hash=key_hash,
        )
        self.client = APIClient()

    def post(self, payload, key=None):
        headers = {"HTTP_X_DEVICE_KEY": key} if key is not None else {}
        return self.client.post(
            "/api/measurements/",
            payload,
            format="json",
            **headers,
        )

    def test_valid_request_creates_measurement(self):
        response = self.post(
            {
                "device_id": "DEV-A",
                "temperature": 6.5,
                "humidity": 50.0,
                "firmware": "1.0.0",
            },
            key=self.raw_key,
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["device_id"], "DEV-A")
        self.assertEqual(response.data["fridge_id"], self.fridge.pk)
        self.assertEqual(Measurement.objects.count(), 1)
        measurement = Measurement.objects.get()
        self.assertEqual(measurement.temperature, 6.5)
        self.assertIsNotNone(measurement.received_at)
        self.device.refresh_from_db()
        self.assertEqual(self.device.firmware, "1.0.0")
        self.assertIsNotNone(self.device.last_seen)

    def test_invalid_key_is_rejected_with_401(self):
        response = self.post(
            {"device_id": "DEV-A", "temperature": 6.5, "humidity": 50.0},
            key="bad-key",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(Measurement.objects.count(), 0)

    def test_missing_key_is_rejected_with_401(self):
        response = self.post(
            {"device_id": "DEV-A", "temperature": 6.5, "humidity": 50.0}
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(Measurement.objects.count(), 0)

    def test_unknown_device_returns_404(self):
        response = self.post(
            {"device_id": "UNKNOWN", "temperature": 6.5, "humidity": 50.0},
            key=self.raw_key,
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(Measurement.objects.count(), 0)

    def test_invalid_payload_returns_400(self):
        response = self.post({"device_id": "DEV-A", "temperature": "hot"}, key=self.raw_key)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Measurement.objects.count(), 0)

    def test_sensor_not_ok_payload_is_accepted(self):
        response = self.post(
            {"device_id": "DEV-A", "sensor_ok": False},
            key=self.raw_key,
        )

        self.assertEqual(response.status_code, 201)
        measurement = Measurement.objects.get()
        self.assertFalse(measurement.sensor_ok)

    def test_client_cannot_override_server_received_at(self):
        response = self.post(
            {
                "device_id": "DEV-A",
                "temperature": 5.0,
                "humidity": 50.0,
                "received_at": "2000-01-01T00:00:00Z",
            },
            key=self.raw_key,
        )

        self.assertEqual(response.status_code, 201)
        self.assertGreater(Measurement.objects.get().received_at.year, 2000)
