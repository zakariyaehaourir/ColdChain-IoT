from django.utils import timezone

from core.channels.base import NotificationChannel
from core.dto import DeliveryResult, NotificationRequest
from core.models import Incident, IncidentEvent


class InAppChannel(NotificationChannel):
    """In-app channel: appends the alert to the incident timeline."""

    name = "in_app"

    def send(self, request: NotificationRequest) -> DeliveryResult:
        if not Incident.objects.filter(pk=request.incident_id).exists():
            return DeliveryResult.failure("Incident introuvable pour la notification in-app.")

        IncidentEvent.objects.create(
            incident_id=request.incident_id,
            kind=IncidentEvent.Kind.NOTIFICATION_SENT,
            body=request.message or request.incident_type_label,
            metadata={
                "notification_id": request.notification_id,
                "recipient_id": request.recipient_id,
                "recipient_name": request.recipient_name,
                "level": request.level,
                "channel": self.name,
            },
            created_at=request.occurred_at or timezone.now(),
        )
        return DeliveryResult.ok("Notification in-app ajoutée à la timeline.")
