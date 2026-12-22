import logging
import os
import threading

import duckdb
import pygeohash as pgh

from services.logging_client import timed_checkpoint
from services.query_embedding import DIM
from services.secret_manager_client import fetch_secret

DEFAULT_GEOHASH_PRECISION = 6
CANDIDATE_CELL_STEP_DEG = 0.001
GCS_HMAC_KEY_ID_SECRET = "gcs-index-data-hmac-key-id"
GCS_HMAC_SECRET_SECRET = "gcs-index-data-hmac-secret"
TOP_SPECIES_COUNT = 5
# Explicit cap well under the 2Gi Cloud Run limit (leaving room for Python,
# the embedding model and request handling) so heavy concurrent scans spill
# or error inside DuckDB instead of OOM-killing the container - not left to
# DuckDB's own detection of the container's memory limit.
DUCKDB_MEMORY_LIMIT = "1GiB"

logger = logging.getLogger(__name__)

RANK_TO_COLUMN = {
    "kingdom": "kingdom",
    "phylum": "phylum",
    "class": "class",
    "order": "order",
    "family": "family",
    "genus": "genus",
}


def candidate_cells(
    polygon_wkt: str,
    precision: int = DEFAULT_GEOHASH_PRECISION,
    step_deg: float = CANDIDATE_CELL_STEP_DEG,
) -> list[str]:
    min_lat, max_lat, min_lon, max_lon = _polygon_bbox(polygon_wkt)
    cells = set()
    lat = min_lat
    while lat <= max_lat:
        lon = min_lon
        while lon <= max_lon:
            cells.add(pgh.encode(lat, lon, precision=precision))
            lon += step_deg
        lat += step_deg
    return sorted(cells)


def open_index_connection() -> duckdb.DuckDBPyConnection:
    """On Cloud Run (K_SERVICE set), configures httpfs with a long-lived
    HMAC key for the read-only app identity (provisioned in
    infra/gcs_index_data.tf) so read_parquet can address gs:// paths.
    Locally, returns a plain connection - callers pass local file paths
    instead."""
    with timed_checkpoint("t_connect"):
        con = duckdb.connect()
        con.execute(f"SET memory_limit = '{DUCKDB_MEMORY_LIMIT}'")
    if os.environ.get("K_SERVICE"):
        with timed_checkpoint("t_install_load_httpfs"):
            con.execute("INSTALL httpfs")
            con.execute("LOAD httpfs")
        with timed_checkpoint("t_fetch_secret_gcs_key_id"):
            key_id = fetch_secret(GCS_HMAC_KEY_ID_SECRET)
        with timed_checkpoint("t_fetch_secret_gcs_secret"):
            secret = fetch_secret(GCS_HMAC_SECRET_SECRET)
        with timed_checkpoint("t_create_secret"):
            con.execute(f"CREATE SECRET (TYPE GCS, KEY_ID '{key_id}', SECRET '{secret}')")
    return con


_shared_connection: duckdb.DuckDBPyConnection | None = None
_shared_connection_lock = threading.Lock()


def get_shared_connection() -> duckdb.DuckDBPyConnection:
    """Builds the index connection (and, on Cloud Run, its httpfs/GCS-secret
    setup) at most once per process, reusing it for the rest of the
    container's lifetime - see docs/status_docs/REPORT_duckdb_caching_latency_experiment_221026.md.
    Callers must use get_connection_cursor() for the actual per-request work,
    not this connection directly - a single DuckDBPyConnection's execute/fetch
    state isn't safe under concurrent request threads (confirmed empirically,
    see that report)."""
    global _shared_connection
    if _shared_connection is None:
        with _shared_connection_lock:
            if _shared_connection is None:
                _shared_connection = open_index_connection()
    return _shared_connection


def get_connection_cursor() -> duckdb.DuckDBPyConnection:
    """A cheap, per-request handle into the shared connection - shares its
    already-loaded httpfs extension and already-created GCS secret, but keeps
    its own independent execute/fetch state so concurrent requests can't see
    each other's results."""
    return get_shared_connection().cursor()


def reset_shared_connection() -> None:
    global _shared_connection
    with _shared_connection_lock:
        _shared_connection = None


def warm_index_files(con: duckdb.DuckDBPyConnection, paths: list[str]) -> None:
    """Reads one row from each index file at startup so the first user query
    doesn't pay the remote metadata fetch. Best-effort: a failure is logged
    and skipped, never allowed to stop the container from starting."""
    for path in paths:
        try:
            with timed_checkpoint("t_warm_index_file", path=path):
                con.execute("SELECT * FROM read_parquet(?) LIMIT 1", [path]).fetchall()
        except Exception:
            logger.warning("index_warm_failed", extra={"path": path}, exc_info=True)


def query_species_for_filter(
    con: duckdb.DuckDBPyConnection,
    fact_path: str,
    dim_path: str,
    taxon_filter: dict,
    cells: list[str],
) -> list[dict]:
    column = RANK_TO_COLUMN[taxon_filter["taxonRank"]]
    with timed_checkpoint(
        "t_query_execute",
        taxon_rank=taxon_filter["taxonRank"],
        taxon_value=taxon_filter["taxonValue"],
    ):
        return _query_species(
            con,
            fact_path,
            dim_path,
            cells,
            taxon_clause=f'AND LOWER(s."{column}") = LOWER(?)',
            taxon_params=[taxon_filter["taxonValue"]],
        )


def query_species_in_cells(
    con: duckdb.DuckDBPyConnection,
    fact_path: str,
    dim_path: str,
    cells: list[str],
) -> list[dict]:
    """Every species recorded in the cells, any taxon - the candidate set the
    semantic fallback ranks, so it can never return a species not present."""
    with timed_checkpoint("t_query_species_in_cells"):
        return _query_species(con, fact_path, dim_path, cells, taxon_clause="", taxon_params=[])


def rank_species_by_similarity(
    con: duckdb.DuckDBPyConnection,
    embeddings_path: str,
    candidates: list[dict],
    query_vector: list[float],
    k: int,
) -> list[dict]:
    """Top-k of the given candidates by cosine similarity to the query, each
    returned with a "score". Ranks only the candidates (never a global top-k
    filtered down); candidates with no embedding are skipped."""
    if not candidates:
        return []
    sql = f"""
        SELECT specieskey,
               array_cosine_similarity(embedding::FLOAT[{DIM}], ?::FLOAT[{DIM}]) AS score
        FROM read_parquet(?)
        WHERE specieskey IN (SELECT UNNEST(?))
        ORDER BY score DESC
        LIMIT ?
    """
    by_key = {c["specieskey"]: c for c in candidates}
    with timed_checkpoint("t_semantic_rank", candidate_count=len(candidates)):
        rows = con.execute(sql, [query_vector, embeddings_path, list(by_key), k]).fetchall()
    return [{**by_key[key], "score": float(score)} for key, score in rows]


def _query_species(
    con: duckdb.DuckDBPyConnection,
    fact_path: str,
    dim_path: str,
    cells: list[str],
    taxon_clause: str,
    taxon_params: list,
) -> list[dict]:
    sql = f"""
        WITH joined AS (
            SELECT f.cell, f.occurrence_count, s.specieskey, s.species, s.common_name
            FROM read_parquet(?) f
            JOIN read_parquet(?) s ON f.specieskey = s.specieskey
            WHERE f.cell IN (SELECT UNNEST(?)) {taxon_clause}
        ),
        totals AS (
            SELECT specieskey, species, common_name, SUM(occurrence_count) AS total
            FROM joined
            GROUP BY specieskey, species, common_name
        ),
        ranked_cells AS (
            SELECT specieskey, cell, occurrence_count,
                   ROW_NUMBER() OVER (PARTITION BY specieskey ORDER BY occurrence_count DESC) AS rn
            FROM joined
        )
        SELECT t.specieskey, t.species, t.common_name, t.total,
               r.cell AS hotspot_cell, r.occurrence_count AS hotspot_count
        FROM totals t JOIN ranked_cells r ON t.specieskey = r.specieskey AND r.rn = 1
        ORDER BY t.total DESC
    """
    rows = con.execute(sql, [fact_path, dim_path, cells, *taxon_params]).fetchall()

    species_list = []
    for specieskey, species, common_name, total, hotspot_cell, hotspot_count in rows:
        lat, lon, lat_err, lon_err = pgh.decode_exactly(hotspot_cell)
        species_list.append(
            {
                "specieskey": specieskey,
                "species": species,
                "common_name": common_name,
                "count": int(total),
                "hotspot_count": int(hotspot_count),
                "cell": hotspot_cell,
                "hotspot_lat": lat,
                "hotspot_lon": lon,
                "cell_lat_err": lat_err,
                "cell_lon_err": lon_err,
            }
        )
    return species_list


def parse_polygon_vertices(polygon_wkt: str) -> list[tuple[float, float]]:
    """Parses a WKT POLYGON's vertices into (lon, lat) pairs, excluding the
    closing repeat of the first vertex."""
    ring = polygon_wkt.removeprefix("POLYGON((").removesuffix("))")
    points = [_parse_vertex(pair) for pair in ring.split(",")]
    if points[0] == points[-1]:
        points = points[:-1]
    return points


def _parse_vertex(pair: str) -> tuple[float, float]:
    lon, lat = pair.split()
    return float(lon), float(lat)


def polygon_centroid(polygon_wkt: str) -> tuple[float, float]:
    """Simple average of a WKT POLYGON's vertices ("lon lat" pairs), excluding
    the closing repeat of the first vertex. Returns (lat, lon)."""
    points = parse_polygon_vertices(polygon_wkt)
    lats = [lat for _, lat in points]
    lons = [lon for lon, _ in points]
    return sum(lats) / len(lats), sum(lons) / len(lons)


def _select_species_across_groups(groups: list[list[dict]], target_total: int) -> list[dict]:
    num_groups = len(groups)
    base_quota, remainder = divmod(target_total, num_groups)
    quotas = [base_quota + (1 if i < remainder else 0) for i in range(num_groups)]

    taken = [group[:quota] for group, quota in zip(groups, quotas)]
    shortfall = target_total - sum(len(t) for t in taken)

    while shortfall > 0:
        gave_any = False
        for i, group in enumerate(groups):
            if shortfall == 0:
                break
            available_extra = group[len(taken[i]) : len(taken[i]) + 1]
            if available_extra:
                taken[i].extend(available_extra)
                shortfall -= 1
                gave_any = True
        if not gave_any:
            break

    selected = []
    for group_taken in taken:
        selected.extend(group_taken)
    return sorted(selected, key=lambda s: s["count"], reverse=True)


def _polygon_bbox(polygon_wkt: str) -> tuple[float, float, float, float]:
    points = parse_polygon_vertices(polygon_wkt)
    lons = [p[0] for p in points]
    lats = [p[1] for p in points]
    return min(lats), max(lats), min(lons), max(lons)
