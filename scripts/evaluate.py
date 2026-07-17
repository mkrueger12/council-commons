from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from evaluations.evaluator import (
    EvaluationError,
    evaluate_runs,
    load_benchmark_manifest,
    load_evaluation_run,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

DEFAULT_BENCHMARK_PATH = (
    Path(__file__).resolve().parents[1]
    / "evaluations"
    / "benchmarks"
    / "synthetic_development_v1.json"
)


class _Arguments(argparse.Namespace):
    benchmark: Path
    results: list[Path]
    output: Path | None


def _parse_arguments(arguments: Sequence[str] | None) -> _Arguments:
    parser = argparse.ArgumentParser(
        description=("Evaluate versioned EnrichmentResult runs against a typed benchmark manifest")
    )
    parser.add_argument("--benchmark", type=Path, default=DEFAULT_BENCHMARK_PATH)
    parser.add_argument(
        "--results",
        type=Path,
        action="append",
        required=True,
        help="EvaluationRun JSON; repeat for baseline and candidate comparisons",
    )
    parser.add_argument("--output", type=Path, help="Optional path for the JSON report")
    namespace = _Arguments()
    parser.parse_args(arguments, namespace=namespace)
    return namespace


def main(arguments: Sequence[str] | None = None) -> int:
    parsed = _parse_arguments(arguments)
    try:
        manifest = load_benchmark_manifest(parsed.benchmark)
        runs = tuple(load_evaluation_run(path) for path in parsed.results)
        report = evaluate_runs(manifest, runs)
        serialized = f"{report.model_dump_json(indent=2)}\n"
        if parsed.output is not None:
            parsed.output.parent.mkdir(parents=True, exist_ok=True)
            parsed.output.write_text(serialized, encoding="utf-8")
    except (EvaluationError, OSError, ValidationError) as error:
        sys.stderr.write(f"Evaluation failed: {error}\n")
        return 2

    sys.stdout.write(serialized)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
