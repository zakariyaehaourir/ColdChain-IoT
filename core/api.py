import logging

from django.conf import settings
from rest_framework import generics, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from config.serializers import DHT11serialize
from core.Exceptions import (
    DeviceNotFoundError,
    InvalidDeviceKeyError,
    PayloadValidationError,
)
from core.services.ingestion import MeasurementIngestionService

from .models import FridgeSensor
from .signals import high_temperature_detected

logger = logging.getLogger(__name__)

class SensorListCreateView(generics.ListCreateAPIView):
    """
    Endpoint RESTful :
    - GET
    - POST 
    """
    queryset = FridgeSensor.objects.all()
    serializer_class = DHT11serialize

    def perform_create(self, serializer):
        instance = serializer.save()
        temperature = float(instance.temp)
        
        if temperature > settings.CRITICAL_TEMPERATURE_THRESHOLD:
            high_temperature_detected.send(sender=self.__class__, temperature=temperature)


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