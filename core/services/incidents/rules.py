from abc import ABC, abstractmethod
from datetime import datetime, timedelta

from core.models import Fridge, Incident, Measurement


class IncidentRule(ABC):
    """Strategy interface for detecting and resolving one incident type."""

    incident_type: str

    @abstractmethod
    def triggers_on_measurement(self, fridge: Fridge, measurement: Measurement) -> bool:
        """Whether the measurement shows the abnormal condition for this rule."""

    @abstractmethod
    def is_resolved_by(self, fridge: Fridge, measurement: Measurement) -> bool:
        """Whether the measurement ends an incident of this rule's type."""

    def triggers_at(
        self,
        fridge: Fridge,
        last_measurement_at: datetime | None,
        now: datetime,
    ) -> bool:
        """Time-based trigger (used by the worker). Default: never triggers."""
        return False

    @property
    def is_time_based(self) -> bool:
        return False


class SensorRule(IncidentRule):
    incident_type = Incident.Type.SENSOR

    def triggers_on_measurement(self, fridge: Fridge, measurement: Measurement) -> bool:
        return not measurement.sensor_ok

    def is_resolved_by(self, fridge: Fridge, measurement: Measurement) -> bool:
        return measurement.sensor_ok


class TemperatureRule(IncidentRule):
    incident_type = Incident.Type.TEMP

    def triggers_on_measurement(self, fridge: Fridge, measurement: Measurement) -> bool:
        if not measurement.sensor_ok or measurement.temperature is None:
            return False
        return (
            measurement.temperature < fridge.temp_min
            or measurement.temperature > fridge.temp_max
        )

    def is_resolved_by(self, fridge: Fridge, measurement: Measurement) -> bool:
        if not measurement.sensor_ok or measurement.temperature is None:
            return False
        return fridge.temp_min <= measurement.temperature <= fridge.temp_max


class HumidityRule(IncidentRule):
    incident_type = Incident.Type.HUMIDITY

    def triggers_on_measurement(self, fridge: Fridge, measurement: Measurement) -> bool:
        if not measurement.sensor_ok or measurement.humidity is None:
            return False
        if not self._is_configured(fridge):
            return False
        if fridge.hum_min is not None and measurement.humidity < fridge.hum_min:
            return True
        return fridge.hum_max is not None and measurement.humidity > fridge.hum_max

    def is_resolved_by(self, fridge: Fridge, measurement: Measurement) -> bool:
        if not measurement.sensor_ok or measurement.humidity is None:
            return False
        if not self._is_configured(fridge):
            return True
        if fridge.hum_min is not None and measurement.humidity < fridge.hum_min:
            return False
        return not (fridge.hum_max is not None and measurement.humidity > fridge.hum_max)

    @staticmethod
    def _is_configured(fridge: Fridge) -> bool:
        return fridge.hum_min is not None or fridge.hum_max is not None


class OfflineRule(IncidentRule):
    incident_type = Incident.Type.OFFLINE

    def triggers_on_measurement(self, fridge: Fridge, measurement: Measurement) -> bool:
        return False

    def is_resolved_by(self, fridge: Fridge, measurement: Measurement) -> bool:
        # Any new measurement proves the node is back online.
        return True

    def triggers_at(
        self,
        fridge: Fridge,
        last_measurement_at: datetime | None,
        now: datetime,
    ) -> bool:
        if last_measurement_at is None:
            return False
        return last_measurement_at + timedelta(minutes=fridge.offline_after_min) <= now

    @property
    def is_time_based(self) -> bool:
        return True


def default_rules() -> tuple[IncidentRule, ...]:
    """Ordered rule set: priority when several conditions occur at once."""
    return (SensorRule(), TemperatureRule(), HumidityRule(), OfflineRule())
