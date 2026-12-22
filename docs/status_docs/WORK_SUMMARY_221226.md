# Work Summary — 22 December 2026

Two pieces of work.
1. **Finished and shipped semantic species search** (continuing
   `WORK_SUMMARY_211226.md`): the cold-start decision, docs, hardening,
   then merge and deploy (PR #48, `938e4e0`), with production checks.
2. **Built the Australia / world-copy coordinates fix** on branch
   `fix_aus_coord_bug`, per
   `docs/specs/spec-tool-map-world-bounds-and-error-fallback-201126.md`.
   It is committed but **not yet merged or deployed.**

## Session 1: semantic search, cold starts, ship

### What was built
- **Cold-start setup applied to production** (`terraform apply` of
  `e23188c`):
  - Request-based billing (`cpu_idle = true`).
  - Cloud Scheduler job `nature-quest-keep-warm` (`GET /health`,
    `*/10 6-23 * * *` UTC).
  - Verified revision `nature-quest-production-00031-4sz`:
    `cpu-throttling: true`, 2Gi, `/health` 200, and a manual scheduler run
    succeeded.
- **Server-side PostHog under request-based billing:** a consented query
  (`distinct_id=posthog-cpu-idle-check-221226`, 11:30:24 UTC) produced its
  `$ai_generation` event. Confirmed by the user; no flush change needed.
- **Budget alert:** created by the user in the Cloud Console. Monthly £5,
  alerting at 20% (£1), 50% and 100% of actual spend and at 100% of
  forecast. Google budgets have no daily period.
- **ADRs:**
  - `ADR-021` (`a982447`): semantic search routing, confidence floor,
    intent guardrail, bucket-read serving.
  - `ADR-022`: cold starts. Includes the full `cpu_idle` explainer
    (one-visitor timeline, what changes and what doesn't, PostHog
    implication) and the options comparison.
- **Docs** (`c6b9713`):
  - `ARCHITECTURE.md`: semantic fallback, guardrail, `query_embedding.py`,
    Wikipedia embeddings pipeline, Cloud Run memory/billing/keep-warm.
  - `infra/README.md`: recurring plan drift; apply env vars before merging
    code that reads them; keep-warm; Console-managed budget.
  - `README.md`: descriptive queries, cold-start note, corrected local
    setup (OpenRouter key and three parquet paths).
  - Planning doc pointer to ADR-021.
- **Hardening:**
  - `f2681cb`: DuckDB `memory_limit = 1GiB` set in
    `open_index_connection()`, applying to all cursors.
  - `853bcb5`: `resolve_query()` validates intent, the `taxonFilters` list
    and each filter's rank against `TAXON_RANKS`. Any malformed LLM output
    raises `ValueError`; the router returns the generic "unresolved" reply
    with `failed_step="llm_output_invalid"` (no 500).
- **Merged PR #48 and deployed** (revision `nature-quest-production-00032-x9b`).

### What was explored / learnt
- **Cold-start options compared:**
  - Pings plus request-based billing: cents a month.
  - 1 minimum instance on request-based billing: ~$15-20/month, because idle
    minimum instances still pay for memory and 2Gi makes that pricier.
  - 1 minimum instance on instance-based billing: ~$50-60/month.
  - A daytime minimum instance: ~75% of the always-on cost.
  - Separate frontend hosting with a wake-on-page-load ping: ~£0, and the
    only option that fixes the blank-page experience. Deferred, not
    rejected.
- **Under instance-based billing, pinging would have cost ~$10-25/month.**
  Request-based billing makes idle warm time free.
- **Memory with the 1GiB DuckDB cap:** real-data peak still ~760MB (DuckDB
  share ~400MB).
- **Narration is safe with semantic walks:** the frontend sends only five
  explicit fields, so the extra `score`/`specieskey` fields don't matter.
- **Observability: how a query resolved shows only in Cloud Logging.**
  - `query_outcome` carries `branch`, `top_score`, `guardrail` and
    `failed_step`.
  - The Monitoring log metric has no branch label.
  - The PostHog frontend `query_outcome` only sends `{status}`.
- **"something that looks like a mushroom"** resolved via the LLM to
  `kingdom: Fungi`, not semantic search. Top result was Common Sunburst
  Lichen. The "looks like" nuance is lost on LLM-matched queries (a
  limitation of the LLM-first design). Timing: LLM ~1.9s, DuckDB ~0.5s,
  Wikipedia ~2.5s, ~4.9s total.
- **`gcloud logging read`** over 2h on `jsonPayload` fields is slow
  (tens of seconds); use `--freshness=15m`.

### Decisions and trade-offs
- **Decision:** request-based billing plus 10-minute pings 06:00-23:50 UTC,
  with no minimum instance.
  **Why:** most of the benefit for cents. The nightly gap restarts
  instances after the monthly GBIF update (00:00 UTC on the 7th).
  **Trade-off:** cold starts overnight and right after deploys. A minimum
  instance is the first upgrade if logs show cold starts remain common.
- **Decision:** budget alert in the Console, not Terraform.
  **Why:** Terraform would need the billing account ID and
  `billingbudgets.googleapis.com` enabled.
  **Trade-off:** not tracked in the repo (documented in `infra/README.md`).
- **Decision:** curiosity about dangerous species stays a `nature_walk`,
  because it supports safe actions such as knowing what to avoid.

## Session 2: Australia coordinates fix (`fix_aus_coord_bug`)

### What was built
- **Spec updated in place** (`aecfc75`, then marked built in `9c91dce`):
  - A "Changes since drafting" note.
  - The §8 test patch target is now `routers.query._resolve_taxon_filters`
    with a `RuntimeError`, since a `ValueError` is now a 200 "unresolved".
  - Validation is now on the Mac against the real backend.
  - REQ-004 resolved (`MIN_ZOOM` stays 2).
  - A validation record.
- **E, frontend fallback** (`cd87c0c`):
  - New `src/lib/http.ts` `readJsonSafely()`.
  - `MapView.handleSubmit` uses try/catch/finally and always leaves
    loading. A failed fetch or non-JSON body gives outcome `error` with
    `GENERIC_ERROR_MESSAGE`; the query and area are kept.
  - `QueryPanel`: new outcomes `invalid_request`/`internal_error`/`error`;
    an unknown outcome or empty message still renders an error.
  - `NarrationControl.handleGenerate`: same treatment.
- **D1, backend range check** (`efb02ce`): `models/query.py` rejects
  vertices outside lon [-180, 180] / lat [-90, 90] with a 422 before any
  LLM or index work. Boundaries are inclusive. `NaN`/`inf` are also
  rejected.
- **D2/D3, structured errors** (`0c82eac`), new
  `services/error_handlers.py` registered in `main.create_app`:
  - 422 `{"error": "invalid_request", "message"}` for validation errors.
  - 500 `{"error": "internal_error", "message"}` catch-all, which logs the
    traceback.
  - Both log `query_outcome`/`narration_outcome`.
- **A2, single-world map** (`42a4720`): `WORLD_BOUNDS` `maxBounds`,
  `maxBoundsViscosity: 1.0`, `noWrap` in `MapView.tsx`.
- **Coordinate regression net:**
  - `02f9b12`: `tests/test_coordinate_round_trip.py`, 26 cases over 13
    reference points: every hemisphere, equator, prime meridian, both sides
    of ±180, ±78°. The frontend `polygon.test.ts` round-trips the same
    points.
  - `4860372`: `tests/evals/test_coordinate_grounding_eval.py` (eval tier,
    local data, no API calls). 14 real places, all pass with 167-2,462
    species each and every hotspot inside the drawn area. Results are
    recognisably local (Pied Currawong in Toowoomba, Cape Francolin at
    Kirstenbosch, Scoresby's Gull in Ushuaia, Red-vented Bulbul in Samoa).
- **`ADR-023`** plus `ARCHITECTURE.md` updates (`9c91dce`).
- **Tests:** backend 355 pass, frontend 93 pass; ruff, mypy, `tsc -b` and
  oxlint clean.

### What was explored / learnt
- **Agent-browser checks on the Mac:**
  - Hooked the Leaflet map via the hashed Vite module
    (`/node_modules/.vite/deps/leaflet.js?v=...`, patching
    `L.Map.prototype.fire`).
  - `mouse wheel` didn't zoom the map; Leaflet's "Zoom out" button did.
  - `setView` to lon 511.96 clamped to 123.8.
  - Dragging east 4x stopped at a visible east edge of exactly 180.
  - At zoom 2, tiles at x=-1 and x=4 exist as DOM nodes but never load
    (`noWrap` confirmed on the layer); the screenshots show one world.
  - Coordinate-click polygon drawing was abandoned (it was unreliable
    before). The user verified the Toowoomba draw-and-submit flow by hand.
- **Mutation check:** swapping lat/lon in the range check fails the 6
  reference points with |lon| > 90. The old Madrid-only tests couldn't
  catch a swap.
- **The catch-all 500 handler can't recover the request body,** because the
  route already consumed it. Its `query_outcome` (`internal_error`) has no
  query or `distinct_id`; correlate via `query_submitted`.
- **zsh doesn't word-split `set -- $var`** in shell loops; pass explicit
  arguments.

### Decisions and trade-offs
- **Decision:** keep `MIN_ZOOM` at 2.
  **Why:** the margins at 1280px and 1920px look plain, not broken.
  **Trade-off:** wide grey margins at minimum zoom on large screens.
- **Decision:** antimeridian polygons stay unsupported (can't be drawn;
  422 if sent).

## Next steps
1. **Cap logged fields in the 422 handler.** Log `query` only when it's a
   `str`, truncated to `MAX_QUERY_LENGTH`, and cap `distinctId`. Optionally
   use a distinct log message for 422s so they don't feed the per-query
   `query_outcome` alert. Small, test-first.
2. **Open the PR for `fix_aus_coord_bug`;** CI runs the new frontend and
   backend tests.
3. **After deploy:** the Toowoomba flow on the live app, no
   `invalid_request` 422 clusters or `pygeohash` errors in Cloud Logging.
4. **Over the next days:** confirm real Cloud Run cost (~£0.01-0.02/day) and
   cold-start frequency (expect one start soon after 06:00 UTC, few during
   the day). Peak memory should stay well under 2Gi.
5. **Observability follow-ups:** add `branch`/`guardrail` labels to the
   log-based metric, and return `branch` in the `/api/query` response for
   PostHog `query_outcome`. Also consider logging `intent`, and nudging the
   prompt to decline appearance-based queries ("looks like a mushroom") so
   they reach semantic search.
6. **Remaining follow-ups:**
   - Push the semantic ranking into a single SQL statement (Python
     currently holds every in-area species).
   - Verify the model checksum at Docker build.
   - Test whether a warm DuckDB connection serves stale data after a bucket
     file is replaced.
   - Consider separate frontend hosting with a wake-on-load ping.
7. **Housekeeping:** the backend (`uvicorn` :8000) and frontend (Vite
   :5173) dev servers started this session may still be running in the
   background.
