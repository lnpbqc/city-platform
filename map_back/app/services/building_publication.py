"""Publish the cumulative, versioned result of a building task."""

from datetime import datetime, timezone
from uuid import uuid4

from shapely import STRtree
from sqlalchemy import select

from app.cruds.layers import next_layer_order
from app.database import FILES_DIR
from app.errors import ApiProblem
from app.models import Asset, Layer
from app.schemas.layers import LayerOutput
from app.services.assets import directory, ensure_initial_version, lock_catalog
from app.services.building_height import BUILDING_LAYER_CATEGORY, building_layer_filter, model_building_height
from app.services.geojson_snapshot import encode, ensure_snapshot, feature_value, iter_features
from app.services.geojson_stream import features
from app.services.object_index import index_asset
from app.services.rendering import enqueue
from app.services.spatial import parse_geometry

MIN_BUILDING_IOU = .5


def merge_buildings(published, incoming):
    """Replace matched whole footprints and retain independently detected buildings."""
    if not published or not incoming:
        return published + incoming
    old_polygons = [parse_geometry(feature['geometry']) for feature in published]
    index = STRtree(old_polygons)
    matches = []
    for new_id, feature in enumerate(incoming):
        polygon = parse_geometry(feature['geometry'])
        for old_id in index.query(polygon, predicate='intersects'):
            previous = old_polygons[old_id]
            common = polygon.intersection(previous).area
            union = polygon.area + previous.area - common
            if union and common / union >= MIN_BUILDING_IOU:
                matches.append((-common / union, int(old_id), new_id))
    merged = published.copy()
    used_old, used_new = set(), set()
    for _, old_id, new_id in sorted(matches):
        if old_id in used_old or new_id in used_new:
            continue
        merged[old_id] = incoming[new_id]
        used_old.add(old_id)
        used_new.add(new_id)
    merged.extend(feature for index, feature in enumerate(incoming) if index not in used_new)
    return merged


def incoming_buildings(path):
    result = []
    for feature in features(path):
        geometry = feature.get('geometry') or {}
        if geometry.get('type') not in ('Polygon', 'MultiPolygon'):
            continue
        properties = {**(feature.get('properties') or {})}
        height = model_building_height(geometry['type'], properties)
        properties.pop('map_extrude_height_m', None)
        if height is not None:
            properties['map_extrude_height_m'] = height
        result.append({**feature, 'properties': properties})
    return result


def source_name(incoming, input_folder):
    if (input_folder / 'footprints.geojson').is_file():
        return '已有轮廓 · RS3DAda'
    if any(feature['properties'].get('footprint_model') == 'Pix2Poly WHU' for feature in incoming):
        return 'Pix2Poly WHU · RS3DAda'
    return 'SAMPolyBuild WHU-Mix · RS3DAda'


def publish(session, job, display):
    from app.services import building_jobs as jobs

    if job.status != 'succeeded':
        jobs.artifact(session, job)
    lock_catalog(session)
    task = jobs.task_for_job(session, job)
    asset = session.get(Asset, task.asset_id) if task.asset_id else None
    if asset and asset.status != 'active':
        raise ApiProblem(409, 'BUILDING_ASSET_UNAVAILABLE', '任务已发布成果不可用')
    previous = []
    if asset:
        if not ensure_snapshot(session, asset.id, asset.current_version):
            state = index_asset(session, asset)
            if not state or state.status != 'ready':
                raise ApiProblem(409, 'BUILDING_ASSET_UNAVAILABLE', '无法读取任务已发布成果')
        previous = [feature_value(row) for row in iter_features(session, asset.id, asset.current_version)]
    new_revision = asset is None or job.id not in task.published_job_ids
    incoming = incoming_buildings(jobs.artifact(session, job)) if new_revision else []
    merged = merge_buildings(previous, incoming) if new_revision else previous
    has_height = any(model_building_height(feature['geometry']['type'], feature.get('properties') or {}) is not None
                     for feature in merged)
    if display == 'heatmap' and not has_height:
        raise ApiProblem(422, 'BUILDING_HEIGHT_EMPTY', '没有有效估高，无法发布高度热图')

    written = None
    try:
        if new_revision:
            if asset is None:
                name = task.name
                if task.id == job.id:
                    prefix = '高度热图 ' if display == 'heatmap' else '建筑轮廓 '
                    name = prefix + jobs.task_time(job).astimezone(jobs.SHANGHAI).strftime('%Y-%m-%d %H:%M')
                asset = Asset(id=task.id, name=name, type='geojson', source_kind='upload',
                              original_name='buildings.geojson', coordinate_description='WGS84；候选建筑估高单位为米',
                              uploaded_at=datetime.now(timezone.utc))
                session.add(asset)
                root = FILES_DIR / asset.id
                root.mkdir(exist_ok=True)
            root = directory(FILES_DIR, asset.id)
            number = int(asset.current_version.split('.')[0]) + 1 if task.asset_id else 1
            while True:
                version = f'{number}.0.0'
                relative = 'data.geojson' if number == 1 else f'{version}/data.geojson'
                target = root / relative
                if not target.exists():
                    break
                number += 1
            target.parent.mkdir(parents=True, exist_ok=True)
            payload = encode({'type': 'FeatureCollection', 'features': merged}).encode('utf-8')
            with target.open('xb') as file:
                written = target
                file.write(payload)
            asset.entry_url = f'/data-files/{asset.id}/{relative}'
            asset.current_version, asset.byte_size, asset.file_count = version, len(payload), 1
            asset.source = source_name(incoming, jobs.directory(job))
            session.flush()
            version_record = ensure_initial_version(session, asset)
            session.flush()
            state = index_asset(session, asset, version_record)
            if not state or state.status != 'ready':
                raise ApiProblem(422, 'BUILDING_INDEX_FAILED', state.error if state else '无法建立建筑成果索引')
            task.asset_id = asset.id
            task.published_job_ids = [*task.published_job_ids, job.id]
            enqueue(session, asset.id, version, BUILDING_LAYER_CATEGORY)

        layers = {layer.building_display: layer for layer in session.scalars(
            select(Layer).where(Layer.asset_id == asset.id, building_layer_filter()))}
        for mode in ('model', 'heatmap'):
            layer = layers.get(mode)
            if layer is None and (mode == 'model' or has_height):
                name = '建筑轮廓／白模' if mode == 'model' else '高度热图'
                if task.id == job.id:
                    prefix = '建筑轮廓 ' if mode == 'model' else '高度热图 '
                    name = prefix + jobs.task_time(job).astimezone(jobs.SHANGHAI).strftime('%Y-%m-%d %H:%M')
                layer = Layer(id=str(uuid4()), name=name, type='geojson', building_display=mode, map_attached=True,
                              map_opacity=.6 if mode == 'heatmap' else 1, map_order=next_layer_order(session),
                              orderable=mode == 'heatmap', asset_id=asset.id)
                layers[mode] = layer
                session.add(layer)
            if layer is not None:
                layer.url, layer.asset_version, layer.source = asset.entry_url, asset.current_version, asset.source
                layer.category = BUILDING_LAYER_CATEGORY
        session.flush()
        result = LayerOutput.model_validate(layers[display])
        session.commit()
        return result
    except Exception:
        session.rollback()
        if written is not None:
            written.unlink(missing_ok=True)
        raise
