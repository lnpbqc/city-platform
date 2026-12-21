"""Turn model polygons in image pixels into WGS84 buildings with candidate heights."""

import logging
from pathlib import Path
from time import perf_counter

import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.features import rasterize, shapes
from rasterio.warp import transform_geom
from rasterio.windows import Window
from shapely.affinity import affine_transform
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union


logger = logging.getLogger("uvicorn.error.building")
MAX_VALID_IMAGE_SIDE = 4096


def read_geotiff(path):
    with rasterio.open(path) as source:
        if source.driver != "GTiff" or not source.crs:
            raise ValueError("需要带坐标参考系的 GeoTIFF")
        if (source.count not in (3, 4) or any(kind != "uint8" for kind in source.dtypes)
                or (source.count == 4 and source.colorinterp[3] != ColorInterp.alpha)):
            raise ValueError("需要 8 位 RGB 或 RGBA 影像")
        if source.width * source.height > 64_000_000:
            raise ValueError("影像超过 6400 万像素，请缩小选区或裁剪原图")

        valid = source.dataset_mask() != 0
        rows = np.flatnonzero(valid.any(axis=1))
        columns = np.flatnonzero(valid.any(axis=0))
        if not rows.size:
            raise ValueError("选区内没有有效影像像素")
        width = int(columns[-1] - columns[0] + 1)
        height = int(rows[-1] - rows[0] + 1)
        if max(width, height) > MAX_VALID_IMAGE_SIDE:
            raise ValueError("有效影像范围超过 4096 × 4096 像素，请缩小选区或裁剪原图")

        column, row = int(columns[0]), int(rows[0])
        window = Window(column, row, width, height)
        valid = valid[row:row + height, column:column + width]
        transform = source.window_transform(window)
        crs = source.crs
        rgb = source.read((1, 2, 3), window=window).transpose(1, 2, 0)
    rgb[~valid] = 0
    return rgb, valid, transform, crs


def footprint_pixels(polygon, size):
    rows, cols = size
    left, top, right, bottom = polygon.bounds
    x, y = max(0, int(left)), max(0, int(top))
    end_x, end_y = min(cols, int(np.ceil(right))), min(rows, int(np.ceil(bottom)))
    if x >= end_x or y >= end_y:
        return None
    window = np.s_[y:end_y, x:end_x]
    mask = rasterize([mapping(polygon)], out_shape=(end_y-y, end_x-x),
                     transform=rasterio.Affine.translation(x, y), dtype="uint8").astype(bool)
    return window, mask


def estimate_supplied(document, rgb, valid, transform, crs, height, cancelled=lambda: False):
    if not isinstance(document, dict) or document.get("type") != "FeatureCollection":
        raise ValueError("轮廓须为 WGS84 GeoJSON FeatureCollection")
    inverse = ~transform
    matrix = [inverse.a, inverse.b, inverse.d, inverse.e, inverse.c, inverse.f]
    estimates = None
    features = []
    for item in document.get("features", []):
        if cancelled():
            raise InterruptedError("建筑估高已取消")
        geometry = item.get("geometry") or {}
        if geometry.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        projected = shape(transform_geom("EPSG:4326", crs, geometry))
        polygon = affine_transform(projected, matrix)
        if polygon.is_empty or not polygon.is_valid:
            raise ValueError("建筑轮廓几何无效")
        pixels = footprint_pixels(polygon, valid.shape)
        if pixels is None:
            continue
        window, mask = pixels
        mask &= valid[window]
        if not mask.any():
            continue
        if estimates is None:
            estimates = height(rgb)
            if cancelled():
                raise InterruptedError("建筑估高已取消")
            if estimates.shape != valid.shape:
                raise ValueError("估高栅格与输入影像尺寸不一致")
        values = estimates[window][mask]
        values = values[np.isfinite(values)]
        median = float(np.median(values)) if values.size else None
        properties = dict(item.get("properties") or {})
        properties.pop("map_extrude_height_m", None)
        properties.update(footprint_model="provided", height_model="RS3DAda",
                          model_height_estimate_m=median if median and median > 0 else None)
        features.append({**item, "properties": properties})
    if not features:
        raise ValueError("建筑轮廓与有效影像没有重叠像素，请检查选区和坐标系")
    return {"type": "FeatureCollection", "features": features}


def infer_geotiff(path, outline, height, *, footprints=None, cancelled=lambda: False):
    if cancelled():
        raise InterruptedError("建筑推理已取消")
    rgb, valid, transform, crs = read_geotiff(path)
    if cancelled():
        raise InterruptedError("建筑推理已取消")
    job_id = Path(path).parent.name
    rows, columns = valid.shape
    logger.info("Building job %s image width=%d height=%d", job_id, columns, rows)

    def timed_height(image):
        logger.info("Building job %s height started", job_id)
        started = perf_counter()
        estimates = height(image)
        logger.info("Building job %s height completed elapsed_s=%.2f", job_id, perf_counter() - started)
        return estimates

    if footprints is not None:
        return estimate_supplied(footprints, rgb, valid, transform, crs, timed_height, cancelled)
    valid_region = box(0, 0, columns, rows)
    if not valid.all():
        valid_region = unary_union([
            shape(geometry) for geometry, _ in shapes(valid.astype(np.uint8), mask=valid)
        ])

    footprints = []
    for polygon in outline(rgb):
        if cancelled():
            raise InterruptedError("建筑识别已取消")
        clipped = polygon.intersection(valid_region)
        if clipped.geom_type == "GeometryCollection":
            clipped = unary_union([part for part in clipped.geoms if part.area > 0])
        if clipped.area > 0:
            footprints.append(clipped)
    document = {"type": "FeatureCollection", "features": []}
    if not footprints:
        return document

    if cancelled():
        raise InterruptedError("建筑估高已取消")
    estimates = timed_height(rgb)
    if estimates.shape != valid.shape:
        raise ValueError("估高栅格与输入影像尺寸不一致")
    usable = valid & np.isfinite(estimates)
    matrix = [transform.a, transform.b, transform.d, transform.e, transform.c, transform.f]
    for footprint in footprints:
        if cancelled():
            raise InterruptedError("建筑估高已取消")
        sample = footprint_pixels(footprint, valid.shape)
        if sample is None:
            continue
        window, pixels = sample
        values = estimates[window][pixels & usable[window]]
        median = float(np.median(values)) if values.size else None
        projected = affine_transform(footprint, matrix)
        document["features"].append({
            "type": "Feature",
            "geometry": transform_geom(crs, "EPSG:4326", mapping(projected)),
            "properties": {
                "footprint_model": "SAMPolyBuild WHU-Mix",
                "height_model": "RS3DAda",
                "model_height_estimate_m": median if median is not None and median > 0 else None,
            },
        })
    return document
