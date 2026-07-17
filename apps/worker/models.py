from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.civic_domain.models import (  # noqa: TC001 - Pydantic resolves this annotation.
    PipelineRunSummary,
)


class WorkerModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DailyRunResult(WorkerModel):
    stages: tuple[PipelineRunSummary, ...] = Field(min_length=5)

    @model_validator(mode="after")
    def require_distinct_stages(self) -> DailyRunResult:
        stage_names = tuple(summary.stage for summary in self.stages)
        if len(stage_names) != len(set(stage_names)):
            msg = "daily run summaries must contain each stage at most once"
            raise ValueError(msg)
        return self

    @property
    def failed(self) -> int:
        return sum(summary.failed for summary in self.stages)


class WorkerPricing(WorkerModel):
    speech_usd_per_minute: Decimal = Field(default=Decimal(0), ge=Decimal(0))
    gemini_input_usd_per_million_tokens: Decimal = Field(default=Decimal(0), ge=Decimal(0))
    gemini_output_usd_per_million_tokens: Decimal = Field(default=Decimal(0), ge=Decimal(0))
    embedding_input_usd_per_million_tokens: Decimal = Field(default=Decimal(0), ge=Decimal(0))
