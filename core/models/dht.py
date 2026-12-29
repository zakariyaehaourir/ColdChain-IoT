from django.db import models


class FridgeSensor(models.Model):
    temp = models.FloatField(null=True)
    hum = models.FloatField(null=True)
    dt = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        measured_at = self.dt.strftime("%d/%m/%Y %H:%M:%S") if self.dt else "date inconnue"
        return f"Temp: {self.temp} °C - {measured_at}"
