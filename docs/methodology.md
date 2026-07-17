# Methodology

Council Commons estimates substantive attention in the available San Diego City Council meeting
corpus. It does not measure public support, political importance, policy impact, sentiment, or all
San Diego government activity. Every result must link back to transcript evidence and the original
meeting source.

## Canonical Transcript

V1 transcribes every usable recording with Google Cloud Speech-to-Text V2 dynamic batch so meetings
share one timestamp and quality contract. Official captions and transcripts remain provenance,
quality-evaluation inputs, and possible recovery aids; they are not silently mixed into the
canonical transcript. Ordered segments retain timestamps, generic speaker labels when reliable,
confidence, recording identity, provider/model, and transcription version.

When provider output has no timestamped content, malformed offsets, unordered segments, or an
unexpected schema, transcription fails for that meeting. The system never fabricates a successful
empty transcript.

## Windowing And Extraction

`enrichment-v1` processes deterministic fixed windows of 12 transcript segments with a 2-segment
overlap. Segment IDs, ordering, timestamps, and speaker labels are preserved. Overlap supplies
context at boundaries; evidence spans sharing any segment are merged before scoring so overlap
cannot inflate occurrence counts or duration.

Gemini receives one typed window at a time and returns schema-constrained topics with primary or
secondary importance, substantive or procedural classification, supporting segment IDs, confidence,
and related concepts. Procedural output is excluded. Cited IDs must exist in the input window and
all normalized labels must account for extracted labels. Invalid output receives at most the
configured validation retries and then becomes a recorded failure.

Agendas can inform source metadata and future segmentation but do not prove discussion. Topic
classification always uses what was said in the transcript.

## Topic Normalization

Normalization is conservative and versioned. Labels are canonicalized only when they express the
same civic concept, such as "affordable housing" and "housing affordability." Original labels are
retained. Related but distinct issues, such as homelessness, housing affordability, and residential
zoning, stay separate even when they are useful search neighbors.

V1 uses a stable global canonical-label registry plus Gemini's typed normalization output. It does
not periodically and automatically recluster all history. A registry or prompt change increments
the enrichment/normalization version, reruns affected transcripts, and rebuilds downstream
aggregates. This prevents a label from changing meaning without a traceable version boundary.

## Attention V1

Evidence duration is the sum of selected transcript segment durations. A segment with both offsets
uses `end_seconds - start_seconds`; a segment missing either offset uses the documented fallback of
15 seconds. Merged evidence spans are counted once.

The meeting-topic score is:

```text
duration_seconds = sum(valid segment durations or 15-second fallbacks)
distinct_spans = count(merged substantive evidence spans)

attention_v1 =
    (duration_seconds * 1.0)
    + min(distinct_spans * 0.25, 2.0)
```

Duration is deliberately dominant. The occurrence contribution can never exceed 2 points, so many
brief mentions cannot outrank sustained discussion merely through repetition. The score is an
inspectable ranking unit, not a percentage. The UI must show estimated duration, meeting count, and
evidence alongside it rather than presenting a naked score.

At least one validated substantive evidence span with a non-empty excerpt and known transcript
segment IDs is required for a meeting topic to enter aggregation. V1 does not impose an additional
duration cutoff because timestamp fallback and meeting formats vary; passing-mention failures are
handled by substantive classification and evaluation.

## Aggregation

For canonical topic `t` and inclusive date range `D`, V1 computes:

```text
total_attention(t, D) = sum(meeting_topic_attention for matching meetings in D)
total_duration(t, D)  = sum(estimated evidence duration for matching meetings in D)
meeting_count(t, D)   = count(distinct matching meetings in D)
```

Homepage order is descending `total_attention`, then descending `meeting_count`, then deterministic
case-insensitive canonical-topic order. Breadth is a tie-breaker and is also exposed rather than
hidden. V1 persists the top five and their clipped monthly buckets for the selected inclusive range.
Reaggregation is deterministic for a fixed canonical input set and aggregation version.

## Search Semantics

Search uses persisted canonical topics, extracted labels, related concepts, evidence text, and
Gemini document embeddings. GCS stores the V1 production index; the typed search engine performs
deterministic cosine comparison over compatible persisted vectors, so a separate vector database
is not justified. Matching topic metadata seeds a centroid of persisted document vectors for
semantic expansion. Queries without a persisted lexical seed remain lexical. Page requests never
invoke Gemini.

Candidate generation and explanation use this precedence:

| Match reason | Meaning | Result label |
| --- | --- | --- |
| Extracted-label phrase | Case-folded query tokens form a contiguous phrase in a retained extracted label | `direct_match` |
| Canonical-topic phrase | Case-folded query tokens form a contiguous phrase in the canonical topic | `canonical_topic_match` |
| Transcript phrase/keywords | Evidence contains the contiguous query phrase or all query tokens | `transcript_keyword_match` |
| Semantic similarity | Persisted query/topic embeddings have cosine similarity at or above `0.70` | `related_concept` |
| Enrichment relevance | Gemini classified the cited evidence as directly about or conceptually related to its canonical topic | `direct` or `related` evidence |

Similarity alone never upgrades evidence to direct discussion. "Direct" requires a canonical/phrase
match or the offline relevance classification supported by cited transcript segments. Semantic
candidates below 0.70 are omitted in V1. Results are filtered by meeting occurrence date and ordered
by match-reason precedence, similarity, attention, recency, then stable topic ID. Each hit includes
the reason, meeting, evidence, timestamp when available, and source link.

Search favors precision and explanation over maximum recall. Person-name discovery, sentiment, and
inference about individuals are not V1 search features. Sensitive public-comment rules are defined
in `docs/security.md`.

## Evaluation And Versioning

Founder spot checks cover major-topic recall, passing mentions, evidence relevance, procedural
exclusion, duration direction, direct/related labeling, and normalization. The benchmark includes
long single-topic meetings, many short items, public comment, poor media, ambiguous boundaries, and
related but distinct topics. Real failures become fixtures.

Every output records ingestion, transcription, enrichment, prompt/model, attention, embedding, and
aggregation versions as applicable. A methodology change is compared against the benchmark before
promotion and reruns only the affected stage plus downstream stages.
