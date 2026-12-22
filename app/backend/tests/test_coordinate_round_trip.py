"""Coordinate correctness across every hemisphere: a polygon drawn around a
known point must survive validation, centroid, candidate-cell and geohash
decoding without a sign flip, lat/lon swap or hemisphere error. Madrid alone
can't catch a swap (both values are small), so the points deliberately
include |lon| > 90, both sides of +-180 and high latitudes."""

import pygeohash as pgh
import pytest

from models.query import QueryRequest
from services.species_index import (
    DEFAULT_GEOHASH_PRECISION,
    candidate_cells,
    parse_polygon_vertices,
    polygon_centroid,
)

HALF_SIDE_DEG = 0.005

REFERENCE_POINTS = [
    ("toowoomba_se", -27.5645, 151.9545),
    ("madrid_nw", 40.4153, -3.6844),
    ("ushuaia_sw", -54.8019, -68.3030),
    ("tokyo_ne", 35.7148, 139.7745),
    ("anchorage_far_nw", 61.2181, -149.9003),
    ("quito_equator", -0.1807, -78.4678),
    ("london_prime_meridian", 51.5073, -0.0005),
    ("greenwich_east_of_meridian", 51.4769, 0.0005),
    ("fiji_near_plus_180", -16.7800, 179.9900),
    ("samoa_near_minus_180", -13.8000, -179.9900),
    ("svalbard_high_north", 78.2232, 15.6267),
    ("antarctic_high_south", -77.8460, 166.6760),
    ("null_island", 0.0005, 0.0005),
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


@pytest.mark.parametrize(("name", "lat", "lon"), REFERENCE_POINTS)
def test_polygon_around_a_point_round_trips_to_the_same_place(name, lat, lon):
    wkt = _square_wkt(lat, lon)

    request = QueryRequest(query="birds", distinctId="anon-1", polygon=wkt)
    assert request.polygon == wkt

    parsed_lon, parsed_lat = parse_polygon_vertices(wkt)[0]
    assert parsed_lon == pytest.approx(lon - HALF_SIDE_DEG)
    assert parsed_lat == pytest.approx(lat - HALF_SIDE_DEG)

    centre_lat, centre_lon = polygon_centroid(wkt)
    assert (centre_lat, centre_lon) == pytest.approx((lat, lon))

    cells = candidate_cells(wkt)
    centre_cell = pgh.encode(lat, lon, precision=DEFAULT_GEOHASH_PRECISION)
    assert centre_cell in cells

    cell_lat, cell_lon, lat_err, lon_err = pgh.decode_exactly(centre_cell)
    assert abs(cell_lat - lat) <= lat_err
    assert abs(cell_lon - lon) <= lon_err


@pytest.mark.parametrize(("name", "lat", "lon"), REFERENCE_POINTS)
def test_every_candidate_cell_lies_within_the_drawn_area(name, lat, lon):
    wkt = _square_wkt(lat, lon)

    for cell in candidate_cells(wkt):
        cell_lat, cell_lon, lat_err, lon_err = pgh.decode_exactly(cell)
        assert lat - HALF_SIDE_DEG - lat_err <= cell_lat <= lat + HALF_SIDE_DEG + lat_err, cell
        assert lon - HALF_SIDE_DEG - lon_err <= cell_lon <= lon + HALF_SIDE_DEG + lon_err, cell
