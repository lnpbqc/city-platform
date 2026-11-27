import io
import json
import tempfile
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import ColorInterp
from rasterio.features import geometry_mask
from rasterio.transform import from_bounds
from rasterio.warp import transform_geom
from rasterio.windows import Window

from app.database import STORAGE_DIR
from app.errors import ApiProblem
from app.services.spatial import selection_polygon

from .assets import CLASSES, register_file


def prepare_image(session, manifest, files, name):
    try:
        document = json.loads(manifest)
        geometry = selection_polygon(document['geometry'])
        width, height = document['width'], document['height']
        if type(width) is not int or type(height) is not int or min(width, height) < 1:
            raise ValueError('影像像素尺寸无效')
        if width * height > 64_000_000:
            raise ValueError('单批超过 6400 万像素，请分批添加范围')
        bounds = document['bounds']
        if len(bounds) != 4 or not np.isfinite(bounds).all() or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            raise ValueError('影像范围无效')
        crs = document['crs']
        if crs not in ('EPSG:3857', 'EPSG:4326'):
            raise ValueError('当前影像投影不支持提取')
        tiles = document['tiles']
        if len(tiles) != len(files) or not tiles:
            raise ValueError('影像瓦片不完整')
        transform = from_bounds(*bounds, width, height)
        projected = transform_geom('EPSG:4326', crs, document['geometry'])
        temporary_root = STORAGE_DIR / 'tmp'
        temporary_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='oem-capture-', dir=temporary_root) as temporary:
            path = Path(temporary) / 'input.tif'
            coverage = np.zeros((height, width), dtype=bool)
            with rasterio.open(path, 'w', driver='GTiff', width=width, height=height,
                    count=4, dtype='uint8', crs=crs, transform=transform, compress='deflate') as target:
                target.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
                for tile, file in zip(tiles, files):
                    x, y, w, h = (tile[key] for key in ('x', 'y', 'width', 'height'))
                    if any(type(v) is not int for v in (x, y, w, h)) or min(x, y) < 0 or min(w, h) < 1 or x+w > width or y+h > height:
                        raise ValueError('瓦片位置无效')
                    if coverage[y:y+h, x:x+w].any():
                        raise ValueError('输入瓦片重复')
                    data = file.file.read(8_000_001)
                    if len(data) > 8_000_000:
                        raise ValueError('单张瓦片过大')
                    with Image.open(io.BytesIO(data)) as image:
                        if image.size != (w, h):
                            raise ValueError('瓦片像素尺寸不匹配')
                        pixels = np.array(image.convert('RGBA'))
                    window = Window(x, y, w, h)
                    inside = geometry_mask([projected], (h, w), target.window_transform(window), invert=True)
                    pixels[..., 3] = np.where(inside, pixels[..., 3], 0)
                    target.write(pixels.transpose(2, 0, 1), window=window)
                    coverage[y:y+h, x:x+w] = True
                if not coverage.all():
                    raise ValueError('影像存在缺失瓦片，请重新获取')
            with rasterio.open(path) as source:
                if not source.dataset_mask().any():
                    raise ValueError('选区内没有有效影像')
            geographic = list(geometry.bounds)
            asset = register_file(session, path, 'input.tif', name + '·原影像', profile_bounds=geographic)
        document.update(bounds=geographic, raster_bounds=bounds, pixels=width * height, classes=CLASSES,
                        warning='范围较大，建议分批添加' if width * height > 16_000_000 else '')
        return asset, document
    except (ValueError, KeyError, TypeError, OSError, rasterio.errors.RasterioError) as failure:
        raise ApiProblem(422, 'OEM_CAPTURE_INVALID', str(failure)) from failure
