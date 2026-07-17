from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from apps.streamlit.models import (
    MeetingDetailResponse,
    SearchResponse,
    TopicDetailResponse,
    TopTopicsResponse,
)

if TYPE_CHECKING:
    from datetime import date
    from typing import Self

    from pydantic import HttpUrl

    from packages.civic_domain.config import Settings

ResponseModel = TypeVar("ResponseModel", bound=BaseModel)
NOT_FOUND_STATUS = 404


class ApiError(RuntimeError):
    """Safe, user-displayable failure from the Council Commons read API."""


class ApiUnavailableError(ApiError):
    """The read API could not be reached."""


class ApiResponseError(ApiError):
    """The read API returned an unsuccessful HTTP response."""


class ApiValidationError(ApiError):
    """The read API response did not satisfy the UI contract."""


class CivicApiClient:
    """Focused synchronous client for Streamlit's read-only serving path."""

    def __init__(
        self,
        *,
        base_url: str | HttpUrl,
        timeout_seconds: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=str(base_url).rstrip("/"),
            timeout=timeout_seconds,
            transport=transport,
            headers={"Accept": "application/json"},
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> CivicApiClient:
        return cls(
            base_url=settings.api_base_url,
            timeout_seconds=settings.http_timeout_seconds,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def top_topics(self, *, start_date: date, end_date: date) -> TopTopicsResponse:
        return self._get(
            "/v1/topics",
            params={
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
            response_model=TopTopicsResponse,
        )

    def topic(
        self,
        canonical_topic: str,
        *,
        start_date: date,
        end_date: date,
    ) -> TopicDetailResponse:
        topic_path = quote(canonical_topic, safe="")
        return self._get(
            f"/v1/topics/{topic_path}",
            params={"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
            response_model=TopicDetailResponse,
        )

    def meeting(self, meeting_id: str) -> MeetingDetailResponse:
        meeting_path = quote(meeting_id, safe="")
        return self._get(
            f"/v1/meetings/{meeting_path}",
            params=None,
            response_model=MeetingDetailResponse,
        )

    def search(
        self,
        query: str,
        *,
        start_date: date,
        end_date: date,
    ) -> SearchResponse:
        return self._get(
            "/v1/search",
            params={
                "query": query,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "limit": "20",
            },
            response_model=SearchResponse,
        )

    def _get(
        self,
        path: str,
        *,
        params: dict[str, str] | None,
        response_model: type[ResponseModel],
    ) -> ResponseModel:
        try:
            response = self._client.get(path, params=params)
            response.raise_for_status()
        except httpx.RequestError as exc:
            msg = "Council Commons could not reach the civic data service. Please try again."
            raise ApiUnavailableError(msg) from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == NOT_FOUND_STATUS:
                msg = "That civic record is not available in the current corpus."
            else:
                msg = "The civic data service could not complete this request. Please try again."
            raise ApiResponseError(msg) from exc

        try:
            return response_model.model_validate_json(response.content)
        except (ValidationError, ValueError) as exc:
            msg = "The civic data service returned data the newsroom could not verify."
            raise ApiValidationError(msg) from exc
