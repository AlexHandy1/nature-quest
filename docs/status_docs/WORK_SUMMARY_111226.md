# Work Summary — 11 December 2026

Branch: `investigate_gbif_update_block`. Investigated why the 7 Dec 2026 monthly
GBIF update ran and reported a guardrail block, traced the drop to a plausible
upstream cause, and concluded the right response is to wait one cycle rather
than change any code.

## What was built

Nothing shipped — this was a pure investigation session, no code changes.

## What was explored / learnt

- **The 7 Dec run did not fail or crash.** Cloud Run Job execution
  `nature-quest-monthly-gbif-update-qlzd8` (europe-west1) completed
  successfully (exit 0, "Execution completed successfully in 3m42.27s").
  `main()`'s design treats a `block` verdict as an expected, already-logged
  outcome, not a crash - only an unhandled exception should trip the
  GCP-level backstop alert, and none did here.
- **Structured logs (Cloud Logging, filtered by
  `resource.labels.job_name="nature-quest-monthly-gbif-update"` and
  `labels."run.googleapis.com/execution_name"`) show exactly why it
  blocked:**
  - `total occurrence count` decreased: 3,047,598,546 -> 2,949,563,217
    (-3.2%, -98,035,329 occurrences)
  - `distinct cell count` decreased: 12,288,302 -> 12,196,680 (-0.75%)
  - `distinct species count` *increased*: 1,338,218 -> 1,340,329
  - Both schema checks passed.
  - `_count_check` in `monthly_gbif_update.py` blocks on *any* decrease
    versus current production, unconditionally - no threshold applies to a
    decrease; thresholds (`NEAR_ZERO_CHANGE_THRESHOLD_PCT`,
    `LARGE_SWING_THRESHOLD_PCT`) only apply when the release value is `>=`
    baseline. This is working exactly as designed - first time this
    specific check has actually tripped (no prior block of this kind found
    in `docs/status_docs/` or `docs/decisions/`).
  - Nov 2026's run logs (`nature-quest-monthly-gbif-update-vb77t`) could not
    be retrieved - Cloud Logging's default ~30-day retention had already
    expired them (run was 7 Nov, checked 11 Dec, 34 days later).
- **No pipeline code has changed since October** (`git log` on
  `monthly_gbif_update.py` - last touch `0f9bea0`, Oct). Ruled out a
  pipeline regression as the cause.
- **Correlated with an upstream GBIF event**:
  `bigquery-public-data.gbif.occurrences`'s `lastModifiedTime` is
  2026-12-02, five days before the run - a new public snapshot landed just
  before this execution. Web research found GBIF reprocessed its occurrence
  data against a new Catalogue of Life Extended Release, **COL26.10 XR**,
  replacing **COL26.6 XR** (the version our own
  `CHECKLISTBANK_COL_XR_DATASET_KEY = 315557` constant is pinned to,
  verified 2026-10-23 per its code comment) - secondary sources placed this
  reindex around 5-10 Nov 2026, with real taxon-key churn reported elsewhere
  (e.g. ~300 NZ Plantae species keys changed, American wigeon re-filed from
  one specieskey to another).
- **`occurrenceStatus` vocabulary change (`PRESENT`/`ABSENT` ->
  `DETECTED`/`NOT_DETECTED`) - confirmed real, but confirmed not to affect
  this pipeline today.** A secondary source (faunal.org) first raised this
  as GBIF's November reprocessing changing `occurrenceStatus` values. Two
  separate checks were run:
  1. **BigQuery mirror** (what this pipeline actually reads): queried the
     live table directly (`SELECT occurrencestatus, COUNT(*) ... GROUP BY
     occurrencestatus`) - only `PRESENT` (3,750,353,006), `ABSENT`
     (137,011,368), and null (29) exist; these three sum to exactly
     3,887,364,403, the table's full row count from its metadata - proving
     the query captured every row with nothing missed, and that no
     `DETECTED`/`NOT_DETECTED` value is present anywhere in this table as
     of today (11 Dec 2026).
  2. **AWS Open Data mirror** (`s3://gbif-open-data-us-east-1/occurrence/`,
     public, `--no-sign-request`): the user separately reported colleagues
     had seen pipelines break there after `occurrenceStatus` switched
     entirely to `DETECTED`/`NOT_DETECTED`. Checked directly - downloaded
     one small shard (`occurrence/2026-12-01/occurrence.parquet/000001`,
     ~145KB, 3,191 rows) and read it locally with DuckDB:
     `NOT_DETECTED` (213) + `DETECTED` (2,978) = 3,191, every row
     accounted for, **zero** `PRESENT`/`ABSENT` values anywhere in the
     shard. The AWS snapshot's own timestamp (2026-12-02 00:11) matches
     the BigQuery table's `lastModifiedTime` (2026-12-02 00:01) almost
     exactly - same underlying GBIF release, mirrored to two clouds.
  **Conclusion**: GBIF genuinely made this vocabulary change for the Dec
  2026 release (confirming the colleagues' report), but the two mirrors
  have diverged on it - AWS exposes the new raw vocabulary directly, while
  BigQuery's public dataset still normalizes/maps it back to the legacy
  `PRESENT`/`ABSENT` values (via its own export job, deliberately or
  simply not yet caught up). Our pipeline's hardcoded
  `WHERE occurrencestatus = 'PRESENT'` filter reads BigQuery, so it is
  **not** the cause of the Dec 7 block - but this is a live, forward-
  looking risk, not a closed one: if BigQuery's mirror ever catches up to
  AWS's new vocabulary, this filter would silently exclude every row with
  no error, exactly as it reportedly did elsewhere. See Next steps.
  **Cost note**: the BigQuery check above, plus a second one checking
  null/non-null
  `specieskey` counts, ran as real (not dry-run) queries against the full
  3.89B-row table with no cost check first - 153,377,308,672 bytes billed
  total (~153.4 GB, ~$0.95 at on-demand pricing). User flagged this
  correctly as a process error - should have dry-run or asked first before
  querying the raw table directly. No further BigQuery queries were run
  after that point in the session.
- **Clarified a conflated distinction**: `specieskey` is assigned entirely
  upstream by GBIF's own backbone matching before any row reaches
  `bigquery-public-data.gbif.occurrences` - our pipeline never resolves or
  computes it. `CHECKLISTBANK_COL_XR_DATASET_KEY` is a completely separate,
  downstream concern - used only in step 4 (`fetch_and_merge_common_names`,
  after guardrails are already evaluated in step 3) to fetch vernacular
  names. A stale value there causes missing `common_name` values for newly
  resolved species - a data-quality nit, not a guardrail trigger - and
  cannot explain the count drop. This was initially conflated in
  conversation (both involve "COL XR") and caused real confusion; worth
  remembering as two unrelated things next time this comes up.
- **Specieskey set diff** (local DuckDB, no BigQuery cost - downloaded
  `species_dimension_with_common_names.parquet` from the bucket root
  (current production, last promoted 7 Nov) and the 7 Dec target release's
  `raw_dimension-*.parquet` shards from
  `gs://nature-quest-504414-index-data/releases/2026-12-07/`):
  - 1,338,009 specieskeys common to both
  - 209 lost (present in Nov production, absent from the Dec target)
  - 2,320 new (present in Dec target, absent from Nov production)
  - Net +2,111, matching the observed species-count increase exactly.
- **Magnitude check on that diff**: for the 209 fully-lost species to
  account for the full ~98M occurrence drop, they would need to average
  ~469,000 occurrences each - implausible for 209 species simultaneously.
  This makes "a small number of species vanished entirely and took ~98M
  occurrences with them" an unlikely explanation on its own.
- **Identified a blind spot in that diff**: the species-*set* diff can only
  catch species that disappear entirely. It would miss a more plausible
  diffuse mechanism - GBIF's backbone re-match flipping a *subset* of a
  species' occurrence rows to a null `specieskey` (e.g. rows tagged with an
  older synonym/subspecies name that resolved to species rank under
  COL26.6 XR but now resolves only to a higher rank under COL26.10 XR),
  while that species keeps enough other valid-specieskey records to still
  appear in both snapshots' species lists. Spread thinly across hundreds of
  thousands of species, this kind of leakage is invisible to a species-set
  diff but could plausibly sum to tens of millions of lost occurrences.
  Distinguishing this from plain upstream data retraction would require a
  per-specieskey occurrence-count diff on the actual fact tables (~2GB
  files each), not just the dimension/species-list diff done this session
  - not yet done.

  **Illustrative example worked through in conversation** (hypothetical
  numbers, to make the mechanism concrete): take European Robin,
  specieskey `12345`, present unchanged in both the Nov production and Dec
  target species lists. Robin occurrence records arrive from thousands of
  different publishers, each submitting their own raw scientific-name
  string for GBIF to match. Most say `"Erithacus rubecula"` - matches
  cleanly to `12345` under any backbone version. A smaller slice come from
  older/less-curated datasets using a now-outdated synonym or a
  subspecies-level name (e.g. `"Erithacus rubecula melophilus"`). Under the
  old backbone (COL26.6 XR), GBIF's matcher happened to resolve that string
  down to species rank anyway. Under the new backbone (COL26.10 XR) -
  where that synonym may have been reassigned, split, or deprecated - the
  same string is now ambiguous, and the matcher falls back to a
  higher-rank match only (e.g. genus `Erithacus`), leaving `specieskey`
  **null** for just those specific records. So: last month Robin had
  500,000 occurrences, all with `specieskey = 12345`. This month, 495,000
  of those same records still resolve cleanly to `12345`, but 5,000 (the
  synonym/subspecies-tagged ones) now come back null and get silently
  dropped by our `specieskey IS NOT NULL` filter before they ever reach
  the fact table. Robin itself never disappears from either species list
  - it just quietly loses ~1% of its occurrence volume, invisible to the
  species-set diff. Repeat that same small-percentage leakage independently
  across tens or hundreds of thousands of species, each individually
  unaffected in the species *list*, and the cumulative effect across the
  whole dataset could plausibly account for a large chunk of the ~98M
  occurrence drop without a single species ever appearing as "lost."
- **Clarified the shrinkage between "raw qualifying rows" and the final
  fact table**: of the table's 3,887,364,403 total rows, 3,309,503,840 pass
  the pipeline's raw filter (`PRESENT` + non-null `specieskey` + non-null
  lat/long). That 3.31B shrinks further to the 2,949,563,217 final
  `total_occurrence_count` via `_FACT_SELECT_SQL`'s
  `HAVING occurrence_count > 1` - which discards every `(cell, specieskey)`
  pair with exactly one raw occurrence, by design, every month. This
  explains the 3.31B -> 2.95B gap and is not evidence of a problem; the
  meaningful comparison is the two *final*, post-aggregation figures
  (3,047,598,546 in Nov vs. 2,949,563,217 in Dec), which already both had
  this filter applied.
- **Worked out the guardrail's behaviour for the next run precisely**:
  because the Dec run blocked before step 4/5
  (`if outcome.verdict == "block": return`), it never promoted - current
  production is still the 7 Nov release. Every future run compares against
  that same frozen Nov baseline, not against the most recent blocked
  attempt. `_count_check` only ever compares `release_value` to
  `baseline_value`; there is no rolling or "getting closer" comparison.

## Decisions and trade-offs

- **Decision: wait one monthly cycle (the January run) before taking any
  other action, rather than changing pipeline code or manually overriding
  now.** **Why:** the drop is most consistent with an upstream GBIF
  taxonomy-backbone transition (COL26.6 XR -> COL26.10 XR) rather than a
  pipeline bug - no pipeline code has changed, the schema checks passed,
  species count rose, and the magnitude check argues against a trivial
  "209 species vanished" explanation. Whether this is a transient dip from
  the transition settling or a genuine new lower baseline is exactly the
  kind of thing one more month's data resolves cheaply. **Trade-off:**
  production stays pinned at the 7 Nov release for (at least) another
  month, so Nov's occurrence/cell counts are what the live app continues to
  serve throughout December.
- **Decision: did not pursue the per-specieskey fact-table diff (comparing
  occurrence-count totals per surviving specieskey between Nov production
  and the Dec target) this session**, despite identifying it as the test
  that would actually distinguish "diffuse backbone-driven null-keying"
  from "plain upstream data retraction." **Why:** given the decision to
  wait a cycle, resolving the exact mechanism isn't needed to decide what
  to do right now - the January run's outcome will narrow this down anyway
  (see "how we'd read January's result" below). **Trade-off:** the root
  cause of the Dec drop remains only partially diagnosed, not confirmed.
- **Decision: do not touch `CHECKLISTBANK_COL_XR_DATASET_KEY` (still pinned
  to COL26.6 XR / dataset 315557) as part of responding to this block.**
  **Why:** confirmed this constant is unrelated to the guardrail block - it
  only affects common-name lookup coverage (step 4, after guardrails are
  evaluated) and cannot cause a row to be dropped from the counts that
  blocked this release. Updating it is a real, separate, worthwhile fix
  (it would restore common-name coverage for the 2,320 newly-appeared
  specieskeys) but is out of scope for this investigation.

## How we'd read January's result

Worked out explicitly so the next session doesn't have to re-derive it:

- **If January's `total_occurrence_count` and `distinct_cell_count` both
  come back `>=` the 7 Nov baseline** (3,047,598,546 / 12,288,302): the
  guardrail passes or at worst warns (large-swing threshold, >20% change),
  and the pipeline promotes automatically in the same run - no manual
  action needed. This closes out the episode.
- **If January is still below the 7 Nov baseline**, even if it has
  partially recovered from December's 2,949,563,217: it blocks again, on
  the same check, compared against the *same* frozen Nov baseline (not
  against December's number) - `_count_check` has no concept of "closer to
  recovery." If this is in fact a permanent lower baseline from the
  backbone transition rather than a transient dip, this guardrail would
  block indefinitely, freezing production at the Nov release until a human
  manually overrides and accepts a lower number as the new legitimate
  baseline. "Wait a cycle" only resolves itself automatically under the
  first bullet above.

## Next steps

1. **Do nothing until the January 2027 run - reaffirmed, including in
   light of the `occurrenceStatus` finding above.** That finding is a
   forward-looking risk (BigQuery's mirror could later adopt
   `DETECTED`/`NOT_DETECTED` too), not evidence bearing on the Dec 7 block
   itself, so it doesn't change the decision to wait a cycle. Re-check
   January's guardrail outcome against the two scenarios already worked
   out above.
2. **Add a defensive check against the `occurrenceStatus` vocabulary
   silently changing on the BigQuery side too.** Currently
   `_SCAN_INTO_TEMP_TABLE_SQL` hardcodes
   `WHERE occurrencestatus = 'PRESENT'` with no validation - if BigQuery's
   mirror ever catches up to AWS's new `DETECTED`/`NOT_DETECTED`
   vocabulary (confirmed real there, see above), every row would silently
   fail this filter with no error, the same failure mode reported
   elsewhere.
   - **Worked out what this would actually do to the pipeline, precisely**:
     not a clean `block` verdict. If the filter matches zero rows, the
     scan/export/recombine/verify steps would likely still succeed
     (BigQuery still writes a schema-valid, empty shard), but
     `compute_stats_from_parquet`'s `SELECT SUM(occurrence_count), ...`
     returns SQL `NULL` (Python `None`) for `total_occurrence_count` over
     zero rows, not `0`. That `None` then hits `_count_check`'s
     `if release_value < baseline_value` and raises an unhandled
     `TypeError: '<' not supported between instances of 'NoneType' and
     'int'` - **crashing the job**, not logging a structured `block`
     outcome with `block_reasons`.
   - **Confirmed this doesn't put production at risk either way**: a crash
     and a graceful block both stop before step 4/5's promote, so the
     live release is unaffected regardless. The only real cost of the
     crash path is diagnostic speed - a crash surfaces as a bare
     `TypeError` in Cloud Run's failure logs rather than this session's
     clean, structured `block_reasons` output, so root-causing it would
     take longer than it did this time, not that anything breaks.
   - Mitigation (still worth doing, not urgent): assert/log the distinct
     `occurrencestatus` values seen each run (or just their count) as part
     of the existing guardrail/logging step, so a silent vocabulary shift
     surfaces immediately and by name, instead of as a bare `TypeError`
     stack trace to reverse-engineer later. Today's BigQuery data is
     unaffected, so this can wait until there's other work touching this
     file.
3. If January still blocks: run the per-specieskey fact-table diff (Nov
   production vs. whichever target) that this session identified but
   didn't execute, to pin down whether this is diffuse backbone-driven
   null-keying or plain upstream retraction - at that point, enough data
   (two blocked months) would justify the cost of pulling the full ~2GB
   fact files from both releases.
4. Separately, unrelated to the block itself: update
   `CHECKLISTBANK_COL_XR_DATASET_KEY` from 315557 (COL26.6 XR) to whatever
   dataset key corresponds to COL26.10 XR in ChecklistBank, following the
   verification chain already documented in the code comment (GBIF
   registry -> `identifiers[].identifier` where
   `type == "CLB_DATASET_KEY"` -> compare alias/version at
   `api.checklistbank.org/dataset/{key}`). Restores common-name coverage
   for the 2,320 newly-appeared species; not blocking, can be done
   independently at any time.
5. **Process note for future BigQuery investigation sessions**: always
   `--dry_run` (or otherwise estimate bytes) before querying
   `bigquery-public-data.gbif.occurrences` or any other multi-billion-row
   public table directly - this session billed ~153 GB (~$0.95) across two
   queries run without checking cost first, which the user correctly
   flagged as the wrong order of operations.
