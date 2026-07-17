from __future__ import annotations

import argparse
import sys
from datetime import datetime  # noqa: TC003 - Pydantic resolves this runtime annotation.
from typing import TYPE_CHECKING, Literal, NoReturn, Protocol
from urllib.parse import parse_qs, urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    ValidationError,
    field_validator,
    model_validator,
)

from packages.civic_domain.models import utc_now
from packages.ingestion import (
    GRANICUS_MEDIA_HOSTS,
    MediaAcquisitionError,
    MediaDownloadConfig,
    MediaDownloader,
    MediaHttpStatusError,
    MediaProbeRequest,
    MediaProbeResult,
)
from packages.ingestion.granicus import parse_granicus_player
from packages.ingestion.source_client import (
    SourceClientConfig,
    SourceClientError,
    SourceHttpClient,
    SourceHttpStatusError,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import TextIO

    import httpx

DEFAULT_CLIP_ID = "9475"
PLAYER_HOST = "sandiego.granicus.com"
PLAYER_PATH = "/MediaPlayer.php"
MAX_PLAYER_BYTES = 2_000_000
MAX_PROBE_BYTES = 65_536
MAX_MANIFEST_BYTES = 1_048_576

type ProbeErrorCode = Literal[
    "invalid_arguments",
    "invalid_player",
    "player_request_failed",
    "media_request_failed",
    "unexpected_failure",
]


class ProbeBoundaryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class ProbeRequest(ProbeBoundaryModel):
    clip: str | None = Field(default=None, pattern=r"^\d+$")
    mp4_url: HttpUrl | None = None
    hls_url: HttpUrl | None = None

    @model_validator(mode="after")
    def require_one_target_mode(self) -> ProbeRequest:
        has_explicit_url = self.mp4_url is not None or self.hls_url is not None
        if (self.clip is not None) == has_explicit_url:
            msg = "select a clip or explicit media URLs"
            raise ValueError(msg)
        return self


class ProbeUrls(ProbeBoundaryModel):
    player_url: HttpUrl | None = None
    mp4_url: HttpUrl | None = None
    hls_url: HttpUrl | None = None


class TimestampedProbeOutput(ProbeBoundaryModel):
    timestamp: datetime

    @field_validator("timestamp")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            msg = "probe timestamp must be timezone-aware"
            raise ValueError(msg)
        return value


class ProbeSuccess(TimestampedProbeOutput):
    status: Literal["ok"] = "ok"
    clip: str | None = Field(default=None, pattern=r"^\d+$")
    urls: ProbeUrls
    observations: MediaProbeResult


class ProbeErrorResult(TimestampedProbeOutput):
    status: Literal["error"] = "error"
    clip: str | None = Field(default=None, pattern=r"^\d+$")
    error: ProbeErrorCode
    message: str
    status_code: int | None = Field(default=None, ge=100, le=599)
    retryable: bool


class ProbeUsageError(ValueError):
    pass


class PlayerResolutionError(RuntimeError):
    pass


class ProbeRunner(Protocol):
    def __call__(self, request: ProbeRequest, *, timestamp: datetime) -> ProbeSuccess: ...


class _ProbeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        raise ProbeUsageError


class _Arguments(argparse.Namespace):
    clip_id: str | None
    mp4_url: str | None
    hls_url: str | None

    def __init__(self) -> None:
        super().__init__()
        self.clip_id = None
        self.mp4_url = None
        self.hls_url = None


class MediaProbeRunner:
    def __init__(
        self,
        *,
        source_transport: httpx.BaseTransport | None = None,
        media_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._source_transport = source_transport
        self._media_transport = media_transport

    def __call__(self, request: ProbeRequest, *, timestamp: datetime) -> ProbeSuccess:
        urls = self._resolve_urls(request)
        with MediaDownloader(
            MediaDownloadConfig(
                allowed_hosts=GRANICUS_MEDIA_HOSTS,
                max_probe_bytes=MAX_PROBE_BYTES,
                max_manifest_bytes=MAX_MANIFEST_BYTES,
            ),
            transport=self._media_transport,
        ) as downloader:
            observations = downloader.probe(
                MediaProbeRequest(mp4_url=urls.mp4_url, hls_url=urls.hls_url)
            )
        return ProbeSuccess(
            timestamp=timestamp,
            clip=request.clip,
            urls=urls,
            observations=observations,
        )

    def _resolve_urls(self, request: ProbeRequest) -> ProbeUrls:
        if request.clip is None:
            return ProbeUrls(mp4_url=request.mp4_url, hls_url=request.hls_url)

        player_url = HttpUrl(f"https://{PLAYER_HOST}{PLAYER_PATH}?view_id=3&clip_id={request.clip}")
        with SourceHttpClient(
            SourceClientConfig(
                allowed_hosts=(PLAYER_HOST,),
                max_response_bytes=MAX_PLAYER_BYTES,
            ),
            transport=self._source_transport,
        ) as source_client:
            document = source_client.get(player_url)
        _require_expected_player(document.final_url, clip=request.clip)
        metadata = parse_granicus_player(document)
        if metadata.mp4_url is None and metadata.hls_url is None:
            raise PlayerResolutionError
        return ProbeUrls(
            player_url=document.final_url,
            mp4_url=metadata.mp4_url,
            hls_url=metadata.hls_url,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = _ProbeArgumentParser(
        prog="council-commons-media-probe",
        description="Run bounded validation probes against San Diego Granicus media.",
    )
    parser.add_argument(
        "--clip-id",
        help=f"San Diego Granicus clip ID (default: {DEFAULT_CLIP_ID})",
    )
    parser.add_argument("--mp4-url", help="explicit allowlisted HTTPS MP4 URL")
    parser.add_argument("--hls-url", help="explicit allowlisted HTTPS HLS manifest URL")
    return parser


def parse_probe_request(argv: Sequence[str] | None = None) -> ProbeRequest:
    namespace = build_parser().parse_args(
        list(argv) if argv is not None else None,
        namespace=_Arguments(),
    )
    clip_id = namespace.clip_id
    if clip_id is None and namespace.mp4_url is None and namespace.hls_url is None:
        clip_id = DEFAULT_CLIP_ID
    try:
        return ProbeRequest(
            clip=clip_id,
            mp4_url=HttpUrl(namespace.mp4_url) if namespace.mp4_url is not None else None,
            hls_url=HttpUrl(namespace.hls_url) if namespace.hls_url is not None else None,
        )
    except ValidationError as error:
        raise ProbeUsageError from error


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: ProbeRunner | None = None,
    clock: Callable[[], datetime] = utc_now,
    output: TextIO | None = None,
) -> int:
    timestamp = clock()
    writer = output if output is not None else sys.stdout
    clip: str | None = None
    try:
        request = parse_probe_request(argv)
        clip = request.clip
        result = (runner or MediaProbeRunner())(request, timestamp=timestamp)
    except Exception as error:  # noqa: BLE001 - the CLI boundary must emit safe JSON for every failure.
        failure = _safe_error(error, timestamp=timestamp, clip=clip)
        _write_output(failure, writer)
        return 2 if isinstance(error, ProbeUsageError) else 1
    _write_output(result, writer)
    return 0


def _require_expected_player(url: HttpUrl, *, clip: str) -> None:
    parsed = urlsplit(str(url))
    query = parse_qs(parsed.query)
    is_legacy_player = (
        parsed.path == PLAYER_PATH
        and query.get("view_id") == ["3"]
        and query.get("clip_id") == [clip]
    )
    is_canonical_player = parsed.path == f"/player/clip/{clip}" and query.get("view_id") == ["3"]
    if (
        parsed.scheme != "https"
        or parsed.hostname != PLAYER_HOST
        or not (is_legacy_player or is_canonical_player)
    ):
        raise PlayerResolutionError


def _safe_error(
    error: Exception,
    *,
    timestamp: datetime,
    clip: str | None,
) -> ProbeErrorResult:
    code: ProbeErrorCode
    status_code: int | None = None
    if isinstance(error, ProbeUsageError):
        code = "invalid_arguments"
        message = "invalid media probe arguments"
        retryable = False
    elif isinstance(error, (PlayerResolutionError, ValidationError)):
        code = "invalid_player"
        message = "the player did not provide valid probeable media"
        retryable = False
    elif isinstance(error, SourceHttpStatusError):
        code = "player_request_failed"
        message = "the player returned an unsuccessful HTTP status"
        status_code = error.status_code
        retryable = error.retryable
    elif isinstance(error, SourceClientError):
        code = "player_request_failed"
        message = "the player request failed safety or transport checks"
        retryable = error.retryable
    elif isinstance(error, MediaHttpStatusError):
        code = "media_request_failed"
        message = "the media source returned an unsuccessful HTTP status"
        status_code = error.status_code
        retryable = error.retryable
    elif isinstance(error, MediaAcquisitionError):
        code = "media_request_failed"
        message = "the media request failed safety, size, or content checks"
        retryable = error.retryable
    else:
        code = "unexpected_failure"
        message = "the media probe failed unexpectedly"
        retryable = False
    return ProbeErrorResult(
        timestamp=timestamp,
        clip=clip,
        error=code,
        message=message,
        status_code=status_code,
        retryable=retryable,
    )


def _write_output(result: ProbeSuccess | ProbeErrorResult, output: TextIO) -> None:
    output.write(f"{result.model_dump_json()}\n")


if __name__ == "__main__":
    raise SystemExit(main())
