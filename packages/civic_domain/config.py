from enum import StrEnum
from pathlib import Path

from pydantic import Field, HttpUrl
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    PRODUCTION = "production"


class PersistenceBackend(StrEnum):
    LOCAL = "local"
    BIGQUERY = "bigquery"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="COUNCIL_",
        extra="ignore",
        frozen=True,
    )

    environment: Environment = Environment.LOCAL
    persistence_backend: PersistenceBackend = PersistenceBackend.LOCAL
    gcp_project: str | None = None
    gcp_location: str = "us-central1"
    bigquery_dataset: str = "council_commons"
    artifact_bucket: str | None = None
    gemini_model: str = "gemini-2.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_input_usd_per_million_tokens: float = Field(default=0.10, ge=0.0)
    gemini_output_usd_per_million_tokens: float = Field(default=0.40, ge=0.0)
    embedding_input_usd_per_million_tokens: float = Field(default=0.15, ge=0.0)
    speech_usd_per_minute: float = Field(default=0.003, ge=0.0)
    speech_recognizer: str = "_"
    local_data_path: Path = Path("artifacts/local-data.json")
    local_search_index_path: Path = Path("artifacts/search-index.json")
    local_object_store_path: Path = Path("artifacts/objects")
    api_base_url: HttpUrl = HttpUrl("http://localhost:8000")
    granicus_archive_url: HttpUrl = HttpUrl(
        "https://sandiego.granicus.com/ViewPublisher.php?view_id=3"
    )
    http_timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    max_download_bytes: int = Field(default=2_147_483_648, gt=0)
    transcript_window_segments: int = Field(default=200, ge=1, le=500)
    transcript_window_overlap: int = Field(default=20, ge=0, le=100)
    occurrence_weight: float = Field(default=0.25, ge=0.0, le=1.0)
    max_occurrence_component: float = Field(default=2.0, ge=0.0)
    semantic_related_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    max_retries: int = Field(default=3, ge=0, le=10)
    gemini_retry_backoff_seconds: float = Field(default=5.0, ge=0.0, le=300.0)
    gemini_transformation_batch_size: int = Field(default=4, ge=1, le=50)
    gemini_normalization_batch_size: int = Field(default=50, ge=1, le=100)


def load_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue]
