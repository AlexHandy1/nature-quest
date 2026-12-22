import pytest
from pydantic import ValidationError

from models.query import QueryRequest

RETIRO_POLYGON = (
    "POLYGON((-3.68876 40.4199,-3.689 40.40777,-3.67912 40.4076,"
    "-3.676 40.41148,-3.68002 40.42163,-3.68876 40.4199))"
)


def test_missing_polygon_raises_validation_error():
    with pytest.raises(ValidationError):
        QueryRequest(query="birds", distinctId="anon-1")


def test_valid_polygon_is_accepted():
    request = QueryRequest(query="birds", distinctId="anon-1", polygon=RETIRO_POLYGON)

    assert request.polygon == RETIRO_POLYGON


def test_polygon_with_fewer_than_three_vertices_raises_validation_error():
    two_vertex_polygon = "POLYGON((-3.68876 40.4199,-3.689 40.40777,-3.68876 40.4199))"

    with pytest.raises(ValidationError):
        QueryRequest(query="birds", distinctId="anon-1", polygon=two_vertex_polygon)


def test_polygon_well_above_the_old_gbif_cap_is_now_accepted():
    # ~30km x 23km bounding box (~660 km^2) - well above the old, removed
    # 25 km^2 GBIF-motivated cap, comfortably under the new one.
    polygon = "POLYGON((-3.85 40.0,-3.5 40.0,-3.5 40.2,-3.85 40.2,-3.85 40.0))"

    request = QueryRequest(query="birds", distinctId="anon-1", polygon=polygon)

    assert request.polygon == polygon


def test_polygon_exceeding_the_new_area_cap_raises_validation_error():
    # ~111km x 85km bounding box (~9,400 km^2), well above the 2,000 km^2
    # cap. This cap exists for a different reason than the old one: it
    # bounds services.species_index.candidate_cells' own Python-side
    # grid-sampling cost/memory, not GBIF's rate limits (see security
    # review, build_duckdb_migration branch) - measured empirically to
    # stay well under 1s even at extreme (near-Arctic) latitudes.
    oversized_polygon = "POLYGON((-4.0 40.0,-3.0 40.0,-3.0 41.0,-4.0 41.0,-4.0 40.0))"

    with pytest.raises(ValidationError):
        QueryRequest(query="birds", distinctId="anon-1", polygon=oversized_polygon)


# Toowoomba (~151.96E) as Leaflet reports it on a repeated world copy: +360
# and -360 offsets of a real longitude (production log, 7 Nov 2026).
TOOWOOMBA_PLUS_360 = "POLYGON((511.95 -27.56,511.96 -27.56,511.96 -27.55,511.95 -27.56))"
TOOWOOMBA_MINUS_360 = "POLYGON((-208.05 -27.56,-208.04 -27.56,-208.04 -27.55,-208.05 -27.56))"
LATITUDE_91 = "POLYGON((0.0 90.99,0.01 90.99,0.01 91.0,0.0 90.99))"


@pytest.mark.parametrize("polygon", [TOOWOOMBA_PLUS_360, TOOWOOMBA_MINUS_360, LATITUDE_91])
def test_polygon_with_out_of_range_coordinates_raises_validation_error(polygon):
    with pytest.raises(ValidationError):
        QueryRequest(query="birds", distinctId="anon-1", polygon=polygon)


@pytest.mark.parametrize(
    "polygon",
    [
        "POLYGON((179.99 0.0,180.0 0.0,180.0 0.01,179.99 0.0))",
        "POLYGON((-180.0 0.0,-179.99 0.0,-179.99 0.01,-180.0 0.0))",
        "POLYGON((0.0 89.99,0.01 89.99,0.01 90.0,0.0 89.99))",
        "POLYGON((0.0 -90.0,0.01 -90.0,0.01 -89.99,0.0 -90.0))",
    ],
)
def test_polygon_on_the_exact_coordinate_boundaries_is_accepted(polygon):
    assert QueryRequest(query="birds", distinctId="anon-1", polygon=polygon).polygon == polygon
