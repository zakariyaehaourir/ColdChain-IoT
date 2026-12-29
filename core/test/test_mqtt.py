from types import SimpleNamespace
from unittest.mock import Mock, patch

import paho.mqtt.client as mqtt
from django.core.management import call_command
from django.test import TestCase, override_settings

from core.commands.run_mqtt import on_message
from core.models import Device, Fridge, Measurement


class MQTTWorkerTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")
        self.device = Device.objects.create(device_id="DEV-A", fridge=self.fridge)

    @override_settings(MQTT_DEFAULT_DEVICE_ID="DEV-A")
    def test_on_message_ingests_payload_with_default_device(self):
        message = SimpleNamespace(
            topic="test/sensors",
            payload=b'{"temp": 7.5, "hum": 61}',
        )

        with self.assertLogs("core.commands.run_mqtt", level="INFO") as logs:
            on_message(None, None, message)

        measurement = Measurement.objects.get()
        self.assertEqual(measurement.device, self.device)
        self.assertEqual(measurement.fridge, self.fridge)
        self.assertEqual(measurement.temperature, 7.5)
        self.assertEqual(measurement.humidity, 61.0)
        self.assertIn("temperature=7.5 C, humidity=61.0%", logs.output[0])

    @override_settings(MQTT_DEFAULT_DEVICE_ID="DEV-A")
    def test_on_message_uses_payload_device_id_when_present(self):
        other_fridge = Fridge.objects.create(name="Frigo B")
        other_device = Device.objects.create(device_id="DEV-B", fridge=other_fridge)
        message = SimpleNamespace(
            topic="test/sensors",
            payload=b'{"temp": 4.0, "hum": 50, "device_id": "DEV-B"}',
        )

        with self.assertLogs("core.commands.run_mqtt", level="INFO"):
            on_message(None, None, message)

        measurement = Measurement.objects.get()
        self.assertEqual(measurement.device, other_device)
        self.assertEqual(measurement.fridge, other_fridge)

    def test_on_message_logs_unknown_device_without_storing(self):
        message = SimpleNamespace(
            topic="test/sensors",
            payload=b'{"temp": 4.0, "hum": 50, "device_id": "UNKNOWN"}',
        )

        with self.assertLogs("core.commands.run_mqtt", level="ERROR") as logs:
            on_message(None, None, message)

        self.assertIn("Could not ingest MQTT message", logs.output[0])
        self.assertEqual(Measurement.objects.count(), 0)

    def test_on_message_logs_invalid_json_without_storing(self):
        message = SimpleNamespace(topic="test/sensors", payload=b"not-json")

        with self.assertLogs("core.commands.run_mqtt", level="ERROR") as logs:
            on_message(None, None, message)

        self.assertIn("Could not ingest MQTT message", logs.output[0])
        self.assertEqual(Measurement.objects.count(), 0)

    @override_settings(
        MQTT_BROKER_HOST="test-broker",
        MQTT_BROKER_PORT=1883,
        MQTT_TOPIC="test/sensors",
        MQTT_DEFAULT_DEVICE_ID="DEV-A",
    )
    @patch("core.commands.run_mqtt.mqtt.Client")
    def test_command_connects_subscribes_and_ingests_messages(self, client_factory):
        client = Mock()
        client.subscribe.return_value = (mqtt.MQTT_ERR_SUCCESS, 1)
        client_factory.return_value = client

        call_command("run_mqtt")

        client.connect.assert_called_once_with("test-broker", 1883, keepalive=60)
        client.loop_forever.assert_called_once_with()
        client.on_connect(client, None, None, Mock(is_failure=False), None)
        client.subscribe.assert_called_once_with("test/sensors")

        message = SimpleNamespace(
            topic="test/sensors",
            payload=b'{"temp": 7.5, "hum": 61}',
        )
        with self.assertLogs("core.commands.run_mqtt", level="INFO") as logs:
            client.on_message(client, None, message)

        self.assertIn("temperature=7.5 C, humidity=61.0%", logs.output[0])
        self.assertEqual(Measurement.objects.count(), 1)
