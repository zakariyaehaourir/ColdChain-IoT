class AckNotAllowedError(Exception):
    """Raised when a user is not allowed to acknowledge an incident."""


class InvalidAckTokenError(Exception):
    """Raised when a signed acknowledgement link is invalid or expired."""
