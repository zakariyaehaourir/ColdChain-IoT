"""End-to-end cold-chain scenario simulation (CC-20).

Drives the real ingestion service and alert engine through a scripted
timeline with a simulated clock (no real waiting):

    normal -> out of range (TEMP incident, N1)
           -> +20 min (N1+N2) -> +40 min (N1+N2+N3)
           -> back in range (incident ends, notifications stop)

The optional ``pause`` callable is invoked between steps so the
management command can slow the show down (``--interval``); tests pass
no pause and run instantly.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from django.utils import timezone

from core.models import Device, Incident
from core.services.alert_engine import AlertEngine
from core.services.ingestion import MeasurementIngestionService


@dataclass(frozen=True)
class SimulationSummary:
    device_id: str
    fridge_name: str
    incident_id: int | None
    measurements_created: int
    ticks_run: int
    notifications_enqueued: int


class ColdChainScenarioSimulator:
    def __init__(
        self,
        device_id: str | None = None,
        pause: Callable[[], None] | None = None,
        start=None,
    ):
        self._device_id = device_id
        self._pause = pause or (lambda: None)
        self._now = start or timezone.now()
        self._ingestion = MeasurementIngestionService(clock=lambda: self._now)
        self._engine = AlertEngine(clock=lambda: self._now)
        self._ticks_run = 0
        self._measurements_created = 0
        self._notifications_enqueued = 0

    # -- steps ------------------------------------------------------------

    def _ingest(self, temperature: float) -> None:
        device = self._device()
        self._ingestion.ingest_from_mqtt(
            {
                "device_id": device.device_id,
                "temperature": temperature,
                "humidity": 55.0,
                "sensor_ok": True,
            }
        )
        self._measurements_created += 1

    def _tick(self) -> None:
        result = self._engine.tick(now=self._now)
        self._ticks_run += 1
        self._notifications_enqueued += result.notifications_enqueued

    def _step(self, minutes: float, temperature: float) -> None:
        self._now = self._now + timedelta(minutes=minutes)
        self._ingest(temperature)
        self._pause()

    def _device(self) -> Device:
        queryset = Device.objects.select_related("fridge").order_by("device_id")
        if self._device_id:
            queryset = queryset.filter(device_id=self._device_id)
        device = queryset.first()
        if device is None:
            raise ValueError(
                "Aucun nœud trouvé : lancez d'abord `seed_demo` "
                "ou passez --device-id."
            )
        return device

    # -- scenario ----------------------------------------------------------

    def run(self) -> SimulationSummary:
        device = self._device()
        fridge = device.fridge

        if Incident.objects.filter(fridge=fridge, ended_at__isnull=True).exists():
            raise ValueError(
                f"Un incident actif existe déjà pour {fridge.name} : "
                "termine-le ou choisis un autre nœud avant de simuler."
            )

        in_range = (fridge.temp_min + fridge.temp_max) / 2
        out_of_range = fridge.temp_max + 4.0

        # 1. Normal operation.
        self._ingest(in_range)
        self._pause()

        # 2. Out of range: TEMP incident opens (N1 on first tick).
        self._step(1, out_of_range)
        self._tick()
        self._pause()

        # 3. +20 min after opening: N1+N2, then +40 min: N1+N2+N3.
        self._now = self._now + timedelta(minutes=20)
        self._tick()
        self._pause()
        self._now = self._now + timedelta(minutes=20)
        self._tick()
        self._pause()

        # 4. Back in range: incident ends; a further tick stays silent.
        self._step(1, in_range)
        self._now = self._now + timedelta(minutes=20)
        self._tick()

        incident = (
            Incident.objects.filter(fridge=fridge, type=Incident.Type.TEMP)
            .order_by("-started_at")
            .first()
        )
        return SimulationSummary(
            device_id=device.device_id,
            fridge_name=fridge.name,
            incident_id=incident.pk if incident else None,
            measurements_created=self._measurements_created,
            ticks_run=self._ticks_run,
            notifications_enqueued=self._notifications_enqueued,
        )
