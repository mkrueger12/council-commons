# Council Commons

Council Commons turns public San Diego City Council meetings into structured,
searchable, evidence-backed civic information. It measures substantive attention in
council meetings; it does not measure public opinion or all San Diego government activity.

The V1 system has three independently runnable pipelines:

1. Ingestion discovers San Diego meetings and produces canonical timestamped transcripts.
2. Enrichment extracts and normalizes topics, evidence, and inspectable attention scores.
3. Aggregation precomputes date-filtered rankings and a transparent semantic search index.

FastAPI and Streamlit read persisted serving data. They never invoke Gemini during a page
request.

## Local Setup

Python 3.12 and [`uv`](https://docs.astral.sh/uv/) are required.

```bash
uv sync
cp .env.example .env
uv run python -m scripts.seed_demo
```

Start the read API and civic front page in separate terminals:

```bash
uv run uvicorn apps.api.main:app --reload
uv run streamlit run apps/streamlit/main.py
```

Run individual pipeline stages:

```bash
uv run python -m apps.worker.main ingest
uv run python -m apps.worker.main transcribe
uv run python -m apps.worker.main enrich
uv run python -m apps.worker.main aggregate
uv run python -m apps.worker.main index
uv run python -m apps.worker.main daily
```

Production stages require Application Default Credentials plus the GCP values documented
in `.env.example`. Local mode uses the same domain contracts with a file-backed repository
and deterministic development providers.

## Validation

Every change must pass the same deterministic gates used by CI:

```bash
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
```

## Documentation

- `docs/architecture.md`: pipeline and storage ownership
- `docs/san-diego-source-research.md`: source sampling and adapter constraints
- `docs/methodology.md`: topic, attention, and search semantics
- `docs/operations.md`: local and Cloud Run workflows, retries, and recovery
- `docs/security.md`: public-data, provenance, and sensitive-comment policy
- `docs/dependencies.md`: dependency review and replacement strategy
- `docs/data-dictionary.md`: persisted entities, migration, and version semantics

## Corpus Limitation

Results describe substantive discussion in the available **San Diego City Council meeting
corpus only**. They are not claims about public support, political importance, policy impact,
or the views and priorities of all San Diego residents.
