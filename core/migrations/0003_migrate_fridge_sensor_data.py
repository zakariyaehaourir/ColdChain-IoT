from django.db import migrations
from django.utils import timezone

DEFAULT_FRIDGE_NAME = "Frigo laboratoire (migré)"
DEFAULT_DEVICE_ID = "FRIGO-LAB-01"


def forwards(apps, schema_editor):
    FridgeSensor = apps.get_model("core", "FridgeSensor")
    Fridge = apps.get_model("core", "Fridge")
    Device = apps.get_model("core", "Device")
    Measurement = apps.get_model("core", "Measurement")

    sensors = FridgeSensor.objects.all().order_by("dt", "id")
    if not sensors.exists():
        return

    fridge, _ = Fridge.objects.get_or_create(
        name=DEFAULT_FRIDGE_NAME,
        defaults={"location": "Migration des mesures FridgeSensor"},
    )
    device, _ = Device.objects.get_or_create(
        device_id=DEFAULT_DEVICE_ID,
        defaults={"fridge": fridge},
    )

    batch = []
    last_seen = None
    for sensor in sensors.iterator():
        received_at = sensor.dt or timezone.now()
        if last_seen is None or received_at > last_seen:
            last_seen = received_at
        batch.append(
            Measurement(
                fridge=fridge,
                device=device,
                temperature=sensor.temp,
                humidity=sensor.hum,
                sensor_ok=sensor.temp is not None and sensor.hum is not None,
                received_at=received_at,
            )
        )
        if len(batch) >= 500:
            Measurement.objects.bulk_create(batch)
            batch.clear()

    if batch:
        Measurement.objects.bulk_create(batch)

    if last_seen is not None:
        device.last_seen = last_seen
        device.save(update_fields=["last_seen"])


def backwards(apps, schema_editor):
    Fridge = apps.get_model("core", "Fridge")
    Device = apps.get_model("core", "Device")
    Measurement = apps.get_model("core", "Measurement")

    devices = list(Device.objects.filter(device_id=DEFAULT_DEVICE_ID))
    for device in devices:
        Measurement.objects.filter(device=device).delete()
        fridge_id = device.fridge_id
        device.delete()
        Fridge.objects.filter(pk=fridge_id, name=DEFAULT_FRIDGE_NAME).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0002_eventlog_fridge_device_incident_incidentevent_and_more"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
