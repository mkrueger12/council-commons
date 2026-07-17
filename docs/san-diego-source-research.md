# San Diego City Council Source Research

Research date: 2026-07-16

## Scope and Recommendation

The V1 source is the City of San Diego's Granicus archive for City Council Meetings,
`view_id=3`. The recommended ingestion path is:

1. Poll the latest-100 video RSS feed for inexpensive daily discovery.
2. Merge RSS entries with the archive page by numeric Granicus `clip_id`.
3. Enrich each new clip from its player page for direct media, HLS, captions, and agenda
   index metadata.
4. Follow only validated document redirects and preserve the final OnBase URL.
5. Run a separate monthly OnBase backfill for historical document coverage.
6. Probe media from Cloud Run before selecting the production transcription transfer path.

This source supports the V1 San Diego City Council corpus, but it should not be interpreted as
all City of San Diego government activity. Even `view_id=3` contains occasional non-council
events, so records still require a governing-body filter.

## Source Inventory

| Surface | URL pattern | Use | Important limits |
| --- | --- | --- | --- |
| Granicus archive | `https://sandiego.granicus.com/ViewPublisher.php?view_id=3` | Full archive discovery, duration, clip ID, direct MP4, and document links | Large HTML page; dates can be publication/upload dates for historical imports |
| Video RSS | `https://sandiego.granicus.com/ViewPublisherRSS.php?view_id=3&mode=vpodcast` | Daily discovery and local date/time metadata | Latest 100 entries only |
| Agenda RSS | `https://sandiego.granicus.com/ViewPublisherRSS.php?view_id=3&mode=agendas` | Agenda cross-check and `AgendaViewer.php` links | Not a complete historical document system |
| Minutes RSS | `https://sandiego.granicus.com/ViewPublisherRSS.php?view_id=3&mode=minutes` | Historical minutes cross-check | Stale after 2024-10-29 |
| Player | `https://sandiego.granicus.com/MediaPlayer.php?view_id=3&clip_id={clip_id}` | HLS, MP4, captions, agenda index, and document metadata | HTML/JavaScript contract rather than a documented API |
| Caption track | `https://sandiego.granicus.com/videos/{clip_id}/captions.vtt` | Timestamped official captions when populated | Track presence does not prove usable caption text |
| OnBase | Current and legacy City document endpoints | Official agenda/minutes and attachments | Search limits require bounded date windows; legacy redirects can be stale |

## Stable Identity and Deduplication

The numeric Granicus `clip_id` is the best meeting-level identity. It appears in archive, RSS,
player, agenda, minutes, caption, and share URLs. Canonical meeting IDs therefore use:

```text
san-diego-city-council:granicus:{clip_id}
```

The RSS `<guid>` and the UUID in a direct MP4 filename are useful external identities, but they
are not interchangeable. Some delayed or imported entries have an RSS GUID that differs from
the eventual MP4 media UUID. Both should be retained as provenance, while the clip ID remains
the deduplication key.

Player agenda entries expose two more identifiers:

- `data-id`: a Granicus agenda-item numeric ID.
- `data-uid`: an agenda-item UUID, such as `4e772011-b79c-430b-bab1-056cfb32596a` on clip
  `9475`.

These identify indexed sections within a recording, not separate meetings. They are useful for
future agenda crosswalks and timestamp alignment.

## Representative Clips

### Clip 9475

`9475` is the July 14, 2026 "Tuesday Agenda Revised Added S500-S511" meeting. It demonstrates
the current source shape:

- RSS discovery with `gran:pubDateParts`.
- A stable numeric clip ID and RSS GUID.
- Direct MP4 with media UUID `a5a3b37a-3093-4a2f-95e0-80ec2e5a8b1f`.
- HLS at an `archive-stream.granicus.com` playlist URL.
- Timestamped VTT captions with substantive text.
- Indexed agenda points with numeric IDs, UUIDs, labels, and start seconds.

### Clip 9410

`9410` is titled "City Council Meeting November 18 1997" but was added to the archive in April
2026. It demonstrates two critical edge cases:

- The archive/RSS publication date is not always the meeting occurrence date. An explicit City
  Council date embedded in the title must take precedence, while the source publication values
  remain in provenance.
- The player advertises `/videos/9410/captions.vtt`, but the file contains only an empty
  zero-length cue. A caption URL should be published to the canonical meeting only after the VTT
  contains at least one non-empty timed cue.

## Meeting Date and Time

For normal RSS entries, use the numeric components in `gran:pubDateParts`, then attach the IANA
timezone `America/Los_Angeles`. The feed's `tz='7'` and `tz='8'` values track daylight and
standard time, but an IANA zone is safer than treating those values as a permanent fixed offset.
The ordinary RSS `<pubDate>` representation has enough inconsistencies that it should remain
secondary evidence.

Date precedence is:

1. An explicit full date embedded in a title that says "City Council Meeting". This handles
   historical imports such as clip `9410`.
2. The meeting-date suffix in the RSS title.
3. `gran:pubDateParts`.
4. For archive-only backfill rows, the archive date at local midnight with provenance indicating
   day-only precision.

## Media and Captions

The player exposes both a direct MP4 download and an HLS playlist. The MP4 filename generally
contains a stable media UUID, while HLS references the same underlying MP4 under Granicus's
on-demand path.

The current development environment receives HTTP 403 responses when attempting byte-range
media retrieval. That result does not establish that Cloud Run will behave the same way; it may
depend on egress, headers, range behavior, or Granicus controls. Ingestion should retain source
URLs without treating a local media probe as a durable availability result.

Timestamped VTT is usually available on recent clips and is valuable as source evidence or a
transcription aid. It is not guaranteed to be populated, as clip `9410` shows. The captions also
do not provide a reliable structured speaker field. Apparent names in caption text are content,
not trustworthy speaker attribution, so V1 should leave speaker identification to the
transcription pipeline.

## Agendas, Minutes, and OnBase

Granicus document links can redirect into the City's OnBase system. The practical crosswalk is:

```text
Granicus clip_id
  -> Granicus agenda/minutes viewer or player document URL
  -> validated redirect chain
  -> final OnBase document URL
  -> agenda/minutes/attachment metadata
```

Legacy links involving `onbase.sandiego.gov` can be stale. Redirects therefore must be followed
manually with HTTPS and host validation at every hop; unsafe or failed redirects should become
record-scoped ingestion failures rather than trusted URLs.

OnBase is the historical document source for approximately 2009 to the present. Its search
result limits make one unbounded historical query unreliable. Backfill should use monthly date
windows, save a deterministic checkpoint per month, and crosswalk results to Granicus by date,
meeting type, clip ID/document link evidence, and agenda identifiers where available. Ambiguous
matches should remain unresolved rather than being joined by title alone.

The Granicus minutes RSS feed is not suitable for current discovery: its newest observed entry
is 2024-10-29. Current minutes should come from validated Granicus/OnBase document links and the
monthly OnBase reconciliation process.

## Corpus Filtering

The archive is labeled City Council Meetings, but it includes records such as State of the City
events. V1 should accept only recognizable City Council records:

- Titles containing "City Council Meeting".
- The view's standard Monday, Tuesday, Wednesday, Thursday, Friday, or Special Agenda titles.

This intentionally excludes State of the City addresses/public comment and any future committee
or unrelated event that appears in the view. The canonical governing body is always
`San Diego City Council`; the adapter must not infer a different body from a generic title.

## Failure and Refresh Strategy

Daily discovery should poll video RSS and the archive independently. If either source fails, the
other can still produce candidates. Records are merged by clip ID before player requests, which
avoids duplicate work. Player, caption, and document failures are enrichment failures for one
clip and must not stop other records or discard a meeting that already has sufficient RSS or
archive metadata.

Recommended cadence:

- Daily: latest-100 video RSS plus archive merge for newly seen clip IDs.
- Daily: player metadata and caption validation for new or changed clips.
- Monthly: OnBase backfill/reconciliation in one-month windows from 2009 onward.
- Periodic: retry unresolved document redirects and meetings whose player/caption metadata was
  unavailable.

Every source response should retain fetch time, SHA-256, adapter version, clip identity, and the
source URL in provenance. The adapter should not download MP4/HLS while merely discovering
meetings.

## Transcription Cost Envelope

The observed Speech-to-Text planning rates are:

- Dynamic batch: `$0.003/minute`.
- Standard: `$0.016/minute`.

For 30 meetings lasting two to five hours each:

| Mode | 30 x 2-hour meetings | 30 x 5-hour meetings |
| --- | ---: | ---: |
| Dynamic batch | $10.80 | $27.00 |
| Standard | $57.60 | $144.00 |

The dynamic-batch range is appropriate for the V1 overnight pipeline if latency and accuracy
tests are acceptable. Costs exclude storage, media transfer, retries, channel multiplication,
and any minimum billing increments. Duration should come from the archive when available and be
recorded before jobs are submitted so estimated and actual spend can be compared.

## Required Cloud Run Media Probe

Before enabling production transcription, deploy a small Cloud Run job in the intended region
and service account. The probe must test representative recent and historical clips, including
`9475` and `9410`, from the same network environment as ingestion.

For each clip, record:

1. DNS/TLS success and redirect chain for the MP4 and HLS URLs.
2. Status and response headers for a small MP4 `Range` GET, without downloading the full file.
3. HLS master/media playlist retrieval and one small segment request.
4. VTT status, content type, size, and whether it has a non-empty timed cue.
5. Bytes transferred, latency, egress region, user agent, and any 403 response headers.

Healthy evidence is a successful bounded MP4 range response or retrievable HLS playlist/segment,
plus caption retrieval where advertised. A repeated 403 from Cloud Run is a release blocker for
that transfer path and should trigger a documented alternative, such as HLS-based extraction or
coordination with the publisher. The probe must use the same URL allowlist, timeout, redirect,
byte, and retry controls as ingestion and must never fetch an entire multi-hour recording merely
to test access.

## Open Operational Questions

- Whether Cloud Run receives the same media-range 403 as the development environment.
- Whether direct MP4 or HLS is more reliable for long-running batch transcription preparation.
- How quickly captions appear after a meeting and whether they can change after first publish.
- The exact OnBase crosswalk fields that remain stable across the full 2009-present range.
- How often stale legacy OnBase links recover or migrate to a new host.

These questions should be answered with logged probes and fixture updates, not assumptions in the
canonical domain model.
