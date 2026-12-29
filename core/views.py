from django.contrib.auth import get_user_model
from django.http import (
    HttpResponseForbidden,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from core.Exceptions import AckNotAllowedError, InvalidAckTokenError
from core.models import FridgeSensor, Incident
from core.services.ack_links import AckLinkService
from core.services.escalation import IncidentAcknowledgementService

User = get_user_model()


def test_json_view(request):
    return JsonResponse("Yoooooo GIGI!", safe=False)


def home_view(request):
    latest_sensor = FridgeSensor.objects.order_by("-dt").first()
    context = {
        "latest_sensor": latest_sensor,
        "active_page": "dashboard",
    }
    return render(request, "index.html", context)


def history_view(request):
    sensors = FridgeSensor.objects.order_by("-dt")
    context = {
        "sensors": sensors,
        "active_page": "history",
    }
    return render(request, "history.html", context)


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
    if not request.user.is_authenticated:
        if _wants_json(request):
            return JsonResponse(
                {"detail": "Authentification requise."},
                status=403,
            )
        return HttpResponseForbidden("Authentification requise.")

    already = incident.acked_at is not None
    try:
        incident = IncidentAcknowledgementService().acknowledge(
            incident,
            request.user,
        )
    except AckNotAllowedError as exc:
        if _wants_json(request):
            return JsonResponse({"detail": str(exc)}, status=403)
        return HttpResponseForbidden(str(exc))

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
