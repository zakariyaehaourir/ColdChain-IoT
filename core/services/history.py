"""Measurement history queries (CC-16).

Single responsibility: build the role-scoped, filtered measurement
queryset shared by the paginated HTML page and the CSV export, so both
always apply exactly the same filters. No HTTP/request handling here.
"""

from dataclasses import dataclass
from datetime import time

from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from core.models import Measurement
from core.permissions import accessible_fridges


@dataclass(frozen=True)
class MeasurementHistoryFilter:
    """User-chosen history filters (all optional)."""

    fridge_id: int | None = None
    date_from: object | None = None  # aware datetime, inclusive
    date_to: object | None = None  # aware datetime, inclusive


def _parse_bound(raw: str | None, *, end_of_day: bool):
    """Parse a ``date`` or ``datetime`` query value into an aware datetime.

    Date-only values mean start-of-day (``date_from``) or end-of-day
    (``date_to``) in the current timezone. Invalid values return ``None``
    (filter ignored) rather than raising in the view.
    """
    if not raw:
        return None
    tz = timezone.get_current_timezone()
    # Date-only values (YYYY-MM-DD) are day bounds; parse_datetime would
    # otherwise read them as midnight and exclude the rest of the day.
    if "T" not in raw and " " not in raw:
        parsed_date = parse_date(raw)
        if parsed_date is not None:
            bound = time.max if end_of_day else time.min
            return timezone.make_aware(timezone.datetime.combine(parsed_date, bound), tz)
    parsed_dt = parse_datetime(raw)
    if parsed_dt is not None:
        return timezone.make_aware(parsed_dt, tz) if timezone.is_naive(parsed_dt) else parsed_dt
    parsed_date = parse_date(raw)
    if parsed_date is not None:
        bound = time.max if end_of_day else time.min
        return timezone.make_aware(
            timezone.datetime.combine(parsed_date, bound), tz
        )
    return None


def parse_history_filter(params) -> MeasurementHistoryFilter:
    """Build a filter from GET parameters (``fridge``, ``date_from``, ``date_to``)."""
    fridge_raw = params.get("fridge")
    try:
        fridge_id = int(fridge_raw) if fridge_raw else None
    except (TypeError, ValueError):
        fridge_id = None
    return MeasurementHistoryFilter(
        fridge_id=fridge_id,
        date_from=_parse_bound(params.get("date_from"), end_of_day=False),
        date_to=_parse_bound(params.get("date_to"), end_of_day=True),
    )


class MeasurementHistoryService:
    """Role-scoped measurement queries for the history page and CSV export."""

    def __init__(self, accessible_fridges_fn=accessible_fridges):
        self._accessible_fridges = accessible_fridges_fn

    def queryset_for(self, actor, history_filter: MeasurementHistoryFilter):
        """Measurements visible to ``actor``, newest first, filters applied.

        Visibility is intersected with the actor's accessible fridges, so
        requesting a fridge outside the actor's scope simply yields no
        rows instead of leaking other fridges' measurements.
        """
        queryset = (
            Measurement.objects.filter(fridge__in=self._accessible_fridges(actor))
            .select_related("fridge", "device")
            .order_by("-received_at", "-pk")
        )
        if history_filter.fridge_id is not None:
            queryset = queryset.filter(fridge_id=history_filter.fridge_id)
        if history_filter.date_from is not None:
            queryset = queryset.filter(received_at__gte=history_filter.date_from)
        if history_filter.date_to is not None:
            queryset = queryset.filter(received_at__lte=history_filter.date_to)
        return queryset

    def accessible_fridges_for(self, actor):
        """Fridges the actor may pick in the filter form."""
        return self._accessible_fridges(actor)
