# Evaluation And Local Demonstration

## Corpus Status

`evaluations/benchmarks/synthetic_development_v1.json` is a small, versioned development
benchmark. Every source uses a reserved `.test` URL, every review record is marked
`synthetic_expectation`, and the manifest validates that
`satisfies_real_release_corpus` is `false`.

These fixtures are useful for schema, evaluator, and prompt-pipeline development. They are not
reviewed San Diego meeting transcripts and do not satisfy either the required real benchmark
corpus or the real 30-meeting V1 release corpus. Build the release benchmark from founder-reviewed
real meetings and preserve their public source URLs before using scores for a release decision.

The deployed prototype has a separate 30-meeting real `official-vtt-v2` corpus. That production
corpus satisfies the vertical-slice volume target but does not become a reviewed benchmark until the
founder spot-check template is completed against selected meetings.

The synthetic manifest covers different years, meeting types, duration bands, recording-quality
bands, public comment, procedural content, ambiguous boundaries, and related-but-distinct topics.
Its contract is defined in `evaluations/schemas.py`.

## Evaluation Input

The evaluator consumes one or more JSON files containing a strict `EvaluationRun`. Each result is
the canonical `packages.enrichment.models.EnrichmentResult` emitted by one coherent combination of
pipeline, prompt, model, and attention versions.

```json
{
  "label": "candidate-pipeline-v2",
  "results": [
    {
      "meeting_id": "synthetic-benchmark-2024-regular",
      "transcript_fingerprint": "...",
      "cache_key": "...",
      "enrichment_version": "enrichment-v2",
      "model_version": "gemini-model-version",
      "prompt_versions": {
        "topic_extraction": "topic-extraction-v2",
        "topic_normalization": "topic-normalization-v1",
        "relevance_classification": "relevance-v1",
        "neutral_description": "description-v1"
      },
      "attention_version": "attention-v1",
      "topics": []
    }
  ]
}
```

Run one candidate:

```bash
uv run python -m scripts.evaluate --results /path/to/candidate.json
```

Compare a candidate with a baseline. The first run is the baseline and each later run gets a typed
delta report:

```bash
uv run python -m scripts.evaluate \
  --benchmark evaluations/benchmarks/synthetic_development_v1.json \
  --results /path/to/baseline.json \
  --results /path/to/candidate.json \
  --output evaluations/reports/local-comparison.json
```

Input validation rejects extra fields, duplicate meetings, mixed version identities within one
run, malformed enrichment results, and results for meetings absent from the selected benchmark.
Missing benchmark meetings remain in the denominator and reduce recall and evidence coverage.

## Reported Measures

The JSON report contains exact numerators and denominators rather than only rounded scores.

| Measure | Meaning |
| --- | --- |
| Major-topic recall | Expected major topics matched by canonical label or a reviewed accepted label |
| Forbidden-topic violations | Predicted topics matching a reviewed forbidden topic or alias |
| Evidence coverage | Expected transcript segment IDs cited by the matched topic |
| Attention-range accuracy | Matched topics whose duration, and optional score, fall within reviewed bounds |
| Procedural exclusion | Procedural benchmark segment IDs not cited by any predicted topic |
| Normalization fidelity | Matched topics whose canonical label equals the reviewed canonical label |

Recall and normalization are intentionally separate. A predicted `Affordable housing` label can
match the expected `Housing affordability` topic for recall while still failing normalization
fidelity if the canonical output did not preserve the reviewed target label.

Automated measures support comparison; they do not replace judgment. Use
`evaluations/reports/founder_spot_check_template.md` for all eight PRD quality questions and the
timed under-one-minute product journey. Add real failures to a reviewed real benchmark version.

## Synthetic Local Demo

Create deterministic local UI data with:

```bash
uv run python -m scripts.seed_demo
```

The command replaces the configured local demo artifacts with exactly 30 clearly labeled
`[SYNTHETIC DEMO]` meetings. They span May 1 through June 28, 2026, and include canonical
timestamped transcripts, three evidence-backed topics per meeting, full-range top-five aggregates,
date buckets, and a search index embedded by the deterministic local hash provider.

Default outputs are controlled by `COUNCIL_LOCAL_DATA_PATH` and
`COUNCIL_LOCAL_SEARCH_INDEX_PATH`. Paths can be overridden for an isolated demonstration:

```bash
uv run python -m scripts.seed_demo \
  --data-path /tmp/council-commons-demo/data.json \
  --search-index-path /tmp/council-commons-demo/search-index.json
```

Rerunning the command produces byte-identical artifacts. It refuses to run when
`COUNCIL_ENVIRONMENT=production` and refuses every non-local persistence backend. The demo data is
synthetic and does not satisfy the required real 30-meeting release corpus.

## Targeted Verification

```bash
uv run pytest tests/evaluations tests/scripts
uv run ruff format --check evaluations scripts/evaluate.py scripts/seed_demo.py \
  tests/evaluations tests/scripts
uv run ruff check evaluations scripts/evaluate.py scripts/seed_demo.py \
  tests/evaluations tests/scripts
uv run pyright evaluations scripts/evaluate.py scripts/seed_demo.py \
  tests/evaluations tests/scripts
```
