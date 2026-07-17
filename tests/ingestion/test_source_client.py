from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from packages.ingestion.source_client import (
    SourceClientConfig,
    SourceHttpClient,
    SourceResponseTooLargeError,
    UnsafeSourceUrlError,
)

NOW = datetime(2026, 7, 16, 12, tzinfo=UTC)


def test_client_retries_transport_and_retryable_status_failures() -> None:
    attempts = 0
    delays: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            msg = "timed out"
            raise httpx.ReadTimeout(msg, request=request)
        if attempts == 2:
            return httpx.Response(503, request=request)
        return httpx.Response(
            200,
            headers={"content-type": "application/xml; charset=utf-8"},
            content=b"<rss />",
            request=request,
        )

    client = SourceHttpClient(
        SourceClientConfig(
            allowed_hosts=("source.test",),
            max_retries=2,
            retry_backoff_seconds=0.1,
        ),
        transport=httpx.MockTransport(handler),
        sleep=delays.append,
        clock=lambda: NOW,
    )
    try:
        document = client.get("https://source.test/feed.xml")
    finally:
        client.close()

    assert document.body == b"<rss />"
    assert document.retry_count == 2
    assert attempts == 3
    assert delays == [0.1, 0.2]


@pytest.mark.parametrize(
    "url",
    [
        "http://source.test/feed.xml",
        "https://127.0.0.1/feed.xml",
        "https://evil.test/feed.xml",
        "https://user:secret@source.test/feed.xml",
        "https://source.test:444/feed.xml",
        "https://source.test/feed.xml#fragment",
    ],
)
def test_client_rejects_unsafe_urls_before_request(url: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"unexpected request to {request.url}")

    client = SourceHttpClient(
        SourceClientConfig(allowed_hosts=("source.test",)),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(UnsafeSourceUrlError):
            client.get(url)
    finally:
        client.close()


def test_client_validates_every_redirect_hop() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            302,
            headers={"location": "http://127.0.0.1/latest/meta-data"},
            request=request,
        )

    client = SourceHttpClient(
        SourceClientConfig(allowed_hosts=("source.test",)),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(UnsafeSourceUrlError):
            client.get("https://source.test/feed.xml")
    finally:
        client.close()

    assert attempts == 1


def test_client_stops_reading_oversized_responses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"12345", request=request)

    client = SourceHttpClient(
        SourceClientConfig(allowed_hosts=("source.test",), max_response_bytes=4),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(SourceResponseTooLargeError):
            client.get("https://source.test/feed.xml")
    finally:
        client.close()
