from __future__ import annotations

from datetime import date  # noqa: TC003 - FastAPI resolves endpoint annotations at runtime.
from typing import Annotated

from fastapi import FastAPI, Path, Query, Request
from fastapi.responses import JSONResponse

from apps.api.read_service import (
    ReadService,
    RecordNotFoundError,
    RequestValidationError,
    SearchUnavailableError,
)
from apps.api.schemas import (
    HealthResponse,
    MeetingDetailResponse,
    OperationalMetricsResponse,
    SearchResponse,
    TopicDetailResponse,
    TopicRankingResponse,
)
from packages.civic_domain.config import Environment, Settings, load_settings
from packages.persistence import GCSObjectStore, Repository, repository_from_settings
from packages.search import (
    LocalJsonSearchIndexStore,
    ObjectStoreSearchIndexStore,
    SearchIndex,
    SearchIndexStore,
)


class _StaticSearchIndexStore:
    def __init__(self, index: SearchIndex) -> None:
        self._index = index

    def save(self, index: SearchIndex) -> None:
        self._index = index

    def load(self) -> SearchIndex:
        return self._index


def create_app(
    *,
    settings: Settings | None = None,
    repository: Repository | None = None,
    index_store: SearchIndexStore | None = None,
    search_index: SearchIndex | None = None,
) -> FastAPI:
    """Build the read API with explicit seams for local and production dependencies."""
    service = _read_service(
        settings=settings,
        repository=repository,
        index_store=index_store,
        search_index=search_index,
    )
    api = FastAPI(
        title="Council Commons Read API",
        version="1.0.0",
        description="Evidence-backed San Diego City Council meeting data.",
    )
    api.add_exception_handler(RecordNotFoundError, _not_found_handler)
    api.add_exception_handler(RequestValidationError, _validation_handler)
    api.add_exception_handler(SearchUnavailableError, _search_unavailable_handler)
    _register_routes(api, service)
    return api


def _read_service(
    *,
    settings: Settings | None,
    repository: Repository | None,
    index_store: SearchIndexStore | None,
    search_index: SearchIndex | None,
) -> ReadService:
    if index_store is not None and search_index is not None:
        msg = "Provide either index_store or search_index, not both"
        raise ValueError(msg)
    resolved_settings = settings or load_settings()
    resolved_repository = repository or repository_from_settings(resolved_settings)
    resolved_index_store: SearchIndexStore
    if index_store is not None:
        resolved_index_store = index_store
    elif search_index is not None:
        resolved_index_store = _StaticSearchIndexStore(search_index)
    else:
        resolved_index_store = _configured_index_store(resolved_settings)
    return ReadService(
        resolved_repository,
        resolved_index_store,
        semantic_similarity_threshold=resolved_settings.semantic_related_threshold,
    )


def _register_routes(api: FastAPI, service: ReadService) -> None:
    def _health() -> HealthResponse:
        return HealthResponse()

    def _top_topics(
        start_date: Annotated[date | None, Query()] = None,
        end_date: Annotated[date | None, Query()] = None,
    ) -> TopicRankingResponse:
        return service.top_topics(
            start_date=start_date,
            end_date=end_date,
        )

    def _topic_detail(
        canonical_topic: Annotated[str, Path(min_length=1, max_length=200)],
        start_date: Annotated[date | None, Query()] = None,
        end_date: Annotated[date | None, Query()] = None,
    ) -> TopicDetailResponse:
        return service.topic_detail(
            canonical_topic,
            start_date=start_date,
            end_date=end_date,
        )

    def _user_search(
        query: Annotated[str, Query(min_length=1, max_length=500)],
        start_date: Annotated[date | None, Query()] = None,
        end_date: Annotated[date | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> SearchResponse:
        return service.search(
            query,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )

    def _meeting_detail(
        meeting_id: Annotated[str, Path(min_length=1, max_length=200)],
    ) -> MeetingDetailResponse:
        return service.meeting_detail(meeting_id)

    def _operational_metrics(
        manual_topic_errors: Annotated[int, Query(ge=0)] = 0,
    ) -> OperationalMetricsResponse:
        return service.operational_metrics(manual_topic_errors=manual_topic_errors)

    api.add_api_route(
        "/health",
        _health,
        methods=["GET"],
        response_model=HealthResponse,
        tags=["operations"],
    )
    for ranking_path in ("/v1/topics/top", "/v1/topics", "/v1"):
        api.add_api_route(
            ranking_path,
            _top_topics,
            methods=["GET"],
            response_model=TopicRankingResponse,
            tags=["topics"],
        )
    api.add_api_route(
        "/v1/topics/{canonical_topic}",
        _topic_detail,
        methods=["GET"],
        response_model=TopicDetailResponse,
        tags=["topics"],
    )
    api.add_api_route(
        "/v1/search",
        _user_search,
        methods=["GET"],
        response_model=SearchResponse,
        tags=["search"],
    )
    api.add_api_route(
        "/v1/meetings/{meeting_id}",
        _meeting_detail,
        methods=["GET"],
        response_model=MeetingDetailResponse,
        tags=["meetings"],
    )
    for metrics_path in ("/v1/metrics", "/v1/metrics/operational"):
        api.add_api_route(
            metrics_path,
            _operational_metrics,
            methods=["GET"],
            response_model=OperationalMetricsResponse,
            tags=["operations"],
        )


def _configured_index_store(settings: Settings) -> SearchIndexStore:
    if settings.environment is not Environment.PRODUCTION:
        return LocalJsonSearchIndexStore(settings.local_search_index_path)
    if settings.artifact_bucket is None:
        msg = "COUNCIL_ARTIFACT_BUCKET is required in production"
        raise ValueError(msg)
    return ObjectStoreSearchIndexStore(
        GCSObjectStore(bucket=settings.artifact_bucket, project=settings.gcp_project)
    )


async def _not_found_handler(_request: Request, error: Exception) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(error)})


async def _validation_handler(_request: Request, error: Exception) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(error)})


async def _search_unavailable_handler(_request: Request, error: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(error)})


app = create_app()
