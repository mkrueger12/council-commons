from __future__ import annotations

from typing import TYPE_CHECKING

from apps.streamlit.models import MatchReason, Relevance

if TYPE_CHECKING:
    from datetime import date

CORPUS_LIMITATION = (
    "Council Commons currently covers the available San Diego City Council meeting corpus only. "
    "It does not represent all San Diego government activity, public opinion, or the priorities "
    "of all San Diego residents."
)

SEARCH_REASON_EXPLANATIONS: dict[MatchReason, str] = {
    MatchReason.DIRECT: "Direct match: the discussion uses the searched topic as its main label.",
    MatchReason.CANONICAL_TOPIC: (
        "Canonical-topic match: the wording differs, but it was normalized to the searched topic."
    ),
    MatchReason.RELATED_CONCEPT: (
        "Related concept: the discussion is semantically connected, but is not the same topic."
    ),
    MatchReason.TRANSCRIPT_KEYWORD: (
        "Transcript keyword: the exact words appear in supporting transcript evidence."
    ),
}


def format_timestamp(seconds: float | None) -> str:
    if seconds is None:
        return "Timestamp unavailable"
    rounded_seconds = max(0, round(seconds))
    hours, remainder = divmod(rounded_seconds, 3600)
    minutes, display_seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{display_seconds:02d}"
    return f"{minutes:02d}:{display_seconds:02d}"


def format_timestamp_range(start_seconds: float | None, end_seconds: float | None) -> str:
    if start_seconds is None:
        return "Timestamp unavailable"
    start = format_timestamp(start_seconds)
    if end_seconds is None or end_seconds == start_seconds:
        return start
    return f"{start} - {format_timestamp(end_seconds)}"


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "Duration unavailable"
    total_minutes = round(seconds / 60)
    if total_minutes < 1:
        return "Less than 1 minute"
    hours, minutes = divmod(total_minutes, 60)
    if not hours:
        return f"{minutes} min"
    if not minutes:
        return f"{hours} hr"
    return f"{hours} hr {minutes} min"


def format_date_range(start_date: date, end_date: date) -> str:
    if start_date.year == end_date.year:
        return f"{start_date:%b %-d} - {end_date:%b %-d, %Y}"
    return f"{start_date:%b %-d, %Y} - {end_date:%b %-d, %Y}"


def format_attention(score: float) -> str:
    return f"{score:,.1f} points"


def relevance_label(relevance: Relevance) -> str:
    if relevance is Relevance.DIRECT:
        return "Direct discussion"
    return "Related discussion"


def search_reason_label(reason: MatchReason) -> str:
    labels = {
        MatchReason.DIRECT: "Direct match",
        MatchReason.CANONICAL_TOPIC: "Canonical-topic match",
        MatchReason.RELATED_CONCEPT: "Related concept",
        MatchReason.TRANSCRIPT_KEYWORD: "Transcript keyword match",
    }
    return labels[reason]
