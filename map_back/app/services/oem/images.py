"""RGB uploads and affine registration in original, EXIF-normalized pixels."""
import base64
import hashlib
import io
import json
import tempfile
from pathlib import Path
from uuid import uuid4

import numpy as np
import rasterio
from affine import Affine
from PIL import Image, ImageOps
from pyproj import Transformer
from rasterio.enums import ColorInterp, Resampling
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_geom
from shapely.geometry import Polygon, mapping, shape

from app.database import STORAGE_DIR
from app.errors import ApiProblem
from app.models import OemBatch
from app.services.assets import delete_asset, references
from app.services.spatial import selection_polygon
from .assets import CLASSES, file_for, provenance, register_file


def pixel_limit(width, height):
    if min(width, height) < 1 or width * height > 64_000_000:
        raise ValueError('单批超过 6400 万像素，请先裁小影像或拆分文件')


def inspect(path, suffix):
    if suffix in ('.tif', '.tiff'):
        with rasterio.open(path) as source:
            pixel_limit(source.width, source.height)
            if source.driver != 'GTiff' or source.count not in (3, 4) or any(dtype != 'uint8' for dtype in source.dtypes):
                raise ValueError('首期支持 uint8 RGB/RGBA GeoTIFF，不支持多光谱或自动拉伸')
            if source.count == 4 and ColorInterp.alpha not in source.colorinterp:
                raise ValueError('四波段影像须有 RGBA 通道标识，不将近红外波段作为透明度')
            return {'width': source.width, 'height': source.height, 'format': 'GeoTIFF',
                'has_georeference': source.crs is not None and source.transform != Affine.identity(),
                'crs': str(source.crs) if source.crs else None, 'transform': list(source.transform)[:6]}
    with Image.open(path) as image:
        if image.format not in ('JPEG', 'PNG'):
            raise ValueError('请选择 JPG、PNG 或 RGB/RGBA GeoTIFF')
        pixel_limit(image.width, image.height)
        normalized = ImageOps.exif_transpose(image)
        return {'width': normalized.width, 'height': normalized.height, 'format': image.format,
            'has_georeference': False, 'crs': None, 'transform': None}


def pixels(path, info, thumbnail=False):
    width, height = info['width'], info['height']
    if thumbnail:
        scale = min(1, 1024 / max(width, height))
        width, height = max(1, round(width * scale)), max(1, round(height * scale))
    if info['format'] == 'GeoTIFF':
        with rasterio.open(path) as source:
            colors = source.colorinterp
            indices = [colors.index(color) + 1 for color in (ColorInterp.red, ColorInterp.green, ColorInterp.blue)] if all(color in colors for color in (ColorInterp.red, ColorInterp.green, ColorInterp.blue)) else [1, 2, 3]
            rgb = source.read(indices, out_shape=(3, height, width), resampling=Resampling.bilinear)
            alpha = source.dataset_mask(out_shape=(height, width), resampling=Resampling.nearest)
            return np.concatenate([rgb, alpha[None]], axis=0).transpose(1, 2, 0)
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image).convert('RGBA')
        if thumbnail:
            image = image.resize((width, height), Image.Resampling.LANCZOS)
        return np.array(image)


def upload_image(session, task, upload, key):
    suffix = Path(upload.filename or '').suffix.lower()
    if suffix not in ('.jpg', '.jpeg', '.png', '.tif', '.tiff'):
        raise ApiProblem(422, 'OEM_IMAGE_FORMAT', '请选择 JPG、PNG 或 RGB/RGBA GeoTIFF')
    temporary_root = STORAGE_DIR / 'tmp'
    temporary_root.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='oem-upload-', dir=temporary_root) as temporary:
            path = Path(temporary) / ('original' + suffix)
            digest, total = hashlib.sha256(), 0
            with path.open('wb') as target:
                while chunk := upload.file.read(1024 * 1024):
                    total += len(chunk)
                    if total > 1024 ** 3:
                        raise ApiProblem(413, 'OEM_IMAGE_TOO_LARGE', '单幅影像上传上限为 1 GiB')
                    digest.update(chunk); target.write(chunk)
            if key:
                from sqlalchemy import select
                previous = session.scalar(select(OemBatch).where(OemBatch.task_id == task.id,
                    OemBatch.document['capture_key'].as_string() == key))
                if previous:
                    if previous.document.get('capture_sha256') != digest.hexdigest():
                        raise ApiProblem(409, 'IDEMPOTENCY_CONFLICT', '幂等键已用于其他影像')
                    return previous
            info = inspect(path, suffix)
            asset = register_file(session, path, 'original' + suffix, task.name + '·原始上传文件', profile_bounds=None)
            asset.original_name = Path(upload.filename).name
            asset.source_kind = 'upload'
            record = OemBatch(id=str(uuid4()), task_id=task.id, input_asset_id=asset.id, original_asset_id=asset.id,
                status='positioning', stage='确认影像位置', document={'source': {'provider': '用户上传影像'},
                    'image_info': info, 'width': info['width'], 'height': info['height'], 'pixels': info['width'] * info['height'],
                    'bounds': None, 'classes': CLASSES, 'capture_key': key, 'capture_sha256': digest.hexdigest(),
                    'warning': '范围较大，建议分批添加' if info['width'] * info['height'] > 16_000_000 else ''})
            record.document = {**record.document, 'image_url': f'/api/oem/batches/{record.id}/image-preview'}
            provenance(asset, task, 'original', record.id)
            session.add(record)
            session.commit()
            return record
    except (ValueError, OSError, rasterio.errors.RasterioError) as error:
        raise ApiProblem(422, 'OEM_IMAGE_INVALID', str(error)) from error


def place_image(info, body):
    errors, rmse = [], 0.
    if body.mode == 'embedded':
        if not info['has_georeference']:
            raise ValueError('影像没有有效地理坐标，请使用配对控制点定位')
        affine, crs = Affine(*info['transform']), info['crs']
    else:
        if len(body.points) < 3:
            raise ValueError('至少需要三对不共线控制点')
        xy = np.array([[point.x, point.y] for point in body.points])
        if np.any(xy[:, 0] > info['width']) or np.any(xy[:, 1] > info['height']):
            raise ValueError('控制点必须位于原图像素范围内')
        design = np.column_stack((xy[:, 0] / info['width'], xy[:, 1] / info['height'], np.ones(len(xy))))
        transformer = Transformer.from_crs('EPSG:4326', 'EPSG:3857', always_xy=True)
        mapped = np.array([transformer.transform(point.longitude, point.latitude) for point in body.points])
        if np.linalg.matrix_rank(design) < 3 or np.linalg.matrix_rank(np.column_stack((mapped - mapped.mean(0), np.ones(len(xy))))) < 3:
            raise ValueError('控制点共线或重复，无法确定二维位置，请重新选择')
        coefficients = np.linalg.lstsq(design, mapped, rcond=None)[0]
        distances = np.linalg.norm(design @ coefficients - mapped, axis=1)
        errors, rmse = distances.tolist(), float(np.sqrt(np.mean(distances ** 2)))
        affine = Affine(coefficients[0, 0] / info['width'], coefficients[1, 0] / info['height'], coefficients[2, 0],
            coefficients[0, 1] / info['width'], coefficients[1, 1] / info['height'], coefficients[2, 1])
        crs = 'EPSG:3857'
    corners = [affine * point for point in ((0, 0), (info['width'], 0), (info['width'], info['height']), (0, info['height']), (0, 0))]
    geographic = transform_geom(crs, 'EPSG:4326', mapping(Polygon(corners)))
    footprint = selection_polygon(geographic)
    if body.geometry:
        footprint = footprint.intersection(selection_polygon(body.geometry))
        if footprint.is_empty or footprint.area == 0:
            raise ValueError('选区与上传影像没有交集')
    return {'mode': body.mode, 'crs': crs, 'transform': list(affine)[:6],
        'points': [point.model_dump() for point in body.points], 'errors_m': errors, 'rmse_m': rmse,
        'geometry': mapping(footprint), 'bounds': list(footprint.bounds)}


def placement(batch, body):
    return place_image(batch.document['image_info'], body)


def png(data):
    encoded = io.BytesIO(); Image.fromarray(data).save(encoded, 'PNG')
    return encoded.getvalue()


def thumbnail(session, batch):
    return png(pixels(file_for(session, batch.original_asset_id), batch.document['image_info'], thumbnail=True))


def preview_image(path, info, body):
    geo = place_image(info, body)
    image = pixels(path, info, thumbnail=True)
    transform = Affine(*geo['transform']) * Affine.scale(info['width'] / image.shape[1], info['height'] / image.shape[0])
    selected = transform_geom('EPSG:4326', geo['crs'], geo['geometry'])
    image[..., 3] = np.where(geometry_mask([selected], image.shape[:2], transform, invert=True), image[..., 3], 0)
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', width=image.shape[1], height=image.shape[0], count=4,
                dtype='uint8', crs=geo['crs'], transform=transform) as target:
            target.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
            target.write(image.transpose(2, 0, 1))
        with memory.open() as source, WarpedVRT(source, crs='EPSG:4326', resampling=Resampling.bilinear) as projected:
            result = projected.read([1, 2, 3, 4]).transpose(1, 2, 0)
            bounds = list(projected.bounds)
    return {**geo, 'overlay_url': 'data:image/png;base64,' + base64.b64encode(png(result)).decode(), 'overlay_bounds': bounds}


def preview(session, batch, body):
    return preview_image(file_for(session, batch.original_asset_id), batch.document['image_info'], body)


def write_registered_image(path, source_path, info, geo):
    image = pixels(source_path, info)
    transform = Affine(*geo['transform'])
    selected = transform_geom('EPSG:4326', geo['crs'], geo['geometry'])
    image[..., 3] = np.where(geometry_mask([selected], image.shape[:2], transform, invert=True), image[..., 3], 0)
    valid = image[..., 3] > 0
    if not valid.any():
        raise ValueError('选区内没有有效像素')
    rows, columns = np.where(valid)
    top, left, bottom, right = rows.min(), columns.min(), rows.max()+1, columns.max()+1
    image = image[top:bottom, left:right]
    transform = transform * Affine.translation(int(left), int(top))
    height, width = image.shape[:2]
    with rasterio.open(path, 'w', driver='GTiff', width=width, height=height, count=4,
            dtype='uint8', crs=geo['crs'], transform=transform, compress='deflate') as target:
        target.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
        target.write(image.transpose(2, 0, 1))
    return width, height


def prepare(session, task, batch, body):
    info = batch.document['image_info']
    geo = place_image(info, body)
    old_input = batch.input_asset_id
    with tempfile.TemporaryDirectory(prefix='oem-placement-', dir=STORAGE_DIR / 'tmp') as temporary:
        path = Path(temporary) / 'input.tif'
        width, height = write_registered_image(path, file_for(session, batch.original_asset_id), info, geo)
        asset = register_file(session, path, 'input.tif', task.name + '·配准影像', profile_bounds=geo['bounds'])
        provenance(asset, task, 'input', batch.id)
    batch.input_asset_id, batch.status, batch.stage = asset.id, 'prepared', '影像已准备'
    batch.document = {**batch.document, 'geometry': geo['geometry'], 'georeference': geo,
        'bounds': geo['bounds'], 'width': width, 'height': height, 'pixels': width * height,
        'placement_revision': batch.document.get('placement_revision', 0) + 1}
    session.commit()
    if old_input != batch.original_asset_id and not references(session, old_input):
        delete_asset(session, old_input)
    return batch
