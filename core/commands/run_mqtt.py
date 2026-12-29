import logging

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.Exceptions import IngestionError
from core.services.ingestion import MeasurementIngestionService

logger = logging.getLogger(__name__)


def on_message(client, userdata, message):
    service = MeasurementIngestionService()
    try:
        measurement = service.ingest_from_mqtt(
            message.payload,
            default_device_id=settings.MQTT_DEFAULT_DEVICE_ID,
        )
    except IngestionError as exc:
        logger.error(
            "Could not ingest MQTT message from topic %s: %s",
            message.topic,
            exc,
        )
        return

    logger.info(
        "Stored MQTT measurement #%s from topic %s for %s: temperature=%s C, humidity=%s%%",
        measurement.pk,
        message.topic,
        measurement.device.device_id,
        measurement.temperature,
        measurement.humidity,
    )


class Command(BaseCommand):
    help = "Connect to the configured MQTT broker and ingest sensor readings."

    def handle(self, *args, **options):
        broker_host = settings.MQTT_BROKER_HOST
        broker_port = settings.MQTT_BROKER_PORT
        topic = settings.MQTT_TOPIC

        if not broker_host:
            raise CommandError("MQTT_BROKER_HOST must be configured.")
        if not topic:
            raise CommandError("MQTT_TOPIC must be configured.")

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

        def on_connect(client, userdata, connect_flags, reason_code, properties):
            if reason_code.is_failure:
                logger.error("MQTT connection to %s failed: %s", broker_host, reason_code)
                return

            logger.info("Connected to MQTT broker at %s:%s.", broker_host, broker_port)
            result, _ = client.subscribe(topic)
            if result != mqtt.MQTT_ERR_SUCCESS:
                logger.error("Failed to subscribe to MQTT topic %s.", topic)
                return
            logger.info("Subscribed to MQTT topic %s.", topic)

        client.on_connect = on_connect
        client.on_message = on_message

        logger.info("Connecting to MQTT broker at %s:%s.", broker_host, broker_port)
        try:
            client.connect(broker_host, broker_port, keepalive=60)
            client.loop_forever()
        except (OSError, Exception) as exc:
            raise CommandError(
                f"MQTT worker failed while connecting to {broker_host}:{broker_port}: {exc}"
            ) from exc
