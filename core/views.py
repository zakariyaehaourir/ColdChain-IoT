from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from core.Exceptions import (
    AckNotAllowedError,
    InvalidAccessTokenError,
    InvalidAckTokenError,
)
from core.models import FridgeSensor, Incident
from core.permissions import accessible_fridges, get_actor
from core.services.ack_links import AckLinkService
from core.services.escalation import IncidentAcknowledgementService
from core.services.operator_access import (
    OperatorAccessService,
    open_operator_session,
)

User = get_user_model()


def test_json_view(request):
    return JsonResponse("Yoooooo GIGI!", safe=False)


def home_view(request):
    actor = get_actor(request)
    if actor is None:
        return _forbidden(
            request,
            "Utilisez votre lien d'accès personnel ou connectez-vous comme administrateur.",
        )
    fridges = accessible_fridges(actor)
    context = {
        "fridges": fridges,
        "active_page": "dashboard",
        "actor": actor,
    }
    return render(request, "dashboard.html", context)


def incidents_list_view(request):
    """Liste des incidents avec filtres et clôture."""
    actor = get_actor(request)
    if actor is None:
        return _forbidden(
            request,
            "Accès opérateur ou administrateur requis.",
        )

    from core.permissions import is_admin, can_close_incident

    # Filtres
    status_filter = request.GET.get("status", "")
    fridge_id = request.GET.get("fridge", "")
    date_from = request.GET.get("date_from", "")
    date_to = request.GET.get("date_to", "")

    # Base queryset
    incidents = Incident.objects.select_related("fridge", "acked_by")

    # Filtrer par statut
    if status_filter == "actif":
        incidents = incidents.filter(ended_at__isnull=True)
    elif status_filter == "cloture":
        incidents = incidents.filter(ended_at__isnull=False)

    # Filtrer par frigo
    if fridge_id:
        incidents = incidents.filter(fridge_id=fridge_id)

    # Trier : actifs d'abord, puis par date de clôture
    incidents = incidents.order_by(
        "-ended_at__isnull",  # actif d'abord (ended_at IS NULL = 0, non actif = 1)
        "-started_at",
    )

    # Filtres de frigos disponibles pour l'acteur
    if is_admin(actor):
        fridges = Fridge.objects.all()
    elif actor is not None:
        fridges = accessible_fridges(actor)
    else:
        fridges = Fridge.objects.none()

    # Pagination simple (20 par page)
    from django.core.paginator import Paginator
    paginator = Paginator(incidents, 20)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    context = {
        "actor": actor,
        "page_obj": page_obj,
        "status_filter": status_filter,
        "fridge_id": fridge_id,
        "fridges": fridges,
        "can_close_incident": can_close_incident,
    }
    return render(request, "incidents_list.html", context)


def history_view(request):
    if get_actor(request) is None:
        return _forbidden(
            request,
            "Utilisez votre lien d'accès personnel ou connectez-vous comme administrateur.",
        )
    sensors = FridgeSensor.objects.order_by("-dt")
    context = {
        "sensors": sensors,
        "active_page": "history",
    }
    return render(request, "history.html", context)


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
    return render(request, "403.html", status=403)


def _forbidden(request, detail: str):
    if _wants_json(request):
        return JsonResponse({"detail": detail}, status=403)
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

    if not already_acked:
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
                    service.acknowledge(incident, target_user)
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


@require_http_methods(["GET", "POST"])
def incident_detail_view(request, pk):
    """Incident detail page with timeline and chat."""
    incident = get_object_or_404(
        Incident.objects.select_related("fridge", "acked_by"),
        pk=pk,
    )
    actor = get_actor(request)

    # Check permission: actor must be chain member or admin, or operator with link
    if actor is None:
        return _forbidden(request, "Accès opérateur ou administrateur requis.")

    # For now, allow chain members and admins to view
    from core.permissions import can_acknowledge, is_admin
    if not can_acknowledge(actor, incident) and not is_admin(actor):
        return _forbidden(request, "Vous n'êtes pas autorisé à consulter cet incident.")

    # Get recent events for the timeline
    events = incident.event_set.select_related("author").order_by("-created_at")[:50]

    # Get recent messages (IncidentEvent with kind='message')
    messages = incident.event_set.filter(kind="message").order_by("-created_at")[:20]

    if request.method == "POST":
        # Handle new message
        from django import forms
        class MessageForm(forms.Form):
            message = forms.CharField(label="Message", widget=forms.Textarea(attrs={"rows": 3}))

        form = MessageForm(request.POST)
        if form.is_valid():
            message_text = form.cleaned_data["message"]
            # Create event
            IncidentEvent.objects.create(
                incident=incident,
                kind="message",
                author=actor,
                body=message_text,
                metadata={},
            )
            # Redirect to same page to avoid double submit
            return redirect("incident-detail", pk=incident.pk)
    else:
        form = None

    context = {
        "incident": incident,
        "fridge": incident.fridge,
        "actor": actor,
        "events": events,
        "messages": messages,
        "form": form,
    }
    return render(request, "incident_detail.html", context)


@require_http_methods(["GET"])
def fridge_detail_view(request, pk):
    """Détail frigo : statistiques + 2 graphiques (temp/humidité) + filtres."""
    actor = get_actor(request)
    if actor is None:
        return _forbidden(
            request,
            "Accès opérateur ou administrateur requis.",
        )

    from core.permissions import is_admin, accessible_fridges

    # Vérifier l'accès au frigo
    fridges = accessible_fridges(actor)
    fridge_ids = [f.pk for f in fridges] if isinstance(fridges, list) else []
    if pk not in fridge_ids and not is_admin(actor):
        return _forbidden(request, "Vous n'êtes pas autorisé à consulter ce frigo.")

    from core.models import Fridge, Measurement, Incident

    fridge = get_object_or_404(Fridge, pk=pk)

    # Statistiques
    measurements = Measurement.objects.filter(fridge=fridge).order_by("-received_at")
    count = measurements.count()

    if count > 0:
        temp_values = [m.temperature for m in measurements if m.temperature is not None]
        hum_values = [m.humidity for m in measurements if m.humidity is not None]

        min_temp = min(temp_values) if temp_values else None
        max_temp = max(temp_values) if temp_values else None
        avg_temp = sum(temp_values) / len(temp_values) if temp_values else None

        min_hum = min(hum_values) if hum_values else None
        max_hum = max(hum_values) if hum_values else None
        avg_hum = sum(hum_values) / len(hum_values) if hum_values else None
    else:
        min_temp = max_temp = avg_temp = min_hum = max_hum = avg_hum = None

    # Filtres (24h / 7j / 30j / perso)
    from datetime import timedelta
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
                start = timezone.datetime.fromisoformat(start_str)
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
        "min_temp": min_temp,
        "max_temp": max_temp,
        "avg_temp": round(avg_temp, 1) if avg_temp else None,
        "min_hum": min_hum,
        "max_hum": max_hum,
        "avg_hum": round(avg_hum, 1) if avg_hum else None,
        "temp_data": temp_data,
        "hum_data": hum_data,
        "latest": latest,
        "active_incidents": active_incidents,
        "period": period,
    }
    return render(request, "fridge_detail.html", context)
