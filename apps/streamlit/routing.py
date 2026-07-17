from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from urllib.parse import urlencode

DEFAULT_WINDOW_DAYS = 30


class View(StrEnum):
    HOME = "home"
    TOPIC = "topic"
    MEETING = "meeting"
    SEARCH = "search"


@dataclass(frozen=True, slots=True)
class Route:
    view: View
    start_date: date
    end_date: date
    topic: str | None = None
    meeting_id: str | None = None
    query: str | None = None


QueryValue = str | Sequence[str]


def default_date_range(today: date | None = None) -> tuple[date, date]:
    end_date = today or datetime.now(tz=UTC).date()
    return end_date - timedelta(days=DEFAULT_WINDOW_DAYS - 1), end_date


def route_from_query(
    params: Mapping[str, QueryValue],
    *,
    today: date | None = None,
) -> Route:
    default_start, default_end = default_date_range(today)
    start_date = _parse_date(_first(params, "start")) or default_start
    end_date = _parse_date(_first(params, "end")) or default_end
    if end_date < start_date:
        start_date, end_date = default_start, default_end

    try:
        view = View(_first(params, "view") or View.HOME)
    except ValueError:
        view = View.HOME

    topic = _clean(_first(params, "topic"))
    meeting_id = _clean(_first(params, "meeting"))
    query = _clean(_first(params, "q"))
    if view is View.TOPIC and topic is None:
        view = View.HOME
    if view is View.MEETING and meeting_id is None:
        view = View.HOME
    if view is View.SEARCH and query is None:
        view = View.HOME

    return Route(
        view=view,
        start_date=start_date,
        end_date=end_date,
        topic=topic,
        meeting_id=meeting_id,
        query=query,
    )


def route_query(route: Route) -> dict[str, str]:
    query = {
        "view": route.view.value,
        "start": route.start_date.isoformat(),
        "end": route.end_date.isoformat(),
    }
    if route.topic is not None:
        query["topic"] = route.topic
    if route.meeting_id is not None:
        query["meeting"] = route.meeting_id
    if route.query is not None:
        query["q"] = route.query
    return query


def route_url(route: Route) -> str:
    return f"?{urlencode(route_query(route))}"


def home_route(*, start_date: date, end_date: date) -> Route:
    return Route(view=View.HOME, start_date=start_date, end_date=end_date)


def topic_route(topic: str, *, start_date: date, end_date: date) -> Route:
    return Route(view=View.TOPIC, start_date=start_date, end_date=end_date, topic=topic)


def meeting_route(meeting_id: str, *, start_date: date, end_date: date) -> Route:
    return Route(
        view=View.MEETING,
        start_date=start_date,
        end_date=end_date,
        meeting_id=meeting_id,
    )


def search_route(query: str, *, start_date: date, end_date: date) -> Route:
    return Route(
        view=View.SEARCH,
        start_date=start_date,
        end_date=end_date,
        query=query.strip(),
    )


def _first(params: Mapping[str, QueryValue], key: str) -> str | None:
    value = params.get(key)
    if isinstance(value, str):
        return value
    if value:
        return value[0]
    return None


def _parse_date(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None
