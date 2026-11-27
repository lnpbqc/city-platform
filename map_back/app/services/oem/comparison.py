import io
import math

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from sqlalchemy import select

from app.errors import ApiProblem
from app.models import OemBatch, OemPublication, ThematicGroup
from .assets import CLASSES, file_for


def selection(session, batch_id=None, group_id=None, version=None):
    if bool(batch_id) == bool(group_id):
        raise ApiProblem(422, 'OEM_COMPARISON_TARGET', '请选择一个批次或区域组')
    if batch_id:
        batch = session.get(OemBatch, batch_id)
        if batch is None:
            raise ApiProblem(404, 'OEM_BATCH_NOT_FOUND', '批次不存在')
        if batch.deleted_at:
            raise ApiProblem(404, 'OEM_BATCH_NOT_FOUND', '批次已删除')
        if batch.status == 'positioning':
            raise ApiProblem(409, 'OEM_PLACEMENT_REQUIRED', '请先确认上传影像的位置')
        return [batch], batch.document['bounds'], f"batch_id={batch_id}&placement_revision={batch.document.get('placement_revision', 0)}"
    group = session.get(ThematicGroup, group_id)
    if group is None:
        raise ApiProblem(404, 'OEM_GROUP_NOT_FOUND', '区域组不存在')
    version = group.version if version is None else version
    publication = session.scalar(select(OemPublication).where(OemPublication.group_id == group_id,
                                                              OemPublication.version == version))
    if publication is None:
        raise ApiProblem(404, 'OEM_VERSION_NOT_FOUND', '成果版本不存在')
    return [session.get(OemBatch, identity) for identity in publication.document['batches']], publication.document['bounds'], f'group_id={group_id}&version={version}'


def describe(session, batch_id=None, group_id=None, version=None):
    batches, bounds, query = selection(session, batch_id, group_id, version)
    if not batches:
        raise ApiProblem(409, 'OEM_GROUP_EMPTY', '任务尚无已发布成果')
    return {'bounds': bounds, 'classes': CLASSES,
            'original_url': '/api/oem/tiles/original/{z}/{x}/{y}.png?' + query,
            'result_url': '/api/oem/tiles/result/{z}/{x}/{y}.png?' + query if all(batch.result_asset_id for batch in batches) else None}


def render_tile(session, kind, z, x, y, batch_id=None, group_id=None, version=None):
    if kind not in ('original', 'result') or not 0 <= z <= 24 or not 0 <= x < 2**z or not 0 <= y < 2**z:
        raise ApiProblem(422, 'OEM_TILE_INVALID', '瓦片位置无效')
    batches, _, _ = selection(session, batch_id, group_id, version)
    half = math.pi * 6378137
    size = 2 * half / 2**z
    bounds = (-half + x*size, half - (y+1)*size, -half + (x+1)*size, half - y*size)
    transform = from_bounds(*bounds, 256, 256)
    output = np.zeros((256, 256, 4), np.uint8)
    palette = np.array([[0, 0, 0, 0]] + [[*bytes.fromhex(item['color'][1:]), 255] for item in CLASSES], np.uint8)
    for batch in batches:
        valid = None
        if batch.result_asset_id:
            with rasterio.open(file_for(session, batch.result_asset_id)) as source, WarpedVRT(source,
                    crs='EPSG:3857', transform=transform, width=256, height=256, nodata=0,
                    resampling=Resampling.nearest) as projected:
                classes = projected.read(1)
                valid = classes > 0
                if kind == 'result':
                    pixels = palette[classes]
        elif kind == 'result':
            continue
        if kind == 'original':
            with rasterio.open(file_for(session, batch.input_asset_id)) as source, WarpedVRT(source,
                    crs='EPSG:3857', transform=transform, width=256, height=256,
                    resampling=Resampling.bilinear) as projected:
                pixels = projected.read([1, 2, 3, 4]).transpose(1, 2, 0)
                valid = (pixels[..., 3] > 0) if valid is None else valid & (pixels[..., 3] > 0)
        output[valid] = pixels[valid]
    encoded = io.BytesIO()
    Image.fromarray(output).save(encoded, 'PNG')
    return encoded.getvalue()
