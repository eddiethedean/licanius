---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.33 — Geospatial types

**Planned for [0.33.0](../../ROADMAP.md#0330--geospatial-types).** Check coordinates, bounding boxes and structured geometry. Apply the [shared type contract](../CONTRACT.md#planned-type-families). API names and examples are proposals. Implementation and release approval are pending.

## First workflow

```python
import licanius as lc

class Stop(lc.ValidationModel):
    latitude: lc.Latitude
    longitude: lc.Longitude

assert lc.records.read_one({"latitude": 45.0, "longitude": 120.0}).validate(Stop).valid
bad = {"latitude": 120.0, "longitude": 45.0}
report = lc.records.read_one(bad).validate(Stop)
assert report.error_count == 1 and report.errors[0].field == "latitude"
```

A swap can also leave both values in range. Make axis order explicit for positional representations.

## 33A — Coordinates and extents

Apply finite inclusive degree bounds of −90 to 90 for latitude and −180 to 180 for longitude. Specify the order of positional `Coordinate` values and preserve precision. A `Point` carries a declared coordinate reference system. Use geographic bounds only in the appropriate system. Require matching systems for related values. No implicit projection, clipping or wrapping.

For `BoundingBox`, validate each axis and require an explicit antimeridian policy when west exceeds east. Exercise boundary poles, ±180, projected coordinates and a zero-area box.

## 33B — Geometry and encodings

Start `Geometry` with points, line strings and polygons. Define supported GeoJSON objects, longitude-first coordinate order, dimensional consistency, minimum vertex counts and ring closure. Give each invalid vertex a stable nested path. Set finite nesting, ring and visit limits. Document structural coverage separately from topology checks such as self-intersection. Specify the Geohash alphabet, precision and case policy.

## 33C — Installed evidence

Compare numerical bounds and structural failures against independent fixtures in both languages. Cover permitted nulls, empty shapes, nonfinite values, unsupported geometry kinds and malformed closing positions. Preserve coordinate order and source immutability through supported normalization and filtering.

**Primary workload.** 1M points and a fixed total of 1M vertices with varied nesting. Track logical visits. Follow the [performance policy](../PERFORMANCE.md#primary-workloads-for-remaining-phases).
