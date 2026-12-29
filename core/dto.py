import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Any

from core.Exceptions import PayloadValidationError

MAX_DEVICE_ID_LENGTH = 64
MAX_FIRMWARE_LENGTH = 50


@dataclass(frozen=True)
class NotificationRequest:
    """Channel-agnostic payload describing one alert to deliver."""

    notification_id: int
    incident_id: int
    incident_type: str
    incident_type_label: str
    level: int
    fridge_name: str
    fridge_location: str = ""
    temp_min: float | None = None
    temp_max: float | None = None
    temperature: float | None = None
    recipient_id: int | None = None
    recipient_name: str = ""
    recipient_email: str | None = None
    telegram_chat_id: str | None = None
    message: str = ""
    ack_url: str = ""
    occurred_at: datetime | None = None


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of a channel delivery attempt."""

    success: bool
    detail: str = ""

    @classmethod
    def ok(cls, detail: str = "") -> "DeliveryResult":
        return cls(success=True, detail=detail)

    @classmethod
    def failure(cls, detail: str) -> "DeliveryResult":
        return cls(success=False, detail=detail)


@dataclass(frozen=True)
class MeasurementInput:
    """Validated measurement values, independent from HTTP/MQTT transport."""

    device_id: str | None
    temperature: float | None
    humidity: float | None
    sensor_ok: bool = True
    firmware: str = ""


class MeasurementPayloadParser:
    """Parses and validates measurement payloads from HTTP or MQTT.

    Accepts the canonical API field names (``temperature``/``humidity``) and the
    legacy firmware names (``temp``/``hum``).
    """

    TEMPERATURE_KEYS = ("temperature", "temp")
    HUMIDITY_KEYS = ("humidity", "hum")

    def parse(self, payload: bytes | str | Mapping[str, Any]) -> MeasurementInput:
        data = self._as_mapping(payload)

        sensor_ok = data.get("sensor_ok", True)
        if not isinstance(sensor_ok, bool):
            raise PayloadValidationError("Field 'sensor_ok' must be a boolean.")

        temperature = self._parse_number(data, self.TEMPERATURE_KEYS)
        humidity = self._parse_number(data, self.HUMIDITY_KEYS)

        if sensor_ok and (temperature is None or humidity is None):
            raise PayloadValidationError(
                "Fields 'temperature'/'temp' and 'humidity'/'hum' are required "
                "when sensor_ok is true."
            )

        device_id = self._parse_optional_text(data, "device_id", MAX_DEVICE_ID_LENGTH)
        firmware = self._parse_optional_text(data, "firmware", MAX_FIRMWARE_LENGTH) or ""

        return MeasurementInput(
            device_id=device_id,
            temperature=temperature,
            humidity=humidity,
            sensor_ok=sensor_ok,
            firmware=firmware,
        )

    def _as_mapping(self, payload: bytes | str | Mapping[str, Any]) -> Mapping[str, Any]:
        if isinstance(payload, Mapping):
            return payload
        if isinstance(payload, (bytes, bytearray)):
            try:
                payload = payload.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise PayloadValidationError("Payload must be valid UTF-8.") from exc
        if isinstance(payload, str):
            try:
                decoded = json.loads(payload)
            except json.JSONDecodeError as exc:
                raise PayloadValidationError("Payload must be valid JSON.") from exc
            if not isinstance(decoded, dict):
                raise PayloadValidationError("Payload must be a JSON object.")
            return decoded
        raise PayloadValidationError("Payload must be a JSON object.")

    def _parse_number(
        self,
        data: Mapping[str, Any],
        keys: tuple[str, ...],
    ) -> float | None:
        key = next((candidate for candidate in keys if candidate in data), None)
        if key is None:
            return None
        value = data[key]
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PayloadValidationError(f"Field '{key}' must be numeric.")
        try:
            number = float(value)
        except OverflowError as exc:
            raise PayloadValidationError(f"Field '{key}' must be finite.") from exc
        if not isfinite(number):
            raise PayloadValidationError(f"Field '{key}' must be finite.")
        return number

    def _parse_optional_text(
        self,
        data: Mapping[str, Any],
        key: str,
        max_length: int,
    ) -> str | None:
        value = data.get(key)
        if value is None:
            return None
        if not isinstance(value, str):
            raise PayloadValidationError(f"Field '{key}' must be a string.")
        value = value.strip()
        if not value:
            return None
        if len(value) > max_length:
            raise PayloadValidationError(
                f"Field '{key}' must be at most {max_length} characters."
            )
        return value
