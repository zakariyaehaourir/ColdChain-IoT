from django.contrib import admin

from core import models


@admin.register(models.FridgeSensor)
class FridgeSensorAdmin(admin.ModelAdmin):
    list_display = ("dt", "temp", "hum")


@admin.register(models.Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "phone", "receives_email")
    list_filter = ("role", "receives_email")
    search_fields = ("user__username", "user__email", "phone")


@admin.register(models.Fridge)
class FridgeAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "location",
        "temp_min",
        "temp_max",
        "max_excursion_h",
        "is_active",
    )
    list_filter = ("is_active",)
    search_fields = ("name", "location")


@admin.register(models.Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("device_id", "fridge", "status", "last_seen", "firmware")
    list_filter = ("status", "fridge")
    search_fields = ("device_id",)
    readonly_fields = ("api_key_hash",)


@admin.register(models.EscalationChain)
class EscalationChainAdmin(admin.ModelAdmin):
    list_display = ("fridge", "level", "user")
    list_filter = ("fridge", "level")
    search_fields = ("user__username", "user__email")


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
    list_display = ("created_at", "type", "actor", "object_type", "object_id")
    list_filter = ("type",)
    search_fields = ("type", "object_type", "object_id")
