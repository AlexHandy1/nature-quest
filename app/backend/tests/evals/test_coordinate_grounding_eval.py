"""Real-data grounding across the globe: for well-recorded places on every
continent (and both sides of +-180), the real local index must return
species, and every species' hotspot cell must sit inside the drawn area.
A coordinate error anywhere between the drawn polygon, geohash cells and the
fact table shows up here as empty results or pins thousands of km away.

Needs the local index files (FACT/DIMENSION_PARQUET_PATH in .env); no API
calls. Run: pytest tests/evals/test_coordinate_grounding_eval.py -m eval -v -s
"""

import pytest

from routers.query import DIMENSION_PARQUET_PATH, FACT_PARQUET_PATH
from services.species_index import (
    candidate_cells,
    open_index_connection,
    query_species_in_cells,
)

HALF_SIDE_DEG = 0.01

PLACES = [
    ("toowoomba_queens_park", -27.5645, 151.9545),
    ("madrid_retiro", 40.4153, -3.6844),
    ("london_hyde_park", 51.5073, -0.1657),
    ("sydney_botanic_garden", -33.8642, 151.2166),
    ("cape_town_kirstenbosch", -33.9875, 18.4327),
    ("ushuaia", -54.8019, -68.3030),
    ("tokyo_ueno_park", 35.7148, 139.7745),
    ("new_york_central_park", 40.7829, -73.9654),
    ("quito_la_carolina", -0.1834, -78.4855),
    ("anchorage", 61.2181, -149.9003),
    ("reykjavik", 64.1466, -21.9426),
    ("singapore_botanic_gardens", 1.3138, 103.8159),
    ("suva_fiji_east_of_180", -18.1416, 178.4419),
    ("apia_samoa_west_of_180", -13.8333, -171.7667),
]


def _square_wkt(lat: float, lon: float) -> str:
    corners = [
        (lon - HALF_SIDE_DEG, lat - HALF_SIDE_DEG),
        (lon + HALF_SIDE_DEG, lat - HALF_SIDE_DEG),
        (lon + HALF_SIDE_DEG, lat + HALF_SIDE_DEG),
        (lon - HALF_SIDE_DEG, lat + HALF_SIDE_DEG),
    ]
    ring = [*corners, corners[0]]
    return "POLYGON((" + ",".join(f"{x} {y}" for x, y in ring) + "))"


@pytest.fixture(scope="module")
def con():
    return open_index_connection()


@pytest.mark.eval
@pytest.mark.parametrize(("name", "lat", "lon"), PLACES)
def test_species_returned_for_a_place_are_located_inside_the_drawn_area(con, name, lat, lon):
    species = query_species_in_cells(
        con.cursor(), FACT_PARQUET_PATH, DIMENSION_PARQUET_PATH, candidate_cells(_square_wkt(lat, lon))
    )
    print(
        f"[grounding] {name}: {len(species)} species; top: "
        f"{[s['common_name'] or s['species'] for s in species[:3]]}"
    )

    assert species, f"no species recorded around {name} ({lat}, {lon})"
    for s in species:
        assert lat - HALF_SIDE_DEG - s["cell_lat_err"] <= s["hotspot_lat"] <= lat + HALF_SIDE_DEG + s["cell_lat_err"], s
        assert lon - HALF_SIDE_DEG - s["cell_lon_err"] <= s["hotspot_lon"] <= lon + HALF_SIDE_DEG + s["cell_lon_err"], s
