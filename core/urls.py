from django.urls import path

from core.api import MeasurementIngestView, SensorListCreateView
from core.views import history_view, home_view, test_json_view

urlpatterns = [
    path("", test_json_view, name="test_json"),
    path("sensors/", SensorListCreateView.as_view(), name="sensor-list-create"),
    path("api/measurements/", MeasurementIngestView.as_view(), name="measurement-ingest"),
    path("app/", home_view, name="home"),
    path("history/", history_view, name="history"),
]
