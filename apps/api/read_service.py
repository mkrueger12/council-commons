from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from math import fsum
from typing import TYPE_CHECKING
from urllib.parse import urldefrag

from pydantic import HttpUrl, ValidationError

from apps.api.schemas import (
    DailyProcessingLatencyResponse,
    EvidenceResponse,
    MeetingDetailResponse,
    MeetingTopicResponse,
    OperationalMetricsResponse,
    RankedTopicResponse,
    RateMetricResponse,
    SearchResponse,
    SearchResultResponse,
    SpeakerResponse,
    StageCostMetricResponse,
    TopicDetailResponse,
    TopicMeetingResponse,
    TopicRankingResponse,
    TranscriptResponse,
    TranscriptSegmentResponse,
)
from packages.aggregation import aggregate_topics
from packages.civic_domain.models import (
    Meeting,
    MeetingId,
    MeetingTopic,
    RelevanceType,
    SearchMatchReason,
)
from packages.observability import ManualTopicErrorInput, OperationalMetricsCalculator
from packages.search import (
    EmbeddingCompatibilityError,
    IndexedTopicEvidence,
    SearchHit,
    SearchRequest,
    prepare_persisted_query_embedding,
    search,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from packages.civic_domain.models import TopicEvidence
    from packages.persistence import Repository
    from packages.search import SearchIndexDocument, SearchIndexStore

CORPUS_LIMITATION = (
    "Results cover San Diego City Council meetings in the available corpus only; "
    "they do not represent all San Diego government activity or public opinion."
)
_TOKEN_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)
_MATCH_REASON_ORDER = (
    SearchMatchReason.DIRECT,
    SearchMatchReason.CANONICAL_TOPIC,
    SearchMatchReason.TRANSCRIPT_KEYWORD,
    SearchMatchReason.RELATED_CONCEPT,
)


class RecordNotFoundError(LookupError):
    """Raised when a requested canonical API record does not exist."""


class RequestValidationError(ValueError):
    """Raised when cross-field request validation fails."""


class SearchUnavailableError(RuntimeError):
    """Raised when the persisted semantic search dependency is unavailable."""


def _empty_meeting_topics() -> list[MeetingTopic]:
    return []


@dataclass(slots=True)
class _TopicMeetingGroup:
    meeting: Meeting
    match_type: RelevanceType
    topics: list[MeetingTopic] = field(default_factory=_empty_meeting_topics)


class ReadService:
    """Typed orchestration over canonical repository and precomputed read models."""

    def __init__(
        self,
        repository: Repository,
        index_store: SearchIndexStore,
        *,
        semantic_similarity_threshold: float,
    ) -> None:
        self._repository = repository
        self._index_store = index_store
        self._semantic_similarity_threshold = semantic_similarity_threshold

    def top_topics(
        self,
        *,
        start_date: date | None,
        end_date: date | None,
    ) -> TopicRankingResponse:
        meetings = self._repository.list_meetings()
        corpus_meetings = tuple(
            meeting
            for meeting in meetings
            if _is_target_meeting(meeting) and meeting.versions.enrichment is not None
        )
        resolved_start, resolved_end = _resolve_date_range(
            corpus_meetings,
            start_date,
            end_date,
        )
        topics = _current_topics(meetings, self._repository.list_meeting_topics())
        result = aggregate_topics(
            corpus_meetings,
            topics,
            start_date=resolved_start,
            end_date=resolved_end,
        )
        corpus_meeting_count = sum(
            resolved_start <= meeting.occurred_at.date() <= resolved_end
            for meeting in corpus_meetings
        )
        return TopicRankingResponse(
            corpus_limitation=CORPUS_LIMITATION,
            start_date=resolved_start,
            end_date=resolved_end,
            corpus_meeting_count=corpus_meeting_count,
            topics=tuple(
                RankedTopicResponse(
                    canonical_topic=aggregate.canonical_topic,
                    description=aggregate.description,
                    total_attention=aggregate.total_attention,
                    total_duration_seconds=aggregate.total_duration_seconds,
                    meeting_count=aggregate.meeting_count,
                )
                for aggregate in result.aggregates
            ),
        )

    def topic_detail(
        self,
        canonical_topic: str,
        *,
        start_date: date | None,
        end_date: date | None,
    ) -> TopicDetailResponse:
        requested_key = _canonical_key(canonical_topic)
        meetings = self._repository.list_meetings()
        meetings_by_id = {
            meeting.id: meeting
            for meeting in meetings
            if _is_target_meeting(meeting) and meeting.versions.enrichment is not None
        }
        topics = tuple(
            topic
            for topic in _current_topics(meetings, self._repository.list_meeting_topics())
            if topic.meeting_id in meetings_by_id
        )
        direct_topics = tuple(
            topic for topic in topics if topic.canonical_topic.casefold() == requested_key
        )
        if not direct_topics:
            msg = f"Topic '{canonical_topic.strip()}' was not found"
            raise RecordNotFoundError(msg)

        resolved_start, resolved_end = _resolve_date_range(
            tuple(meetings_by_id.values()),
            start_date,
            end_date,
        )
        canonical_name = min(
            (topic.canonical_topic for topic in direct_topics),
            key=lambda value: (value.casefold(), value),
        )
        related_keys = {
            concept.casefold() for topic in direct_topics for concept in topic.related_concepts
        }
        groups: dict[MeetingId, _TopicMeetingGroup] = {}
        for topic in topics:
            meeting = meetings_by_id[topic.meeting_id]
            if not resolved_start <= meeting.occurred_at.date() <= resolved_end:
                continue
            topic_key = topic.canonical_topic.casefold()
            is_direct = topic_key == requested_key
            is_related = topic_key in related_keys or any(
                concept.casefold() == requested_key for concept in topic.related_concepts
            )
            if not is_direct and not is_related:
                continue
            match_type = RelevanceType.DIRECT if is_direct else RelevanceType.RELATED
            group = groups.get(meeting.id)
            if group is None:
                group = _TopicMeetingGroup(meeting=meeting, match_type=match_type)
                groups[meeting.id] = group
            elif is_direct and group.match_type is RelevanceType.RELATED:
                group.match_type = RelevanceType.DIRECT
                group.topics.clear()
            elif group.match_type is RelevanceType.DIRECT and not is_direct:
                continue
            group.topics.append(topic)

        ordered_groups = tuple(
            sorted(groups.values(), key=lambda group: (group.meeting.occurred_at, group.meeting.id))
        )
        responses = tuple(_topic_meeting_response(group) for group in ordered_groups)
        direct_groups = tuple(
            group for group in ordered_groups if group.match_type is RelevanceType.DIRECT
        )
        duration_values = tuple(
            topic.estimated_duration_seconds
            for group in direct_groups
            for topic in group.topics
            if topic.estimated_duration_seconds is not None
        )
        descriptions = {
            topic.description for topic in direct_topics if topic.description is not None
        }
        return TopicDetailResponse(
            canonical_topic=canonical_name,
            description=(
                min(descriptions, key=lambda value: (value.casefold(), value))
                if descriptions
                else None
            ),
            total_attention=_stable_sum(
                topic.attention_score for group in direct_groups for topic in group.topics
            ),
            total_duration_seconds=_stable_sum(duration_values) if duration_values else None,
            meeting_count=len(direct_groups),
            start_date=resolved_start,
            end_date=resolved_end,
            meetings=responses,
        )

    def search(
        self,
        query: str,
        *,
        start_date: date | None,
        end_date: date | None,
        limit: int,
    ) -> SearchResponse:
        _validate_optional_date_range(start_date, end_date)
        index = self._index_store.load()
        if index is None:
            msg = "The persisted search index is unavailable"
            raise SearchUnavailableError(msg)
        try:
            request = SearchRequest(
                query=query,
                start_date=start_date,
                end_date=end_date,
                limit=limit,
                semantic_similarity_threshold=self._semantic_similarity_threshold,
            )
        except ValidationError as error:
            raise RequestValidationError(_validation_message(error)) from error
        prepared_request = prepare_persisted_query_embedding(request, index)
        try:
            package_response = search(index, prepared_request)
        except EmbeddingCompatibilityError as error:
            raise SearchUnavailableError(str(error)) from error

        documents_by_topic_id = {str(document.topic.id): document for document in index.documents}
        return SearchResponse(
            query=request.query,
            start_date=request.start_date,
            end_date=request.end_date,
            limit=request.limit,
            total_matches=package_response.total_matches,
            meeting_count=package_response.total_meetings,
            results=tuple(
                _search_result_response(
                    hit,
                    request=request,
                    document=documents_by_topic_id[str(hit.topic.id)],
                )
                for hit in package_response.results
            ),
        )

    def meeting_detail(self, meeting_id: str) -> MeetingDetailResponse:
        normalized_id = meeting_id.strip()
        if not normalized_id:
            msg = "meeting_id must be non-empty"
            raise RequestValidationError(msg)
        meeting = self._repository.get_meeting(MeetingId(normalized_id))
        if meeting is None or not _is_target_meeting(meeting):
            msg = f"Meeting '{normalized_id}' was not found"
            raise RecordNotFoundError(msg)
        transcript = self._repository.get_transcript(meeting.id)
        if (
            transcript is None
            or meeting.versions.transcription != transcript.transcription_version
            or (
                meeting.recordings
                and transcript.recording_id
                not in {recording.id for recording in meeting.recordings}
            )
        ):
            msg = f"Transcript for meeting '{normalized_id}' was not found"
            raise RecordNotFoundError(msg)

        recording_url = _recording_url(meeting)
        topics = tuple(
            topic
            for topic in self._repository.list_meeting_topics(meeting_id=meeting.id)
            if topic.classification_version == meeting.versions.enrichment
        )
        return MeetingDetailResponse(
            id=str(meeting.id),
            city=meeting.city,
            state=meeting.state,
            governing_body=meeting.governing_body,
            title=meeting.title,
            occurred_at=meeting.occurred_at,
            source_url=meeting.source_url,
            recording_url=recording_url,
            agenda_url=meeting.agenda_url,
            minutes_url=meeting.minutes_url,
            processing_status=meeting.processing_status,
            transcript=TranscriptResponse(
                language=transcript.language,
                duration_seconds=transcript.duration_seconds,
                segments=tuple(
                    TranscriptSegmentResponse(
                        id=str(segment.id),
                        sequence=segment.sequence,
                        start_seconds=segment.start_seconds,
                        end_seconds=segment.end_seconds,
                        speaker=(
                            SpeakerResponse(
                                label=segment.speaker.label,
                                source=segment.speaker.source,
                            )
                            if segment.speaker is not None
                            else None
                        ),
                        text=segment.text,
                        confidence=segment.confidence,
                    )
                    for segment in sorted(transcript.segments, key=lambda item: item.sequence)
                ),
            ),
            topics=tuple(
                MeetingTopicResponse(
                    id=str(topic.id),
                    canonical_topic=topic.canonical_topic,
                    description=topic.description,
                    extracted_labels=topic.extracted_labels,
                    related_concepts=topic.related_concepts,
                    attention_score=topic.attention_score,
                    estimated_duration_seconds=topic.estimated_duration_seconds,
                    occurrence_count=topic.occurrence_count,
                    evidence=_evidence_responses(
                        topic.evidence,
                        meeting=meeting,
                    ),
                )
                for topic in topics
            ),
        )

    def operational_metrics(self, *, manual_topic_errors: int) -> OperationalMetricsResponse:
        metrics = OperationalMetricsCalculator(self._repository).calculate(
            ManualTopicErrorInput(count=manual_topic_errors)
        )
        return OperationalMetricsResponse(
            corpus_meeting_count=metrics.corpus_meeting_count,
            discovered_meeting_count=metrics.discovered_meeting_count,
            ingestion_success=RateMetricResponse(
                successful=metrics.ingestion_success.successful,
                total=metrics.ingestion_success.total,
                rate=metrics.ingestion_success.rate,
            ),
            transcription_success=RateMetricResponse(
                successful=metrics.transcription_success.successful,
                total=metrics.transcription_success.total,
                rate=metrics.transcription_success.rate,
            ),
            enrichment_success=RateMetricResponse(
                successful=metrics.enrichment_success.successful,
                total=metrics.enrichment_success.total,
                rate=metrics.enrichment_success.rate,
            ),
            daily_processing_latency=tuple(
                DailyProcessingLatencyResponse(
                    processing_date=item.processing_date,
                    run_count=item.run_count,
                    average_seconds=item.average_seconds,
                    maximum_seconds=item.maximum_seconds,
                )
                for item in metrics.daily_processing_latency
            ),
            transcription_cost=StageCostMetricResponse(
                total_usd=metrics.transcription_cost.total_usd,
                attributed_meeting_count=metrics.transcription_cost.attributed_meeting_count,
                average_per_meeting_usd=(metrics.transcription_cost.average_per_meeting_usd),
            ),
            enrichment_cost=StageCostMetricResponse(
                total_usd=metrics.enrichment_cost.total_usd,
                attributed_meeting_count=metrics.enrichment_cost.attributed_meeting_count,
                average_per_meeting_usd=metrics.enrichment_cost.average_per_meeting_usd,
            ),
            failed_job_count=metrics.failed_job_count,
            manually_identified_topic_error_count=(metrics.manually_identified_topic_error_count),
            evidence_coverage=RateMetricResponse(
                successful=metrics.evidence_coverage.successful,
                total=metrics.evidence_coverage.total,
                rate=metrics.evidence_coverage.rate,
            ),
            timestamp_coverage=RateMetricResponse(
                successful=metrics.timestamp_coverage.successful,
                total=metrics.timestamp_coverage.total,
                rate=metrics.timestamp_coverage.rate,
            ),
        )


def _topic_meeting_response(group: _TopicMeetingGroup) -> TopicMeetingResponse:
    topics = tuple(sorted(group.topics, key=lambda topic: str(topic.id)))
    durations = tuple(
        topic.estimated_duration_seconds
        for topic in topics
        if topic.estimated_duration_seconds is not None
    )
    match_reason = (
        SearchMatchReason.CANONICAL_TOPIC
        if group.match_type is RelevanceType.DIRECT
        else SearchMatchReason.RELATED_CONCEPT
    )
    return TopicMeetingResponse(
        meeting_id=str(group.meeting.id),
        title=group.meeting.title,
        occurred_at=group.meeting.occurred_at,
        match_type=group.match_type,
        match_reasons=(match_reason,),
        attention_score=_stable_sum(topic.attention_score for topic in topics),
        estimated_duration_seconds=_stable_sum(durations) if durations else None,
        occurrence_count=sum(topic.occurrence_count for topic in topics),
        extracted_labels=_stable_unique(
            label for topic in topics for label in topic.extracted_labels
        ),
        source_url=group.meeting.source_url,
        recording_url=_recording_url(group.meeting),
        evidence=_evidence_responses(
            (evidence for topic in topics for evidence in topic.evidence),
            meeting=group.meeting,
        ),
    )


def _current_topics(
    meetings: Sequence[Meeting],
    topics: Sequence[MeetingTopic],
) -> tuple[MeetingTopic, ...]:
    enrichment_versions = {
        meeting.id: meeting.versions.enrichment
        for meeting in meetings
        if meeting.versions.enrichment is not None
    }
    return tuple(
        topic
        for topic in topics
        if enrichment_versions.get(topic.meeting_id) == topic.classification_version
    )


def _search_result_response(
    hit: SearchHit,
    *,
    request: SearchRequest,
    document: SearchIndexDocument,
) -> SearchResultResponse:
    return SearchResultResponse(
        meeting_id=str(hit.meeting.id),
        topic_id=str(hit.topic.id),
        canonical_topic=hit.topic.canonical_topic,
        title=hit.meeting.title,
        occurred_at=hit.meeting.occurred_at,
        match_type=hit.match_type,
        primary_match_reason=hit.reason,
        match_reasons=_all_match_reasons(hit, request=request, document=document),
        similarity=hit.similarity,
        attention_score=hit.topic.attention_score,
        source_url=hit.meeting.source_url,
        recording_url=_recording_url(hit.meeting),
        evidence=_evidence_responses(hit.evidence, meeting=hit.meeting),
    )


def _all_match_reasons(
    hit: SearchHit,
    *,
    request: SearchRequest,
    document: SearchIndexDocument,
) -> tuple[SearchMatchReason, ...]:
    query_tokens = _tokens(request.query)
    reasons: set[SearchMatchReason] = {hit.reason}
    if any(_contains_phrase(label, query_tokens) for label in hit.topic.extracted_labels):
        reasons.add(SearchMatchReason.DIRECT)
    if _contains_phrase(hit.topic.canonical_topic, query_tokens):
        reasons.add(SearchMatchReason.CANONICAL_TOPIC)
    if any(_indexed_evidence_matches(item, query_tokens) for item in document.evidence):
        reasons.add(SearchMatchReason.TRANSCRIPT_KEYWORD)
    if any(_contains_phrase(concept, query_tokens) for concept in hit.topic.related_concepts) or (
        hit.similarity is not None and hit.similarity >= request.semantic_similarity_threshold
    ):
        reasons.add(SearchMatchReason.RELATED_CONCEPT)
    return tuple(reason for reason in _MATCH_REASON_ORDER if reason in reasons)


def _indexed_evidence_matches(
    evidence: IndexedTopicEvidence,
    query_tokens: tuple[str, ...],
) -> bool:
    searchable_tokens = _tokens(
        " ".join(
            (
                evidence.evidence.excerpt,
                *(segment.text for segment in evidence.transcript_segments),
            )
        )
    )
    return _is_contiguous_subsequence(query_tokens, searchable_tokens) or set(query_tokens) <= set(
        searchable_tokens
    )


def _evidence_responses(
    evidence_items: Iterable[TopicEvidence],
    *,
    meeting: Meeting,
) -> tuple[EvidenceResponse, ...]:
    recording_url = _recording_url(meeting)
    ordered = sorted(
        evidence_items,
        key=lambda evidence: (
            evidence.start_seconds is None,
            evidence.start_seconds or 0.0,
            evidence.end_seconds is None,
            evidence.end_seconds or 0.0,
            evidence.excerpt,
        ),
    )
    return tuple(
        EvidenceResponse(
            transcript_segment_ids=tuple(
                str(segment_id) for segment_id in evidence.transcript_segment_ids
            ),
            excerpt=evidence.excerpt,
            start_seconds=evidence.start_seconds,
            end_seconds=evidence.end_seconds,
            relevance=evidence.relevance,
            confidence=evidence.confidence,
            source_url=meeting.source_url,
            recording_url=recording_url,
            recording_timestamp_url=_recording_timestamp_url(
                recording_url,
                evidence.start_seconds,
            ),
        )
        for evidence in ordered
    )


def _resolve_date_range(
    meetings: Sequence[Meeting],
    start_date: date | None,
    end_date: date | None,
) -> tuple[date, date]:
    target_dates = tuple(
        meeting.occurred_at.date() for meeting in meetings if _is_target_meeting(meeting)
    )
    fallback = datetime.now(tz=UTC).date()
    earliest = min(target_dates) if target_dates else fallback
    latest = max(target_dates) if target_dates else fallback
    resolved_start = start_date or min(earliest, end_date or earliest)
    resolved_end = end_date or max(latest, start_date or latest)
    _validate_optional_date_range(resolved_start, resolved_end)
    return resolved_start, resolved_end


def _validate_optional_date_range(start_date: date | None, end_date: date | None) -> None:
    if start_date is not None and end_date is not None and start_date > end_date:
        msg = "start_date must be on or before end_date"
        raise RequestValidationError(msg)


def _canonical_key(value: str) -> str:
    normalized = value.strip()
    if not normalized or not any(character.isalnum() for character in normalized):
        msg = "canonical_topic must contain a word or number"
        raise RequestValidationError(msg)
    return normalized.casefold()


def _recording_url(meeting: Meeting) -> HttpUrl | None:
    if meeting.recording_url is not None:
        return meeting.recording_url
    if not meeting.recordings:
        return None
    recording = meeting.recordings[0]
    return recording.stream_url or recording.source_url


def _recording_timestamp_url(
    recording_url: HttpUrl | None,
    start_seconds: float | None,
) -> HttpUrl | None:
    if recording_url is None or start_seconds is None:
        return None
    base_url, _fragment = urldefrag(str(recording_url))
    return HttpUrl(f"{base_url}#t={start_seconds:g}")


def _is_target_meeting(meeting: Meeting) -> bool:
    return (
        meeting.city.casefold() == "san diego"
        and meeting.state.casefold() == "ca"
        and meeting.governing_body.casefold() == "san diego city council"
    )


def _stable_sum(values: Iterable[float]) -> float:
    return fsum(sorted(values))


def _stable_unique(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(set(values), key=lambda value: (value.casefold(), value)))


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(_TOKEN_PATTERN.findall(text.casefold()))


def _contains_phrase(text: str, query_tokens: tuple[str, ...]) -> bool:
    return _is_contiguous_subsequence(query_tokens, _tokens(text))


def _is_contiguous_subsequence(needle: tuple[str, ...], haystack: tuple[str, ...]) -> bool:
    if len(needle) > len(haystack):
        return False
    return any(
        haystack[start : start + len(needle)] == needle
        for start in range(len(haystack) - len(needle) + 1)
    )


def _validation_message(error: ValidationError) -> str:
    first_error = error.errors(include_url=False)[0]
    return first_error["msg"]
