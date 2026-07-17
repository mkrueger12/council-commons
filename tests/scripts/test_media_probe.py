from __future__ import annotations

from datetime import UTC, datetime
from io import StringIO

import httpx
import pytest

from packages.ingestion import MediaHttpStatusError
from scripts.media_probe import (
    MAX_MANIFEST_BYTES,
    MAX_PROBE_BYTES,
    MediaProbeRunner,
    ProbeErrorResult,
    ProbeRequest,
    ProbeSuccess,
    main,
)

TIMESTAMP = datetime(2026, 7, 16, 12, tzinfo=UTC)
PLAYER_URL = "https://sandiego.granicus.com/MediaPlayer.php?view_id=3&clip_id=9475"
CANONICAL_PLAYER_URL = "https://sandiego.granicus.com/player/clip/9475?view_id=3&redirect=true"
MP4_URL = "https://archive-video.granicus.com/sandiego/meeting.mp4"
HLS_URL = "https://archive-stream.granicus.com/sandiego/master.m3u8"


def test_default_clip_resolves_player_and_runs_only_bounded_media_probes() -> None:
    source_requests: list[str] = []
    media_requests: list[tuple[str, str | None]] = []

    def source_handler(request: httpx.Request) -> httpx.Response:
        source_requests.append(str(request.url))
        if str(request.url) == PLAYER_URL:
            return httpx.Response(
                302,
                headers={"location": CANONICAL_PLAYER_URL},
                request=request,
            )
        player = (
            f'<video><source src="{MP4_URL}" type="video/mp4">'
            f'<source src="{HLS_URL}" type="application/x-mpegURL"></video>'
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=player.encode(),
            request=request,
        )

    def media_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        media_requests.append((url, request.headers.get("range")))
        if url == MP4_URL:
            return httpx.Response(
                206,
                headers={"content-type": "video/mp4"},
                content=b"mp4-prefix",
                request=request,
            )
        if url == HLS_URL:
            return httpx.Response(
                200,
                headers={"content-type": "application/vnd.apple.mpegurl"},
                content=b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nmedia.m3u8\n",
                request=request,
            )
        if url.endswith("/media.m3u8"):
            return httpx.Response(
                200,
                headers={"content-type": "application/x-mpegurl"},
                content=b"#EXTM3U\n#EXTINF:10.0,\nsegment-1.ts\n#EXT-X-ENDLIST\n",
                request=request,
            )
        if url.endswith("/segment-1.ts"):
            return httpx.Response(
                206,
                headers={"content-type": "video/mp2t"},
                content=b"segment-prefix",
                request=request,
            )
        pytest.fail(f"unexpected media request to {url}")

    output = StringIO()
    exit_code = main(
        (),
        runner=MediaProbeRunner(
            source_transport=httpx.MockTransport(source_handler),
            media_transport=httpx.MockTransport(media_handler),
        ),
        clock=lambda: TIMESTAMP,
        output=output,
    )

    result = ProbeSuccess.model_validate_json(output.getvalue())
    assert exit_code == 0
    assert result.timestamp == TIMESTAMP
    assert result.clip == "9475"
    assert str(result.urls.player_url) == CANONICAL_PLAYER_URL
    assert result.observations.mp4_range is not None
    assert result.observations.hls_manifest is not None
    assert result.observations.hls_media_manifest is not None
    assert result.observations.hls_segment is not None
    assert source_requests == [PLAYER_URL, CANONICAL_PLAYER_URL]
    assert media_requests == [
        (MP4_URL, f"bytes=0-{MAX_PROBE_BYTES - 1}"),
        (HLS_URL, None),
        ("https://archive-stream.granicus.com/sandiego/media.m3u8", None),
        (
            "https://archive-stream.granicus.com/sandiego/segment-1.ts",
            f"bytes=0-{MAX_PROBE_BYTES - 1}",
        ),
    ]
    assert result.observations.hls_manifest.bytes_received < MAX_MANIFEST_BYTES


def test_explicit_url_bypasses_player_resolution() -> None:
    def source_handler(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"unexpected player request to {request.url}")

    def media_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == MP4_URL
        assert request.headers["range"] == f"bytes=0-{MAX_PROBE_BYTES - 1}"
        return httpx.Response(
            206,
            headers={"content-type": "video/mp4"},
            content=b"mp4-prefix",
            request=request,
        )

    output = StringIO()
    exit_code = main(
        ("--mp4-url", MP4_URL),
        runner=MediaProbeRunner(
            source_transport=httpx.MockTransport(source_handler),
            media_transport=httpx.MockTransport(media_handler),
        ),
        clock=lambda: TIMESTAMP,
        output=output,
    )

    result = ProbeSuccess.model_validate_json(output.getvalue())
    assert exit_code == 0
    assert result.clip is None
    assert result.urls.player_url is None
    assert str(result.urls.mp4_url) == MP4_URL
    assert result.observations.mp4_range is not None
    assert result.observations.hls_manifest is None


def test_media_failure_emits_safe_retryable_json_and_nonzero_exit() -> None:
    class FailingRunner:
        def __call__(self, request: ProbeRequest, *, timestamp: datetime) -> ProbeSuccess:
            del request, timestamp
            raise MediaHttpStatusError(
                url="https://archive-video.granicus.com/meeting.mp4?token=do-not-log",
                status_code=503,
                retry_count=2,
            )

    output = StringIO()
    exit_code = main(
        ("--mp4-url", MP4_URL),
        runner=FailingRunner(),
        clock=lambda: TIMESTAMP,
        output=output,
    )

    raw_output = output.getvalue()
    result = ProbeErrorResult.model_validate_json(raw_output)
    assert exit_code == 1
    assert result.status == "error"
    assert result.error == "media_request_failed"
    assert result.status_code == 503
    assert result.retryable
    assert "do-not-log" not in raw_output
    assert MP4_URL not in raw_output


def test_invalid_arguments_emit_safe_json_without_running_probe() -> None:
    class UnexpectedRunner:
        def __call__(self, request: ProbeRequest, *, timestamp: datetime) -> ProbeSuccess:
            del request, timestamp
            pytest.fail("invalid arguments must not run the probe")

    output = StringIO()
    exit_code = main(
        ("--unknown", "do-not-log"),
        runner=UnexpectedRunner(),
        clock=lambda: TIMESTAMP,
        output=output,
    )

    raw_output = output.getvalue()
    result = ProbeErrorResult.model_validate_json(raw_output)
    assert exit_code == 2
    assert result.error == "invalid_arguments"
    assert not result.retryable
    assert "do-not-log" not in raw_output
