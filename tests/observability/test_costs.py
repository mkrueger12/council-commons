from decimal import Decimal

import pytest
from pydantic import ValidationError

from packages.observability import (
    GeminiPricing,
    GeminiUsage,
    SpeechPricing,
    SpeechUsage,
    calculate_gemini_cost,
    calculate_speech_cost,
)


def test_speech_cost_uses_billed_minutes() -> None:
    cost = calculate_speech_cost(
        SpeechUsage(billed_minutes=Decimal("12.5")),
        SpeechPricing(usd_per_minute=Decimal("0.016")),
    )

    assert cost.billed_minutes == Decimal("12.5")
    assert cost.total_usd == Decimal("0.2000")


def test_gemini_cost_prices_input_and_output_units_independently() -> None:
    cost = calculate_gemini_cost(
        GeminiUsage(input_units=2_000_000, output_units=500_000),
        GeminiPricing(
            input_usd_per_million_units=Decimal("0.075"),
            output_usd_per_million_units=Decimal("0.30"),
        ),
    )

    assert cost.input_cost_usd == Decimal("0.150")
    assert cost.output_cost_usd == Decimal("0.150")
    assert cost.total_usd == Decimal("0.300")


def test_cost_inputs_reject_negative_usage() -> None:
    with pytest.raises(ValidationError):
        SpeechUsage(billed_minutes=Decimal("-0.1"))
