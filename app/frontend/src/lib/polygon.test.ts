import { test, expect } from 'vitest'
import { pointsToWkt, validatePolygonPoints, wktToPoints } from './polygon'

test('converts a WKT polygon back to [lat, lon] points, dropping the closing repeat', () => {
  const wkt =
    'POLYGON((-3.68876 40.4199,-3.689 40.40777,-3.67912 40.4076,-3.68876 40.4199))'

  expect(wktToPoints(wkt)).toEqual([
    [40.4199, -3.68876],
    [40.40777, -3.689],
    [40.4076, -3.67912],
  ])
})

test('converts Leaflet [lat, lon] points to a closed WKT polygon in "lon lat" order', () => {
  const points: [number, number][] = [
    [40.4199, -3.68876],
    [40.40777, -3.689],
    [40.4076, -3.67912],
  ]

  const wkt = pointsToWkt(points)

  expect(wkt).toBe(
    'POLYGON((-3.68876 40.4199,-3.689 40.40777,-3.67912 40.4076,-3.68876 40.4199))'
  )
})

test('rejects a polygon with fewer than 3 vertices', () => {
  const points: [number, number][] = [
    [40.4199, -3.68876],
    [40.40777, -3.689],
  ]

  expect(validatePolygonPoints(points)).toEqual({
    valid: false,
    reason: 'too_few_vertices',
  })
})

test('accepts a valid small polygon', () => {
  const points: [number, number][] = [
    [40.4199, -3.68876],
    [40.40777, -3.689],
    [40.4076, -3.67912],
  ]

  expect(validatePolygonPoints(points)).toEqual({ valid: true })
})

test('accepts a polygon well above the old GBIF-motivated cap', () => {
  // ~30km x 23km bounding box (~660 km^2) - well above the old, removed
  // 25 km^2 GBIF cap, comfortably under the new 2,000 km^2 one.
  const points: [number, number][] = [
    [40.0, -3.85],
    [40.0, -3.5],
    [40.2, -3.5],
    [40.2, -3.85],
  ]

  expect(validatePolygonPoints(points)).toEqual({ valid: true })
})

test('rejects a polygon exceeding the 2,000 km^2 area cap', () => {
  // ~111km x 85km bounding box (~9,400 km^2). This cap bounds
  // candidate_cells' own Python-side grid-sampling cost/memory, not
  // GBIF's rate limits - measured empirically to stay well under 1s even
  // at extreme (near-Arctic) latitudes.
  const points: [number, number][] = [
    [40.0, -4.0],
    [40.0, -3.0],
    [41.0, -3.0],
    [41.0, -4.0],
  ]

  expect(validatePolygonPoints(points)).toEqual({
    valid: false,
    reason: 'area_too_large',
  })
})

// Same reference points as the backend's test_coordinate_round_trip.py: every
// hemisphere, both sides of +-180 and high latitudes, so a lat/lon swap or
// sign error can't hide behind Madrid's small values.
const REFERENCE_POINTS: [string, number, number][] = [
  ['toowoomba_se', -27.5645, 151.9545],
  ['madrid_nw', 40.4153, -3.6844],
  ['ushuaia_sw', -54.8019, -68.303],
  ['tokyo_ne', 35.7148, 139.7745],
  ['anchorage_far_nw', 61.2181, -149.9003],
  ['quito_equator', -0.1807, -78.4678],
  ['fiji_near_plus_180', -16.78, 179.99],
  ['samoa_near_minus_180', -13.8, -179.99],
  ['svalbard_high_north', 78.2232, 15.6267],
  ['antarctic_high_south', -77.846, 166.676],
]

test.each(REFERENCE_POINTS)(
  '%s: Leaflet points round-trip through WKT unchanged, in "lon lat" order',
  (_name, lat, lon) => {
    const points: [number, number][] = [
      [lat - 0.005, lon - 0.005],
      [lat - 0.005, lon + 0.005],
      [lat + 0.005, lon + 0.005],
      [lat + 0.005, lon - 0.005],
    ]

    const wkt = pointsToWkt(points)

    expect(wkt.startsWith(`POLYGON((${lon - 0.005} ${lat - 0.005},`)).toBe(true)
    expect(wktToPoints(wkt)).toEqual(points)
    expect(validatePolygonPoints(points)).toEqual({ valid: true })
  }
)
