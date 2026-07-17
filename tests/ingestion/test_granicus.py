from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from pydantic import HttpUrl

from packages.civic_domain.models import MeetingId
from packages.ingestion.contracts import MeetingSourceAdapter
from packages.ingestion.granicus import (
    GRANICUS_ARCHIVE_URL,
    GRANICUS_VIDEO_RSS_URL,
    SAN_DIEGO_SOURCE_HOSTS,
    SanDiegoGranicusAdapter,
    parse_granicus_archive,
    parse_granicus_player,
    parse_granicus_video_rss,
    vtt_has_text_cues,
)
from packages.ingestion.source_client import SourceClientConfig, SourceDocument, SourceHttpClient

if TYPE_CHECKING:
    from collections.abc import Callable

FIXTURES = Path(__file__).parents[2] / "evaluations" / "fixtures" / "sources"
OBSERVED_AT = datetime(2026, 7, 16, 12, tzinfo=UTC)


def _fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _document(name: str, url: str) -> SourceDocument:
    return SourceDocument(
        requested_url=HttpUrl(url),
        final_url=HttpUrl(url),
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=_fixture_bytes(name),
        fetched_at=OBSERVED_AT,
    )


def test_fixture_parsers_capture_stable_ids_dates_and_player_metadata() -> None:
    rss = parse_granicus_video_rss(
        _document("san_diego_granicus_video_rss.xml", GRANICUS_VIDEO_RSS_URL)
    )
    archive = parse_granicus_archive(
        _document("san_diego_granicus_archive.html", GRANICUS_ARCHIVE_URL)
    )
    player = parse_granicus_player(
        _document(
            "san_diego_granicus_player_9475.html",
            "https://sandiego.granicus.com/MediaPlayer.php?view_id=3&clip_id=9475",
        )
    )

    assert [record.clip_id for record in rss.records] == ["9475", "9410", "9360", "9998"]
    assert rss.records[1].occurred_at.isoformat() == "1997-11-18T16:00:00-08:00"
    assert rss.records[1].date_source == "embedded_title"
    assert [issue.clip_id for issue in rss.issues] == ["9999"]
    assert [record.clip_id for record in archive.records] == ["9475", "9410", "9000"]
    assert archive.records[0].duration_seconds == 16_380
    assert [issue.clip_id for issue in archive.issues] == ["9997"]
    assert player.title == "Tuesday Agenda Revised Added S500-S511"
    assert player.media_id == "a5a3b37a-3093-4a2f-95e0-80ec2e5a8b1f"
    assert str(player.caption_url) == "https://sandiego.granicus.com/videos/9475/captions.vtt"
    assert [point.uid for point in player.agenda_points] == [
        "4e772011-b79c-430b-bab1-056cfb32596a",
        "e6031d4b-278a-40ab-bba6-daddb027fd74",
    ]


def test_vtt_requires_a_nonempty_text_cue() -> None:
    assert vtt_has_text_cues(_fixture_text("san_diego_granicus_captions_9475.vtt"))
    assert not vtt_has_text_cues(_fixture_text("san_diego_granicus_captions_9410.vtt"))


def test_adapter_deduplicates_filters_and_isolates_record_failures() -> None:
    player_9000_attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal player_9000_attempts
        url = str(request.url)
        responses: dict[str, Callable[[], httpx.Response]] = {
            GRANICUS_VIDEO_RSS_URL: lambda: _response_fixture(
                request, "san_diego_granicus_video_rss.xml", "application/rss+xml"
            ),
            GRANICUS_ARCHIVE_URL: lambda: _response_fixture(
                request, "san_diego_granicus_archive.html", "text/html"
            ),
            "https://sandiego.granicus.com/MediaPlayer.php?view_id=3&clip_id=9475": (
                lambda: _response_fixture(
                    request, "san_diego_granicus_player_9475.html", "text/html"
                )
            ),
            "https://sandiego.granicus.com/MediaPlayer.php?view_id=3&clip_id=9410": (
                lambda: _response_fixture(
                    request, "san_diego_granicus_player_9410.html", "text/html"
                )
            ),
            "https://sandiego.granicus.com/videos/9475/captions.vtt": (
                lambda: _response_fixture(
                    request, "san_diego_granicus_captions_9475.vtt", "text/vtt"
                )
            ),
            "https://sandiego.granicus.com/videos/9410/captions.vtt": (
                lambda: _response_fixture(
                    request, "san_diego_granicus_captions_9410.vtt", "text/vtt"
                )
            ),
            "https://sandiego.granicus.com/AgendaViewer.php?view_id=3&clip_id=9475": (
                lambda: httpx.Response(
                    302,
                    headers={
                        "location": (
                            "https://onbase.sandiego.gov/OnBaseAgendaOnline/"
                            "Documents/ViewDocument/9475"
                        )
                    },
                    request=request,
                )
            ),
            "https://onbase.sandiego.gov/OnBaseAgendaOnline/Documents/ViewDocument/9475": (
                lambda: httpx.Response(200, request=request)
            ),
        }
        if url == "https://sandiego.granicus.com/MediaPlayer.php?view_id=3&clip_id=9000":
            player_9000_attempts += 1
            return httpx.Response(503, request=request)
        response = responses.get(url)
        if response is None:
            msg = f"unexpected request to {url}"
            raise AssertionError(msg)
        return response()

    client = SourceHttpClient(
        SourceClientConfig(
            allowed_hosts=SAN_DIEGO_SOURCE_HOSTS,
            max_retries=1,
            retry_backoff_seconds=0,
        ),
        transport=httpx.MockTransport(handler),
        sleep=lambda _delay: None,
        clock=lambda: OBSERVED_AT,
    )
    adapter = SanDiegoGranicusAdapter(client)
    try:
        assert isinstance(adapter, MeetingSourceAdapter)
        first = adapter.discover(observed_at=OBSERVED_AT)
        second = adapter.discover(observed_at=OBSERVED_AT)
    finally:
        client.close()

    expected_ids = {
        MeetingId("san-diego-city-council:granicus:9475"),
        MeetingId("san-diego-city-council:granicus:9410"),
        MeetingId("san-diego-city-council:granicus:9000"),
    }
    assert {meeting.id for meeting in first.meetings} == expected_ids
    assert [meeting.id for meeting in first.meetings] == [meeting.id for meeting in second.meetings]
    assert player_9000_attempts == 4

    current = next(meeting for meeting in first.meetings if str(meeting.id).endswith("9475"))
    historical = next(meeting for meeting in first.meetings if str(meeting.id).endswith("9410"))
    archive_only = next(meeting for meeting in first.meetings if str(meeting.id).endswith("9000"))
    assert current.agenda_url == HttpUrl(
        "https://onbase.sandiego.gov/OnBaseAgendaOnline/Documents/ViewDocument/9475"
    )
    assert current.caption_url == HttpUrl("https://sandiego.granicus.com/videos/9475/captions.vtt")
    assert current.recordings[0].duration_seconds == 16_380
    assert any(
        attribute.name == "agenda_item_uids"
        for provenance in current.provenance
        for attribute in provenance.attributes
    )
    assert historical.occurred_at.year == 1997
    assert historical.caption_url is None
    assert archive_only.recording_url == HttpUrl(
        "https://archive-video.granicus.com/sandiego/"
        "sandiego_11111111-2222-4333-8444-555555555555.mp4"
    )
    assert archive_only.occurred_at.year == 1994
    assert archive_only.agenda_url is None
    assert len(first.failures) == 5
    assert any(
        failure.meeting_id == archive_only.id and failure.retryable for failure in first.failures
    )
    assert all(meeting.governing_body == "San Diego City Council" for meeting in first.meetings)


def _response_fixture(
    request: httpx.Request,
    fixture_name: str,
    content_type: str,
) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"content-type": f"{content_type}; charset=utf-8"},
        content=_fixture_bytes(fixture_name),
        request=request,
    )
