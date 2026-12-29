from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class FridgeSensorDataMigrationTests(TransactionTestCase):
    migrate_from = [
        ("core", "0002_eventlog_fridge_device_incident_incidentevent_and_more"),
    ]
    migrate_to = [("core", "0003_migrate_fridge_sensor_data")]

    def setUp(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        OldFridgeSensor = old_apps.get_model("core", "FridgeSensor")
        OldFridgeSensor.objects.create(temp=3.5, hum=55.0)
        OldFridgeSensor.objects.create(temp=None, hum=60.0)

        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_to)
        self.apps = executor.loader.project_state(self.migrate_to).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_fridge_sensor_rows_are_copied_to_measurements(self):
        Fridge = self.apps.get_model("core", "Fridge")
        Device = self.apps.get_model("core", "Device")
        Measurement = self.apps.get_model("core", "Measurement")

        fridge = Fridge.objects.get(name="Frigo laboratoire (migré)")
        device = Device.objects.get(device_id="FRIGO-LAB-01", fridge=fridge)
        measurements = list(
            Measurement.objects.filter(fridge=fridge).order_by("received_at", "id")
        )

        self.assertEqual(len(measurements), 2)
        self.assertEqual([m.temperature for m in measurements], [3.5, None])
        self.assertEqual([m.humidity for m in measurements], [55.0, 60.0])
        self.assertEqual([m.sensor_ok for m in measurements], [True, False])
        self.assertTrue(all(m.device_id == device.id for m in measurements))
        self.assertEqual(device.last_seen, measurements[-1].received_at)
