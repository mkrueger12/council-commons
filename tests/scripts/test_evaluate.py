from pathlib import Path

import pytest

from evaluations import (
    EvaluationRun,
    EvaluationSuiteReport,
    load_benchmark_manifest,
)
from packages.enrichment.models import EnrichmentResult, PromptVersions
from scripts.evaluate import main

MANIFEST_PATH = (
    Path(__file__).resolve().parents[2]
    / "evaluations"
    / "benchmarks"
    / "synthetic_development_v1.json"
)


def test_cli_writes_valid_deterministic_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    meeting_id = load_benchmark_manifest(MANIFEST_PATH).examples[0].meeting_id
    run = EvaluationRun(
        label="cli-smoke",
        results=(
            EnrichmentResult(
                meeting_id=meeting_id,
                transcript_fingerprint="fingerprint",
                cache_key="cache-key",
                enrichment_version="enrichment-cli-v1",
                model_version="model-cli-v1",
                prompt_versions=PromptVersions(
                    topic_extraction="extract-cli-v1",
                    topic_normalization="normalize-cli-v1",
                    relevance_classification="relevance-cli-v1",
                    neutral_description="description-cli-v1",
                ),
                attention_version="attention-cli-v1",
                topics=(),
            ),
        ),
    )
    results_path = tmp_path / "run.json"
    output_path = tmp_path / "report.json"
    results_path.write_text(run.model_dump_json(indent=2), encoding="utf-8")

    exit_code = main(
        (
            "--benchmark",
            str(MANIFEST_PATH),
            "--results",
            str(results_path),
            "--output",
            str(output_path),
        )
    )

    assert exit_code == 0
    report = EvaluationSuiteReport.model_validate_json(output_path.read_bytes())
    assert report.reports[0].label == "cli-smoke"
    assert report.reports[0].metrics.major_topic_recall.rate == 0.0
    assert capsys.readouterr().out == output_path.read_text(encoding="utf-8")
