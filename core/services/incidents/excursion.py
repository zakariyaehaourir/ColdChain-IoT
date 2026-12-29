from datetime import datetime, timedelta

from django.utils import timezone

from core.models import Incident

EXCURSION_INCIDENT_TYPES = frozenset({Incident.Type.TEMP, Incident.Type.HUMIDITY})


class ExcursionCalculator:
    """Computes excursion duration for TEMP/HUMIDITY incidents only.

    OFFLINE and SENSOR incidents are not counted in the excursion counter.
    """

    def duration(self, incident: Incident, now: datetime | None = None) -> timedelta:
        if incident.type not in EXCURSION_INCIDENT_TYPES:
            return timedelta(0)
        end = incident.ended_at or (now or timezone.now())
        return max(end - incident.started_at, timedelta(0))

    def is_counted(self, incident: Incident) -> bool:
        return incident.type in EXCURSION_INCIDENT_TYPES
