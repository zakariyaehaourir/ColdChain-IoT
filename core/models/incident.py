from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class Incident(models.Model):
    """An abnormal event on a fridge, from detection to automatic end/closure."""

    class Type(models.TextChoices):
        TEMP = "temp", "Température"
        HUMIDITY = "humidity", "Humidité"
        OFFLINE = "offline", "Nœud hors ligne"
        SENSOR = "sensor", "Capteur défaillant"

    fridge = models.ForeignKey(
        "core.Fridge",
        on_delete=models.PROTECT,
        related_name="incidents",
        verbose_name="frigo",
    )
    type = models.CharField("type", max_length=20, choices=Type.choices)
    started_at = models.DateTimeField("début", default=timezone.now)
    ended_at = models.DateTimeField("fin", null=True, blank=True)
    current_level = models.PositiveSmallIntegerField("niveau courant", default=1)
    acked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="acked_incidents",
        verbose_name="acquitté par",
    )
    acked_at = models.DateTimeField("acquitté le", null=True, blank=True)
    next_alert_at = models.DateTimeField("prochaine alerte", null=True, blank=True)
    alerted_5h_at = models.DateTimeField("alerte 5 h envoyée le", null=True, blank=True)
    alerted_8h_at = models.DateTimeField("alerte 8 h envoyée le", null=True, blank=True)
    alerted_10h_at = models.DateTimeField(
        "alerte 10 h envoyée le",
        null=True,
        blank=True,
    )
    compromised_at = models.DateTimeField("réactifs compromis le", null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="closed_incidents",
        verbose_name="clôturé par",
    )
    closed_at = models.DateTimeField("clôturé le", null=True, blank=True)
    close_comment = models.TextField("commentaire de clôture", blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("mis à jour le", auto_now=True)

    class Meta:
        verbose_name = "incident"
        verbose_name_plural = "incidents"
        ordering = ["-started_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["fridge"],
                condition=Q(ended_at__isnull=True),
                name="one_open_incident_per_fridge",
            ),
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True) | Q(ended_at__gte=F("started_at")),
                name="incident_ends_after_start",
            ),
            models.CheckConstraint(
                condition=Q(current_level__gte=1) & Q(current_level__lte=4),
                name="incident_level_between_1_and_4",
            ),
        ]

    def __str__(self):
        return f"{self.fridge} · {self.get_type_display()} · #{self.pk}"

    @property
    def is_active(self):
        return self.ended_at is None

    @property
    def is_compromised(self):
        return self.compromised_at is not None


class IncidentEvent(models.Model):
    """Single timeline entry for an incident (system event or operator message)."""

    class Kind(models.TextChoices):
        OPENED = "opened", "Incident ouvert"
        NOTIFICATION_SENT = "notification_sent", "Notification envoyée"
        ESCALATED = "escalated", "Escalade"
        ACK = "ack", "Prise en charge"
        MESSAGE = "message", "Message"
        BACK_IN_RANGE = "back_in_range", "Retour dans la plage"
        THRESHOLD_5H = "threshold_5h", "Seuil 5 h atteint"
        THRESHOLD_8H = "threshold_8h", "Seuil 8 h atteint"
        THRESHOLD_10H = "threshold_10h", "Seuil 10 h atteint"
        ENDED = "ended", "Incident terminé"
        CLOSED = "closed", "Incident clôturé"

    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name="events",
        verbose_name="incident",
    )
    kind = models.CharField("type d'événement", max_length=30, choices=Kind.choices)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="incident_events",
        verbose_name="auteur",
    )
    body = models.TextField("contenu", blank=True)
    metadata = models.JSONField("métadonnées", default=dict, blank=True)
    created_at = models.DateTimeField("créé le", default=timezone.now)

    class Meta:
        verbose_name = "événement d'incident"
        verbose_name_plural = "événements d'incident"
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"#{self.incident_id} · {self.get_kind_display()}"


class Notification(models.Model):
    """Outbox row tracking one alert sent to one recipient on one channel."""

    class Channel(models.TextChoices):
        EMAIL = "email", "E-mail"
        TELEGRAM = "telegram", "Telegram"
        IN_APP = "in_app", "Application"
        NTFY = "ntfy", "ntfy"

    class Status(models.TextChoices):
        PENDING = "pending", "En attente"
        SENT = "sent", "Envoyée"
        FAILED = "failed", "Échouée"

    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name="incident",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
        verbose_name="destinataire",
    )
    level = models.PositiveSmallIntegerField("niveau")
    channel = models.CharField("canal", max_length=20, choices=Channel.choices)
    status = models.CharField(
        "statut",
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    sent_at = models.DateTimeField("envoyée le", null=True, blank=True)
    read_at = models.DateTimeField("lue le", null=True, blank=True)
    attempts = models.PositiveSmallIntegerField("tentatives d'envoi", default=0)
    error = models.TextField("erreur", blank=True)
    created_at = models.DateTimeField("créée le", default=timezone.now)

    class Meta:
        verbose_name = "notification"
        verbose_name_plural = "notifications"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["incident", "user"],
                name="notification_incident_user_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(level__gte=1) & Q(level__lte=4),
                name="notification_level_between_1_and_4",
            ),
        ]

    def __str__(self):
        return f"#{self.incident_id} · N{self.level} · {self.channel} · {self.status}"
