import json
import tempfile
from pathlib import Path
from uuid import uuid4

import numpy as np
import rasterio
from rasterio.features import shapes
from rasterio.warp import transform_geom
from shapely.geometry import mapping, shape
from shapely.ops import unary_union
from sqlalchemy import select

from app.database import STORAGE_DIR
from app.errors import ApiProblem
from app.models import Asset, Layer, OemBatch, OemPublication, OemTask, ThematicGroup
from app.cruds.transactions import reserve_writer
from app.services.object_index import index_asset
from app.services.spatial import area_m2

from .assets import CLASSES, MODEL_VERSION, file_for, register_file


def group_output(session, group, document=None):
    document = document or group.document
    layers = []
    for item in document.get('layers', []):
        layers.append({**item, 'group_id': group.id, 'group_name': group.name})
    return {'id': group.id, 'task_id': group.task_id, 'name': group.name, 'version': document.get('version', group.version),
            'layers': layers, 'stats': document.get('stats', []), 'bounds': document.get('bounds'),
            'batches': document.get('batches', [])}


def vectorize(session, batch):
    features = {item['id']: [] for item in CLASSES}
    masks = []
    with rasterio.open(file_for(session, batch.result_asset_id)) as source:
        classes = source.read(1)
        for geometry, identity in shapes(classes, mask=classes > 0, transform=source.transform):
            identity = int(identity)
            geographic = transform_geom(source.crs, 'EPSG:4326', geometry)
            masks.append(shape(geographic))
            features[identity].append({'type': 'Feature', 'geometry': geographic, 'properties': {
                'oem_class_id': identity, 'oem_class_name': CLASSES[identity-1]['name'],
                'batch_id': batch.id, 'model_version': MODEL_VERSION, 'semantic_source': 'oem_fasterseg',
                'fill': CLASSES[identity-1]['color']}})
    return features, unary_union(masks)


def ensure_task_idle(session, task_id):
    from app.models import OemOperation
    if session.scalar(select(OemOperation.id).where(OemOperation.task_id == task_id,
            OemOperation.status.in_(('queued', 'running')))):
        raise ApiProblem(409, 'OEM_TASK_BUSY', '任务正在撤回或清理，请等待完成')


def rename_task(session, task, name):
    task.name = name
    group = session.scalar(select(ThematicGroup).where(ThematicGroup.task_id == task.id))
    if group:
        group.name = name
    for asset in session.scalars(select(Asset).where(Asset.oem_task_id == task.id)):
        asset.oem_task_name = name
        if asset.oem_role == 'classification':
            layer = session.scalar(select(Layer).where(Layer.asset_id == asset.id))
            if layer:
                asset.name = name + '·' + layer.name


def compose(session, batches):
    features = {item['id']: [] for item in CLASSES}
    bounds = None
    for batch in batches:
        added, mask = vectorize(session, batch)
        for identity in features:
            remaining = []
            for feature in features[identity]:
                geometry = shape(feature['geometry']).difference(mask)
                if not geometry.is_empty:
                    remaining.append({**feature, 'geometry': mapping(geometry)})
            features[identity] = remaining + added[identity]
        extent = batch.document['bounds']
        bounds = list(extent) if bounds is None else [min(bounds[0], extent[0]), min(bounds[1], extent[1]),
            max(bounds[2], extent[2]), max(bounds[3], extent[3])]
    return features, bounds


def write_publication(session, group, batches, *, batch_id=None, key=None, request=None):
    from .assets import provenance
    features, bounds = compose(session, batches)
    version_number = group.version + 1
    version = f'{version_number}.0.0'
    task = session.get(OemTask, group.task_id)
    layers, statistics = [], []
    with tempfile.TemporaryDirectory(prefix='oem-publish-', dir=STORAGE_DIR / 'tmp') as temporary:
        for item in CLASSES:
            identity = item['id']
            layer = session.scalar(select(Layer).where(Layer.group_id == group.id, Layer.class_id == identity))
            if not batches:
                if layer:
                    session.delete(layer)
                statistics.append({**item, 'area_m2': 0, 'count': 0, 'ratio': 0})
                continue
            path = Path(temporary) / f'{identity}.geojson'
            path.write_text(json.dumps({'type': 'FeatureCollection', 'features': features[identity]},
                ensure_ascii=False, allow_nan=False), encoding='utf-8')
            asset = register_file(session, path, f'class-{identity}.geojson', group.name + '·' + item['name'],
                profile_bounds=bounds, asset=session.get(Asset, layer.asset_id) if layer else None,
                version=version, kind='geojson')
            provenance(asset, task, 'classification')
            state = index_asset(session, asset)
            if state is None or state.status != 'ready':
                raise ApiProblem(422, 'OEM_INDEX_FAILED', '分割面索引失败，原成果保持不变')
            if layer is None:
                layer = Layer(id=str(uuid4()), name=item['name'], category='专题', type='geojson',
                    source='OEM FasterSeg 算法识别', group_id=group.id, class_id=identity,
                    url=asset.entry_url, asset_id=asset.id, asset_version=version,
                    map_attached=True, map_visible=True, map_opacity=.65, orderable=True, map_order=100 + identity)
                session.add(layer)
            else:
                layer.url, layer.asset_version = asset.entry_url, version
            area = sum(area_m2(feature['geometry']) or 0 for feature in features[identity])
            statistics.append({**item, 'area_m2': area, 'count': len(features[identity])})
            layers.append({'id': layer.id, 'name': layer.name, 'class_id': identity, 'asset_id': asset.id,
                           'asset_version': version, 'url': asset.entry_url, 'color': item['color']})
    total = sum(row['area_m2'] for row in statistics)
    for row in statistics:
        row['ratio'] = row['area_m2'] / total if total else 0
    document = {'version': version_number, 'layers': layers, 'stats': statistics, 'bounds': bounds,
                'batches': [batch.id for batch in batches]}
    session.add(OemPublication(id=str(uuid4()), group_id=group.id, batch_id=batch_id,
        version=version_number, key=key, request=request or {}, document=document))
    group.version, group.document = version_number, document
    task.group_id = group.id
    session.flush()
    return document


def publish(session, batch, body, key):
    request = {'batch_id': batch.id, **body.model_dump()}
    reserve_writer(session)
    ensure_task_idle(session, batch.task_id)
    group = session.scalar(select(ThematicGroup).where(ThematicGroup.task_id == batch.task_id))
    if body.group_id and (group is None or group.id != body.group_id):
        raise ApiProblem(409, 'OEM_TASK_GROUP_MISMATCH', '每个任务拥有独立成果，不能发布到其他任务的图层组')
    if key:
        existing = session.scalar(select(OemPublication).where(OemPublication.key == key))
        if existing:
            if existing.request != request:
                raise ApiProblem(409, 'IDEMPOTENCY_CONFLICT', '幂等键已用于不同发布请求')
            return group_output(session, session.get(ThematicGroup, existing.group_id), existing.document)
    if batch.deleted_at or batch.status != 'succeeded' or not batch.result_asset_id:
        raise ApiProblem(409, 'OEM_NOT_SUCCEEDED', '识别成功后才能发布到地图')
    if group and batch.id in group.document.get('batches', []):
        return group_output(session, group)
    if (group.version if group else 0) != body.expected_version:
        raise ApiProblem(409, 'OEM_VERSION_CONFLICT', '任务成果已更新，请刷新后重试')
    task = session.get(OemTask, batch.task_id)
    if group is None:
        group = ThematicGroup(id=str(uuid4()), task_id=task.id, name=task.name, version=0, document={})
        session.add(group)
        session.flush()
    batches = [session.get(OemBatch, identity) for identity in group.document.get('batches', [])] + [batch]
    write_publication(session, group, batches, batch_id=batch.id, key=key, request=request)
    session.commit()
    return group_output(session, group)
