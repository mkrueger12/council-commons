from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.civic_domain.config import Settings


class AttentionFormulaConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    version: str = Field(default="attention-v1", min_length=1)
    duration_weight: float = Field(default=1.0, gt=0.0)
    occurrence_weight: float = Field(default=0.25, ge=0.0)
    max_occurrence_component: float = Field(default=2.0, ge=0.0)
    fallback_seconds_per_segment: float = Field(default=15.0, gt=0.0)

    @model_validator(mode="after")
    def require_duration_dominance(self) -> Self:
        if self.duration_weight <= self.occurrence_weight:
            msg = "duration weight must be greater than occurrence weight"
            raise ValueError(msg)
        return self


class EnrichmentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    version: str = Field(default="enrichment-v1", min_length=1)
    window_segments: int = Field(default=12, ge=1)
    window_overlap: int = Field(default=2, ge=0)
    transformation_batch_size: int = Field(default=4, ge=1, le=50)
    normalization_batch_size: int = Field(default=50, ge=1, le=100)
    attention: AttentionFormulaConfig = Field(default_factory=AttentionFormulaConfig)

    @model_validator(mode="after")
    def validate_window_overlap(self) -> Self:
        if self.window_overlap >= self.window_segments:
            msg = "window overlap must be smaller than the window size"
            raise ValueError(msg)
        return self

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        enrichment_version: str = "enrichment-v2",
        attention_version: str = "attention-v1",
    ) -> Self:
        return cls(
            version=enrichment_version,
            window_segments=settings.transcript_window_segments,
            window_overlap=settings.transcript_window_overlap,
            transformation_batch_size=settings.gemini_transformation_batch_size,
            normalization_batch_size=settings.gemini_normalization_batch_size,
            attention=AttentionFormulaConfig(
                version=attention_version,
                occurrence_weight=settings.occurrence_weight,
                max_occurrence_component=settings.max_occurrence_component,
            ),
        )
