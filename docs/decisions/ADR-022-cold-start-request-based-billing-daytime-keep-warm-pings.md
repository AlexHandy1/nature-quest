# ADR-022: Cold Starts - Request-Based Billing Plus Daytime Keep-Warm Pings

## Status
Accepted

## Date
2026-12-22

## Context

Cloud Run scales `nature-quest-production` to zero, so a visit after a
quiet spell hits a cold start.
- **Size of the delay:** about 19s before the page loads (the backend also
  serves the frontend, ADR-001), plus about 5.5s on the first query for
  remote parquet metadata (`REPORT_duckdb_caching_latency_experiment_221026.md`).
- **Semantic search makes startup heavier (ADR-021):** the embedding model
  loads at startup, and the image is larger.
- **Current cost:** about £0.01/day, nearly all inside Cloud Run's free
  allowance. The goal is far fewer cold starts at close to that cost.

The service was running on **instance-based ("CPU always allocated")
billing** (`cpu_idle = false`, revision annotation
`run.googleapis.com/cpu-throttling: false`). There is no record of this
being a deliberate choice; it was most likely the default at first deploy.
Under it, anything that keeps an instance alive is billed for every second
the instance exists. That makes keep-warm pinging expensive.

## Decision

1. **Request-based billing:** `cpu_idle = true` in `infra/cloud_run.tf`.
2. **Daytime keep-warm pings:** Cloud Scheduler job `nature-quest-keep-warm`
   (`infra/keep_warm.tf`), `GET /health` every 10 minutes from 06:00 to
   23:50 UTC (`*/10 6-23 * * *`).
   - **Every 10 minutes, not 15:** Cloud Run's idle shutdown (roughly
     15 min) isn't exact, so 15 would sit on the edge.
   - **The 00:00-06:00 UTC gap is deliberate.** Idle instances shut down
     every night, so each day starts on a fresh instance with fresh
     caches. That window also contains the monthly GBIF update (00:00 UTC
     on the 7th), which limits the risk of a long-lived instance serving
     stale cached parquet data to minutes rather than days (see
     Consequences).
3. **Best-effort startup warm-up:** `warm_caches()` reads one row from each
   index file (fact, dimension, embeddings) via
   `species_index.warm_index_files()`, so the first user query doesn't pay
   the remote metadata fetch. A failure is logged (`index_warm_failed`)
   and skipped, so a transient GCS problem can never stop a container from
   starting.
4. **Budget alert in the Cloud Console (not Terraform):** monthly £5,
   alerting at 20% (£1), 50% and 100% of actual spend and at 100% of
   forecast. Google budgets have no daily period; the £1 and forecast
   thresholds are the closest equivalent to a daily alert.

## What request-based billing (`cpu_idle`) changes

`cpu_idle` controls one thing: whether an instance keeps its CPU, and keeps
being billed, while it sits idle between requests.

**An instance's life.** One visitor arrives at 10:00, their query takes
3 seconds, nobody else comes. The instance doesn't vanish when the query
finishes. Cloud Run keeps it warm (model loaded, DuckDB cache in memory,
connections open) for roughly 15 minutes in case another request arrives,
then shuts it down.

| | Before (`cpu_idle = false`) | Now (`cpu_idle = true`) |
|---|---|---|
| 10:00:00-10:00:03, handling the query | Full CPU, billed | Full CPU, billed |
| 10:00:03-~10:15, idle and waiting | Full CPU, **billed** | CPU paused, **not billed** |
| A visitor arrives at 10:05 | Warm, no cold start | Warm, no cold start; CPU resumes instantly |
| Billed time | ~900 seconds | ~3 seconds |

Think of a taxi waiting at the kerb. Before, the meter kept running while
it waited; now it only runs while driving. Either way the taxi is still
there when needed.

**Why this matters for pings.** Under instance-based billing, a ping every
10 minutes keeps the meter running nonstop: roughly $10-25/month for 18
hours a day. Under request-based billing the meter only runs for each
ping's ~0.1s, about 15 seconds of billed time a day, well inside the free
allowance.

**What doesn't change:**
- **Request speed:** requests get the full CPU, as before.
- **Startup:** it gets the full CPU, including `startup_cpu_boost`, so
  `warm_caches()` runs as before.
- **How often cold starts happen:** the pings reduce them; `cpu_idle` only
  changes what the idle time costs.
- **Logs:** Cloud Run collects stdout from outside the container.

**What does change:**
1. **Background work freezes between requests.** Anything the app does
   after a response has gone out pauses until the next request. In this
   app that is only the server-side PostHog client, which sends AI-model
   events from a background thread about every 0.5s.
   - **Usually fine:** the event is captured early in each request
     (before DuckDB, Wikipedia or TTS work) and usually sent before the
     response finishes.
   - **If not:** it waits for the next request or ping (at most about
     10 minutes in the daytime). It is lost only if the instance shuts
     down first.
   - **Scope:** only AI-model analytics for users who accepted tracking.
     Users don't notice; frontend analytics are unaffected.
   - **Fix if needed:** flush before returning the response, which adds a
     small delay for consenting users only.
2. **Each active second costs slightly more,** plus a small per-request
   fee (2M requests/month free). Total cost drops because idle time is
   free.
3. **The service can't run timed background tasks.** It doesn't today.

**Reversibility:** one Terraform line. Changing it creates a new revision
with no downtime.

**Verification (22 Dec 2026):**
- Revision `nature-quest-production-00031-4sz` is serving with
  `cpu-throttling: true`, `/health` returns 200, and a manually triggered
  scheduler run succeeded.
- PostHog check: a consented test query sent at 11:30:24 UTC
  (`distinct_id=posthog-cpu-idle-check-221226`) produced its
  `$ai_generation` event in PostHog. **Confirmed by the maintainer** - no
  flush change needed.
- Budget alert created in the Cloud Console as described in Decision 4.
  **Confirmed by the maintainer.**

## Alternatives Considered

Prices are approximate list prices for 1 vCPU / 2Gi before the free
allowance; check them against the GCP pricing calculator.

### Do nothing
- Pros: £0.
- Cons: most visits after a quiet spell wait about 25-30s, much of it on a
  blank page.
- Rejected because: the most visible UX problem in the app.

### Keep-warm pings on instance-based billing
- Cons: about $10-25/month for 18h/day. 30-minute pings would cost about
  $10/month and still leave gaps.
- Rejected because: the same benefit is available for cents by switching
  billing mode.

### 1 minimum instance on request-based billing
- Pros: one Terraform line. Near-zero cold starts 24/7. Cloud Run starts
  the minimum instance before shifting traffic on a deploy, so deploys
  don't cause cold starts either.
- Cons: about $15-20/month (idle minimum instances still pay for memory,
  so 2Gi makes this pricier). No nightly restart, so the stale-cache risk
  grows.
- Rejected for now because: the pings give most of the benefit for
  almost nothing. **This is the first upgrade if logs show cold starts
  remain common,** or if the overnight gap matters.

### 1 minimum instance on instance-based billing
- Cons: about $50-60/month.
- Pros: no PostHog background-thread caveat.
- Rejected because: cost.

### Minimum instance toggled on and off on a daytime schedule
- About 75% of the always-on minimum-instance cost, and keeps the nightly
  restart.
- Rejected because: more moving parts than the pings, for a similar
  result.

### Serve the frontend separately and wake the backend on page load
- **Idea:** host the built frontend on Firebase Hosting or GCS+CDN so the
  page always loads instantly, and have it call `/health` on open so the
  backend starts while the user reads and types. Firebase Hosting can
  rewrite `/api` to Cloud Run on the same origin.
- Pros: about £0, and fixes what users actually see (a blank page) at any
  hour.
- Cons: an architecture and deploy-pipeline change, revisiting ADR-001's
  single-service layout.
- **Deferred, not rejected:** a worthwhile follow-up independent of this
  decision.

### Shorten cold starts directly
- Options: Cloud Run's first-generation execution environment, trimming
  startup imports, moving warm-up after port bind.
- Complementary to any option above; not pursued yet.

## Consequences

- Cold starts become rare from 06:00 to 23:50 UTC and remain common
  overnight. The first visit after a deploy can be cold until the next
  ping (at most 10 minutes). Cloud Run still doesn't guarantee to keep an
  idle instance, so watch cold-start frequency in the logs.
- Expected cost stays close to the previous ~£0.01/day. Confirm in
  billing over the first days; the budget alert is the backstop.
- Startup does more work: connection setup, model load and file warm-up,
  roughly 10-15s before serving. The pings hide this most of the time.
- Ping requests appear in Cloud Run request metrics and access logs (about
  108 a day). They don't produce `query_outcome` lines, so the per-query
  alert (ADR-010) is unaffected. A broken ping job alerts nobody; the
  effect is simply a return to cold starts.
- **Open follow-up:** a warm DuckDB connection caches parquet metadata and
  blocks. It is untested whether it notices a bucket file being replaced
  (monthly promotion, embeddings re-upload) or serves stale data or
  mismatched reads until restart. The nightly gap limits exposure; test
  this before relying on longer-lived instances (e.g. a minimum
  instance). Do manual embeddings uploads inside 00:00-06:00 UTC.
