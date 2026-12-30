"""Read model for the multi-fridge dashboard (CC-12).

Prepares, for each fridge accessible to the actor, the latest measurement,
the active incident and the business status (normal / out of range /
offline / sensor fault). Keeps presentation templates free of business
logic and avoids N+1 queries on the fridge list.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db.models import OuterRef, Subquery
from django.utils import timezone

from core.models import Device, Fridge, Incident, Measurement
from core.permissions import accessible_fridges

TONE_OK = "emerald"
TONE_ALERT = "red"
TONE_WARN = "amber"
TONE_NEUTRAL = "slate"


def format_age(delta: timedelta) -> str:
    """Short French duration, e.g. ``2 h 5 min`` or ``3 jours``."""
    seconds = max(0, int(delta.total_seconds()))
    if seconds <= 1:
        return "quelques secondes"
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        minutes = seconds // 60
        remaining = seconds % 60
        return f"{minutes} min" + (f" {remaining} s" if remaining else "")
    if seconds < 86400:
        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        return f"{hours} h" + (f" {minutes} min" if minutes else "")
    days = seconds // 86400
    return f"{days} jour{'s' if days > 1 else ''}"


def format_remaining(delta: timedelta) -> str:
    """Remaining time before the critical excursion threshold."""
    seconds = max(0, int(delta.total_seconds()))
    if seconds < 60:
        return f"{seconds} s"
    minutes_total = seconds // 60
    hours, minutes = divmod(minutes_total, 60)
    if hours and minutes:
        return f"{hours} h {minutes} min"
    if hours:
        return f"{hours} h"
    return f"{minutes} min"


@dataclass(frozen=True)
class FridgeCard:
    """Everything a dashboard card needs for one fridge."""

    fridge: Fridge
    last_measurement: Measurement | None
    active_incident: Incident | None
    sync_at: datetime | None
    sync_age: str
    temperature: float | None
    humidity: float | None
    temperature_tone: str
    temperature_label: str
    humidity_label: str
    status: str
    status_label: str
    status_tone: str
    excursion_remaining: str | None
    excursion_expired: bool


class DashboardService:
    """Build dashboard cards for the fridges visible to ``actor``."""

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or timezone.now

    def cards_for(self, actor) -> list[FridgeCard]:
        now = self._clock()
        latest_id = (
            Measurement.objects.filter(fridge=OuterRef("pk"))
            .order_by("-received_at", "-pk")
            .values("id")[:1]
        )
        fridges = list(
            accessible_fridges(actor).annotate(last_measurement_id=Subquery(latest_id))
        )
        if not fridges:
            return []

        fridge_ids = [fridge.pk for fridge in fridges]
        measurement_ids = [
            fridge.last_measurement_id
            for fridge in fridges
            if fridge.last_measurement_id is not None
        ]
        measurements = {
            measurement.pk: measurement
            for measurement in Measurement.objects.filter(
                pk__in=measurement_ids
            ).select_related("device")
        }
        incidents: dict[int, Incident] = {}
        for incident in (
            Incident.objects.filter(
                fridge_id__in=fridge_ids,
                ended_at__isnull=True,
            )
            .select_related("acked_by")
            .order_by("-started_at")
        ):
            # Newest active incident per fridge (first in descending order).
            incidents.setdefault(incident.fridge_id, incident)

        cards = [
            self._build_card(
                fridge,
                measurements.get(fridge.last_measurement_id),
                incidents.get(fridge.pk),
                now,
            )
            for fridge in fridges
        ]
        # Prioritize alerts and then the most recently updated fridges.
        cards.sort(
            key=lambda card: (
                card.status_tone != TONE_ALERT and card.active_incident is None,
                card.sync_at is None,
                -(card.sync_at.timestamp() if card.sync_at else 0),
                card.fridge.name,
            )
        )
        return cards

    def _build_card(
        self,
        fridge: Fridge,
        last_measurement: Measurement | None,
        active_incident: Incident | None,
        now: datetime,
    ) -> FridgeCard:
        sync_at = last_measurement.received_at if last_measurement else None
        temperature = (
            last_measurement.temperature
            if last_measurement is not None and last_measurement.sensor_ok
            else None
        )
        humidity = (
            last_measurement.humidity
            if last_measurement is not None and last_measurement.sensor_ok
            else None
        )

        if last_measurement is None:
            temperature_tone = TONE_NEUTRAL
            temperature_label = "Aucune mesure"
            humidity_label = "Non disponible"
            status, status_label, status_tone = (
                "no_data",
                "Aucune mesure",
                TONE_NEUTRAL,
            )
        else:
            if not last_measurement.sensor_ok:
                temperature_tone = TONE_ALERT
                temperature_label = "Capteur défaillant"
                humidity_label = "Capteur défaillant"
                status, status_label, status_tone = (
                    "sensor",
                    "Capteur défaillant",
                    TONE_ALERT,
                )
            else:
                if temperature is None:
                    temperature_tone = TONE_NEUTRAL
                    temperature_label = "Non disponible"
                elif fridge.temp_min <= temperature <= fridge.temp_max:
                    temperature_tone = TONE_OK
                    temperature_label = (
                        f"Dans la plage {fridge.temp_min:g}–{fridge.temp_max:g} °C"
                    )
                else:
                    temperature_tone = TONE_ALERT
                    temperature_label = (
                        f"Hors plage ({fridge.temp_min:g}–{fridge.temp_max:g} °C)"
                    )

                if humidity is None:
                    humidity_label = "Non disponible"
                elif fridge.hum_min is not None and fridge.hum_max is not None:
                    humidity_label = (
                        f"Plage {fridge.hum_min:g}–{fridge.hum_max:g} % "
                        "(information)"
                    )
                else:
                    humidity_label = "Mesurée"

                offline = (
                    last_measurement.device.status == Device.Status.OFFLINE
                    or sync_at + timedelta(minutes=fridge.offline_after_min) <= now
                )
                if offline:
                    status, status_label, status_tone = (
                        "offline",
                        "Hors ligne",
                        TONE_WARN,
                    )
                elif temperature_tone == TONE_ALERT:
                    status, status_label, status_tone = (
                        "alert",
                        "Hors plage",
                        TONE_ALERT,
                    )
                else:
                    status, status_label, status_tone = (
                        "normal",
                        "Normal",
                        TONE_OK,
                    )

        excursion_remaining = None
        excursion_expired = False
        if active_incident is not None and active_incident.type == Incident.Type.TEMP:
            deadline = active_incident.started_at + timedelta(
                hours=fridge.max_excursion_h
            )
            if active_incident.alerted_10h_at or deadline <= now:
                excursion_expired = True
            else:
                excursion_remaining = format_remaining(deadline - now)

        return FridgeCard(
            fridge=fridge,
            last_measurement=last_measurement,
            active_incident=active_incident,
            sync_at=sync_at,
            sync_age=format_age(now - sync_at) if sync_at else "",
            temperature=temperature,
            humidity=humidity,
            temperature_tone=temperature_tone,
            temperature_label=temperature_label,
            humidity_label=humidity_label,
            status=status,
            status_label=status_label,
            status_tone=status_tone,
            excursion_remaining=excursion_remaining,
            excursion_expired=excursion_expired,
        )
