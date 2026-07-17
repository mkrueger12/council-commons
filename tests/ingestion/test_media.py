from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

import httpx
import pytest
from pydantic import HttpUrl

from apps.worker.storage import LocalObjectStore
from packages.ingestion.media import (
    InvalidMediaContentError,
    MediaDownloadConfig,
    MediaDownloader,
    MediaDownloadRequest,
    MediaProbeRequest,
    MediaResponseTooLargeError,
    UnsafeMediaUrlError,
    acquired_media_uri,
)

if TYPE_CHECKING:
    from pathlib import Path

_MP4 = b"\x00\x00\x00\x18ftypmp42" + (b"media" * 20)


def test_acquire_streams_hashes_and_uses_a_content_stable_object_key(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("range") is None
        return httpx.Response(
            200,
            headers={"content-type": "video/mp4", "content-length": str(len(_MP4))},
            content=_MP4,
            request=request,
        )

    store = LocalObjectStore(tmp_path / "objects")
    downloader = MediaDownloader(
        MediaDownloadConfig(allowed_hosts=("media.granicus.test",), max_download_bytes=1024),
        transport=httpx.MockTransport(handler),
    )
    try:
        request = MediaDownloadRequest(
            source_url=HttpUrl("https://media.granicus.test/council/meeting.mp4")
        )
        first = downloader.acquire(request, store)
        second = downloader.acquire(request, store)
    finally:
        downloader.close()

    expected_hash = hashlib.sha256(_MP4).hexdigest()
    assert first == second
    assert first.content_sha256 == expected_hash
    assert first.object_key == f"recordings/sha256/{expected_hash[:2]}/{expected_hash}.mp4"
    assert store.get(acquired_media_uri(first)) == _MP4


@pytest.mark.parametrize(
    "url",
    [
        "http://media.granicus.test/meeting.mp4",
        "https://127.0.0.1/meeting.mp4",
        "https://other.test/meeting.mp4",
        "https://user:secret@media.granicus.test/meeting.mp4",
        "https://media.granicus.test:444/meeting.mp4",
        "https://media.granicus.test/meeting.mp4#fragment",
    ],
)
def test_acquire_rejects_unsafe_urls_before_network_access(tmp_path: Path, url: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"unexpected request to {request.url}")

    downloader = MediaDownloader(
        MediaDownloadConfig(allowed_hosts=("media.granicus.test",)),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(UnsafeMediaUrlError):
            downloader.acquire(
                MediaDownloadRequest(source_url=HttpUrl(url)),
                LocalObjectStore(tmp_path / "objects"),
            )
    finally:
        downloader.close()


def test_acquire_validates_redirect_hosts() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            302,
            headers={"location": "https://attacker.test/private.mp4"},
            request=request,
        )

    downloader = MediaDownloader(
        MediaDownloadConfig(allowed_hosts=("media.granicus.test",)),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(UnsafeMediaUrlError, match="allowlisted"):
            downloader.probe(
                MediaProbeRequest(mp4_url=HttpUrl("https://media.granicus.test/meeting.mp4"))
            )
    finally:
        downloader.close()

    assert attempts == 1


def test_acquire_rejects_declared_or_streamed_oversize_responses(tmp_path: Path) -> None:
    responses = (
        httpx.Response(
            200,
            headers={"content-type": "video/mp4", "content-length": "100"},
            content=_MP4,
        ),
        httpx.Response(200, headers={"content-type": "video/mp4"}, content=_MP4),
    )
    attempt = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempt
        response = responses[attempt]
        attempt += 1
        response.request = request
        return response

    downloader = MediaDownloader(
        MediaDownloadConfig(
            allowed_hosts=("media.granicus.test",),
            max_download_bytes=16,
        ),
        transport=httpx.MockTransport(handler),
    )
    try:
        for _ in responses:
            with pytest.raises(MediaResponseTooLargeError):
                downloader.acquire(
                    MediaDownloadRequest(
                        source_url=HttpUrl("https://media.granicus.test/meeting.mp4")
                    ),
                    LocalObjectStore(tmp_path / "objects"),
                )
    finally:
        downloader.close()


@pytest.mark.parametrize(
    ("content_type", "body"),
    [
        ("text/html", b"<html>access denied</html>"),
        ("video/mp4", b"<!doctype html><html>access denied</html>"),
        ("video/mp4", b'{"error":"denied"}'),
    ],
)
def test_acquire_rejects_html_error_and_wrong_type_bodies(
    tmp_path: Path,
    content_type: str,
    body: bytes,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": content_type},
            content=body,
            request=request,
        )

    downloader = MediaDownloader(
        MediaDownloadConfig(allowed_hosts=("media.granicus.test",)),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(InvalidMediaContentError):
            downloader.acquire(
                MediaDownloadRequest(source_url=HttpUrl("https://media.granicus.test/meeting.mp4")),
                LocalObjectStore(tmp_path / "objects"),
            )
    finally:
        downloader.close()


def test_probe_reads_only_an_mp4_range_hls_manifests_and_one_segment() -> None:
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append((url, request.headers.get("range")))
        if url.endswith("meeting.mp4"):
            return httpx.Response(
                206,
                headers={"content-type": "video/mp4"},
                content=_MP4[:24],
                request=request,
            )
        if url.endswith("master.m3u8"):
            return httpx.Response(
                200,
                headers={"content-type": "application/vnd.apple.mpegurl"},
                content=b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nmedia.m3u8\n",
                request=request,
            )
        if url.endswith("media.m3u8"):
            return httpx.Response(
                200,
                headers={"content-type": "application/x-mpegurl"},
                content=b"#EXTM3U\n#EXTINF:10.0,\nsegment-1.ts\n#EXT-X-ENDLIST\n",
                request=request,
            )
        if url.endswith("segment-1.ts"):
            return httpx.Response(
                206,
                headers={"content-type": "video/mp2t"},
                content=b"segment-prefix",
                request=request,
            )
        pytest.fail(f"unexpected request to {url}")

    downloader = MediaDownloader(
        MediaDownloadConfig(
            allowed_hosts=("stream.granicus.test",),
            max_probe_bytes=32,
        ),
        transport=httpx.MockTransport(handler),
    )
    try:
        result = downloader.probe(
            MediaProbeRequest(
                mp4_url=HttpUrl("https://stream.granicus.test/meeting.mp4"),
                hls_url=HttpUrl("https://stream.granicus.test/master.m3u8"),
            )
        )
    finally:
        downloader.close()

    assert result.mp4_range is not None
    assert result.mp4_range.partial
    assert result.hls_manifest is not None
    assert result.hls_media_manifest is not None
    assert result.hls_segment is not None
    assert result.hls_segment.partial
    assert seen == [
        ("https://stream.granicus.test/meeting.mp4", "bytes=0-31"),
        ("https://stream.granicus.test/master.m3u8", None),
        ("https://stream.granicus.test/media.m3u8", None),
        ("https://stream.granicus.test/segment-1.ts", "bytes=0-31"),
    ]
