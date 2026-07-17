from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

NonNegativeDecimal = Annotated[
    Decimal,
    Field(ge=Decimal(0), allow_inf_nan=False),
]
NonNegativeInt = Annotated[int, Field(ge=0)]
_ONE_MILLION = Decimal(1_000_000)


class CostModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class SpeechUsage(CostModel):
    billed_minutes: NonNegativeDecimal


class SpeechPricing(CostModel):
    usd_per_minute: NonNegativeDecimal


class SpeechCost(CostModel):
    currency: Literal["USD"] = "USD"
    billed_minutes: NonNegativeDecimal
    total_usd: NonNegativeDecimal


class GeminiUsage(CostModel):
    input_units: NonNegativeInt
    output_units: NonNegativeInt


class GeminiPricing(CostModel):
    input_usd_per_million_units: NonNegativeDecimal
    output_usd_per_million_units: NonNegativeDecimal


class GeminiCost(CostModel):
    currency: Literal["USD"] = "USD"
    input_cost_usd: NonNegativeDecimal
    output_cost_usd: NonNegativeDecimal
    total_usd: NonNegativeDecimal


class CostCalculator:
    """Exact, vendor-object-free cost calculations for metered model usage."""

    @staticmethod
    def speech(usage: SpeechUsage, pricing: SpeechPricing) -> SpeechCost:
        total = usage.billed_minutes * pricing.usd_per_minute
        return SpeechCost(billed_minutes=usage.billed_minutes, total_usd=total)

    @staticmethod
    def gemini(usage: GeminiUsage, pricing: GeminiPricing) -> GeminiCost:
        input_cost = Decimal(usage.input_units) * pricing.input_usd_per_million_units / _ONE_MILLION
        output_cost = (
            Decimal(usage.output_units) * pricing.output_usd_per_million_units / _ONE_MILLION
        )
        return GeminiCost(
            input_cost_usd=input_cost,
            output_cost_usd=output_cost,
            total_usd=input_cost + output_cost,
        )


def calculate_speech_cost(usage: SpeechUsage, pricing: SpeechPricing) -> SpeechCost:
    return CostCalculator.speech(usage, pricing)


def calculate_gemini_cost(usage: GeminiUsage, pricing: GeminiPricing) -> GeminiCost:
    return CostCalculator.gemini(usage, pricing)
