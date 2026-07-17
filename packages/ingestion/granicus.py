from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, model_validator

from packages.civic_domain.models import (
    CityId,
    ExternalIdentity,
    Meeting,
    MeetingId,
    PipelineStage,
    PipelineVersions,
    ProcessingFailure,
    ProcessingStatus,
    RecordingAsset,
    RecordingId,
    SourceAttribute,
    SourceProvenance,
    utc_now,
)
from packages.ingestion.contracts import MeetingDiscoveryResult
from packages.ingestion.source_client import (
    SourceClientError,
    SourceDocument,
    SourceHttpClient,
    UnsafeSourceUrlError,
)

GRANICUS_VIEW_ID = "3"
GRANICUS_ARCHIVE_URL = "https://sandiego.granicus.com/ViewPublisher.php?view_id=3"
GRANICUS_VIDEO_RSS_URL = (
    "https://sandiego.granicus.com/ViewPublisherRSS.php?view_id=3&mode=vpodcast"
)
SAN_DIEGO_SOURCE_HOSTS = (
    "sandiego.granicus.com",
    "archive-video.granicus.com",
    "archive-stream.granicus.com",
    "apps.sandiego.gov",
    "onbase.sandiego.gov",
    "sandiego.hylandcloud.com",
)
SAN_DIEGO_TIMEZONE = ZoneInfo("America/Los_Angeles")
INGESTION_VERSION = "san-diego-granicus-v1"

_GRANICUS_NAMESPACE = "https://www.granicus.com/schema/rss-supplements"
_CLIP_ID_PATTERN = re.compile(r"(?:clip_id=|/clip/)(\d+)", re.IGNORECASE)
_MEDIA_ID_PATTERN = re.compile(
    r"/sandiego_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.mp4",
    re.IGNORECASE,
)
_TITLE_SUFFIX_PATTERN = re.compile(
    r"^(?P<title>.*?)\s+-\s+(?P<date>[A-Z][a-z]{2}\s+\d{1,2},\s+\d{4})\s*$"
)
_FULL_DATE_PATTERN = re.compile(
    r"\b(?P<month>January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?[,]?\s+"
    r"(?P<year>\d{4})\b",
    re.IGNORECASE,
)
_COUNCIL_TITLE_PATTERN = re.compile(
    r"\bcity\s+council\s+meeting\b|"
    r"^(?:monday|tuesday|wednesday|thursday|friday|special)\s+agenda\b",
    re.IGNORECASE,
)
_DURATION_PATTERN = re.compile(
    r"(?:(?P<hours>\d+)\s*hr)?\s*(?:(?P<minutes>\d+)\s*min)?\s*"
    r"(?:(?P<seconds>\d+)\s*sec)?",
    re.IGNORECASE,
)
_VTT_TIMING_PATTERN = re.compile(
    r"\d{2}:\d{2}(?::\d{2})?\.\d{3}\s+-->\s+"
    r"\d{2}:\d{2}(?::\d{2})?\.\d{3}"
)
_MINIMUM_ARCHIVE_CELLS = 3
_NO_KNOWN_MEETINGS: frozenset[MeetingId] = frozenset()
_MONTH_NUMBERS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


class GranicusBoundaryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class GranicusParseIssue(GranicusBoundaryModel):
    clip_id: str | None = None
    error_type: str
    message: str


class GranicusRssRecord(GranicusBoundaryModel):
    clip_id: str = Field(pattern=r"^\d+$")
    rss_guid: str = Field(min_length=1)
    title: str = Field(min_length=1)
    occurred_at: datetime
    date_source: Literal["embedded_title", "title_suffix", "granicus_parts"]
    player_url: HttpUrl
    media_redirect_url: HttpUrl | None = None

    @model_validator(mode="after")
    def require_timezone(self) -> GranicusRssRecord:
        if self.occurred_at.tzinfo is None:
            msg = "Granicus occurrence time must be timezone-aware"
            raise ValueError(msg)
        return self


class GranicusRssParseResult(GranicusBoundaryModel):
    records: tuple[GranicusRssRecord, ...]
    issues: tuple[GranicusParseIssue, ...] = ()


class GranicusArchiveRecord(GranicusBoundaryModel):
    clip_id: str = Field(pattern=r"^\d+$")
    title: str = Field(min_length=1)
    occurred_date: date
    player_url: HttpUrl
    mp4_url: HttpUrl | None = None
    agenda_url: HttpUrl | None = None
    minutes_url: HttpUrl | None = None
    duration_seconds: float | None = Field(default=None, ge=0.0)


class GranicusArchiveParseResult(GranicusBoundaryModel):
    records: tuple[GranicusArchiveRecord, ...]
    issues: tuple[GranicusParseIssue, ...] = ()


class GranicusAgendaPoint(GranicusBoundaryModel):
    source_id: str = Field(min_length=1)
    uid: str = Field(
        pattern=(
            r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
        )
    )
    start_seconds: float = Field(ge=0.0)
    title: str = Field(min_length=1)


class GranicusPlayerMetadata(GranicusBoundaryModel):
    title: str | None = None
    mp4_url: HttpUrl | None = None
    hls_url: HttpUrl | None = None
    caption_url: HttpUrl | None = None
    document_urls: tuple[HttpUrl, ...] = ()
    agenda_points: tuple[GranicusAgendaPoint, ...] = ()
    media_id: str | None = None


@dataclass(frozen=True, slots=True)
class _ArchiveHtmlRow:
    cells: tuple[str, ...]
    links: tuple[str, ...]
    onclick_values: tuple[str, ...]


class _ArchiveHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[_ArchiveHtmlRow] = []
        self._in_row = False
        self._cell_depth = 0
        self._cells: list[list[str]] = []
        self._links: list[str] = []
        self._onclick_values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name.lower(): value for name, value in attrs if value is not None}
        if tag.lower() == "tr":
            self._in_row = True
            self._cell_depth = 0
            self._cells = []
            self._links = []
            self._onclick_values = []
            return
        if not self._in_row:
            return
        if tag.lower() == "td":
            self._cell_depth += 1
            self._cells.append([])
        if tag.lower() == "a":
            href = attributes.get("href")
            if href is not None:
                self._links.append(href)
            onclick = attributes.get("onclick")
            if onclick is not None:
                self._onclick_values.append(onclick)

    def handle_endtag(self, tag: str) -> None:
        if not self._in_row:
            return
        if tag.lower() == "td" and self._cell_depth > 0:
            self._cell_depth -= 1
        if tag.lower() == "tr":
            cells = tuple(_normalize_text(" ".join(parts)) for parts in self._cells)
            self.rows.append(
                _ArchiveHtmlRow(
                    cells=cells,
                    links=tuple(self._links),
                    onclick_values=tuple(self._onclick_values),
                )
            )
            self._in_row = False

    def handle_data(self, data: str) -> None:
        if self._in_row and self._cell_depth > 0 and self._cells:
            self._cells[-1].append(data)


@dataclass(frozen=True, slots=True)
class _AgendaPointInput:
    source_id: str
    uid: str
    start_seconds: str
    text_parts: tuple[str, ...]


class _PlayerHtmlParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self.mp4_urls: list[str] = []
        self.hls_urls: list[str] = []
        self.caption_urls: list[str] = []
        self.document_urls: list[str] = []
        self.agenda_points: list[_AgendaPointInput] = []
        self.page_title_parts: list[str] = []
        self.video_title_parts: list[str] = []
        self._in_title = False
        self._video_name_depth = 0
        self._agenda_depth = 0
        self._agenda_source_id = ""
        self._agenda_uid = ""
        self._agenda_start = ""
        self._agenda_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name.lower(): value for name, value in attrs if value is not None}
        lowered_tag = tag.lower()
        self._handle_title_and_index(lowered_tag, attributes)
        self._handle_media(lowered_tag, attributes)
        self._handle_links(lowered_tag, attributes)

    def _handle_title_and_index(self, tag: str, attributes: dict[str, str]) -> None:
        if tag == "title":
            self._in_title = True
        class_names = set(attributes.get("class", "").split())
        if tag == "div" and attributes.get("id") == "video-name":
            self._video_name_depth = 1
        elif self._video_name_depth > 0 and tag == "div":
            self._video_name_depth += 1

        if tag == "div" and "index-point" in class_names:
            self._agenda_depth = 1
            self._agenda_source_id = attributes.get("data-id", "")
            self._agenda_uid = attributes.get("data-uid", "")
            self._agenda_start = attributes.get("time", "")
            self._agenda_text = []
        elif self._agenda_depth > 0 and tag == "div":
            self._agenda_depth += 1

    def _handle_media(self, tag: str, attributes: dict[str, str]) -> None:
        source = attributes.get("src")
        if tag == "source" and source is not None:
            resolved = urljoin(self._base_url, source)
            source_type = attributes.get("type", "").lower()
            if "mpegurl" in source_type or resolved.lower().endswith(".m3u8"):
                self.hls_urls.append(resolved)
            elif ".mp4" in resolved.lower():
                self.mp4_urls.append(resolved)
        if (
            tag == "track"
            and source is not None
            and attributes.get("kind", "").lower() in {"captions", "subtitles"}
        ):
            self.caption_urls.append(urljoin(self._base_url, source))

    def _handle_links(self, tag: str, attributes: dict[str, str]) -> None:
        if tag == "a":
            href = attributes.get("href")
            if href is not None:
                resolved = urljoin(self._base_url, href)
                if ".mp4" in resolved.lower():
                    self.mp4_urls.append(resolved)
                elif _looks_like_document_url(resolved):
                    self.document_urls.append(resolved)
        data_url = attributes.get("data-url")
        if data_url is not None:
            resolved = urljoin(self._base_url, data_url)
            if _looks_like_document_url(resolved):
                self.document_urls.append(resolved)

    def handle_endtag(self, tag: str) -> None:
        lowered_tag = tag.lower()
        if lowered_tag == "title":
            self._in_title = False
        if lowered_tag == "div" and self._video_name_depth > 0:
            self._video_name_depth -= 1
        if lowered_tag == "div" and self._agenda_depth > 0:
            self._agenda_depth -= 1
            if self._agenda_depth == 0:
                self.agenda_points.append(
                    _AgendaPointInput(
                        source_id=self._agenda_source_id,
                        uid=self._agenda_uid,
                        start_seconds=self._agenda_start,
                        text_parts=tuple(self._agenda_text),
                    )
                )

    def handle_data(self, data: str) -> None:
        if self._video_name_depth > 0:
            self.video_title_parts.append(data)
        elif self._in_title:
            self.page_title_parts.append(data)
        if self._agenda_depth > 0:
            self._agenda_text.append(data)


@dataclass(frozen=True, slots=True)
class _MeetingCandidate:
    clip_id: str
    title: str
    occurred_at: datetime
    date_source: str
    player_url: str
    rss_guid: str | None = None
    media_redirect_url: str | None = None
    mp4_url: str | None = None
    agenda_url: str | None = None
    minutes_url: str | None = None
    duration_seconds: float | None = None
    rss_document: SourceDocument | None = None
    archive_document: SourceDocument | None = None


@dataclass(frozen=True, slots=True)
class _ProvenanceEnrichment:
    player_document: SourceDocument | None
    player_metadata: GranicusPlayerMetadata
    caption_document: SourceDocument | None
    media_id: str | None
    agenda_url: str | None
    minutes_url: str | None


def parse_granicus_video_rss(document: SourceDocument) -> GranicusRssParseResult:
    upper_body = document.body.upper()
    if b"<!DOCTYPE" in upper_body or b"<!ENTITY" in upper_body:
        msg = "Granicus video RSS must not contain document type or entity declarations"
        raise ValueError(msg)
    try:
        # Input is byte-bounded and entity declarations are rejected above.
        root = ET.fromstring(document.body)  # noqa: S314
    except ET.ParseError as exc:
        msg = "Granicus video RSS is not valid XML"
        raise ValueError(msg) from exc

    records: list[GranicusRssRecord] = []
    issues: list[GranicusParseIssue] = []
    seen_clip_ids: set[str] = set()
    for item in root.findall("./channel/item"):
        link = _element_text(item.find("link"))
        clip_id = _extract_clip_id(link)
        try:
            record = _parse_rss_item(item)
        except (TypeError, ValueError, ValidationError) as exc:
            issues.append(
                GranicusParseIssue(
                    clip_id=clip_id,
                    error_type=type(exc).__name__,
                    message=str(exc),
                )
            )
            continue
        if record.clip_id in seen_clip_ids:
            continue
        seen_clip_ids.add(record.clip_id)
        records.append(record)
    return GranicusRssParseResult(records=tuple(records), issues=tuple(issues))


def parse_granicus_archive(document: SourceDocument) -> GranicusArchiveParseResult:
    parser = _ArchiveHtmlParser()
    parser.feed(document.text())
    parser.close()
    base_url = str(document.final_url)
    records: list[GranicusArchiveRecord] = []
    issues: list[GranicusParseIssue] = []
    seen_clip_ids: set[str] = set()
    for row in parser.rows:
        clip_id = _extract_clip_id(" ".join((*row.links, *row.onclick_values)))
        if clip_id is None or clip_id in seen_clip_ids:
            continue
        try:
            record = _parse_archive_row(row, base_url=base_url, clip_id=clip_id)
        except (TypeError, ValueError, ValidationError) as exc:
            issues.append(
                GranicusParseIssue(
                    clip_id=clip_id,
                    error_type=type(exc).__name__,
                    message=str(exc),
                )
            )
            continue
        seen_clip_ids.add(clip_id)
        records.append(record)
    return GranicusArchiveParseResult(records=tuple(records), issues=tuple(issues))


def parse_granicus_player(document: SourceDocument) -> GranicusPlayerMetadata:
    parser = _PlayerHtmlParser(str(document.final_url))
    parser.feed(document.text())
    parser.close()
    agenda_points: list[GranicusAgendaPoint] = []
    for point in parser.agenda_points:
        try:
            agenda_points.append(
                GranicusAgendaPoint(
                    source_id=point.source_id,
                    uid=point.uid,
                    start_seconds=float(point.start_seconds),
                    title=_normalize_text(" ".join(point.text_parts)),
                )
            )
        except (TypeError, ValueError, ValidationError):
            continue
    mp4_url = _first_unique(parser.mp4_urls)
    hls_url = _first_unique(parser.hls_urls)
    caption_url = _first_unique(parser.caption_urls)
    media_id = _extract_media_id(mp4_url) or _extract_media_id(hls_url)
    title_parts = parser.video_title_parts or parser.page_title_parts
    return GranicusPlayerMetadata(
        title=_normalize_text(" ".join(title_parts)) or None,
        mp4_url=_http_url_or_none(mp4_url),
        hls_url=_http_url_or_none(hls_url),
        caption_url=_http_url_or_none(caption_url),
        document_urls=tuple(HttpUrl(url) for url in dict.fromkeys(parser.document_urls)),
        agenda_points=tuple(agenda_points),
        media_id=media_id,
    )


def vtt_has_text_cues(value: str) -> bool:
    for block in re.split(r"\r?\n\s*\r?\n", value):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        timing_index = next(
            (index for index, line in enumerate(lines) if _VTT_TIMING_PATTERN.search(line)),
            None,
        )
        if timing_index is not None and any(lines[timing_index + 1 :]):
            return True
    return False


class SanDiegoGranicusAdapter:
    """Discover San Diego City Council meetings from Granicus view 3."""

    def __init__(
        self,
        client: SourceHttpClient,
        *,
        archive_url: str | HttpUrl = GRANICUS_ARCHIVE_URL,
        video_rss_url: str | HttpUrl = GRANICUS_VIDEO_RSS_URL,
        ingestion_version: str = INGESTION_VERSION,
        archive_backfill_limit: int = 30,
    ) -> None:
        if archive_backfill_limit < 0:
            msg = "archive_backfill_limit must be non-negative"
            raise ValueError(msg)
        self._client = client
        self._archive_url = self._require_view_three(client.validate_url(archive_url))
        self._video_rss_url = self._require_view_three(client.validate_url(video_rss_url))
        self._ingestion_version = ingestion_version
        self._archive_backfill_limit = archive_backfill_limit

    @property
    def adapter_name(self) -> str:
        return "san-diego-granicus-view-3"

    def discover(
        self,
        *,
        observed_at: datetime | None = None,
        known_meeting_ids: frozenset[MeetingId] = _NO_KNOWN_MEETINGS,
    ) -> MeetingDiscoveryResult:
        observed = observed_at or utc_now()
        if observed.tzinfo is None:
            msg = "observed_at must be timezone-aware"
            raise ValueError(msg)

        failures: list[ProcessingFailure] = []
        rss_document, rss_records = self._load_rss(observed, failures)
        archive_document, archive_records = self._load_archive(observed, failures)
        candidates = self._select_candidates(
            self._merge_candidates(
                rss_document=rss_document,
                rss_records=rss_records,
                archive_document=archive_document,
                archive_records=archive_records,
            ),
            known_meeting_ids=known_meeting_ids,
        )

        meetings: list[Meeting] = []
        for candidate in candidates:
            if not _is_city_council_title(candidate.title):
                continue
            meeting, record_failures = self._materialize(candidate, observed)
            failures.extend(record_failures)
            if meeting is not None:
                meetings.append(meeting)
        meetings.sort(key=lambda meeting: (meeting.occurred_at, str(meeting.id)), reverse=True)
        return MeetingDiscoveryResult(
            meetings=tuple(meetings),
            failures=tuple(failures),
            observed_at=observed,
        )

    def _select_candidates(
        self,
        candidates: tuple[_MeetingCandidate, ...],
        *,
        known_meeting_ids: frozenset[MeetingId],
    ) -> tuple[_MeetingCandidate, ...]:
        recent = tuple(candidate for candidate in candidates if candidate.rss_document is not None)
        recent_clip_ids = {candidate.clip_id for candidate in recent}
        backfill = tuple(
            sorted(
                (
                    candidate
                    for candidate in candidates
                    if candidate.clip_id not in recent_clip_ids
                    and MeetingId(f"san-diego-city-council:granicus:{candidate.clip_id}")
                    not in known_meeting_ids
                ),
                key=lambda candidate: (candidate.occurred_at, candidate.clip_id),
                reverse=True,
            )[: self._archive_backfill_limit]
        )
        return (*recent, *backfill)

    def _load_rss(
        self,
        observed_at: datetime,
        failures: list[ProcessingFailure],
    ) -> tuple[SourceDocument | None, tuple[GranicusRssRecord, ...]]:
        try:
            document = self._client.get(self._video_rss_url)
            parsed = parse_granicus_video_rss(document)
        except (SourceClientError, ValueError) as exc:
            failures.append(self._failure(exc, observed_at, stage=PipelineStage.DISCOVERY))
            return None, ()
        failures.extend(self._issue_failures(parsed.issues, observed_at))
        return document, parsed.records

    def _load_archive(
        self,
        observed_at: datetime,
        failures: list[ProcessingFailure],
    ) -> tuple[SourceDocument | None, tuple[GranicusArchiveRecord, ...]]:
        try:
            document = self._client.get(self._archive_url)
            parsed = parse_granicus_archive(document)
        except (SourceClientError, ValueError) as exc:
            failures.append(self._failure(exc, observed_at, stage=PipelineStage.DISCOVERY))
            return None, ()
        failures.extend(self._issue_failures(parsed.issues, observed_at))
        return document, parsed.records

    def _merge_candidates(
        self,
        *,
        rss_document: SourceDocument | None,
        rss_records: tuple[GranicusRssRecord, ...],
        archive_document: SourceDocument | None,
        archive_records: tuple[GranicusArchiveRecord, ...],
    ) -> tuple[_MeetingCandidate, ...]:
        candidates: dict[str, _MeetingCandidate] = {}
        for record in rss_records:
            candidates[record.clip_id] = _MeetingCandidate(
                clip_id=record.clip_id,
                title=record.title,
                occurred_at=record.occurred_at,
                date_source=record.date_source,
                player_url=str(record.player_url),
                rss_guid=record.rss_guid,
                media_redirect_url=(
                    str(record.media_redirect_url)
                    if record.media_redirect_url is not None
                    else None
                ),
                rss_document=rss_document,
            )
        for record in archive_records:
            existing = candidates.get(record.clip_id)
            if existing is None:
                occurred_at, date_source = _archive_occurrence(record)
                candidates[record.clip_id] = _MeetingCandidate(
                    clip_id=record.clip_id,
                    title=record.title,
                    occurred_at=occurred_at,
                    date_source=date_source,
                    player_url=str(record.player_url),
                    mp4_url=str(record.mp4_url) if record.mp4_url is not None else None,
                    agenda_url=str(record.agenda_url) if record.agenda_url is not None else None,
                    minutes_url=str(record.minutes_url) if record.minutes_url is not None else None,
                    duration_seconds=record.duration_seconds,
                    archive_document=archive_document,
                )
                continue
            candidates[record.clip_id] = replace(
                existing,
                mp4_url=str(record.mp4_url) if record.mp4_url is not None else existing.mp4_url,
                agenda_url=(
                    str(record.agenda_url) if record.agenda_url is not None else existing.agenda_url
                ),
                minutes_url=(
                    str(record.minutes_url)
                    if record.minutes_url is not None
                    else existing.minutes_url
                ),
                duration_seconds=record.duration_seconds,
                archive_document=archive_document,
            )
        return tuple(candidates.values())

    def _materialize(
        self,
        candidate: _MeetingCandidate,
        observed_at: datetime,
    ) -> tuple[Meeting | None, tuple[ProcessingFailure, ...]]:
        meeting_id = MeetingId(f"san-diego-city-council:granicus:{candidate.clip_id}")
        failures: list[ProcessingFailure] = []
        try:
            player_url = self._client.validate_url(candidate.player_url)
        except UnsafeSourceUrlError as exc:
            return None, (
                self._failure(
                    exc,
                    observed_at,
                    stage=PipelineStage.METADATA,
                    meeting_id=meeting_id,
                ),
            )

        player_document: SourceDocument | None = None
        player_metadata = GranicusPlayerMetadata()
        try:
            player_document = self._client.get(player_url)
            player_metadata = parse_granicus_player(player_document)
        except (SourceClientError, ValueError, ValidationError) as exc:
            failures.append(
                self._failure(
                    exc,
                    observed_at,
                    stage=PipelineStage.METADATA,
                    meeting_id=meeting_id,
                )
            )
            player_metadata = GranicusPlayerMetadata()

        caption_url, caption_document = self._load_caption(
            player_metadata,
            meeting_id=meeting_id,
            observed_at=observed_at,
            failures=failures,
        )
        agenda_url = self._resolve_document(
            candidate.agenda_url or _player_document_url(player_metadata, "agenda"),
            meeting_id=meeting_id,
            observed_at=observed_at,
            failures=failures,
        )
        minutes_url = self._resolve_document(
            candidate.minutes_url or _player_document_url(player_metadata, "minute"),
            meeting_id=meeting_id,
            observed_at=observed_at,
            failures=failures,
        )

        mp4_url = self._safe_optional_url(
            str(player_metadata.mp4_url) if player_metadata.mp4_url is not None else None,
            meeting_id=meeting_id,
            observed_at=observed_at,
            failures=failures,
        )
        if mp4_url is None:
            mp4_url = self._safe_optional_url(
                candidate.mp4_url,
                meeting_id=meeting_id,
                observed_at=observed_at,
                failures=failures,
            )
        hls_url = self._safe_optional_url(
            str(player_metadata.hls_url) if player_metadata.hls_url is not None else None,
            meeting_id=meeting_id,
            observed_at=observed_at,
            failures=failures,
        )
        media_redirect_url = self._safe_optional_url(
            candidate.media_redirect_url,
            meeting_id=meeting_id,
            observed_at=observed_at,
            failures=failures,
        )
        recording_url = mp4_url or media_redirect_url or hls_url
        media_id = player_metadata.media_id or _extract_media_id(mp4_url)
        recording_id_value = media_id or f"clip-{candidate.clip_id}"
        recordings: tuple[RecordingAsset, ...] = ()
        if recording_url is not None:
            recordings = (
                RecordingAsset(
                    id=RecordingId(f"granicus:{recording_id_value}"),
                    source_url=HttpUrl(recording_url),
                    stream_url=_http_url_or_none(hls_url),
                    media_type=("video/mp4" if mp4_url is not None else "application/x-mpegURL"),
                    duration_seconds=candidate.duration_seconds,
                ),
            )

        identities = [ExternalIdentity(source="granicus", kind="clip_id", value=candidate.clip_id)]
        if candidate.rss_guid is not None:
            identities.append(
                ExternalIdentity(source="granicus", kind="rss_guid", value=candidate.rss_guid)
            )
        if media_id is not None:
            identities.append(ExternalIdentity(source="granicus", kind="media_id", value=media_id))

        try:
            meeting = Meeting(
                id=meeting_id,
                city_id=CityId("san-diego-ca"),
                governing_body="San Diego City Council",
                title=candidate.title,
                occurred_at=candidate.occurred_at,
                source_url=HttpUrl(player_url),
                recording_url=_http_url_or_none(recording_url),
                agenda_url=_http_url_or_none(agenda_url),
                minutes_url=_http_url_or_none(minutes_url),
                caption_url=_http_url_or_none(caption_url),
                processing_status=(
                    ProcessingStatus.RECORDING_AVAILABLE
                    if recording_url is not None
                    else ProcessingStatus.METADATA_FETCHED
                ),
                versions=PipelineVersions(ingestion=self._ingestion_version),
                external_identities=tuple(identities),
                recordings=recordings,
                provenance=self._build_provenance(
                    candidate,
                    _ProvenanceEnrichment(
                        player_document=player_document,
                        player_metadata=player_metadata,
                        caption_document=caption_document,
                        media_id=media_id,
                        agenda_url=agenda_url,
                        minutes_url=minutes_url,
                    ),
                ),
                first_seen_at=observed_at,
                updated_at=observed_at,
            )
        except ValidationError as exc:
            failures.append(
                self._failure(
                    exc,
                    observed_at,
                    stage=PipelineStage.METADATA,
                    meeting_id=meeting_id,
                )
            )
            return None, tuple(failures)
        return meeting, tuple(failures)

    def _load_caption(
        self,
        metadata: GranicusPlayerMetadata,
        *,
        meeting_id: MeetingId,
        observed_at: datetime,
        failures: list[ProcessingFailure],
    ) -> tuple[str | None, SourceDocument | None]:
        if metadata.caption_url is None:
            return None, None
        url = str(metadata.caption_url)
        try:
            document = self._client.get(url)
        except SourceClientError as exc:
            failures.append(
                self._failure(
                    exc,
                    observed_at,
                    stage=PipelineStage.METADATA,
                    meeting_id=meeting_id,
                )
            )
            return None, None
        if not vtt_has_text_cues(document.text()):
            return None, document
        return str(document.final_url), document

    def _resolve_document(
        self,
        url: str | None,
        *,
        meeting_id: MeetingId,
        observed_at: datetime,
        failures: list[ProcessingFailure],
    ) -> str | None:
        if url is None:
            return None
        try:
            resolved = self._client.resolve(url)
        except SourceClientError as exc:
            failures.append(
                self._failure(
                    exc,
                    observed_at,
                    stage=PipelineStage.METADATA,
                    meeting_id=meeting_id,
                )
            )
            return None
        return str(resolved.final_url)

    def _build_provenance(
        self,
        candidate: _MeetingCandidate,
        enrichment: _ProvenanceEnrichment,
    ) -> tuple[SourceProvenance, ...]:
        attributes = [
            SourceAttribute(name="view_id", value=GRANICUS_VIEW_ID),
            SourceAttribute(name="clip_id", value=candidate.clip_id),
            SourceAttribute(name="date_source", value=candidate.date_source),
        ]
        if candidate.rss_guid is not None:
            attributes.append(SourceAttribute(name="rss_guid", value=candidate.rss_guid))
        if enrichment.media_id is not None:
            attributes.append(SourceAttribute(name="media_id", value=enrichment.media_id))
        if candidate.duration_seconds is not None:
            attributes.append(
                SourceAttribute(
                    name="duration_seconds",
                    value=str(candidate.duration_seconds),
                )
            )
        if enrichment.player_metadata.agenda_points:
            attributes.append(
                SourceAttribute(
                    name="agenda_item_uids",
                    value=",".join(point.uid for point in enrichment.player_metadata.agenda_points),
                )
            )
        if enrichment.player_metadata.document_urls:
            attributes.append(
                SourceAttribute(
                    name="player_document_urls",
                    value=",".join(str(url) for url in enrichment.player_metadata.document_urls),
                )
            )
        if enrichment.agenda_url is not None:
            attributes.append(SourceAttribute(name="agenda_url", value=enrichment.agenda_url))
        if enrichment.minutes_url is not None:
            attributes.append(SourceAttribute(name="minutes_url", value=enrichment.minutes_url))
        identity = ExternalIdentity(
            source="granicus",
            kind="clip_id",
            value=candidate.clip_id,
        )
        source_documents = (
            ("video_rss", candidate.rss_document),
            ("archive", candidate.archive_document),
            ("player", enrichment.player_document),
            ("captions", enrichment.caption_document),
        )
        provenance: list[SourceProvenance] = []
        for source_kind, document in source_documents:
            if document is None:
                continue
            provenance.append(
                SourceProvenance(
                    adapter=self.adapter_name,
                    source_identity=identity,
                    fetched_at=document.fetched_at,
                    content_sha256=document.content_sha256,
                    attributes=(
                        *attributes,
                        SourceAttribute(name="source_kind", value=source_kind),
                        SourceAttribute(name="source_url", value=str(document.final_url)),
                    ),
                )
            )
        return tuple(provenance)

    def _safe_optional_url(
        self,
        url: str | None,
        *,
        meeting_id: MeetingId,
        observed_at: datetime,
        failures: list[ProcessingFailure],
    ) -> str | None:
        if url is None:
            return None
        try:
            return self._client.validate_url(url)
        except UnsafeSourceUrlError as exc:
            failures.append(
                self._failure(
                    exc,
                    observed_at,
                    stage=PipelineStage.METADATA,
                    meeting_id=meeting_id,
                )
            )
            return None

    def _issue_failures(
        self,
        issues: tuple[GranicusParseIssue, ...],
        observed_at: datetime,
    ) -> tuple[ProcessingFailure, ...]:
        return tuple(
            ProcessingFailure(
                meeting_id=(
                    MeetingId(f"san-diego-city-council:granicus:{issue.clip_id}")
                    if issue.clip_id is not None
                    else None
                ),
                stage=PipelineStage.DISCOVERY,
                error_type=issue.error_type,
                message=issue.message,
                retryable=False,
                occurred_at=observed_at,
                pipeline_version=self._ingestion_version,
            )
            for issue in issues
        )

    def _failure(
        self,
        exc: Exception,
        occurred_at: datetime,
        *,
        stage: PipelineStage,
        meeting_id: MeetingId | None = None,
    ) -> ProcessingFailure:
        retryable = isinstance(exc, SourceClientError) and exc.retryable
        retry_count = exc.retry_count if isinstance(exc, SourceClientError) else 0
        return ProcessingFailure(
            meeting_id=meeting_id,
            stage=stage,
            error_type=type(exc).__name__,
            message=str(exc),
            retryable=retryable,
            retry_count=retry_count,
            occurred_at=occurred_at,
            pipeline_version=self._ingestion_version,
        )

    @staticmethod
    def _require_view_three(url: str) -> str:
        query = parse_qs(urlsplit(url).query)
        if query.get("view_id") != [GRANICUS_VIEW_ID]:
            msg = "San Diego Granicus adapter requires view_id=3"
            raise ValueError(msg)
        return url


def _parse_rss_item(item: ET.Element) -> GranicusRssRecord:
    raw_title = _required_element_text(item.find("title"), "title")
    link = _required_element_text(item.find("link"), "link")
    clip_id = _extract_clip_id(link)
    if clip_id is None:
        msg = "Granicus RSS item link has no numeric clip_id"
        raise ValueError(msg)
    _require_view_id(link)
    guid = _required_element_text(item.find("guid"), "guid")
    parts = item.find(f"{{{_GRANICUS_NAMESPACE}}}pubDateParts")
    if parts is None:
        msg = "Granicus RSS item has no gran:pubDateParts"
        raise ValueError(msg)
    occurred_at = datetime(
        year=int(_required_attribute(parts, "yr")),
        month=int(_required_attribute(parts, "mo")),
        day=int(_required_attribute(parts, "day")),
        hour=int(_required_attribute(parts, "hr")),
        minute=int(_required_attribute(parts, "min")),
        second=int(_required_attribute(parts, "sec")),
        tzinfo=SAN_DIEGO_TIMEZONE,
    )
    title, suffix_date = _split_rss_title(raw_title)
    embedded_date = _embedded_council_date(title)
    date_source: Literal["embedded_title", "title_suffix", "granicus_parts"]
    if embedded_date is not None:
        occurred_at = occurred_at.replace(
            year=embedded_date.year,
            month=embedded_date.month,
            day=embedded_date.day,
        )
        date_source = "embedded_title"
    elif suffix_date is not None:
        occurred_at = occurred_at.replace(
            year=suffix_date.year,
            month=suffix_date.month,
            day=suffix_date.day,
        )
        date_source = "title_suffix"
    else:
        date_source = "granicus_parts"
    enclosure = item.find("enclosure")
    enclosure_url = enclosure.get("url") if enclosure is not None else None
    return GranicusRssRecord(
        clip_id=clip_id,
        rss_guid=guid,
        title=title,
        occurred_at=occurred_at,
        date_source=date_source,
        player_url=HttpUrl(link),
        media_redirect_url=_http_url_or_none(enclosure_url),
    )


def _parse_archive_row(
    row: _ArchiveHtmlRow,
    *,
    base_url: str,
    clip_id: str,
) -> GranicusArchiveRecord:
    if len(row.cells) < _MINIMUM_ARCHIVE_CELLS:
        msg = "Granicus archive row has fewer than three cells"
        raise ValueError(msg)
    title = row.cells[0]
    if not title:
        msg = "Granicus archive row has no title"
        raise ValueError(msg)
    occurred_date = (
        datetime.strptime(row.cells[1], "%b %d, %Y").replace(tzinfo=SAN_DIEGO_TIMEZONE).date()
    )
    duration_seconds = _parse_duration(row.cells[2])
    absolute_links = tuple(urljoin(base_url, link) for link in row.links)
    player_url = next(
        (link for link in absolute_links if "MediaPlayer.php" in link),
        f"https://sandiego.granicus.com/MediaPlayer.php?view_id=3&clip_id={clip_id}",
    )
    if not any("MediaPlayer.php" in link for link in absolute_links):
        onclick_text = " ".join(row.onclick_values)
        match = re.search(r"(?:https?:)?//[^'\"]+MediaPlayer\.php\?[^'\"]+", onclick_text)
        if match is not None:
            player_url = urljoin(base_url, match.group(0))
    _require_view_id(player_url)
    return GranicusArchiveRecord(
        clip_id=clip_id,
        title=title,
        occurred_date=occurred_date,
        player_url=HttpUrl(player_url),
        mp4_url=_http_url_or_none(
            next((link for link in absolute_links if ".mp4" in link.lower()), None)
        ),
        agenda_url=_http_url_or_none(
            next((link for link in absolute_links if "AgendaViewer.php" in link), None)
        ),
        minutes_url=_http_url_or_none(
            next((link for link in absolute_links if "MinutesViewer.php" in link), None)
        ),
        duration_seconds=duration_seconds,
    )


def _parse_duration(value: str) -> float | None:
    match = _DURATION_PATTERN.fullmatch(value.strip())
    if match is None or not any(match.groupdict().values()):
        return None
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return float((hours * 3600) + (minutes * 60) + seconds)


def _split_rss_title(value: str) -> tuple[str, date | None]:
    normalized = _normalize_text(value)
    match = _TITLE_SUFFIX_PATTERN.fullmatch(normalized)
    if match is None:
        return normalized, None
    return _normalize_text(match.group("title")), datetime.strptime(
        match.group("date"),
        "%b %d, %Y",
    ).replace(tzinfo=SAN_DIEGO_TIMEZONE).date()


def _embedded_council_date(title: str) -> date | None:
    if "city council meeting" not in title.lower():
        return None
    match = _FULL_DATE_PATTERN.search(title)
    if match is None:
        return None
    month = _MONTH_NUMBERS[match.group("month").lower()]
    return date(int(match.group("year")), month, int(match.group("day")))


def _archive_occurrence(record: GranicusArchiveRecord) -> tuple[datetime, str]:
    embedded_date = _embedded_council_date(record.title)
    occurred_date = embedded_date or record.occurred_date
    date_source = "embedded_title" if embedded_date is not None else "archive_day"
    return (
        datetime.combine(occurred_date, time.min, tzinfo=SAN_DIEGO_TIMEZONE),
        date_source,
    )


def _player_document_url(metadata: GranicusPlayerMetadata, marker: str) -> str | None:
    return next(
        (str(url) for url in metadata.document_urls if marker in str(url).lower()),
        None,
    )


def _extract_clip_id(value: str | None) -> str | None:
    if value is None:
        return None
    match = _CLIP_ID_PATTERN.search(value)
    return match.group(1) if match is not None else None


def _extract_media_id(value: str | None) -> str | None:
    if value is None:
        return None
    match = _MEDIA_ID_PATTERN.search(value)
    return match.group(1).lower() if match is not None else None


def _require_view_id(url: str) -> None:
    query = parse_qs(urlsplit(url).query)
    if query.get("view_id") != [GRANICUS_VIEW_ID]:
        msg = "Granicus record does not belong to view_id=3"
        raise ValueError(msg)


def _element_text(element: ET.Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value or None


def _required_element_text(element: ET.Element | None, name: str) -> str:
    value = _element_text(element)
    if value is None:
        msg = f"Granicus RSS item has no {name}"
        raise ValueError(msg)
    return value


def _required_attribute(element: ET.Element, name: str) -> str:
    value = element.get(name)
    if value is None or not value.strip():
        msg = f"Granicus pubDateParts has no {name}"
        raise ValueError(msg)
    return value


def _normalize_text(value: str) -> str:
    return " ".join(value.replace("\xa0", " ").split())


def _is_city_council_title(title: str) -> bool:
    return _COUNCIL_TITLE_PATTERN.search(title.strip()) is not None


def _first_unique(values: list[str]) -> str | None:
    return next(iter(dict.fromkeys(values)), None)


def _http_url_or_none(value: str | None) -> HttpUrl | None:
    return HttpUrl(value) if value is not None else None


def _looks_like_document_url(url: str) -> bool:
    lowered = url.lower()
    if lowered.startswith(("javascript:", "mailto:")):
        return False
    if "support.granicus.com" in lowered or lowered.endswith("/default.html"):
        return False
    return any(
        marker in lowered for marker in ("agendaviewer", "minutesviewer", "onbase", "document")
    )
