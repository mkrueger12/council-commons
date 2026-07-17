from __future__ import annotations

import sys
from decimal import Decimal
from typing import TYPE_CHECKING

from apps.worker.models import WorkerPricing
from apps.worker.orchestrator import SEARCH_INDEX_VERSION, Worker
from apps.worker.storage import LocalObjectStore
from packages.aggregation import AGGREGATION_VERSION, AggregationPipeline
from packages.civic_domain.config import Environment, Settings, load_settings
from packages.enrichment import (
    DeterministicTopicExtractionEngine,
    EnrichmentConfig,
    EnrichmentPipeline,
    GeminiVertexTopicExtractionEngine,
    InMemoryEnrichmentCache,
    ObjectStoreStructuredOutputCache,
)
from packages.ingestion import (
    GRANICUS_MEDIA_HOSTS,
    MediaDownloadConfig,
    MediaDownloader,
    SanDiegoGranicusAdapter,
    SourceClientConfig,
    SourceHttpClient,
)
from packages.ingestion.granicus import SAN_DIEGO_SOURCE_HOSTS
from packages.observability import StructuredJsonLogger
from packages.persistence import GCSObjectStore, repository_from_settings
from packages.search import (
    DeterministicEmbeddingProvider,
    GeminiVertexEmbeddingProvider,
    LocalJsonSearchIndexStore,
    ObjectStoreSearchIndexStore,
)
from packages.transcription import (
    FakeTranscriptionProvider,
    GoogleSpeechV2Config,
    GoogleSpeechV2Provider,
    MemoryTranscriptionCache,
    NormalizedTranscription,
    NormalizedTranscriptSegment,
    OfficialVttTranscriptProvider,
)

if TYPE_CHECKING:
    from packages.enrichment.engine import TopicExtractionEngine
    from packages.persistence.contracts import ObjectStore
    from packages.search.embeddings import EmbeddingProvider
    from packages.search.persistence import SearchIndexStore
    from packages.transcription.provider import TranscriptionProvider


def build_worker(settings: Settings | None = None) -> Worker:
    configured = settings or load_settings()
    repository = repository_from_settings(configured)
    source_client = SourceHttpClient(
        SourceClientConfig(
            allowed_hosts=SAN_DIEGO_SOURCE_HOSTS,
            timeout_seconds=configured.http_timeout_seconds,
            max_retries=min(configured.max_retries, 5),
        )
    )
    source_adapter = SanDiegoGranicusAdapter(
        source_client,
        archive_url=configured.granicus_archive_url,
    )
    media_downloader = MediaDownloader(
        MediaDownloadConfig(
            allowed_hosts=GRANICUS_MEDIA_HOSTS,
            timeout_seconds=configured.http_timeout_seconds,
            max_download_bytes=configured.max_download_bytes,
            max_retries=min(configured.max_retries, 5),
        )
    )
    enrichment_config = EnrichmentConfig.from_settings(configured)

    object_store: ObjectStore
    transcription_provider: TranscriptionProvider
    topic_engine: TopicExtractionEngine
    embedding_provider: EmbeddingProvider
    search_index_store: SearchIndexStore
    if configured.environment in {Environment.LOCAL, Environment.TEST}:
        object_store = LocalObjectStore(configured.local_object_store_path)
        transcription_provider = FakeTranscriptionProvider(_local_transcription())
        topic_engine = DeterministicTopicExtractionEngine()
        embedding_provider = DeterministicEmbeddingProvider()
        search_index_store = LocalJsonSearchIndexStore(configured.local_search_index_path)
    else:
        project = _required(configured.gcp_project, "COUNCIL_GCP_PROJECT")
        bucket = _required(configured.artifact_bucket, "COUNCIL_ARTIFACT_BUCKET")
        object_store = GCSObjectStore(bucket=bucket, project=project)
        transcription_provider = GoogleSpeechV2Provider(
            GoogleSpeechV2Config(
                project_id=project,
                location=configured.gcp_location,
                recognizer=configured.speech_recognizer,
                output_gcs_uri=f"gs://{bucket}/transient/speech",
            )
        )
        topic_engine = GeminiVertexTopicExtractionEngine.from_settings(
            configured,
            structured_output_cache=ObjectStoreStructuredOutputCache(object_store),
        )
        embedding_provider = GeminiVertexEmbeddingProvider.from_settings(configured)
        search_index_store = ObjectStoreSearchIndexStore(object_store)

    enrichment_pipeline = EnrichmentPipeline(
        topic_engine,
        config=enrichment_config,
        cache=InMemoryEnrichmentCache(),
    )
    return Worker(
        repository=repository,
        source_adapter=source_adapter,
        media_downloader=media_downloader,
        object_store=object_store,
        transcription_provider=transcription_provider,
        transcription_cache=MemoryTranscriptionCache(),
        enrichment_pipeline=enrichment_pipeline,
        enrichment_version=enrichment_config.version,
        aggregation_pipeline=AggregationPipeline(
            repository,
            pipeline_version=AGGREGATION_VERSION,
        ),
        aggregation_version=AGGREGATION_VERSION,
        embedding_provider=embedding_provider,
        search_index_store=search_index_store,
        search_index_version=SEARCH_INDEX_VERSION,
        logger=StructuredJsonLogger(sys.stdout),
        official_transcript_provider=(
            OfficialVttTranscriptProvider()
            if configured.environment is Environment.PRODUCTION
            else None
        ),
        caption_loader=(
            source_client if configured.environment is Environment.PRODUCTION else None
        ),
        pricing=WorkerPricing(
            speech_usd_per_minute=Decimal(str(configured.speech_usd_per_minute)),
            gemini_input_usd_per_million_tokens=Decimal(
                str(configured.gemini_input_usd_per_million_tokens)
            ),
            gemini_output_usd_per_million_tokens=Decimal(
                str(configured.gemini_output_usd_per_million_tokens)
            ),
            embedding_input_usd_per_million_tokens=Decimal(
                str(configured.embedding_input_usd_per_million_tokens)
            ),
        ),
        closeables=(source_client, media_downloader),
    )


def _local_transcription() -> NormalizedTranscription:
    return NormalizedTranscription(
        language="en-US",
        duration_seconds=10.0,
        segments=(
            NormalizedTranscriptSegment(
                start_seconds=0.0,
                end_seconds=10.0,
                text="Local deterministic transcript for pipeline development.",
                speaker_label="Speaker 1",
                confidence=1.0,
            ),
        ),
    )


def _required(value: str | None, environment_name: str) -> str:
    if value is None or not value.strip():
        msg = f"{environment_name} is required in production"
        raise ValueError(msg)
    return value
