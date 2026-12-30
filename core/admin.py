from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from core import models
from core.services.device_keys import ApiKeyService


@admin.register(models.FridgeSensor)
class FridgeSensorAdmin(admin.ModelAdmin):
    list_display = ("dt", "temp", "hum")


@admin.register(models.Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "phone", "receives_email")
    list_filter = ("role", "receives_email")
    search_fields = ("user__username", "user__email", "phone")


class ProfileInline(admin.StackedInline):
    model = models.Profile
    can_delete = False
    extra = 0
    verbose_name = "profil applicatif"
    verbose_name_plural = "profil applicatif"


admin.site.unregister(get_user_model())


@admin.register(get_user_model())
class UserProfileAdmin(BaseUserAdmin):
    """Django users with their application profile (CC-17)."""

    inlines = (ProfileInline,)


@admin.register(models.Fridge)
class FridgeAdmin(admin.ModelAdmin):
    """Fridge configuration; threshold changes are audit-logged (CC-17)."""

    THRESHOLD_FIELDS = (
        "temp_min",
        "temp_max",
        "hum_min",
        "hum_max",
        "max_excursion_h",
        "offline_after_min",
        "confirm_after",
    )

    list_display = (
        "name",
        "location",
        "temp_min",
        "temp_max",
        "offline_after_min",
        "max_excursion_h",
        "is_active",
    )
    list_filter = ("is_active",)
    search_fields = ("name", "location")

    def save_model(self, request, obj, form, change):
        changes = {}
        if change and obj.pk:
            old = models.Fridge.objects.filter(pk=obj.pk).first()
            if old is not None:
                for field in self.THRESHOLD_FIELDS:
                    old_value = getattr(old, field)
                    new_value = getattr(obj, field)
                    if old_value != new_value:
                        changes[field] = {"old": old_value, "new": new_value}

        super().save_model(request, obj, form, change)

        if changes:
            actor = request.user if getattr(request.user, "is_authenticated", False) else None
            models.EventLog.objects.create(
                actor=actor,
                type="fridge_thresholds_changed",
                object_type="fridge",
                object_id=str(obj.pk),
                details={"fridge": obj.name, "changes": changes},
            )


@admin.register(models.Device)
class DeviceAdmin(admin.ModelAdmin):
    """IoT nodes; API keys are generated here and shown only once (CC-17)."""

    list_display = ("device_id", "fridge", "status", "last_seen", "firmware")
    list_filter = ("status", "fridge")
    search_fields = ("device_id",)
    readonly_fields = ("api_key_hash", "last_seen")
    actions = ("generate_api_key_action",)

    def generate_api_key(self, device, key_service=None) -> str:
        """Issue a new key for ``device``, store only its hash, return raw key."""
        raw_key, key_hash = (key_service or ApiKeyService()).issue()
        device.api_key_hash = key_hash
        device.save(update_fields=["api_key_hash", "updated_at"])
        return raw_key

    @admin.action(description="Générer une nouvelle clé API (affichée une seule fois)")
    def generate_api_key_action(self, request, queryset):
        for device in queryset:
            raw_key = self.generate_api_key(device)
            self.message_user(
                request,
                f"Clé API pour {device.device_id} : {raw_key} "
                "— à copier maintenant, elle ne sera plus affichée.",
                level=messages.SUCCESS,
            )


@admin.register(models.EscalationChain)
class EscalationChainAdmin(admin.ModelAdmin):
    list_display = ("fridge", "level", "user")
    list_filter = ("fridge", "level")
    search_fields = ("user__username", "user__email")
    autocomplete_fields = ("fridge", "user")


@admin.register(models.Measurement)
class MeasurementAdmin(admin.ModelAdmin):
    list_display = (
        "received_at",
        "fridge",
        "device",
        "temperature",
        "humidity",
        "sensor_ok",
    )
    list_filter = ("fridge", "sensor_ok")
    date_hierarchy = "received_at"


@admin.register(models.Incident)
class IncidentAdmin(admin.ModelAdmin):
    readonly_fields = ("ended_at", "closed_at", "closed_by", "close_comment")
    list_display = (
        "fridge",
        "type",
        "started_at",
        "ended_at",
        "current_level",
        "acked_by",
        "compromised_at",
    )
    list_filter = ("type", "fridge")
    date_hierarchy = "started_at"


@admin.register(models.IncidentEvent)
class IncidentEventAdmin(admin.ModelAdmin):
    list_display = ("incident", "kind", "author", "created_at")
    list_filter = ("kind",)


@admin.register(models.Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = (
        "incident",
        "user",
        "level",
        "channel",
        "status",
        "attempts",
        "created_at",
    )
    list_filter = ("channel", "status", "level")
    search_fields = ("incident__fridge__name", "user__username", "error")


@admin.register(models.EventLog)
class EventLogAdmin(admin.ModelAdmin):
    """Append-only audit journal: readable in admin, never editable (CC-17)."""

    list_display = ("created_at", "type", "actor", "object_type", "object_id")
    list_filter = ("type",)
    search_fields = ("type", "object_type", "object_id")
    readonly_fields = ("created_at", "actor", "type", "object_type", "object_id", "details")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
