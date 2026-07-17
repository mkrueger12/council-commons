from datetime import date

from apps.streamlit.routing import (
    View,
    route_from_query,
    route_query,
    route_url,
    search_route,
    topic_route,
)


def test_topic_route_constructs_encoded_query_with_date_window() -> None:
    route = topic_route(
        "Housing & tenant protections",
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 30),
    )

    assert route_query(route) == {
        "view": "topic",
        "start": "2026-06-01",
        "end": "2026-06-30",
        "topic": "Housing & tenant protections",
    }
    assert route_url(route) == (
        "?view=topic&start=2026-06-01&end=2026-06-30&topic=Housing+%26+tenant+protections"
    )


def test_search_route_round_trips_from_query_params() -> None:
    original = search_route(
        "housing affordability",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )

    parsed = route_from_query(route_query(original), today=date(2026, 7, 1))

    assert parsed == original


def test_invalid_or_incomplete_route_returns_safe_home_route() -> None:
    route = route_from_query(
        {"view": "meeting", "start": "not-a-date", "end": "2026-01-01"},
        today=date(2026, 7, 16),
    )

    assert route.view is View.HOME
    assert route.start_date == date(2026, 6, 17)
    assert route.end_date == date(2026, 7, 16)
