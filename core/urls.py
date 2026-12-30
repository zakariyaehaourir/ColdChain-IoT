from django.urls import path

from core.api import MeasurementIngestView
from core.views import (
    fridge_detail_view,
    fridge_series_view,
    history_view,
    home_view,
    incident_ack_link_view,
    incident_ack_view,
    incident_detail_view,
    incidents_list_view,
    operator_access_view,
    profile_view,
    test_json_view,
)

urlpatterns = [
    path("", test_json_view, name="test_json"),
    path(
        "access/<str:token>/",
        operator_access_view,
        name="operator-access",
    ),
    path("api/measurements/", MeasurementIngestView.as_view(), name="measurement-ingest"),
    path(
        "incidents/<int:pk>/ack/",
        incident_ack_view,
        name="incident-ack",
    ),
    path(
        "incidents/",
        incidents_list_view,
        name="incidents-list",
    ),
    path(
        "incidents/<int:pk>/",
        incident_detail_view,
        name="incident-detail",
    ),
    path(
        "ack/<str:token>/",
        incident_ack_link_view,
        name="incident-ack-link",
    ),
    path("app/", home_view, name="home"),
    path("history/", history_view, name="history"),
    path("profile/", profile_view, name="profile"),
    path("fridges/<int:pk>/", fridge_detail_view, name="fridge-detail"),
    path(
        "api/fridges/<int:pk>/series/",
        fridge_series_view,
        name="fridge-series",
    ),
]
