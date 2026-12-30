from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from core.Exceptions import (
    DeviceNotFoundError,
    InvalidDeviceKeyError,
    PayloadValidationError,
)
from core.services.ingestion import MeasurementIngestionService
from django.utils import timezone


class MeasurementIngestView(APIView):
    """Device-facing ingestion endpoint: ``POST /api/measurements/``.

    The device authenticates with the ``X-Device-Key`` header; the server sets
    ``received_at``. Business logic lives in ``MeasurementIngestionService``.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get_ingestion_service(self) -> MeasurementIngestionService:
        return MeasurementIngestionService()

    def post(self, request):
        service = self.get_ingestion_service()
        device_key = request.headers.get("X-Device-Key")

        try:
            measurement = service.ingest_from_device(request.data, device_key)
        except PayloadValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except InvalidDeviceKeyError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_401_UNAUTHORIZED)
        except DeviceNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        return Response(
            {
                "id": measurement.pk,
                "fridge_id": measurement.fridge_id,
                "device_id": measurement.device.device_id,
                "temperature": measurement.temperature,
                "humidity": measurement.humidity,
                "sensor_ok": measurement.sensor_ok,
                "received_at": measurement.received_at,
            },
            status=status.HTTP_201_CREATED,
        )


class FridgeSeriesView(APIView):
    """Endpoint séries chronologiques pour un frigo.

    GET /fridges/<int:pk>/series/?from=&to=
    - `from` / `to` : dates ISO (optionnel, défaut 30j en arrière / maintenant)
    Retourne [{timestamp, temperature, humidity}] trié par ordre croissant.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, pk):
        from datetime import datetime, timedelta
        from django.utils.dateparse import parse_datetime

        try:
            incident = Incident.objects.get(pk=pk)
        except Incident.DoesNotExist:
            raise DeviceNotFoundError("Incident introuvable")

        # Filtres de date
        now = timezone.now()
        from_str = request.GET.get("from", None)
        to_str = request.GET.get("to", None)

        from_dt = parse_datetime(from_str) if from_str else now - timedelta(days=30)
        to_dt = parse_datetime(to_str) if to_str else now

        # Récupérer les mesures du frigo (via incidents ou mesures directes)
        from core.models import Measurement

        measurements = (
            Measurement.objects.filter(fridge_id=pk, received_at__gte=from_dt, received_at__lte=to_dt)
            .order_by("received_at")
            .values("received_at", "temperature", "humidity")
        )

        data = [
            {
                "timestamp": m["received_at"].isoformat(),
                "temperature": m["temperature"],
                "humidity": m["humidity"],
            }
            for m in measurements
        ]

        return Response(data)
