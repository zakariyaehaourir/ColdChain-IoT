class IngestionError(Exception):
    """Base error for measurement ingestion."""


class DeviceNotFoundError(IngestionError):
    """Raised when the payload references an unknown device."""


class InvalidDeviceKeyError(IngestionError):
    """Raised when a device key is missing or does not match the stored hash."""


class PayloadValidationError(IngestionError, ValueError):
    """Raised when a measurement payload is malformed or incomplete."""
