from django.contrib.auth import views as auth_views
from django.urls import path

from core.api import MeasurementIngestView
from core.views import (
    fridge_detail_view,
    fridge_series_view,
    history_view,
    home_view,
    incident_ack_link_view,
    incident_ack_view,
    incident_close_view,
    incident_detail_view,
    incident_timeline_view,
    incidents_list_view,
    logout_view,
    operator_access_view,
    operator_links_view,
    profile_view,
    root_view,
)

urlpatterns = [
    path("", root_view, name="root"),
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="login.html",
            redirect_authenticated_user=True,
        ),
        name="login",
    ),
    path("logout/", logout_view, name="logout"),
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
        "incidents/<int:pk>/close/",
        incident_close_view,
        name="incident-close",
    ),
    path(
        "incidents/<int:pk>/timeline/",
        incident_timeline_view,
        name="incident-timeline",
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
    path("profil/", profile_view, name="profile-fr"),
    path("operator-links/", operator_links_view, name="operator-links"),
    path("fridges/<int:pk>/", fridge_detail_view, name="fridge-detail"),
    path(
        "api/fridges/<int:pk>/series/",
        fridge_series_view,
        name="fridge-series",
    ),
]
