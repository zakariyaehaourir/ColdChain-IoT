from abc import ABC, abstractmethod

from core.dto import DeliveryResult, NotificationRequest


class NotificationChannel(ABC):
    """Strategy interface implemented by every notification channel.

    Adding a channel means creating a subclass, registering its dotted path in
    ``settings.NOTIFICATION_CHANNELS`` and writing its tests. The dispatcher and
    the alert engine never change.
    """

    name: str

    @abstractmethod
    def send(self, request: NotificationRequest) -> DeliveryResult:
        """Deliver one notification and report success or failure.

        Implementations must return a ``DeliveryResult`` instead of raising for
        expected delivery errors (network, SMTP, missing recipient, ...).
        """
