# ADR-023: Single-World Map, Reject Out-of-Range Coordinates, Structured API Errors

## Status
Accepted

## Date
2026-12-22

## Context

**The bug.** "Draw your own area" failed for some places. The first report
came from Toowoomba, Australia (production log, 7 Nov 2026).
- Leaflet doesn't wrap longitudes. On a repeated "world copy", Toowoomba
  (≈152°E) is reported as 511.96 or −208.
- Those values passed `QueryRequest`'s polygon validator, which only checked
  vertex count and area. `pygeohash` then raised inside `candidate_cells`,
  so the request returned a plain-text 500.
- The frontend called `response.json()` without guarding it, so that 500 (or
  any network failure) left the UI stuck on "Searching…" forever. The
  narration control had the same flaw.

The full investigation, Leaflet source verification and acceptance criteria
are in `docs/specs/spec-tool-map-world-bounds-and-error-fallback-201126.md`.

## Decision

1. **Lock the map to one non-repeating world.** `MapView.tsx` sets
   `maxBounds` to the whole world, `maxBoundsViscosity: 1.0` and `noWrap` on
   the tile layer.
   - Leaflet's `maxBounds` clamps every way the view can change: drag,
     scroll or double-click zoom, keyboard, and programmatic `setView`.
   - So drawn longitudes are always real values in [−180, 180].
2. **Reject, don't wrap, out-of-range coordinates in the backend.**
   `QueryRequest` returns 422 for any vertex outside
   longitude [−180, 180] / latitude [−90, 90], before any LLM or index work.
3. **One structured error contract on every route,** registered in
   `main.create_app` (`services/error_handlers.py`):
   - Validation failures return 422 `{"error": "invalid_request", "message": …}`.
   - Unhandled exceptions return 500 `{"error": "internal_error", "message": …}`.
   - Messages are fixed copy. Tracebacks, exception text and payloads go only
     to server logs.
   - The existing 429 bodies and all 200 outcomes are unchanged.
4. **The frontend never hangs.**
   - `MapView` and `NarrationControl` parse responses with
     `lib/http.ts` `readJsonSafely()` and always leave their loading state.
   - A missing or unparseable body, or a failed `fetch`, shows a generic
     error message. The user's query and drawn area are kept for a retry.
   - Unknown outcomes still render as an error with a non-empty message.

## Alternatives Considered

### Normalise longitudes in the frontend (shift the polygon by k × 360)
- Pros: users could keep using world copies.
- Cons: coordinate maths plus state handling for layers on a copy, and it
  still can't represent polygons that cross the antimeridian.
- Rejected because: bounding the map removes the cause with a few lines of
  config.

### Normalise in the backend
- Cons: results come back in canonical longitudes while the map stays on the
  copy, so markers would render off screen. The user sees an empty map and
  the logs record a success, hiding the regression.
- Rejected because: it silently masks the bug.

### `worldCopyJump`
- Rejected because: Leaflet only applies it to drag and keyboard panning,
  not to the zoom route that reproduced the bug. It would make the bug
  rarer, not fix it.

## Consequences

- **Map edges:** there is a hard edge at the Pacific. At minimum zoom (2),
  wide screens show grey margins either side of the single world. `MIN_ZOOM`
  stays at 2: the margins were checked at 1280px and 1920px and look plain,
  not broken. Raising it to 3 is a one-line change if preferred.
- **Antimeridian:** polygons that cross ±180 (e.g. around Fiji) can't be
  drawn, and the backend rejects them if they ever arrive. Supporting them
  would need bbox splitting in `candidate_cells`, plus centroid and area
  maths. Deferred.
- **Visible failures:** any future coordinate regression appears as logged
  `invalid_request` 422s, not 500s. Every server failure now ends in a
  visible message rather than a hang.
- **Wider coverage than the original bug:** the catch-all 500 also covers
  newer failure modes, e.g. the semantic fallback's DuckDB memory cap
  raising (ADR-021).
- **Catch-all logging gap:** by the time the catch-all runs, the request
  body has been consumed, so its `query_outcome` line (`internal_error`)
  has no query or `distinct_id`. Correlate via the request's earlier
  `query_submitted` line and the logged traceback.
- **Regression net:**
  - `tests/test_coordinate_round_trip.py` (and the frontend `polygon.test.ts`)
    round-trip 13 reference points across every hemisphere, both sides of
    ±180 and high latitudes. A deliberate lat/lon swap fails 6 of them.
  - `tests/evals/test_coordinate_grounding_eval.py` checks real index data
    for 14 places worldwide: species come back, and every hotspot lies inside
    the drawn area.
