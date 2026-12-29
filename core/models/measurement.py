from django.db import models
from django.utils import timezone


class Measurement(models.Model):
    """Timestamped temperature/humidity reading sent by a device."""

    fridge = models.ForeignKey(
        "core.Fridge",
        on_delete=models.PROTECT,
        related_name="measurements",
        verbose_name="frigo",
    )
    device = models.ForeignKey(
        "core.Device",
        on_delete=models.PROTECT,
        related_name="measurements",
        verbose_name="nœud IoT",
    )
    temperature = models.FloatField("température (°C)", null=True, blank=True)
    humidity = models.FloatField("humidité (%)", null=True, blank=True)
    sensor_ok = models.BooleanField("capteur valide", default=True)
    received_at = models.DateTimeField("reçue le", default=timezone.now)

    class Meta:
        verbose_name = "mesure"
        verbose_name_plural = "mesures"
        ordering = ["-received_at"]
        indexes = [
            models.Index(
                fields=["fridge", "received_at"],
                name="measurement_fridge_time_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.fridge} · {self.temperature} °C / {self.humidity} % "
            f"· {self.received_at:%d/%m/%Y %H:%M}"
        )
