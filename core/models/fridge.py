from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Fridge(models.Model):
    """Laboratory refrigerator monitored by one or more IoT devices."""

    name = models.CharField("nom", max_length=120)
    location = models.CharField("emplacement", max_length=200, blank=True)
    temp_min = models.FloatField("température minimale (°C)", default=2.0)
    temp_max = models.FloatField("température maximale (°C)", default=8.0)
    hum_min = models.FloatField("humidité minimale (%)", null=True, blank=True)
    hum_max = models.FloatField("humidité maximale (%)", null=True, blank=True)
    max_excursion_h = models.FloatField("excursion critique (heures)", default=10.0)
    offline_after_min = models.PositiveIntegerField(
        "délai hors ligne (minutes)",
        default=45,
    )
    confirm_after = models.PositiveSmallIntegerField(
        "mesures consécutives avant ouverture",
        default=1,
    )
    is_active = models.BooleanField("actif", default=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("mis à jour le", auto_now=True)

    class Meta:
        verbose_name = "frigo"
        verbose_name_plural = "frigos"
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(temp_min__lt=F("temp_max")),
                name="fridge_temp_range_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(hum_min__isnull=True)
                    | Q(hum_max__isnull=True)
                    | Q(hum_min__lt=F("hum_max"))
                ),
                name="fridge_humidity_range_valid",
            ),
            models.CheckConstraint(
                condition=Q(confirm_after__gte=1),
                name="fridge_confirm_after_positive",
            ),
        ]

    def __str__(self):
        return self.name


class EscalationChain(models.Model):
    """Assigns a user to an escalation level (1–4) for a given fridge."""

    class Level(models.IntegerChoices):
        N1 = 1, "Niveau 1"
        N2 = 2, "Niveau 2"
        N3 = 3, "Niveau 3"
        N4 = 4, "Direction (N4)"

    fridge = models.ForeignKey(
        Fridge,
        on_delete=models.CASCADE,
        related_name="escalation_chain",
        verbose_name="frigo",
    )
    level = models.PositiveSmallIntegerField("niveau", choices=Level.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="escalation_entries",
        verbose_name="utilisateur",
    )

    class Meta:
        verbose_name = "chaîne d'escalade"
        verbose_name_plural = "chaînes d'escalade"
        ordering = ["fridge", "level"]
        constraints = [
            models.UniqueConstraint(
                fields=["fridge", "level", "user"],
                name="unique_escalation_chain_entry",
            ),
            models.CheckConstraint(
                condition=Q(level__gte=1) & Q(level__lte=4),
                name="escalation_level_between_1_and_4",
            ),
        ]

    def __str__(self):
        return f"{self.fridge} · N{self.level} · {self.user}"
