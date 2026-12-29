# HomeHarvest: daily ingestion incident and recovery runbook

Draft only, 2026-12-30 JST / 2026-12-29 Pacific. Base master:
`0ce258cbe47a9160418225176556ba907a1cf399`. No remote changes, source requests,
workflow executions, or external alerts were made during this investigation.

## Evidence, impact, and missing coverage

- [Dec 29 run 52610170844/job 162798054007](https://github.com/erichoonpark/HomeHarvest/actions/runs/52610170844/job/162798054007):
  all three for-sale cities (Palm Springs, Bermuda Dunes, Indio) failed with 403 on each of
  three pipeline attempts. Zero fetched, deduped, new and updated records; 3,636 retained.
  Window Dec 26 00:00–Dec 28 23:59:59 PST. [Health artifact 18180884829](https://github.com/erichoonpark/HomeHarvest/actions/runs/52610170844/artifacts/18180884829)
  uploaded. GitHub issue creation separately returned 410, Issues disabled.
- [Dec 4 first failed run](https://github.com/erichoonpark/HomeHarvest/actions/runs/47428856551)
  had same all-city 403 failure. 26 consecutive failed daily runs (UTC run dates Dec 4–29;
  no run Dec 7, two Dec 16). Not every intermediate run's root cause was classified.
- [Dec 28](https://github.com/erichoonpark/HomeHarvest/actions/runs/52407148748):
  Palm Springs and Bermuda Dunes zero with no reported error, Indio 403; ingestion incorrectly
  reported success; STR scoring failed merging int64/object property_id, three attempts.
  No successful commit.
- [Dec 3 last successful run](https://github.com/erichoonpark/HomeHarvest/actions/runs/47143204090)
  07:50:02 PST, Nov 30–Dec 2 window; 30 fetched (16 Palm Springs, 3 Bermuda Dunes, 11 Indio),
  24 deduped, 10 new, 14 refreshed, 0 status changes, 3,636 combined. [Data commit](https://github.com/erichoonpark/HomeHarvest/commit/0ce258cbe47a9160418225176556ba907a1cf399)
  pushed successfully. [Committed health report](https://github.com/erichoonpark/HomeHarvest/blob/master/examples/zips/incremental_health_report.json).
- Repo public, non-archived fork, master default, Issues disabled; workflow active, cron
  13:10 UTC; last push Dec 3. The 44.7 MB CSV was not independently downloaded/queried.
  Row count is from committed report and logs. Generated examples/zips/coc_dashboard.html
  embeds Dec 3; checked-in root index.html embeds Apr 29 15:53:52 PDT; publish/index.html
  Apr 29 17:37:52 PDT. The live hosted dashboard was not verified.

**Gap = Dec 3–28 inclusive (26 closed California calendar days).** Extend to the last closed
Pacific day or the explicitly verified provider watermark at recovery. This is missing
coverage, not a known number of listings. The current daily for-sale listing-date filter and
property_id upsert is not an event store; it misses historical transitions and cannot prove current
inventory. A present-day listing search cannot reconstruct past-day price/status/withdrawals.
The three-day rolling window cannot recover a multi-week gap.

## Patch design and verification

1. Source gate default closed. Pause pending documented written authorization and approved
   adapter. HTTP 401/403 or recognized GraphQL authorization errors terminal, even if a proxy
   was configured; no new proxies or headers, no retry of the whole pipeline. Malformed or
   error responses cannot be represented as valid empty results. No new data provider implemented.
2. Any scope failure or skipped scope fails ingest (including allow-empty). Stop calling source
   after authorization denial. Complete all-city zero allowed. Keep old CSV/XLSX and watermark
   on partial failure. Separate current-run health report from committed last-published report.
   Reject date gaps or rewind before requesting data; scope completeness required.
3. Daily scoring must not contact a second listing source via pool enrichment. Explicitly mark
   needed but unattempted; normalize property_id to string on both merge sides, validate many-to-one.
   Genuine zero preserves existing exports. Only publish entire successful validated candidate.
   Reject non-fast-forward push rather than blindly rebasing stale data.
4. Dashboard banner starts unknown, recalculates age client-side on load and each minute,
   marks over 48 hours stale, suppresses "current" count. Recent for-sale coverage is not live status.
   No fake full-scrape time inferred from workbook mtime. Rebuild generated HTML after review;
   patch only changes generator, not checked-in/deployed generated artifacts.
5. First failure: native Actions annotations + status artifact independently of Issues. A
   separate final status distinguishes ingestion success from scoring/publish failure. Approved
   HTTPS receiver receives minimal heartbeat/failure payload, 2xx ack, bounded retries on
   network/429/5xx, terminal 4xx incl 410, no redirects and no secret logging. Configure
   `HOMEHARVEST_ALERT_WEBHOOK` secret and receiver deduplication keyed by run ID/attempt.
   Independently alert after 36h without successful publication heartbeat (covers no-run,
   checkout failures and outages). Enable native Actions failure notifications. Test in sandbox
   after approval; no webhook configured or contacted. Delivery failure does not erase data outcome.

## Authorized source recovery (approval required)

**Preferred:** seek a licensed RESO Web API feed / authorized MLS data provider or licensed
broker export through the California Desert Association of REALTORS/MLS. Confirm the actual
license permits investment analytics, local retention, required historical events, fields, cities,
rate limits, credentials and redisplay; not every IDX/VOW license is suitable. RESO establishes
standards, not MLS data access: https://www.reso.org/reso-web-api/ and
https://www.reso.org/ht-faq/new-faq-question-156/.
CDAR participant/licensed use restrictions: https://cdaronline.org/wp-content/uploads/2024/07/CDARMLSRulesAndRegulations-Effective080624.pdf.

**Alternative:** request express written permission from Move/Realtor.com and documented API/feed,
approved credentials, truthful client identity, permitted retry/rate limits and storage/display.
Their [terms](https://www.realtor.com/terms-of-use/) restrict automated collection and
redistribution. Do not set `HOMEHARVEST_APPROVED_LEGACY_SOURCE` until documented authorization
AND implementation review of endpoint, headers and identity; if denied, retire legacy route.
No bypasses, IP or header manipulation, or third-party scrape workaround.

**Fallback:** broker/provider-supplied authorized CSV covering all scopes, statuses and dates.
Manual verification of individual properties is not evidence of complete city inventory.

**Public-repo blocker:** existing repo contains listing data and generated HTML. Do not resume
public data commits unless rights expressly cover redistribution/retention. Prefer code-only repo
and private licensed object/database storage, access-controlled dashboard, explicit retention,
review of existing public artifacts/history with owner/provider. Authentication on a public
HTML page does not protect data embedded in its source.

## Backfill strategy

A. Preserve last good baseline and checksum CSV/XLSX/scored HTMLs/report at exact SHA in approved
private storage; catalog failed health artifacts. Mark current dashboards historical. Keep the
published dataset unchanged until candidate is verified; do not rewrite history without approval.

B. Obtain authorized **full current inventory** for all three cities and appropriate statuses with
source modification watermark. Validate schema, counts, pagination/end-of-stream completeness,
stable ID, prices and timestamp ranges per city. Confirm withdrawn/sold/expired records against
explicit provider transition/tombstone or exhaustive active snapshot; absence never means sold.

C. Obtain independent historical change/event export Dec 3 00:00 PST through recovery
watermark. Chunk by provider-supported bounds (e.g. weekly with overlap for late changes).
For each city/status chunk store immutable manifest: provider + license reference + scopes +
[start,end) Pacific/UTC + observed_at + source watermark + page/row count + completeness
proof + checksum + source path. Use provider namespace + listing key + modification time/sequence
as event identity, and property ID/address crosswalk only when unambiguous. Replay chronologically
in staging; never overwrite a newer state with an older event. Preserve separate event archive
and current-state materialization. Idempotent repeat must yield same counts/hash. Validate
each window covered contiguously, overlap deduped, after/before counts, prices and statuses.
Do not use legacy listing-date search to claim true event coverage. Missing licensed archive =
explicit permanent historical gap; never fabricate observations or mark unknown days empty.

D. Implement the provider adapter and offline historical import using licensed fixtures (not
included in this incident-hardening patch; exact schema and license unknown). Spot-check
crosswalk, statuses, field mapping, all-city completeness; run scoring offline. Build preview
dashboards with evidence: latest validated coverage vs explicit missing-history intervals.
After review create new complete for-sale coverage report matching candidate data, without
hand-editing JSON to bypass coverage validation. If some historical interval cannot be recovered,
explicitly rebaseline from authorized current snapshot with documented owner approval and
maintain a separate permanent gap ledger; no claim of historical completeness.

E. Configure and test the independent receiver and heartbeat independently; ensure first
failure, recovery, 410, missing heartbeat and delivery failures actionable; confirm rights and
private/public storage design. Only after approval run one authorized canary and review exact
provider counts/pagination/quality/coverage then restore daily scheduling. Verify live hosted
dashboard freshness rather than just repo timestamps. Roll back to matched old data/code/manifest
if validation fails. Do not run workflows or send notifications during this draft.

## Tests

Run offline: `python -m unittest discover -s tests -p 'test_scrape_recovery.py'`.
Run existing deterministic tests with locked dependencies before merging; do not run old
live scraper tests. New tests cover 401/403, GraphQL auth/invalid payload, partial empty,
complete zero, skipped calls, gap/rewind, stale/unknown, data retention, scoring ID join,
offline enrichment status, webhook 410/transient, missing report and pipeline status,
workflow wiring, generated banner. Full locked pytest suite was not available locally.
