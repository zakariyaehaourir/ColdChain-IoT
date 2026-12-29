from django.db.models import QuerySet

from core.models import EscalationChain, Fridge, Profile
from core.services.operator_access import get_session_operator


def get_actor(request):
    """Current actor: authenticated Django user or signed-link operator."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return user
    return get_session_operator(request)


def is_admin(user) -> bool:
    """Application administrator (profile role admin) or Django superuser."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    profile = getattr(user, "profile", None)
    return isinstance(profile, Profile) and profile.role == Profile.Role.ADMIN


def chain_levels(user, fridge) -> set[int]:
    """Escalation levels the user holds on a given fridge."""
    if user is None or not getattr(user, "is_authenticated", False):
        return set()
    return set(
        EscalationChain.objects.filter(
            fridge=fridge,
            user=user,
        ).values_list("level", flat=True)
    )


def can_view_fridge(user, fridge) -> bool:
    """Admins see every fridge; operators only fridges in their chain."""
    if is_admin(user):
        return True
    return bool(chain_levels(user, fridge))


def can_acknowledge(user, incident) -> bool:
    """Chain member or admin can acknowledge an incident."""
    return can_view_fridge(user, incident.fridge)


def can_close_incident(user, incident) -> bool:
    """N2/N3 chain members or admins can close an incident with a comment."""
    if is_admin(user):
        return True
    return bool(chain_levels(user, incident.fridge) & {2, 3})


def accessible_fridges(user) -> QuerySet:
    """Fridges a user is allowed to see (all for admins, chained ones otherwise)."""
    if is_admin(user):
        return Fridge.objects.all()
    if user is None or not getattr(user, "is_authenticated", False):
        return Fridge.objects.none()
    return Fridge.objects.filter(escalation_chain__user=user).distinct()
