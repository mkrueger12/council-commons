from __future__ import annotations

import hashlib
import ipaddress
import re
import time
from dataclasses import dataclass
from datetime import datetime  # noqa: TC003 - Pydantic resolves this runtime annotation.
from typing import TYPE_CHECKING, NoReturn, Self, cast

import httpx
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from packages.civic_domain.models import utc_now

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType

_RETRYABLE_STATUS_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_CHARSET_PATTERN = re.compile(r"charset\s*=\s*[\"']?([^;\s\"']+)", re.IGNORECASE)
_MINIMUM_SUCCESS_STATUS = 200
_MAXIMUM_SUCCESS_STATUS = 300


class SourceBoundaryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class SourceClientConfig(SourceBoundaryModel):
    allowed_hosts: tuple[str, ...]
    timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    max_retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_seconds: float = Field(default=0.25, ge=0.0, le=30.0)
    max_redirects: int = Field(default=5, ge=0, le=10)
    max_response_bytes: int = Field(default=10_000_000, gt=0, le=100_000_000)

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def normalize_hosts(cls, value: object) -> object:
        if isinstance(value, list):
            hosts = cast("list[object]", value)
        elif isinstance(value, tuple):
            hosts = cast("tuple[object, ...]", value)
        else:
            return value
        normalized: list[str] = []
        for host in hosts:
            if not isinstance(host, str):
                msg = "allowed source hosts must be strings"
                raise TypeError(msg)
            normalized.append(host.strip().rstrip(".").lower())
        return tuple(normalized)

    @model_validator(mode="after")
    def validate_hosts(self) -> SourceClientConfig:
        if not self.allowed_hosts:
            msg = "at least one allowed source host is required"
            raise ValueError(msg)
        if any(not host or ":" in host or "/" in host for host in self.allowed_hosts):
            msg = "allowed source hosts must be bare hostnames"
            raise ValueError(msg)
        if len(set(self.allowed_hosts)) != len(self.allowed_hosts):
            msg = "allowed source hosts must be unique"
            raise ValueError(msg)
        return self


class SourceDocument(SourceBoundaryModel):
    requested_url: HttpUrl
    final_url: HttpUrl
    status_code: int = Field(ge=200, lt=300)
    content_type: str | None = None
    body: bytes
    fetched_at: datetime
    retry_count: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def require_timezone(self) -> SourceDocument:
        if self.fetched_at.tzinfo is None:
            msg = "fetched_at must be timezone-aware"
            raise ValueError(msg)
        return self

    @property
    def content_sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()

    def text(self) -> str:
        encoding = "utf-8"
        if self.content_type is not None:
            match = _CHARSET_PATTERN.search(self.content_type)
            if match is not None:
                encoding = match.group(1)
        try:
            return self.body.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            return self.body.decode("utf-8", errors="replace")


class ResolvedSourceUrl(SourceBoundaryModel):
    requested_url: HttpUrl
    final_url: HttpUrl
    status_code: int = Field(ge=200, lt=300)
    resolved_at: datetime
    retry_count: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def require_timezone(self) -> ResolvedSourceUrl:
        if self.resolved_at.tzinfo is None:
            msg = "resolved_at must be timezone-aware"
            raise ValueError(msg)
        return self


class SourceClientError(RuntimeError):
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


class UnsafeSourceUrlError(SourceClientError):
    pass


class SourceResponseTooLargeError(SourceClientError):
    pass


class SourceHttpStatusError(SourceClientError):
    def __init__(self, *, url: str, status_code: int, retry_count: int) -> None:
        super().__init__(
            f"source returned HTTP {status_code}",
            url=url,
            retryable=status_code in _RETRYABLE_STATUS_CODES,
            retry_count=retry_count,
        )
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class _HttpResult:
    status_code: int
    content_type: str | None
    location: str | None
    body: bytes


class SourceHttpClient:
    """Small synchronous source client with explicit SSRF and retry controls."""

    def __init__(
        self,
        config: SourceClientConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._config = config
        self._sleep = sleep
        self._clock = clock
        self._client = httpx.Client(
            timeout=httpx.Timeout(config.timeout_seconds),
            transport=transport,
            follow_redirects=False,
            headers={"User-Agent": "council-commons-ingestion/1"},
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
        except httpx.InvalidURL as exc:
            msg = "source URL is invalid"
            raise UnsafeSourceUrlError(
                msg,
                url=raw_url,
                retryable=False,
            ) from exc

        host = parsed.host
        if parsed.scheme.lower() != "https":
            self._raise_unsafe("source URL must use HTTPS", raw_url)
        if parsed.username or parsed.password:
            self._raise_unsafe("source URL must not include user information", raw_url)
        if parsed.port not in (None, 443):
            self._raise_unsafe("source URL must use the default HTTPS port", raw_url)
        if parsed.fragment:
            self._raise_unsafe("source URL must not include a fragment", raw_url)

        normalized_host = host.rstrip(".").lower()
        try:
            ipaddress.ip_address(normalized_host)
        except ValueError:
            pass
        else:
            self._raise_unsafe("source URL must not use an IP address", raw_url)
        if normalized_host not in self._config.allowed_hosts:
            self._raise_unsafe("source URL host is not allowlisted", raw_url)
        return str(parsed)

    def get(self, url: str | HttpUrl) -> SourceDocument:
        requested_url = self.validate_url(url)
        final_url, result, retry_count = self._follow_redirects(requested_url, read_body=True)
        return SourceDocument(
            requested_url=HttpUrl(requested_url),
            final_url=HttpUrl(final_url),
            status_code=result.status_code,
            content_type=result.content_type,
            body=result.body,
            fetched_at=self._clock(),
            retry_count=retry_count,
        )

    def resolve(self, url: str | HttpUrl) -> ResolvedSourceUrl:
        requested_url = self.validate_url(url)
        final_url, result, retry_count = self._follow_redirects(requested_url, read_body=False)
        return ResolvedSourceUrl(
            requested_url=HttpUrl(requested_url),
            final_url=HttpUrl(final_url),
            status_code=result.status_code,
            resolved_at=self._clock(),
            retry_count=retry_count,
        )

    def _follow_redirects(
        self,
        requested_url: str,
        *,
        read_body: bool,
    ) -> tuple[str, _HttpResult, int]:
        current_url = requested_url
        total_retries = 0
        for redirect_count in range(self._config.max_redirects + 1):
            result, retry_count = self._request_with_retries(current_url, read_body=read_body)
            total_retries += retry_count
            if result.status_code not in _REDIRECT_STATUS_CODES:
                return current_url, result, total_retries
            if redirect_count == self._config.max_redirects:
                msg = "source exceeded the redirect limit"
                raise SourceClientError(
                    msg,
                    url=current_url,
                    retryable=False,
                    retry_count=total_retries,
                )
            if result.location is None:
                msg = "source redirect omitted the Location header"
                raise SourceClientError(
                    msg,
                    url=current_url,
                    retryable=False,
                    retry_count=total_retries,
                )
            current_url = self.validate_url(str(httpx.URL(current_url).join(result.location)))
        msg = "unreachable redirect state"
        raise RuntimeError(msg)

    def _request_with_retries(
        self,
        url: str,
        *,
        read_body: bool,
    ) -> tuple[_HttpResult, int]:
        for attempt in range(self._config.max_retries + 1):
            try:
                result = self._request_once(url, read_body=read_body)
            except httpx.RequestError as exc:
                if attempt < self._config.max_retries:
                    self._backoff(attempt)
                    continue
                msg = f"source request failed: {type(exc).__name__}"
                raise SourceClientError(
                    msg,
                    url=url,
                    retryable=True,
                    retry_count=attempt,
                ) from exc

            if result.status_code in _RETRYABLE_STATUS_CODES and attempt < self._config.max_retries:
                self._backoff(attempt)
                continue
            is_success = _MINIMUM_SUCCESS_STATUS <= result.status_code < _MAXIMUM_SUCCESS_STATUS
            if not is_success and result.status_code not in _REDIRECT_STATUS_CODES:
                raise SourceHttpStatusError(
                    url=url,
                    status_code=result.status_code,
                    retry_count=attempt,
                )
            return result, attempt
        msg = "unreachable retry state"
        raise RuntimeError(msg)

    def _request_once(self, url: str, *, read_body: bool) -> _HttpResult:
        with self._client.stream("GET", url) as response:
            body = b""
            is_success = _MINIMUM_SUCCESS_STATUS <= response.status_code < _MAXIMUM_SUCCESS_STATUS
            if read_body and is_success:
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > self._config.max_response_bytes:
                        msg = "source response exceeded the configured byte limit"
                        raise SourceResponseTooLargeError(
                            msg,
                            url=url,
                            retryable=False,
                        )
                body = bytes(content)
            return _HttpResult(
                status_code=response.status_code,
                content_type=response.headers.get("content-type"),
                location=response.headers.get("location"),
                body=body,
            )

    def _backoff(self, attempt: int) -> None:
        self._sleep(self._config.retry_backoff_seconds * (2**attempt))

    @staticmethod
    def _raise_unsafe(message: str, url: str) -> NoReturn:
        raise UnsafeSourceUrlError(message, url=url, retryable=False)
