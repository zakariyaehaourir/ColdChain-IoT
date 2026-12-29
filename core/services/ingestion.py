from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from django.db import transaction
from django.utils import timezone

from core.dto import MeasurementInput, MeasurementPayloadParser
from core.Exceptions import (
    DeviceNotFoundError,
    InvalidDeviceKeyError,
    PayloadValidationError,
)
from core.models import Device, Measurement
from core.services.device_keys import ApiKeyService
from core.services.incidents import IncidentService


class MeasurementIngestionService:
    """Single entry point for measurement ingestion (HTTP device API and MQTT).

    The service is transport-agnostic: adapters parse their payload format via
    the injected parser and call one of the ``ingest_*`` methods. Dependencies
    (key service, parser, clock) are injected through the constructor.
    """

    def __init__(
        self,
        api_key_service: ApiKeyService | None = None,
        payload_parser: MeasurementPayloadParser | None = None,
        clock: Callable[[], datetime] | None = None,
        incident_service: IncidentService | None = None,
    ) -> None:
        self._api_key_service = api_key_service or ApiKeyService()
        self._payload_parser = payload_parser or MeasurementPayloadParser()
        self._clock = clock or timezone.now
        self._incident_service = incident_service or IncidentService(clock=self._clock)

    def ingest_from_device(
        self,
        payload: bytes | str | Mapping[str, Any],
        api_key: str | None,
    ) -> Measurement:
        """Authenticate a device by API key and store its measurement."""
        measurement_input = self._payload_parser.parse(payload)
        if not measurement_input.device_id:
            raise PayloadValidationError("Field 'device_id' is required.")

        device = self._get_device(measurement_input.device_id)
        if not self._api_key_service.verify(api_key, device.api_key_hash):
            raise InvalidDeviceKeyError("Invalid or missing device API key.")
        return self._store(device, measurement_input)

    def ingest_from_mqtt(
        self,
        payload: bytes | str | Mapping[str, Any],
        default_device_id: str | None = None,
    ) -> Measurement:
        """Store a measurement pushed by the trusted MQTT adapter.

        When the payload has no ``device_id`` (current firmware), the adapter's
        configured fallback device is used.
        """
        measurement_input = self._payload_parser.parse(payload)
        device_id = measurement_input.device_id or default_device_id
        if not device_id:
            raise PayloadValidationError(
                "Field 'device_id' is required when no default device is configured."
            )

        device = self._get_device(device_id)
        return self._store(device, measurement_input)

    def _get_device(self, device_id: str) -> Device:
        try:
            return Device.objects.select_related("fridge").get(device_id=device_id)
        except Device.DoesNotExist as exc:
            raise DeviceNotFoundError(f"Unknown device '{device_id}'.") from exc

    @transaction.atomic
    def _store(self, device: Device, measurement_input: MeasurementInput) -> Measurement:
        received_at = self._clock()
        measurement = Measurement.objects.create(
            fridge=device.fridge,
            device=device,
            temperature=measurement_input.temperature,
            humidity=measurement_input.humidity,
            sensor_ok=measurement_input.sensor_ok,
            received_at=received_at,
        )
        self._incident_service.evaluate_measurement(measurement, now=received_at)

        device.last_seen = received_at
        device.status = Device.Status.ONLINE
        if measurement_input.firmware:
            device.firmware = measurement_input.firmware
        device.save(update_fields=["last_seen", "status", "firmware", "updated_at"])
        return measurement
