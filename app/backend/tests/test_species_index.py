import os
import threading
from unittest.mock import patch

import duckdb
import pygeohash as pgh
import pytest

from services.query_embedding import DIM
from services.species_index import (
    _select_species_across_groups,
    candidate_cells,
    ensure_embeddings_table,
    get_connection_cursor,
    get_shared_connection,
    load_embeddings_table,
    open_index_connection,
    polygon_centroid,
    query_species_for_filter,
    query_species_in_cells,
    rank_species_by_similarity,
    warm_index_files,
)

RETIRO_POLYGON = (
    "POLYGON((-3.68876 40.4199,-3.689 40.40777,-3.67912 40.4076,"
    "-3.676 40.41148,-3.68002 40.42163,-3.68876 40.4199))"
)


def test_candidate_cells_includes_the_geohash_cell_at_the_polygon_center():
    # A small square polygon, well within a single geohash cell at
    # precision 6 (~0.6km x 1.2km at this latitude).
    polygon = "POLYGON((-3.6846 40.4148,-3.6846 40.4149,-3.6845 40.4149,-3.6845 40.4148,-3.6846 40.4148))"

    cells = candidate_cells(polygon, precision=6)

    assert pgh.encode(40.41485, -3.68455, precision=6) in cells


def _write_fixture_index(tmp_path):
    fact_path = str(tmp_path / "fact.parquet")
    dim_path = str(tmp_path / "dimension.parquet")
    con = duckdb.connect()
    con.execute(f"""
        COPY (
            SELECT * FROM (VALUES
                ('u4pruy', 'SP1', 10),
                ('u4pruy', 'SP2', 25),
                ('u4pruz', 'SP1', 5)
            ) AS t(cell, specieskey, occurrence_count)
        ) TO '{fact_path}' (FORMAT PARQUET)
    """)
    con.execute(f"""
        COPY (
            SELECT * FROM (VALUES
                ('SP1', 'Pica pica', 'Animalia', 'Aves', NULL),
                ('SP2', 'Passer domesticus', 'Animalia', 'Aves', 'House Sparrow')
            ) AS t(specieskey, species, kingdom, class, common_name)
        ) TO '{dim_path}' (FORMAT PARQUET)
    """)
    return fact_path, dim_path


def test_ranks_species_by_total_occurrence_count_within_the_candidate_cells(tmp_path):
    fact_path, dim_path = _write_fixture_index(tmp_path)
    con = duckdb.connect()

    species = query_species_for_filter(
        con,
        fact_path,
        dim_path,
        {"taxonRank": "class", "taxonValue": "Aves"},
        cells=["u4pruy", "u4pruz"],
    )

    assert [s["species"] for s in species] == ["Passer domesticus", "Pica pica"]
    assert [s["count"] for s in species] == [25, 15]


def test_returns_each_species_hotspot_as_its_highest_occurrence_cell(tmp_path):
    fact_path, dim_path = _write_fixture_index(tmp_path)
    con = duckdb.connect()

    species = query_species_for_filter(
        con,
        fact_path,
        dim_path,
        {"taxonRank": "class", "taxonValue": "Aves"},
        cells=["u4pruy", "u4pruz"],
    )

    # Pica pica (SP1) has 10 occurrences in u4pruy vs 5 in u4pruz - u4pruy wins.
    pica = next(s for s in species if s["species"] == "Pica pica")
    assert pica["cell"] == "u4pruy"
    lat, lon, lat_err, lon_err = pgh.decode_exactly("u4pruy")
    assert pica["hotspot_lat"] == lat
    assert pica["hotspot_lon"] == lon
    assert pica["cell_lat_err"] == lat_err
    assert pica["cell_lon_err"] == lon_err


def test_returns_the_hotspot_cells_own_count_separately_from_the_area_total(tmp_path):
    fact_path, dim_path = _write_fixture_index(tmp_path)
    con = duckdb.connect()

    species = query_species_for_filter(
        con,
        fact_path,
        dim_path,
        {"taxonRank": "class", "taxonValue": "Aves"},
        cells=["u4pruy", "u4pruz"],
    )

    # Pica pica: 10 occurrences in its hotspot cell (u4pruy) vs 15 total
    # across both candidate cells (10 + 5 in u4pruz).
    pica = next(s for s in species if s["species"] == "Pica pica")
    assert pica["hotspot_count"] == 10
    assert pica["count"] == 15


def test_returns_the_dimension_tables_common_name_falling_back_to_null(tmp_path):
    fact_path, dim_path = _write_fixture_index(tmp_path)
    con = duckdb.connect()

    species = query_species_for_filter(
        con,
        fact_path,
        dim_path,
        {"taxonRank": "class", "taxonValue": "Aves"},
        cells=["u4pruy", "u4pruz"],
    )

    sparrow = next(s for s in species if s["species"] == "Passer domesticus")
    pica = next(s for s in species if s["species"] == "Pica pica")
    assert sparrow["common_name"] == "House Sparrow"
    assert pica["common_name"] is None


def _write_mixed_taxa_fixture_index(tmp_path):
    fact_path = str(tmp_path / "fact.parquet")
    dim_path = str(tmp_path / "dimension.parquet")
    con = duckdb.connect()
    con.execute(f"""
        COPY (
            SELECT * FROM (VALUES
                ('u4pruy', 'SP1', 10),
                ('u4pruy', 'SP3', 40),
                ('u4pruz', 'SP1', 5),
                ('u4zzzz', 'SP4', 99)
            ) AS t(cell, specieskey, occurrence_count)
        ) TO '{fact_path}' (FORMAT PARQUET)
    """)
    con.execute(f"""
        COPY (
            SELECT * FROM (VALUES
                ('SP1', 'Pica pica', 'Animalia', 'Aves', 'Magpie'),
                ('SP3', 'Bellis perennis', 'Plantae', 'Magnoliopsida', 'Daisy'),
                ('SP4', 'Ursus arctos', 'Animalia', 'Mammalia', 'Brown Bear')
            ) AS t(specieskey, species, kingdom, class, common_name)
        ) TO '{dim_path}' (FORMAT PARQUET)
    """)
    return fact_path, dim_path


def test_query_species_in_cells_returns_every_species_recorded_in_the_cells_regardless_of_taxon(tmp_path):
    fact_path, dim_path = _write_mixed_taxa_fixture_index(tmp_path)

    species = query_species_in_cells(
        duckdb.connect(), fact_path, dim_path, cells=["u4pruy", "u4pruz"]
    )

    assert [(s["specieskey"], s["species"], s["count"]) for s in species] == [
        ("SP3", "Bellis perennis", 40),
        ("SP1", "Pica pica", 15),
    ]


def test_open_index_connection_returns_a_working_connection_locally():
    with patch.dict(os.environ, {}, clear=True):
        con = open_index_connection()

    assert con.execute("SELECT 1").fetchone() == (1,)


def test_open_index_connection_caps_duckdb_memory_below_the_container_limit():
    with patch.dict(os.environ, {}, clear=True):
        con = open_index_connection()

    assert con.execute("SELECT current_setting('memory_limit')").fetchone() == ("1.5 GiB",)
    assert con.cursor().execute("SELECT current_setting('memory_limit')").fetchone() == ("1.5 GiB",)


def test_open_index_connection_configures_gcs_auth_on_cloud_run():
    with (
        patch.dict(os.environ, {"K_SERVICE": "nature-quest-backend"}),
        patch(
            "services.species_index.fetch_secret",
            side_effect=["fake-key-id", "fake-secret"],
        ),
    ):
        con = open_index_connection()

    secrets = con.execute("SELECT type FROM duckdb_secrets()").fetchall()
    assert secrets == [("gcs",)]


def test_open_index_connection_logs_only_a_connect_checkpoint_locally(caplog):
    with caplog.at_level("INFO"), patch.dict(os.environ, {}, clear=True):
        open_index_connection()

    checkpoints = [r.checkpoint for r in caplog.records if r.message == "timing_checkpoint"]
    assert checkpoints == ["t_connect"]


def test_open_index_connection_logs_the_gcs_setup_checkpoints_on_cloud_run(caplog):
    with (
        caplog.at_level("INFO"),
        patch.dict(os.environ, {"K_SERVICE": "nature-quest-backend"}),
        patch(
            "services.species_index.fetch_secret",
            side_effect=["fake-key-id", "fake-secret"],
        ),
    ):
        open_index_connection()

    checkpoints = [r.checkpoint for r in caplog.records if r.message == "timing_checkpoint"]
    assert checkpoints == [
        "t_connect",
        "t_install_load_httpfs",
        "t_fetch_secret_gcs_key_id",
        "t_fetch_secret_gcs_secret",
        "t_create_secret",
    ]


def test_query_species_for_filter_logs_a_query_execute_checkpoint(tmp_path, caplog):
    fact_path, dim_path = _write_fixture_index(tmp_path)
    con = duckdb.connect()

    with caplog.at_level("INFO"):
        query_species_for_filter(
            con,
            fact_path,
            dim_path,
            {"taxonRank": "class", "taxonValue": "Aves"},
            cells=["u4pruy", "u4pruz"],
        )

    checkpoints = [r.checkpoint for r in caplog.records if r.message == "timing_checkpoint"]
    assert checkpoints == ["t_query_execute"]


def test_polygon_centroid_averages_the_polygon_vertices():
    # A simple closed square: (0,0),(0,2),(2,2),(2,0),(0,0) in "lon lat" WKT
    # order. Average of the 4 unique vertices (excluding the closing repeat
    # of the first point) is (1, 1).
    square = "POLYGON((0 0,0 2,2 2,2 0,0 0))"

    lat, lon = polygon_centroid(square)

    assert lat == pytest.approx(1.0)
    assert lon == pytest.approx(1.0)


def test_polygon_centroid_of_the_retiro_polygon():
    lat, lon = polygon_centroid(RETIRO_POLYGON)

    assert lat == pytest.approx(40.4137, abs=0.001)
    assert lon == pytest.approx(-3.6826, abs=0.001)


def test_select_species_across_groups_quota_selects_then_sorts_by_count_descending():
    groups = [
        [
            {"species": "Turdus merula", "count": 3},
            {"species": "Passer domesticus", "count": 2},
            {"species": "Corvus monedula", "count": 1},
        ],
        [
            {"species": "Quercus ilex", "count": 2},
            {"species": "Pinus pinea", "count": 1},
        ],
    ]

    selected = _select_species_across_groups(groups, target_total=5)

    # Quota selects 3 from the first group + 2 from the second for fairness,
    # but the final list is sorted by count descending, not by group. Passer
    # and Quercus tie at count 2 - stable sort keeps Passer (first pre-sort)
    # ahead of Quercus.
    assert [s["species"] for s in selected] == [
        "Turdus merula",
        "Passer domesticus",
        "Quercus ilex",
        "Corvus monedula",
        "Pinus pinea",
    ]
    assert [s["count"] for s in selected] == [3, 2, 2, 1, 1]


def test_select_species_across_groups_sorts_the_final_merged_selection_by_count_descending():
    # Reproduces the reported bug: a low-count species from the first-
    # mentioned group (e.g. a lizard, quota-selected for fairness) was
    # appearing ahead of a much-higher-count species from a later group
    # (e.g. a turtle), because groups were concatenated in mention order
    # without a final re-sort by count.
    groups = [
        [{"species": "Podarcis virescens", "count": 1}],
        [
            {"species": "Trachemys scripta", "count": 121},
            {"species": "Graptemys pseudogeographica", "count": 16},
        ],
    ]

    selected = _select_species_across_groups(groups, target_total=5)

    assert [s["species"] for s in selected] == [
        "Trachemys scripta",
        "Graptemys pseudogeographica",
        "Podarcis virescens",
    ]
    assert [s["count"] for s in selected] == [121, 16, 1]


def test_get_shared_connection_returns_the_same_object_across_calls():
    with patch.dict(os.environ, {}, clear=True):
        first = get_shared_connection()
        second = get_shared_connection()

    assert first is second


def test_get_shared_connection_builds_the_connection_only_once_on_cloud_run():
    with (
        patch.dict(os.environ, {"K_SERVICE": "nature-quest-backend"}),
        patch(
            "services.species_index.fetch_secret",
            side_effect=["fake-key-id", "fake-secret"],
        ) as mock_fetch_secret,
    ):
        get_shared_connection()
        get_shared_connection()
        get_shared_connection()

    # Two secrets fetched once each across three calls, not three times each.
    assert mock_fetch_secret.call_count == 2


def test_get_connection_cursor_returns_a_working_but_distinct_cursor_each_call():
    with patch.dict(os.environ, {}, clear=True):
        cursor_one = get_connection_cursor()
        cursor_two = get_connection_cursor()

    assert cursor_one is not cursor_two
    assert cursor_one.execute("SELECT 1").fetchone() == (1,)
    assert cursor_two.execute("SELECT 2").fetchone() == (2,)


def test_concurrent_cursors_do_not_corrupt_each_others_results():
    with patch.dict(os.environ, {}, clear=True):
        get_shared_connection().execute(
            "CREATE TABLE t AS SELECT range AS i FROM range(100000)"
        )

        mismatches = []

        def worker(n):
            cursor = get_connection_cursor()
            for _ in range(20):
                cursor.execute(f"SELECT {n} AS tag, COUNT(*) FROM t WHERE i > {n * 1000}")
                row = cursor.fetchone()
                if row is None or row[0] != n:
                    mismatches.append((n, row))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert mismatches == []



def _unit_vector(*weights: float) -> list[float]:
    vector = [0.0] * DIM
    for i, w in enumerate(weights):
        vector[i] = w
    norm = sum(v * v for v in vector) ** 0.5
    return [v / norm for v in vector]


def _write_embeddings_fixture(tmp_path, rows: dict[str, list[float]]) -> str:
    path = str(tmp_path / "embeddings.parquet")
    con = duckdb.connect()
    con.execute("CREATE TABLE e (specieskey VARCHAR, embedding FLOAT[])")
    con.executemany("INSERT INTO e VALUES (?, ?)", list(rows.items()))
    con.execute(f"COPY e TO '{path}' (FORMAT PARQUET)")
    return path


def test_rank_species_by_similarity_ranks_only_the_candidates_highest_first(tmp_path):
    embeddings_path = _write_embeddings_fixture(
        tmp_path,
        {
            "SP1": _unit_vector(1.0, 1.0),
            "SP3": _unit_vector(1.0, 0.1),
            "ELSEWHERE": _unit_vector(1.0, 0.0),
        },
    )
    candidates = [
        {"specieskey": "SP1", "species": "Pica pica", "count": 15},
        {"specieskey": "SP3", "species": "Bellis perennis", "count": 40},
    ]

    ranked = rank_species_by_similarity(
        duckdb.connect(), embeddings_path, candidates, _unit_vector(1.0, 0.0), k=5
    )

    assert [s["species"] for s in ranked] == ["Bellis perennis", "Pica pica"]
    assert ranked[0]["score"] > ranked[1]["score"]
    assert ranked[0]["count"] == 40


def test_rank_species_by_similarity_returns_at_most_k_and_skips_candidates_without_an_embedding(tmp_path):
    embeddings_path = _write_embeddings_fixture(
        tmp_path,
        {
            "SP1": _unit_vector(1.0, 1.0),
            "SP3": _unit_vector(1.0, 0.1),
            "SP5": _unit_vector(0.0, 1.0),
        },
    )
    candidates = [
        {"specieskey": key, "species": key, "count": 1}
        for key in ["SP1", "SP3", "SP5", "NO_WIKIPEDIA_ARTICLE"]
    ]

    ranked = rank_species_by_similarity(
        duckdb.connect(), embeddings_path, candidates, _unit_vector(1.0, 0.0), k=2
    )

    assert [s["specieskey"] for s in ranked] == ["SP3", "SP1"]


def test_rank_species_by_similarity_returns_nothing_for_an_area_with_no_species(tmp_path):
    embeddings_path = _write_embeddings_fixture(tmp_path, {"SP1": _unit_vector(1.0)})

    assert rank_species_by_similarity(
        duckdb.connect(), embeddings_path, [], _unit_vector(1.0), k=5
    ) == []


def test_warm_index_files_reads_each_file_and_logs_a_checkpoint_per_file(tmp_path, caplog):
    fact_path, dim_path = _write_fixture_index(tmp_path)

    with caplog.at_level("INFO"):
        warm_index_files(duckdb.connect(), [fact_path, dim_path])

    warmed = [r.path for r in caplog.records if getattr(r, "checkpoint", None) == "t_warm_index_file"]
    assert warmed == [fact_path, dim_path]


def test_warm_index_files_logs_and_continues_when_a_file_cannot_be_read(tmp_path, caplog):
    fact_path, _ = _write_fixture_index(tmp_path)
    missing = str(tmp_path / "missing.parquet")

    with caplog.at_level("INFO"):
        warm_index_files(duckdb.connect(), [missing, fact_path])

    failures = [r.path for r in caplog.records if r.getMessage() == "index_warm_failed"]
    warmed = [r.path for r in caplog.records if getattr(r, "checkpoint", None) == "t_warm_index_file"]
    assert failures == [missing]
    assert fact_path in warmed


def test_ranking_uses_the_loaded_table_and_no_longer_reads_the_parquet_file(tmp_path):
    embeddings_path = _write_embeddings_fixture(
        tmp_path, {"SP1": _unit_vector(1.0, 1.0), "SP3": _unit_vector(1.0, 0.1)}
    )
    candidates = [
        {"specieskey": "SP1", "species": "Pica pica", "count": 15},
        {"specieskey": "SP3", "species": "Bellis perennis", "count": 40},
    ]
    con = duckdb.connect()

    load_embeddings_table(con, embeddings_path)
    os.remove(embeddings_path)
    ranked = rank_species_by_similarity(con.cursor(), embeddings_path, candidates, _unit_vector(1.0, 0.0), k=5)

    assert [s["species"] for s in ranked] == ["Bellis perennis", "Pica pica"]
    assert ranked[0]["score"] > ranked[1]["score"]


def test_ensure_embeddings_table_loads_once_onto_the_shared_connection(tmp_path):
    embeddings_path = _write_embeddings_fixture(tmp_path, {"SP1": _unit_vector(1.0)})

    with patch.dict(os.environ, {}, clear=True), patch(
        "services.species_index.load_embeddings_table", wraps=load_embeddings_table
    ) as mock_load:
        assert ensure_embeddings_table(embeddings_path) is True
        assert ensure_embeddings_table(embeddings_path) is True
        os.remove(embeddings_path)
        ranked = rank_species_by_similarity(
            get_connection_cursor(), embeddings_path, [{"specieskey": "SP1", "species": "Pica pica"}],
            _unit_vector(1.0), k=5,
        )

    assert mock_load.call_count == 1
    assert [s["species"] for s in ranked] == ["Pica pica"]


def test_ensure_embeddings_table_logs_and_falls_back_without_retrying_when_loading_fails(tmp_path, caplog):
    missing = str(tmp_path / "missing.parquet")

    with patch.dict(os.environ, {}, clear=True), caplog.at_level("WARNING"), patch(
        "services.species_index.load_embeddings_table", wraps=load_embeddings_table
    ) as mock_load:
        assert ensure_embeddings_table(missing) is False
        assert ensure_embeddings_table(missing) is False

    assert mock_load.call_count == 1
    assert [r.getMessage() for r in caplog.records].count("embeddings_load_failed") == 1
