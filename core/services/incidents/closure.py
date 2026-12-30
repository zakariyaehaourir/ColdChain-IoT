"""Administrative incident closure (audit/history trace, ends nothing).

Closure records who closed an incident and their comment. Like the
acknowledgement, it does not stop escalation: only a return-to-normal
measurement ends the incident (``ended_at``).
"""

from collections.abc import Callable
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from core.Exceptions import IncidentCloseNotAllowedError
from core.models import EventLog, Incident, IncidentEvent
from core.permissions import can_close_incident


class IncidentClosureService:
    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or timezone.now

    def is_allowed(self, incident: Incident, user) -> bool:
        return can_close_incident(user, incident)

    def close(
        self,
        incident: Incident,
        user,
        comment: str,
        now: datetime | None = None,
    ) -> Incident:
        if not self.is_allowed(incident, user):
            raise IncidentCloseNotAllowedError(
                "Seuls un membre N2/N3 de la chaîne d'escalade ou un "
                "administrateur peut clôturer cet incident."
            )
        comment = (comment or "").strip()
        if not comment:
            raise ValueError("Un commentaire de clôture est requis.")
        if incident.closed_at is not None:
            return incident

        at = now or self._clock()
        with transaction.atomic():
            incident.closed_by = user
            incident.closed_at = at
            incident.close_comment = comment
            incident.save(
                update_fields=["closed_by", "closed_at", "close_comment", "updated_at"]
            )

            display_name = user.get_full_name() or user.username
            IncidentEvent.objects.create(
                incident=incident,
                kind=IncidentEvent.Kind.CLOSED,
                author=user,
                body=f"{display_name} a clôturé l'incident : {comment}",
                metadata={
                    "user_id": user.pk,
                    "username": user.username,
                    "comment": comment,
                },
                created_at=at,
            )
            EventLog.objects.create(
                created_at=at,
                actor=user,
                type="incident_closed",
                object_type="incident",
                object_id=str(incident.pk),
                details={
                    "fridge": incident.fridge.name,
                    "user": user.username,
                    "comment": comment,
                },
            )
        return incident
