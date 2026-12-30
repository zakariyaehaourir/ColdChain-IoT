import csv

from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from core.Exceptions import (
    AckNotAllowedError,
    InvalidAccessTokenError,
    InvalidAckTokenError,
)
from core.models import Fridge, Incident, IncidentEvent
from core.permissions import accessible_fridges, get_actor
from core.services.ack_links import AckLinkService
from core.services.escalation import IncidentAcknowledgementService
from core.services.history import MeasurementHistoryService, parse_history_filter
from core.services.operator_access import (
    OperatorAccessService,
    open_operator_session,
)

User = get_user_model()


def _direct_actor(request):
    """Current actor (Django-authenticated user or legacy signed session)."""
    return get_actor(request)


def _login_redirect(request):
    """Send an anonymous visitor to the login page, preserving ``next``."""
    return redirect_to_login(request.get_full_path(), login_url="login")


@require_http_methods(["GET", "POST"])
def logout_view(request):
    """Log out the current user (and any legacy signed operator session)."""
    from django.contrib.auth import logout

    from core.services.operator_access import clear_operator_session

    clear_operator_session(request)
    logout(request)
    return redirect("login")


def root_view(request):
    """Application entry: dashboard when logged in, otherwise login page."""
    actor = _direct_actor(request)
    if actor is None:
        return _login_redirect(request)
    next_url = request.GET.get("next") or ""
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("home")


@require_http_methods(["GET"])
def operator_links_view(request):
    """Admin-only page listing each operator's optional personal link.

    Operators normally log in with their Django account created in /admin/.
    An administrator can still copy a signed link to open a scoped session.
    """
    from core.models import Profile
    from core.permissions import is_admin

    actor = get_actor(request)
    if actor is None:
        return _login_redirect(request)
    if not is_admin(actor):
        return _forbidden(
            request,
            "Seul un administrateur peut générer les liens d'accès opérateurs.",
        )

    access_service = OperatorAccessService()
    operators = (
        User.objects.filter(is_active=True, profile__role=Profile.Role.OPERATOR)
        .select_related("profile")
        .order_by("username")
    )
    rows = [
        {
            "user": operator,
            "link": access_service.build_url(operator),
            "fridges": list(
                accessible_fridges(operator).values_list("name", flat=True)
            ),
        }
        for operator in operators
    ]
    return render(
        request,
        "operator_links.html",
        {"rows": rows, "actor": actor, "active_page": "operator-links"},
    )


def home_view(request):
    from datetime import timedelta

    from django.db.models import F, Window
    from django.db.models.functions import RowNumber
    from django.utils import timezone

    from core.models import Measurement
    from core.services.dashboard import DashboardService, format_age

    actor = _direct_actor(request)
    if actor is None:
        return _login_redirect(request)
    cards = DashboardService().cards_for(actor)
    latest_sync_at = max(
        (card.sync_at for card in cards if card.sync_at is not None),
        default=None,
    )
    context = {
        "cards": cards,
        "fridges": [card.fridge for card in cards],
        "latest_sync_at": latest_sync_at,
        "latest_sync_age": (
            format_age(timezone.now() - latest_sync_at) if latest_sync_at else ""
        ),
        "active_page": "dashboard",
        "actor": actor,
    }
    context["summary"] = {
        "alert": sum(card.status_tone == "red" for card in cards),
        "warning": sum(card.status_tone == "amber" for card in cards),
        "no_data": sum(card.status == "no_data" for card in cards),
    }
    by_id = {str(card.fridge.pk): card for card in cards}
    context["selected"] = by_id.get(request.GET.get("fridge"), next(iter(cards), None))
    now = timezone.now()
    start = now - timedelta(hours=6)
    series = {
        card.fridge.pk: {"name": card.fridge.name, "points": []}
        for card in sorted(cards, key=lambda card: card.fridge.pk)
    }
    if series:
        readings = (
            Measurement.objects.filter(fridge_id__in=series, received_at__range=(start, now))
            .annotate(position=Window(
                expression=RowNumber(),
                partition_by=[F("fridge_id")],
                order_by=[F("received_at").desc(), F("pk").desc()],
            ))
            .filter(position__lte=180)
            .order_by("received_at", "pk")
            .values("fridge_id", "received_at", "sensor_ok", "temperature", "humidity")
        )
        for reading in readings:
            series[reading["fridge_id"]]["points"].append({
                "at": int(reading["received_at"].timestamp() * 1000),
                "temperature": reading["temperature"] if reading["sensor_ok"] else None,
                "humidity": reading["humidity"] if reading["sensor_ok"] else None,
            })
    context["chart_data"] = {
        "from": int(start.timestamp() * 1000),
        "to": int(now.timestamp() * 1000),
        "series": list(series.values()),
    }
    template = "dashboard_metrics.html" if request.GET.get("fragment") == "metrics" else "dashboard.html"
    response = render(request, template, context)
    response["Cache-Control"] = "no-store"
    return response


def incidents_list_view(request):
    """Liste des incidents avec filtres."""
    actor = _direct_actor(request)
    if actor is None:
        return _forbidden(
            request,
            "Accès opérateur ou administrateur requis.",
        )

    from core.services.history import parse_history_filter

    status_filter = request.GET.get("status", "")
    fridge_id = request.GET.get("fridge", "")
    date_filter = parse_history_filter(request.GET)

    # Role-scoped base queryset: only incidents of accessible fridges.
    # Active incidents (ended_at IS NULL) first, then newest first.
    from django.db.models import F

    incidents = (
        Incident.objects.filter(fridge__in=accessible_fridges(actor))
        .select_related("fridge", "acked_by", "closed_by")
        .order_by(F("ended_at").asc(nulls_first=True), "-started_at")
    )

    if status_filter == "actif":
        incidents = incidents.filter(ended_at__isnull=True)
    elif status_filter == "cloture":
        incidents = incidents.filter(ended_at__isnull=False)

    if fridge_id.isascii() and fridge_id.isdigit() and len(fridge_id) <= 18:
        incidents = incidents.filter(fridge_id=fridge_id)
    if date_filter.date_from is not None:
        incidents = incidents.filter(started_at__gte=date_filter.date_from)
    if date_filter.date_to is not None:
        incidents = incidents.filter(started_at__lte=date_filter.date_to)

    # Pagination simple (20 par page)
    from django.core.paginator import Paginator

    page_obj = Paginator(incidents, 20).get_page(request.GET.get("page"))

    context = {
        "actor": actor,
        "page_obj": page_obj,
        "status_filter": status_filter,
        "fridge_id": fridge_id,
        "date_from": request.GET.get("date_from", ""),
        "date_to": request.GET.get("date_to", ""),
        "fridges": accessible_fridges(actor),
        "active_page": "incidents",
    }
    return render(request, "incidents_list.html", context)


HISTORY_PAGE_SIZE = 25
HISTORY_CSV_FILENAME = "historique-mesures.csv"
HISTORY_CSV_COLUMNS = (
    "date_heure",
    "frigo",
    "noeud",
    "temperature_c",
    "humidite_pct",
    "capteur_ok",
)


@require_http_methods(["GET", "POST"])
def profile_view(request):
    """Self-service profile & notification channels (CC-19).

    Available to any actor (Django admin session or signed-link operator),
    edits only the actor's own profile. Role/e-mail/username stay managed
    in the Django admin.
    """
    from django.contrib import messages

    from core.forms import ProfileForm
    from core.services.profile import ProfileService

    actor = _direct_actor(request)
    if actor is None:
        return _forbidden(
            request,
            "Utilisez votre lien d'accès personnel ou connectez-vous comme administrateur.",
        )

    service = ProfileService()
    profile = service.get_or_create_profile(actor)

    if request.method == "POST":
        form = ProfileForm(request.POST, instance=profile)
        if form.is_valid():
            service.update_profile(actor, form.cleaned_data)
            messages.success(request, "Profil mis à jour.")
            return redirect("profile")
    else:
        form = ProfileForm(instance=profile)

    context = {
        "form": form,
        "profile": profile,
        "actor": actor,
        "active_page": "profile",
    }
    return render(request, "profile.html", context)


def history_view(request):
    """Paginated, filtered measurement history (CC-16), with CSV export.

    The page and ``?format=csv`` share the same service/filter, so the
    export always matches what is displayed. Visibility is scoped to the
    actor's accessible fridges by ``MeasurementHistoryService``.
    """
    actor = _direct_actor(request)
    if actor is None:
        return _forbidden(
            request,
            "Utilisez votre lien d'accès personnel ou connectez-vous comme administrateur.",
        )

    service = MeasurementHistoryService()
    history_filter = parse_history_filter(request.GET)
    queryset = service.queryset_for(actor, history_filter)

    if request.GET.get("format") == "csv":
        return _history_csv_response(queryset)

    page_obj = Paginator(queryset, HISTORY_PAGE_SIZE).get_page(
        request.GET.get("page")
    )
    context = {
        "page_obj": page_obj,
        "measurements": page_obj.object_list,
        "total_count": page_obj.paginator.count,
        "fridges": service.accessible_fridges_for(actor),
        "fridge_id": request.GET.get("fridge", ""),
        "date_from": request.GET.get("date_from", ""),
        "date_to": request.GET.get("date_to", ""),
        "active_page": "history",
        "actor": actor,
    }
    return render(request, "history.html", context)


def _history_csv_response(queryset):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="{HISTORY_CSV_FILENAME}"'
    )
    writer = csv.writer(response)
    writer.writerow(HISTORY_CSV_COLUMNS)
    for measurement in queryset.iterator():
        writer.writerow(
            [
                measurement.received_at.isoformat(),
                measurement.fridge.name,
                measurement.device.device_id,
                "" if measurement.temperature is None else measurement.temperature,
                "" if measurement.humidity is None else measurement.humidity,
                "oui" if measurement.sensor_ok else "non",
            ]
        )
    return response


@require_http_methods(["GET"])
def operator_access_view(request, token):
    """Open a password-less operator session from a signed personal link."""
    service = OperatorAccessService()
    try:
        parsed = service.parse_token(token)
    except InvalidAccessTokenError as exc:
        return render(
            request,
            "403.html",
            {"detail": str(exc)},
            status=403,
        )

    user = User.objects.filter(pk=parsed.user_id, is_active=True).first()
    if user is None:
        return render(
            request,
            "403.html",
            {"detail": "Lien d'accès opérateur invalide."},
            status=403,
        )

    open_operator_session(request, user)
    next_url = request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("home")


def permission_denied_view(request, exception=None):
    """Custom 403 page (French, role-aware navigation)."""
    return render(
        request, "403.html", {"next_url": request.path}, status=403
    )


def _forbidden(request, detail: str):
    if _wants_json(request):
        return JsonResponse({"detail": detail}, status=403)
    if get_actor(request) is None:
        return _login_redirect(request)
    return render(request, "403.html", {"detail": detail}, status=403)


def _wants_json(request) -> bool:
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
        or request.GET.get("format") == "json"
    )


def _ack_payload(incident: Incident, already_acknowledged: bool) -> dict:
    acked_by = incident.acked_by
    return {
        "acknowledged": True,
        "already_acknowledged": already_acknowledged,
        "incident_id": incident.pk,
        "acked_by": acked_by.username if acked_by is not None else None,
        "acked_at": incident.acked_at.isoformat() if incident.acked_at else None,
    }


@require_POST
def incident_ack_view(request, pk):
    """Authenticated acknowledgement endpoint (chain member or admin)."""
    incident = get_object_or_404(
        Incident.objects.select_related("fridge", "acked_by"),
        pk=pk,
    )
    actor = get_actor(request)
    if actor is None:
        return _forbidden(request, "Accès opérateur ou administrateur requis.")

    already = incident.acked_at is not None
    try:
        incident = IncidentAcknowledgementService().acknowledge(
            incident,
            actor,
        )
    except AckNotAllowedError as exc:
        return _forbidden(request, str(exc))

    if _wants_json(request):
        return JsonResponse(_ack_payload(incident, already))

    next_url = request.POST.get("next") or request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("home")


@require_http_methods(["GET", "POST"])
def incident_ack_link_view(request, token):
    """Mobile acknowledgement page reached from a signed notification link."""
    links = AckLinkService()
    try:
        parsed = links.parse_token(token)
    except InvalidAckTokenError as exc:
        return render(
            request,
            "incident_ack_link.html",
            {"invalid": True, "error": str(exc)},
            status=400,
        )

    incident = (
        Incident.objects.select_related("fridge", "acked_by")
        .filter(pk=parsed.incident_id)
        .first()
    )
    if incident is None:
        return render(
            request,
            "incident_ack_link.html",
            {
                "invalid": True,
                "error": "Lien d'acquittement invalide.",
            },
            status=400,
        )

    already_acked = incident.acked_at is not None
    target_user = None
    allowed = False
    status = 200
    service = IncidentAcknowledgementService()

    if incident.ended_at is not None and request.method == "POST":
        status = 403
    elif not already_acked and incident.is_active:
        if parsed.user_id is not None:
            target_user = User.objects.filter(
                pk=parsed.user_id,
                is_active=True,
            ).first()
        elif request.user.is_authenticated:
            target_user = request.user

        if target_user is None:
            if request.method == "POST":
                status = 403
        else:
            allowed = service.is_allowed(incident, target_user)
            if request.method == "POST":
                if allowed:
                    try:
                        service.acknowledge(incident, target_user)
                    except AckNotAllowedError as exc:
                        return _forbidden(request, str(exc))
                    return redirect("incident-ack-link", token=token)
                status = 403

    acked_by = incident.acked_by
    acked_by_name = ""
    if acked_by is not None:
        acked_by_name = acked_by.get_full_name() or acked_by.username
    target_name = ""
    if target_user is not None:
        target_name = target_user.get_full_name() or target_user.username

    return render(
        request,
        "incident_ack_link.html",
        {
            "incident": incident,
            "fridge": incident.fridge,
            "already_acked": already_acked,
            "acked_by_name": acked_by_name,
            "target_user": target_user,
            "target_name": target_name,
            "allowed": allowed,
            "active_page": "",
        },
        status=status,
    )


def _incident_for_actor(request, pk):
    """Incident + actor, or a 403 response when access is not allowed."""
    incident = get_object_or_404(
        Incident.objects.select_related("fridge", "acked_by", "closed_by"),
        pk=pk,
    )
    actor = _direct_actor(request)
    if actor is None:
        return None, None, _forbidden(
            request, "Accès opérateur ou administrateur requis."
        )
    from core.permissions import can_view_fridge

    if not can_view_fridge(actor, incident.fridge):
        return None, None, _forbidden(
            request, "Vous n'êtes pas autorisé à consulter cet incident."
        )
    return incident, actor, None


@require_http_methods(["GET", "POST"])
def incident_detail_view(request, pk):
    """Incident detail page: timeline, messages, acknowledgement and counters."""
    from core.forms import MessageForm
    from core.services.escalation import EscalationService

    incident, actor, error_response = _incident_for_actor(request, pk)
    if error_response is not None:
        return error_response

    if request.method == "POST":
        form = MessageForm(request.POST)
        if form.is_valid():
            IncidentEvent.objects.create(
                incident=incident,
                kind=IncidentEvent.Kind.MESSAGE,
                author=actor,
                body=form.cleaned_data["message"].strip(),
                metadata={},
            )
            return redirect("incident-detail", pk=incident.pk)
    else:
        form = MessageForm()

    events = incident.events.select_related("author").order_by("-created_at")[:50]
    context = {
        "incident": incident,
        "fridge": incident.fridge,
        "actor": actor,
        "events": events,
        "last_event_id": events[0].pk if events else 0,
        "form": form,
        "active_page": "incidents",
        "operator_counts": EscalationService.counts_by_operator(incident),
    }
    return render(request, "incident_detail.html", context)


@require_http_methods(["GET"])
def incident_timeline_view(request, pk):
    """JSON polling endpoint: events with ``id > after`` (CC-13 repair)."""
    incident, _actor, error_response = _incident_for_actor(request, pk)
    if error_response is not None:
        return error_response

    try:
        after_id = int(request.GET.get("after", "0"))
    except (TypeError, ValueError):
        after_id = 0

    events = (
        incident.events.select_related("author")
        .filter(pk__gt=after_id)
        .order_by("created_at", "pk")
    )
    return JsonResponse(
        {
            "ended": not incident.is_active,
            "new_events": [
                {
                    "id": event.pk,
                    "kind": event.kind,
                    "kind_label": event.get_kind_display(),
                    "author": (
                        event.author.get_full_name() or event.author.username
                        if event.author is not None
                        else None
                    ),
                    "body": event.body,
                    "created_at": event.created_at.isoformat()
                    if event.created_at
                    else None,
                }
                for event in events
            ]
        }
    )


@require_POST
def incident_close_view(request, pk):
    """Keep old links valid and explain automatic resolution."""
    _incident, _actor, error_response = _incident_for_actor(request, pk)
    if error_response is not None:
        return error_response
    return _forbidden(request, "La clôture est automatique au retour à la normale.")


@require_http_methods(["GET"])
def fridge_detail_view(request, pk):
    """Détail frigo : statistiques + 2 graphiques (temp/humidité) + filtres."""
    actor = _direct_actor(request)
    if actor is None:
        return _forbidden(
            request,
            "Accès opérateur ou administrateur requis.",
        )

    from core.models import Measurement

    # Vérifier l'accès au frigo (admin ou membre de la chaîne)
    if not accessible_fridges(actor).filter(pk=pk).exists():
        return _forbidden(request, "Vous n'êtes pas autorisé à consulter ce frigo.")

    fridge = get_object_or_404(Fridge, pk=pk)

    # Statistiques (agrégats SQL, pas de chargement de toutes les mesures)
    from django.db.models import Avg, Max, Min

    aggregates = Measurement.objects.filter(fridge=fridge).aggregate(
        min_temp=Min("temperature"),
        max_temp=Max("temperature"),
        avg_temp=Avg("temperature"),
        min_hum=Min("humidity"),
        max_hum=Max("humidity"),
        avg_hum=Avg("humidity"),
    )
    count = Measurement.objects.filter(fridge=fridge).count()
    min_temp = aggregates["min_temp"]
    max_temp = aggregates["max_temp"]
    avg_temp = aggregates["avg_temp"]
    min_hum = aggregates["min_hum"]
    max_hum = aggregates["max_hum"]
    avg_hum = aggregates["avg_hum"]

    # Filtres (24h / 7j / 30j / perso)
    from datetime import datetime, timedelta

    from django.utils import timezone

    period = request.GET.get("period", "30j")
    now = timezone.now()
    if period == "24h":
        start = now - timedelta(hours=24)
    elif period == "7j":
        start = now - timedelta(days=7)
    elif period == "30j":
        start = now - timedelta(days=30)
    else:
        # Perso : date de début fournie par l'utilisateur
        start_str = request.GET.get("start", "")
        if start_str:
            try:
                start = datetime.fromisoformat(start_str)
                if timezone.is_naive(start):
                    start = timezone.make_aware(start)
            except (ValueError, TypeError):
                start = now - timedelta(days=30)
        else:
            start = now - timedelta(days=30)

    # Mesures filtrées
    filtered_measurements = Measurement.objects.filter(
        fridge=fridge, received_at__gte=start
    ).order_by("received_at")

    # Graphique température
    temp_data = [
        {"x": m.received_at.isoformat(), "y": m.temperature}
        for m in filtered_measurements if m.temperature is not None
    ]

    # Graphique humidité
    hum_data = [
        {"x": m.received_at.isoformat(), "y": m.humidity}
        for m in filtered_measurements if m.humidity is not None
    ]

    # Dernières mesures (5)
    latest = Measurement.objects.filter(fridge=fridge).order_by("-received_at")[:5]

    # Incidents actifs
    active_incidents = Incident.objects.filter(fridge=fridge, ended_at__isnull=True)

    context = {
        "fridge": fridge,
        "actor": actor,
        "measurements_count": count,
        "min_temp": min_temp,
        "max_temp": max_temp,
        "avg_temp": round(avg_temp, 1) if avg_temp is not None else None,
        "min_hum": min_hum,
        "max_hum": max_hum,
        "avg_hum": round(avg_hum, 1) if avg_hum is not None else None,
        "temp_data": temp_data,
        "hum_data": hum_data,
        "latest": latest,
        "active_incidents": active_incidents,
        "period": period,
        "start": request.GET.get("start", ""),
        "temperature_band": [fridge.temp_min, fridge.temp_max],
        "active_page": "dashboard",
    }
    return render(request, "fridge_detail.html", context)


@require_http_methods(["GET"])
def fridge_series_view(request, pk):
    """JSON time series for one fridge (CC-15): ``GET /api/fridges/<id>/series/``.

    Query params ``from`` / ``to`` are ISO datetimes (defaults: now-30d / now).
    Only an actor allowed on the fridge (admin or chain member) may read it.
    """
    from datetime import timedelta

    from django.utils import timezone
    from django.utils.dateparse import parse_datetime

    from core.models import Measurement
    from core.permissions import can_view_fridge

    fridge = Fridge.objects.filter(pk=pk).first()
    if fridge is None:
        return JsonResponse({"detail": "Frigo introuvable."}, status=404)

    actor = get_actor(request)
    if not can_view_fridge(actor, fridge):
        return JsonResponse({"detail": "Accès non autorisé à ce frigo."}, status=403)

    def _bound(raw, default):
        if not raw:
            return default
        parsed = parse_datetime(raw)
        if parsed is None:
            return None
        return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed

    now = timezone.now()
    from_dt = _bound(request.GET.get("from"), now - timedelta(days=30))
    to_dt = _bound(request.GET.get("to"), now)
    if from_dt is None or to_dt is None:
        return JsonResponse(
            {"detail": "Paramètre de date invalide (format ISO attendu)."},
            status=400,
        )

    measurements = (
        Measurement.objects.filter(
            fridge_id=pk, received_at__gte=from_dt, received_at__lte=to_dt
        )
        .order_by("received_at")
        .values("received_at", "temperature", "humidity")
    )
    data = [
        {
            "timestamp": m["received_at"].isoformat(),
            "temperature": m["temperature"],
            "humidity": m["humidity"],
        }
        for m in measurements
    ]
    return JsonResponse(data, safe=False)
