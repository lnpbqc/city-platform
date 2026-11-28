import shutil
from pathlib import Path
from uuid import uuid4

from app.database import FILES_DIR
from app.models import Asset, AssetVersion

CLASSES = [
    {'id': index + 1, 'name': name, 'color': color}
    for index, (name, color) in enumerate(zip(
        ['裸地', '草灌地', '开发用地', '道路', '树木', '水体', '农业用地', '建筑'],
        ['#800000', '#00FF00', '#C0C0C0', '#FFFFFF', '#318B57', '#0000FF', '#7FFF00', '#FF0000']))
]
MODEL_VERSION = 'oem-fasterseg-8b301688'


def bounds_record(bounds):
    return dict(zip(('west', 'south', 'east', 'north'), bounds), min_height=None, max_height=None)


def provenance(asset, task, role, batch_id=None, result_id=None):
    asset.origin, asset.oem_task_id, asset.oem_task_name = 'simulation', task.id, task.name
    asset.oem_role, asset.oem_batch_id = role, batch_id
    asset.oem_result_id = result_id


def file_for(session, identity):
    asset = session.get(Asset, identity)
    if asset is None or not asset.entry_url:
        raise ValueError('影像资产不存在')
    relative = asset.entry_url.removeprefix(f'/data-files/{identity}/')
    path = (FILES_DIR / identity / relative).resolve()
    if not path.is_relative_to((FILES_DIR / identity).resolve()):
        raise ValueError('资产路径无效')
    return path


def register_file(session, source, filename, name, *, profile_bounds, asset=None, version='1.0.0', kind='raster', description='OEM 遥感解译'):
    if asset is None:
        asset = Asset(id=str(uuid4()), type=kind, original_name=filename, name=name,
            source_kind='generated', source=description, coordinate_description='地理配准影像／WGS84 矢量')
        session.add(asset)
        session.flush()
    relative = filename if version == '1.0.0' else f'{version}/{filename}'
    path = FILES_DIR / asset.id / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, path)
    size = path.stat().st_size
    asset.entry_url = f'/data-files/{asset.id}/{relative}'
    asset.source = description
    asset.current_version, asset.byte_size, asset.file_count = version, size, 1
    session.add(AssetVersion(asset_id=asset.id, version=version, entry_url=asset.entry_url,
        byte_size=size, file_count=1, file_manifest=[{'path': relative, 'size': size}], bounds=bounds_record(profile_bounds) if profile_bounds else None))
    session.flush()
    return asset
