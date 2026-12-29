from django.conf import settings
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver


class Profile(models.Model):
    """Application-level profile attached to every Django user."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Administrateur"
        OPERATOR = "operator", "Opérateur"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
        verbose_name="utilisateur",
    )
    role = models.CharField(
        "rôle",
        max_length=20,
        choices=Role.choices,
        default=Role.OPERATOR,
    )
    phone = models.CharField("téléphone", max_length=30, blank=True)
    ntfy_topic = models.CharField("topic ntfy", max_length=120, blank=True)
    receives_email = models.BooleanField("reçoit les alertes par e-mail", default=True)

    class Meta:
        verbose_name = "profil"
        verbose_name_plural = "profils"

    def __str__(self):
        return f"{self.user} ({self.get_role_display()})"


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_profile_for_new_user(sender, instance, created, **kwargs):
    if not created:
        return
    default_role = (
        Profile.Role.ADMIN if instance.is_superuser else Profile.Role.OPERATOR
    )
    Profile.objects.get_or_create(user=instance, defaults={"role": default_role})
