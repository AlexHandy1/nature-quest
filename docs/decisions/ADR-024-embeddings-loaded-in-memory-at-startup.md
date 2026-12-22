# ADR-024: Embeddings Loaded Into Memory at Startup, Bucket Reads as Fallback

## Status
Accepted. Supersedes decision 4 of ADR-021 ("Embeddings read from the
bucket per query").

## Date
2026-12-22

## Context

ADR-021 read the Wikipedia-extract embeddings straight from the bucket on
every semantic-fallback query (`read_parquet` over httpfs). Production
measurement after launch (revision `00033-w7b`) showed `t_semantic_rank` at
**~2.76s on every query**, against a pre-launch estimate of 0.6-1.2s. With the
species-in-area lookup, descriptive queries took ~5-6s, against ~2-3.5s for
species-group queries.

**Why it was slow:**
- **Little pruning.** The ~700 species recorded in an area are scattered
  randomly across the 240k-row file, so nearly every Parquet row group
  contains at least one. DuckDB can skip very little and pulls most of the
  ~370MB embeddings column from GCS per query.
- **Per-query CPU work.** It then decompresses the data and casts each
  `FLOAT[]` list to `FLOAT[384]`, on 1 vCPU.
- **No effective caching between requests.** Repeat queries on the same
  instance were just as slow. The exact reason (the 1GiB DuckDB memory cap or
  cache settings) wasn't isolated.

The original reason to avoid an in-memory copy was cold-start cost.
ADR-022's keep-warm pings now absorb most of that.

## Decision

- **Load once per process.** `species_index.ensure_embeddings_table()` copies
  the file into an in-memory DuckDB table (`embeddings`), already cast to
  `FLOAT[384]`, on the shared connection. Every request cursor sees it; it is
  read-only after loading.
  - **On Cloud Run** it runs in `warm_caches()`, before the port binds. It
    replaces the one-row embeddings warm-up.
  - **Locally** (where `warm_caches()` is a no-op) it runs lazily on the first
    semantic query.
- **Ranking prefers the table.** `rank_species_by_similarity()` queries the
  table when it exists and otherwise falls back to `read_parquet(path)`.
- **Best-effort load.** On failure it logs `embeddings_load_failed`, and
  ranking keeps working from the bucket: slower, never down. It does not
  retry until the next process start, so a failed load can't make every
  query pay for a full download.
- **DuckDB memory cap raised from 1GiB to 1.5GiB,** to hold the ~370MB
  table plus query working memory, still well under the 2Gi container limit.
- **Observability.** `t_semantic_rank` logs `in_memory=true/false`, and the
  load logs `t_load_embeddings_table`.

## Measurements (local, same data and script before and after)

| | Before (bucket/file reads) | After (in-memory) |
|---|---|---|
| Similarity ranking, median | 626ms (local disk; ~2.76s on GCS in production) | **41ms** (67-87ms through full `/api/query` evals) |
| Species-group lookup | 58ms | 59ms (unchanged) |
| Species-in-area lookup | 178ms | 180ms (unchanged) |
| Top results | - | Identical, so ranking is unchanged |
| Table load | - | ~1.5-2.4s from local disk (expect longer from GCS) |
| Process memory | Peak 760MB | Startup peak 1,078MB (transient while building the table); steady ~700-900MB |

## Alternatives Considered

### Keep bucket reads (ADR-021 as-is)
- Rejected because: the measured ~2.76s per query dominated descriptive
  queries.

### Sort the embeddings file by `specieskey` for row-group pruning
- Rejected because: the species in an area are spread randomly across key
  space, so most row groups would still match. Sorting doesn't cluster them.

### Let DuckDB cache the bucket reads (raise the cap / file-cache settings)
- Pros: less code.
- Cons: implicit, can be evicted, and still pays decompression and the
  `FLOAT[384]` cast on every query.
- Rejected because: a prepared table is predictable and faster.

### Fail startup if the load fails
- Rejected because: it would turn a transient bucket problem into an outage.
  The fallback keeps the service up at the old speed.

## Consequences

- **Speed:** descriptive queries should drop by ~2.5s in production, to
  roughly the speed of species-group queries. The remaining semantic cost is
  the species-in-area lookup (~0.9s in production).
- **Slower cold starts:** each new instance downloads the whole ~370MB file
  at startup, roughly 5-10s more than the previous one-row warm-up (to be
  confirmed in production). The ADR-022 pings hide this from 06:00 to 23:50
  UTC. Overnight visits, the first visit after a deploy, and scale-out to a
  second instance pay it.
- **Memory:** ~370MB more held permanently. The startup peak uses ~53% of
  2Gi; steady state is similar to before, because queries no longer stream
  the file through DuckDB. Concurrent descriptive queries are now lighter.
- **Freshness:** each instance keeps the copy it loaded until it restarts.
  A re-uploaded embeddings file takes effect on the next restart, which the
  nightly keep-warm gap guarantees within a day. Upload inside 00:00-06:00
  UTC.
- **Cost:** none. Cloud Run bills the configured 2Gi regardless, and the
  file is read from the bucket once per instance instead of once per query.
