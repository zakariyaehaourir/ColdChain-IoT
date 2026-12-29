from core.services.operator_access import get_session_operator


def operator_context(request):
    """Expose the signed-link operator (without Django login) to templates."""
    user = getattr(request, "user", None)
    operator = None
    if user is None or not user.is_authenticated:
        operator = get_session_operator(request)
    return {"operator": operator}
