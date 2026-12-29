from django.db import models


class Device(models.Model):
    """IoT node attached to a fridge and authenticated by its device key."""

    class Status(models.TextChoices):
        UNKNOWN = "unknown", "Inconnu"
        ONLINE = "online", "En ligne"
        OFFLINE = "offline", "Hors ligne"

    device_id = models.CharField("identifiant du nœud", max_length=64, unique=True)
    fridge = models.ForeignKey(
        "core.Fridge",
        on_delete=models.PROTECT,
        related_name="devices",
        verbose_name="frigo",
    )
    api_key_hash = models.CharField("clé API (hachée)", max_length=128, blank=True)
    last_seen = models.DateTimeField("dernière mesure", null=True, blank=True)
    firmware = models.CharField("firmware", max_length=50, blank=True)
    status = models.CharField(
        "statut",
        max_length=20,
        choices=Status.choices,
        default=Status.UNKNOWN,
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("mis à jour le", auto_now=True)

    class Meta:
        verbose_name = "nœud IoT"
        verbose_name_plural = "nœuds IoT"
        ordering = ["device_id"]

    def __str__(self):
        return f"{self.device_id} ({self.fridge})"
