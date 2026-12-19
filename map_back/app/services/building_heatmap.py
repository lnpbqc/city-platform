"""Normalized building height interpolation on a geographic raster."""
from collections import OrderedDict
from math import ceil
from threading import Lock

import numpy as np
from pyproj import CRS, Transformer
from shapely.geometry import shape
from shapely import transform
from sqlalchemy import select

from app.models import SpatialObject
from app.services.building_height import model_building_height

CELL_SIZE = 5.0
RADIUS = 200.0
SIGMA = 100.0
MAX_SIDE = 1024
_cache = OrderedDict()
_lock = Lock()


def cached(key, calculate):
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    result = calculate()
    with _lock:
        _cache[key] = result
        while len(_cache) > 4:
            _cache.popitem(last=False)
    return result


def grid(features):
    items = []
    for feature in features:
        geometry = feature.get('geometry') or {}
        height = model_building_height(geometry.get('type'), feature.get('properties') or {})
        if height is not None:
            polygon = shape(geometry)
            if not polygon.is_empty:
                items.append((polygon, height))
    if not items:
        return {'bounds': None, 'width': 0, 'height': 0, 'heights': [], 'alpha': [],
                'cell_size_m': CELL_SIZE, 'building_count': 0, 'height_stats': None}
    raw_heights = np.asarray([h for _, h in items], dtype=float)
    height_stats = {'min_m': float(raw_heights.min()), 'median_m': float(np.median(raw_heights)),
                    'max_m': float(raw_heights.max()), 'above_200_count': int((raw_heights > 200).sum())}
    centers = [polygon.centroid for polygon, _ in items]
    longitude = sum(p.x for p in centers) / len(centers)
    latitude = sum(p.y for p in centers) / len(centers)
    local = CRS.from_proj4(f'+proj=aeqd +lat_0={latitude} +lon_0={longitude} +datum=WGS84 +units=m')
    forward = Transformer.from_crs('EPSG:4326', local, always_xy=True)
    inverse = Transformer.from_crs(local, 'EPSG:4326', always_xy=True)
    points = [(transform(polygon, forward.transform, interleaved=False).centroid, h) for polygon, h in items]
    xs, ys = [p.x for p, _ in points], [p.y for p, _ in points]
    left, bottom, right, top = min(xs) - RADIUS, min(ys) - RADIUS, max(xs) + RADIUS, max(ys) + RADIUS
    west, south, east, north = inverse.transform_bounds(left, bottom, right, top, densify_pts=21)
    cell = max(CELL_SIZE, (right - left) / MAX_SIDE, (top - bottom) / MAX_SIDE)
    width, height = min(MAX_SIDE, ceil((right - left) / cell)), min(MAX_SIDE, ceil((top - bottom) / cell))
    dx, dy = (east - west) / width, (north - south) / height
    lons = west + (np.arange(width) + .5) * dx
    lats = north - (np.arange(height) + .5) * dy
    gx, gy = forward.transform(*np.meshgrid(lons, lats))
    numerator, denominator = np.zeros((height, width)), np.zeros((height, width))
    alpha = np.zeros_like(numerator)
    for point, value in points:
        # Restrict work to the footprint's influence window, not the whole raster.
        w, s, e, n = inverse.transform_bounds(point.x - RADIUS, point.y - RADIUS,
                                             point.x + RADIUS, point.y + RADIUS, densify_pts=21)
        x0, x1 = max(0, int((w - west) / dx)), min(width, ceil((e - west) / dx))
        y0, y1 = max(0, int((north - n) / dy)), min(height, ceil((north - s) / dy))
        distance2 = (gx[y0:y1, x0:x1] - point.x) ** 2 + (gy[y0:y1, x0:x1] - point.y) ** 2
        # Full coverage within 100 m, smooth decay to zero at 200 m.
        taper = np.clip((RADIUS - np.sqrt(distance2)) / (RADIUS / 2), 0, 1)
        taper = taper ** 2 * (3 - 2 * taper)
        weights = np.exp(-distance2 / (2 * SIGMA ** 2)) * taper
        numerator[y0:y1, x0:x1] += weights * value
        denominator[y0:y1, x0:x1] += weights
        # Nearest-building coverage avoids adding opacity according to density.
        np.maximum(alpha[y0:y1, x0:x1], taper, out=alpha[y0:y1, x0:x1])
    valid = denominator > 0
    values = np.divide(numerator, denominator, out=np.zeros_like(numerator), where=valid)
    return {'bounds': [west, south, east, north], 'width': width, 'height': height,
            'heights': [round(float(v), 3) if ok else None for v, ok in zip(values.flat, valid.flat)],
            'alpha': np.round(alpha, 3).ravel().tolist(),
            'cell_size_m': cell, 'building_count': len(items), 'height_stats': height_stats}


def job_grid(session, job):
    from app.services import building_jobs as jobs
    from app.services.geojson_stream import features
    with jobs.job_operation(job.id, jobs._using_job, (jobs._deleting,)):
        path = jobs.artifact(session, job)
        stamp = path.stat()
        return cached(('job', job.id, stamp.st_mtime_ns, stamp.st_size), lambda: grid(features(path)))


def layer_grid(session, reference):
    from app.services.map_queries import validate_reference
    validate_reference(session, reference)
    def calculate():
        rows = session.execute(select(SpatialObject.geometry, SpatialObject.properties).where(
            SpatialObject.asset_id == reference.asset_id, SpatialObject.asset_version == reference.version))
        return grid({'geometry': geometry, 'properties': properties} for geometry, properties in rows)
    return cached(('asset', reference.asset_id, reference.version), calculate)
