from django.conf import settings
from django.db import models
from django.utils import timezone


class EventLog(models.Model):
    """Append-only audit trail for every significant action."""

    created_at = models.DateTimeField("horodatage", default=timezone.now, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="event_logs",
        verbose_name="acteur",
    )
    type = models.CharField("type", max_length=64)
    object_type = models.CharField("type d'objet", max_length=64, blank=True)
    object_id = models.CharField("identifiant d'objet", max_length=64, blank=True)
    details = models.JSONField("détails", default=dict, blank=True)

    class Meta:
        verbose_name = "entrée du journal"
        verbose_name_plural = "journal d'événements"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.created_at:%d/%m/%Y %H:%M} · {self.type}"
