from __future__ import annotations

import hashlib
import ipaddress
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, NoReturn, Self, cast
from urllib.parse import urljoin

import httpx
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from packages.persistence.contracts import ObjectKey, ObjectStore, ObjectUri

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType

GRANICUS_MEDIA_HOSTS = (
    "sandiego.granicus.com",
    "archive-video.granicus.com",
    "archive-stream.granicus.com",
)

_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_RETRYABLE_STATUS_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})
_MP4_CONTENT_TYPES = frozenset(
    {"application/mp4", "application/octet-stream", "binary/octet-stream", "video/mp4"}
)
_HLS_CONTENT_TYPES = frozenset(
    {
        "application/mpegurl",
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "audio/mpegurl",
        "audio/x-mpegurl",
        "application/octet-stream",
        "text/plain",
    }
)
_HLS_SEGMENT_CONTENT_TYPES = frozenset(
    {
        "application/octet-stream",
        "audio/aac",
        "audio/mp4",
        "video/mp2t",
        "video/mp4",
    }
)
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_HTML_PREFIXES = (
    b"<!doctype html",
    b"<html",
    b"<head",
    b"<body",
    b"<script",
    b"<title",
)
_ERROR_PREFIXES = (b"<?xml", b"<error", b"access denied", b"forbidden", b"error:")
_MINIMUM_SUCCESS_STATUS = 200
_MAXIMUM_SUCCESS_STATUS = 300
_PARTIAL_CONTENT_STATUS = 206


class MediaBoundaryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class MediaDownloadConfig(MediaBoundaryModel):
    allowed_hosts: tuple[str, ...] = GRANICUS_MEDIA_HOSTS
    timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    max_download_bytes: int = Field(default=2_147_483_648, gt=0)
    max_probe_bytes: int = Field(default=65_536, ge=1, le=1_048_576)
    max_manifest_bytes: int = Field(default=1_048_576, ge=1, le=10_000_000)
    max_redirects: int = Field(default=5, ge=0, le=10)
    max_retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_seconds: float = Field(default=0.25, ge=0.0, le=30.0)

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def normalize_hosts(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            return value
        raw_hosts = cast("list[object] | tuple[object, ...]", value)
        hosts: list[str] = []
        for host in raw_hosts:
            if not isinstance(host, str):
                msg = "allowed media hosts must be strings"
                raise TypeError(msg)
            hosts.append(host.strip().rstrip(".").lower())
        return tuple(hosts)

    @model_validator(mode="after")
    def validate_config(self) -> Self:
        if not self.allowed_hosts:
            msg = "at least one allowed media host is required"
            raise ValueError(msg)
        if any(not host or "/" in host or ":" in host for host in self.allowed_hosts):
            msg = "allowed media hosts must be bare hostnames"
            raise ValueError(msg)
        if len(self.allowed_hosts) != len(set(self.allowed_hosts)):
            msg = "allowed media hosts must be unique"
            raise ValueError(msg)
        return self


class MediaDownloadRequest(MediaBoundaryModel):
    source_url: HttpUrl


class AcquiredMedia(MediaBoundaryModel):
    requested_url: HttpUrl
    final_url: HttpUrl
    object_uri: str
    object_key: str
    content_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    size_bytes: Annotated[int, Field(gt=0)]
    content_type: str
    retry_count: Annotated[int, Field(ge=0)] = 0


class MediaProbeRequest(MediaBoundaryModel):
    mp4_url: HttpUrl | None = None
    hls_url: HttpUrl | None = None

    @model_validator(mode="after")
    def require_media_url(self) -> Self:
        if self.mp4_url is None and self.hls_url is None:
            msg = "a media probe requires an MP4 or HLS URL"
            raise ValueError(msg)
        return self


class MediaProbeObservation(MediaBoundaryModel):
    requested_url: HttpUrl
    final_url: HttpUrl
    status_code: Annotated[int, Field(ge=200, lt=300)]
    content_type: str
    bytes_received: Annotated[int, Field(gt=0)]
    content_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    partial: bool
    retry_count: Annotated[int, Field(ge=0)] = 0


class MediaProbeResult(MediaBoundaryModel):
    mp4_range: MediaProbeObservation | None = None
    hls_manifest: MediaProbeObservation | None = None
    hls_media_manifest: MediaProbeObservation | None = None
    hls_segment: MediaProbeObservation | None = None


class MediaAcquisitionError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        url: str,
        retryable: bool,
        retry_count: int = 0,
    ) -> None:
        super().__init__(message)
        self.url = url
        self.retryable = retryable
        self.retry_count = retry_count


class UnsafeMediaUrlError(MediaAcquisitionError):
    pass


class MediaResponseTooLargeError(MediaAcquisitionError):
    pass


class InvalidMediaContentError(MediaAcquisitionError):
    pass


class MediaHttpStatusError(MediaAcquisitionError):
    def __init__(self, *, url: str, status_code: int, retry_count: int) -> None:
        super().__init__(
            f"media source returned HTTP {status_code}",
            url=url,
            retryable=status_code in _RETRYABLE_STATUS_CODES,
            retry_count=retry_count,
        )
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class _HttpPayload:
    requested_url: str
    final_url: str
    status_code: int
    content_type: str | None
    body: bytes
    partial: bool
    retry_count: int


@dataclass(frozen=True, slots=True)
class _HttpResult:
    status_code: int
    content_type: str | None
    location: str | None
    content_length: int | None
    body: bytes
    truncated: bool


class MediaDownloader:
    """Bounded Granicus media acquisition with validation on every redirect hop."""

    def __init__(
        self,
        config: MediaDownloadConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config or MediaDownloadConfig()
        self._sleep = sleep
        self._client = httpx.Client(
            timeout=httpx.Timeout(self._config.timeout_seconds),
            transport=transport,
            follow_redirects=False,
            headers={"User-Agent": "council-commons-media/1"},
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def validate_url(self, url: str | HttpUrl) -> str:
        raw_url = str(url)
        try:
            parsed = httpx.URL(raw_url)
            host = parsed.host
            port = parsed.port
        except (httpx.InvalidURL, ValueError) as error:
            msg = "media URL is invalid"
            raise UnsafeMediaUrlError(msg, url=raw_url, retryable=False) from error
        if parsed.scheme.lower() != "https":
            self._raise_unsafe("media URL must use HTTPS", raw_url)
        if parsed.username or parsed.password:
            self._raise_unsafe("media URL must not include user information", raw_url)
        if port not in (None, 443):
            self._raise_unsafe("media URL must use the default HTTPS port", raw_url)
        if parsed.fragment:
            self._raise_unsafe("media URL must not include a fragment", raw_url)

        normalized_host = host.rstrip(".").lower()
        try:
            ipaddress.ip_address(normalized_host)
        except ValueError:
            pass
        else:
            self._raise_unsafe("media URL must not use an IP address", raw_url)
        if normalized_host not in self._config.allowed_hosts:
            self._raise_unsafe("media URL host is not allowlisted", raw_url)
        return str(parsed)

    def acquire(
        self,
        request: MediaDownloadRequest,
        object_store: ObjectStore,
    ) -> AcquiredMedia:
        payload = self._fetch(
            str(request.source_url),
            headers=httpx.Headers(),
            max_bytes=self._config.max_download_bytes,
            truncate=False,
        )
        content_type = self._require_content_type(
            payload,
            accepted=_MP4_CONTENT_TYPES,
            description="MP4 recording",
        )
        self._reject_error_body(payload)
        content_sha256 = hashlib.sha256(payload.body).hexdigest()
        key = media_object_key(content_sha256, content_type=content_type)
        stored = object_store.put(key, payload.body, content_type=content_type)
        if stored.content_sha256 != content_sha256 or stored.size_bytes != len(payload.body):
            msg = "object store did not preserve the acquired media bytes"
            raise InvalidMediaContentError(
                msg,
                url=payload.final_url,
                retryable=False,
                retry_count=payload.retry_count,
            )
        return AcquiredMedia(
            requested_url=HttpUrl(payload.requested_url),
            final_url=HttpUrl(payload.final_url),
            object_uri=str(stored.uri),
            object_key=str(stored.key),
            content_sha256=content_sha256,
            size_bytes=stored.size_bytes,
            content_type=content_type,
            retry_count=payload.retry_count,
        )

    def probe(self, request: MediaProbeRequest) -> MediaProbeResult:
        mp4_range = self._probe_mp4(request.mp4_url) if request.mp4_url is not None else None
        hls_manifest: MediaProbeObservation | None = None
        hls_media_manifest: MediaProbeObservation | None = None
        hls_segment: MediaProbeObservation | None = None
        if request.hls_url is not None:
            (
                hls_manifest,
                hls_media_manifest,
                hls_segment,
            ) = self._probe_hls(request.hls_url)
        return MediaProbeResult(
            mp4_range=mp4_range,
            hls_manifest=hls_manifest,
            hls_media_manifest=hls_media_manifest,
            hls_segment=hls_segment,
        )

    def _probe_mp4(self, url: HttpUrl) -> MediaProbeObservation:
        payload = self._fetch(
            str(url),
            headers=httpx.Headers({"Range": f"bytes=0-{self._config.max_probe_bytes - 1}"}),
            max_bytes=self._config.max_probe_bytes,
            truncate=True,
        )
        content_type = self._require_content_type(
            payload,
            accepted=_MP4_CONTENT_TYPES,
            description="MP4 range response",
        )
        self._reject_error_body(payload)
        return self._observation(payload, content_type=content_type, partial=True)

    def _probe_hls(
        self, url: HttpUrl
    ) -> tuple[MediaProbeObservation, MediaProbeObservation | None, MediaProbeObservation]:
        manifest_payload, manifest_text = self._fetch_manifest(str(url))
        manifest_observation = self._observation(
            manifest_payload,
            content_type=self._normalized_content_type(manifest_payload.content_type),
            partial=False,
        )

        media_payload: _HttpPayload | None = None
        media_text = manifest_text
        media_url = manifest_payload.final_url
        if "#EXT-X-STREAM-INF" in manifest_text.upper():
            child_uri = _first_hls_uri_after(manifest_text, "#EXT-X-STREAM-INF")
            media_url = self.validate_url(urljoin(manifest_payload.final_url, child_uri))
            media_payload, media_text = self._fetch_manifest(media_url)
            media_url = media_payload.final_url

        segment_uri = _first_hls_uri_after(media_text, "#EXTINF")
        segment_url = self.validate_url(urljoin(media_url, segment_uri))
        segment_payload = self._fetch(
            segment_url,
            headers=httpx.Headers({"Range": f"bytes=0-{self._config.max_probe_bytes - 1}"}),
            max_bytes=self._config.max_probe_bytes,
            truncate=True,
        )
        segment_type = self._require_content_type(
            segment_payload,
            accepted=_HLS_SEGMENT_CONTENT_TYPES,
            description="HLS segment",
        )
        self._reject_error_body(segment_payload)
        media_observation = (
            self._observation(
                media_payload,
                content_type=self._normalized_content_type(media_payload.content_type),
                partial=False,
            )
            if media_payload is not None
            else None
        )
        return (
            manifest_observation,
            media_observation,
            self._observation(segment_payload, content_type=segment_type, partial=True),
        )

    def _fetch_manifest(self, url: str) -> tuple[_HttpPayload, str]:
        payload = self._fetch(
            url,
            headers=httpx.Headers(),
            max_bytes=self._config.max_manifest_bytes,
            truncate=False,
        )
        content_type = self._normalized_content_type(payload.content_type)
        if content_type not in _HLS_CONTENT_TYPES:
            msg = f"HLS manifest returned disallowed content type: {content_type}"
            raise InvalidMediaContentError(
                msg,
                url=payload.final_url,
                retryable=False,
                retry_count=payload.retry_count,
            )
        self._reject_error_body(payload)
        try:
            text = payload.body.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            msg = "HLS manifest was not valid UTF-8"
            raise InvalidMediaContentError(
                msg,
                url=payload.final_url,
                retryable=False,
                retry_count=payload.retry_count,
            ) from error
        if not text.lstrip().upper().startswith("#EXTM3U"):
            msg = "HLS response did not contain an EXTM3U manifest"
            raise InvalidMediaContentError(
                msg,
                url=payload.final_url,
                retryable=False,
                retry_count=payload.retry_count,
            )
        return payload, text

    def _fetch(
        self,
        url: str,
        *,
        headers: httpx.Headers,
        max_bytes: int,
        truncate: bool,
    ) -> _HttpPayload:
        requested_url = self.validate_url(url)
        current_url = requested_url
        total_retries = 0
        for redirect_count in range(self._config.max_redirects + 1):
            result, retry_count = self._request_with_retries(
                current_url,
                headers=headers,
                max_bytes=max_bytes,
                truncate=truncate,
            )
            total_retries += retry_count
            if result.status_code not in _REDIRECT_STATUS_CODES:
                return _HttpPayload(
                    requested_url=requested_url,
                    final_url=current_url,
                    status_code=result.status_code,
                    content_type=result.content_type,
                    body=result.body,
                    partial=result.truncated or result.status_code == _PARTIAL_CONTENT_STATUS,
                    retry_count=total_retries,
                )
            if redirect_count == self._config.max_redirects:
                msg = "media source exceeded the redirect limit"
                raise MediaAcquisitionError(
                    msg,
                    url=current_url,
                    retryable=False,
                    retry_count=total_retries,
                )
            if result.location is None:
                msg = "media redirect omitted the Location header"
                raise MediaAcquisitionError(
                    msg,
                    url=current_url,
                    retryable=False,
                    retry_count=total_retries,
                )
            current_url = self.validate_url(urljoin(current_url, result.location))
        msg = "unreachable media redirect state"
        raise RuntimeError(msg)

    def _request_with_retries(
        self,
        url: str,
        *,
        headers: httpx.Headers,
        max_bytes: int,
        truncate: bool,
    ) -> tuple[_HttpResult, int]:
        for attempt in range(self._config.max_retries + 1):
            try:
                result = self._request_once(
                    url,
                    headers=headers,
                    max_bytes=max_bytes,
                    truncate=truncate,
                )
            except httpx.RequestError as error:
                if attempt < self._config.max_retries:
                    self._backoff(attempt)
                    continue
                msg = f"media request failed: {type(error).__name__}"
                raise MediaAcquisitionError(
                    msg,
                    url=url,
                    retryable=True,
                    retry_count=attempt,
                ) from error

            if result.status_code in _RETRYABLE_STATUS_CODES and attempt < self._config.max_retries:
                self._backoff(attempt)
                continue
            is_success = _MINIMUM_SUCCESS_STATUS <= result.status_code < _MAXIMUM_SUCCESS_STATUS
            if not is_success and result.status_code not in _REDIRECT_STATUS_CODES:
                raise MediaHttpStatusError(
                    url=url,
                    status_code=result.status_code,
                    retry_count=attempt,
                )
            return result, attempt
        msg = "unreachable media retry state"
        raise RuntimeError(msg)

    def _request_once(
        self,
        url: str,
        *,
        headers: httpx.Headers,
        max_bytes: int,
        truncate: bool,
    ) -> _HttpResult:
        with self._client.stream("GET", url, headers=headers) as response:
            content_length = _content_length(response.headers.get("content-length"), url=url)
            is_success = _MINIMUM_SUCCESS_STATUS <= response.status_code < _MAXIMUM_SUCCESS_STATUS
            if (
                is_success
                and content_length is not None
                and content_length > max_bytes
                and not truncate
            ):
                msg = "media response exceeded the configured byte limit"
                raise MediaResponseTooLargeError(msg, url=url, retryable=False)

            body = bytearray()
            was_truncated = False
            if is_success:
                for chunk in response.iter_bytes(chunk_size=min(65_536, max_bytes)):
                    remaining = max_bytes - len(body)
                    if len(chunk) <= remaining:
                        body.extend(chunk)
                        continue
                    if truncate:
                        body.extend(chunk[:remaining])
                        was_truncated = True
                        break
                    msg = "media response exceeded the configured byte limit"
                    raise MediaResponseTooLargeError(msg, url=url, retryable=False)
                if not body:
                    msg = "media response body was empty"
                    raise InvalidMediaContentError(msg, url=url, retryable=False)
            return _HttpResult(
                status_code=response.status_code,
                content_type=response.headers.get("content-type"),
                location=response.headers.get("location"),
                content_length=content_length,
                body=bytes(body),
                truncated=was_truncated,
            )

    def _require_content_type(
        self,
        payload: _HttpPayload,
        *,
        accepted: frozenset[str],
        description: str,
    ) -> str:
        content_type = self._normalized_content_type(payload.content_type)
        if content_type not in accepted:
            msg = f"{description} returned disallowed content type: {content_type}"
            raise InvalidMediaContentError(
                msg,
                url=payload.final_url,
                retryable=False,
                retry_count=payload.retry_count,
            )
        return content_type

    @staticmethod
    def _normalized_content_type(value: str | None) -> str:
        return value.split(";", maxsplit=1)[0].strip().lower() if value is not None else "missing"

    @staticmethod
    def _reject_error_body(payload: _HttpPayload) -> None:
        prefix = payload.body[:512].lstrip().lower()
        json_error = prefix.startswith(b"{") and (b'"error"' in prefix or b'"message"' in prefix)
        if prefix.startswith(_HTML_PREFIXES) or prefix.startswith(_ERROR_PREFIXES) or json_error:
            msg = "media source returned an HTML or error body"
            raise InvalidMediaContentError(
                msg,
                url=payload.final_url,
                retryable=False,
                retry_count=payload.retry_count,
            )

    @staticmethod
    def _observation(
        payload: _HttpPayload,
        *,
        content_type: str,
        partial: bool,
    ) -> MediaProbeObservation:
        return MediaProbeObservation(
            requested_url=HttpUrl(payload.requested_url),
            final_url=HttpUrl(payload.final_url),
            status_code=payload.status_code,
            content_type=content_type,
            bytes_received=len(payload.body),
            content_sha256=hashlib.sha256(payload.body).hexdigest(),
            partial=partial or payload.partial,
            retry_count=payload.retry_count,
        )

    def _backoff(self, attempt: int) -> None:
        self._sleep(self._config.retry_backoff_seconds * (2**attempt))

    @staticmethod
    def _raise_unsafe(message: str, url: str) -> NoReturn:
        raise UnsafeMediaUrlError(message, url=url, retryable=False)


SecureMediaDownloader = MediaDownloader


def media_object_key(content_sha256: str, *, content_type: str) -> ObjectKey:
    digest = content_sha256.lower()
    if _SHA256_PATTERN.fullmatch(digest) is None:
        msg = "media content hash must be a SHA-256 digest"
        raise ValueError(msg)
    if content_type not in _MP4_CONTENT_TYPES:
        msg = "only validated MP4 media can be persisted as a recording"
        raise ValueError(msg)
    return ObjectKey(f"recordings/sha256/{digest[:2]}/{digest}.mp4")


def _content_length(value: str | None, *, url: str) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
    except ValueError as error:
        msg = "media response contained an invalid Content-Length"
        raise InvalidMediaContentError(msg, url=url, retryable=False) from error
    if parsed < 0:
        msg = "media response contained a negative Content-Length"
        raise InvalidMediaContentError(msg, url=url, retryable=False)
    return parsed


def _first_hls_uri_after(manifest: str, marker: str) -> str:
    lines = tuple(line.strip() for line in manifest.splitlines())
    for index, line in enumerate(lines):
        if not line.upper().startswith(marker):
            continue
        for candidate in lines[index + 1 :]:
            if candidate and not candidate.startswith("#"):
                return candidate
    msg = f"HLS manifest did not contain a URI after {marker}"
    raise InvalidMediaContentError(msg, url="hls-manifest", retryable=False)


def acquired_media_uri(value: AcquiredMedia) -> ObjectUri:
    return ObjectUri(value.object_uri)
