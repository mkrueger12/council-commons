from __future__ import annotations

import json
from datetime import date
from typing import TYPE_CHECKING

import httpx
import pytest

from apps.streamlit.client import (
    ApiResponseError,
    ApiUnavailableError,
    ApiValidationError,
    CivicApiClient,
)

if TYPE_CHECKING:
    from collections.abc import Callable


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> CivicApiClient:
    return CivicApiClient(
        base_url="https://api.example.test",
        timeout_seconds=2.0,
        transport=httpx.MockTransport(handler),
    )


def _top_topics_payload() -> dict[str, object]:
    return {
        "corpus_limitation": "San Diego City Council meetings in the available corpus only.",
        "start_date": "2026-06-01",
        "end_date": "2026-06-30",
        "corpus_meeting_count": 4,
        "topics": [
            {
                "canonical_topic": "Housing affordability",
                "description": "Discussion of housing costs and affordability programs.",
                "total_attention": 42.5,
                "total_duration_seconds": 900.0,
                "meeting_count": 3,
            }
        ],
    }


def _evidence_payload() -> dict[str, object]:
    return {
        "transcript_segment_ids": ["segment-1"],
        "excerpt": "Council discussed a housing affordability program.",
        "start_seconds": 65.0,
        "end_seconds": 95.0,
        "relevance": "direct",
        "confidence": 0.9,
        "source_url": "https://example.test/meetings/meeting-1",
        "recording_url": "https://example.test/recordings/meeting-1",
        "recording_timestamp_url": "https://example.test/recordings/meeting-1#t=65",
    }


def test_top_topics_uses_focused_read_route_and_validates_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/v1/topics"
        assert dict(request.url.params) == {
            "start_date": "2026-06-01",
            "end_date": "2026-06-30",
        }
        return httpx.Response(200, json=_top_topics_payload())

    with _client(handler) as client:
        result = client.top_topics(
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 30),
        )

    assert result.topics[0].canonical_topic == "Housing affordability"
    assert result.topics[0].meeting_count == 3
    assert result.corpus_meeting_count == 4


def test_topic_route_encodes_arbitrary_canonical_topic() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/topics/Housing & transit"
        return httpx.Response(
            200,
            json={
                "canonical_topic": "Housing & transit",
                "description": "A combined discussion.",
                "total_attention": 1.0,
                "meeting_count": 0,
                "start_date": "2026-06-01",
                "end_date": "2026-06-30",
                "meetings": [],
            },
        )

    with _client(handler) as client:
        result = client.topic(
            "Housing & transit",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 30),
        )

    assert result.canonical_topic == "Housing & transit"


def test_meeting_response_preserves_transcript_speaker_and_evidence() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/meetings/meeting-1"
        return httpx.Response(
            200,
            json={
                "id": "meeting-1",
                "city": "San Diego",
                "state": "CA",
                "governing_body": "San Diego City Council",
                "title": "Regular meeting",
                "occurred_at": "2026-06-15T12:00:00Z",
                "source_url": "https://example.test/meetings/meeting-1",
                "recording_url": "https://example.test/recordings/meeting-1",
                "agenda_url": None,
                "minutes_url": None,
                "processing_status": "enriched",
                "transcript": {
                    "language": "en-US",
                    "duration_seconds": 1800.0,
                    "segments": [
                        {
                            "id": "segment-1",
                            "sequence": 0,
                            "start_seconds": 65.0,
                            "end_seconds": 95.0,
                            "speaker": {"label": "Council member", "source": "transcription"},
                            "text": "Council discussed a housing affordability program.",
                            "confidence": 0.91,
                        }
                    ],
                },
                "topics": [
                    {
                        "id": "topic-1",
                        "canonical_topic": "Housing affordability",
                        "description": "Discussion of housing costs.",
                        "extracted_labels": ["Housing affordability"],
                        "related_concepts": ["Housing costs"],
                        "attention_score": 4.5,
                        "estimated_duration_seconds": 30.0,
                        "occurrence_count": 1,
                        "evidence": [_evidence_payload()],
                    }
                ],
            },
        )

    with _client(handler) as client:
        result = client.meeting("meeting-1")

    assert result.transcript.segments[0].speaker is not None
    assert result.transcript.segments[0].speaker.label == "Council member"
    assert result.topics[0].evidence[0].start_seconds == 65.0


def test_search_response_retains_transparent_match_reasons() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/search"
        assert dict(request.url.params) == {
            "query": "housing costs",
            "start_date": "2026-06-01",
            "end_date": "2026-06-30",
            "limit": "20",
        }
        return httpx.Response(
            200,
            json={
                "query": "housing costs",
                "start_date": "2026-06-01",
                "end_date": "2026-06-30",
                "limit": 20,
                "total_matches": 1,
                "meeting_count": 1,
                "results": [
                    {
                        "meeting_id": "meeting-1",
                        "topic_id": "topic-1",
                        "canonical_topic": "Housing affordability",
                        "title": "Regular meeting",
                        "occurred_at": "2026-06-15T12:00:00Z",
                        "match_type": "direct",
                        "primary_match_reason": "canonical_topic_match",
                        "match_reasons": [
                            "canonical_topic_match",
                            "transcript_keyword_match",
                        ],
                        "similarity": None,
                        "attention_score": 4.5,
                        "source_url": "https://example.test/meetings/meeting-1",
                        "recording_url": "https://example.test/recordings/meeting-1",
                        "evidence": [_evidence_payload()],
                    }
                ],
            },
        )

    with _client(handler) as client:
        result = client.search(
            "housing costs",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 30),
        )

    assert result.results[0].primary_match_reason.value == "canonical_topic_match"
    assert len(result.results[0].match_reasons) == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"start_date": "2026-06-01", "end_date": "2026-06-30"},
        {
            "start_date": "2026-06-01",
            "end_date": "2026-06-30",
            "topics": [{"canonical_topic": "Housing"}],
        },
        {
            **_top_topics_payload(),
            "unexpected_internal_field": "must not cross the UI boundary",
        },
    ],
)
def test_invalid_api_payload_is_rejected(payload: dict[str, object]) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload))

    with _client(handler) as client, pytest.raises(ApiValidationError, match="could not verify"):
        client.top_topics(start_date=date(2026, 6, 1), end_date=date(2026, 6, 30))


def test_http_failure_does_not_expose_response_body() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="private upstream details")

    with _client(handler) as client, pytest.raises(ApiResponseError) as error:
        client.top_topics(start_date=date(2026, 6, 1), end_date=date(2026, 6, 30))

    assert "private upstream details" not in str(error.value)


def test_transport_failure_becomes_safe_unavailable_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        private_message = "private network details"
        raise httpx.ConnectError(private_message, request=request)

    with _client(handler) as client, pytest.raises(ApiUnavailableError) as error:
        client.top_topics(start_date=date(2026, 6, 1), end_date=date(2026, 6, 30))

    assert "private network details" not in str(error.value)
