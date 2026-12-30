import json
import math
from collections import Counter

from pyproj import Geod, CRS, Transformer
from shapely.geometry import mapping, shape, Point, MultiLineString
from shapely import transform, line_merge, prepare
from sqlalchemy import case, func, select
from sqlalchemy.orm import load_only
from sqlalchemy.orm import Session

from app.errors import ApiProblem
from app.models import Asset, SpatialObject, TimeSeriesSnapshot
from app.schemas.objects import ObjectFilters
from app.services.building_height import BUILDING_LAYER_CATEGORIES, model_building_height
from app.services.object_queries import _available, _conditions, referenced_layer_category
from app.services.spatial import parse_bbox
from app.services.display_rules import classify, point_cell, point_style, point_weight
from app.cruds.spatial_index import candidates
from app.services.road_style import RANK, road_rank, classification, road_groups, signature
from app.schemas.map_queries import LayerReference
from app.schemas.map_queries import NearbyInput
from app.schemas.map_queries import RoadGroupsInput
from app.schemas.map_queries import RoadPickInput
from app.schemas.map_queries import ViewportInput

MAX_FEATURES = 2000


MAX_VERTICES = 100_000


MAX_BYTES = 10 * 1024 * 1024


GEOD = Geod(ellps='WGS84')


def validate_reference(session, reference):
    query = ObjectFilters(**reference.model_dump(include=set(LayerReference.model_fields)))
    _conditions(session, query)
    return referenced_layer_category(session, query)


def bbox_windows(bbox):
    west, south, east, north = bbox
    return [(west, south, east, north)] if west <= east else [(west, south, 180, north), (-180, south, east, north)]


def viewport_contains_point(row, windows):
    return any(west <= row.west <= east and south <= row.south <= north for west, south, east, north in windows)


def vertices(geometry):
    if geometry.get('type') == 'GeometryCollection':
        return sum(vertices(child) for child in geometry.get('geometries', []))
    def count(value):
        if not value:
            return 0
        if isinstance(value[0], (float, int)):
            return 1
        return sum(count(child) for child in value)
    return count(geometry.get('coordinates', []))


def lightweight(session, identities):
    # SQL projection avoids reading a potentially enormous line or polygon for a card.
    columns = [getattr(SpatialObject, name) for name in ('id', 'asset_id', 'asset_version', 'feature_index', 'type',
               'name', 'height_m', 'level', 'semantic_source', 'confidence', 'coordinates', 'properties', 'display_kind')]
    point_geometry = case((func.json_extract(SpatialObject.geometry, '$.type') == 'Point', SpatialObject.geometry), else_=None)
    rows = session.execute(select(*columns, point_geometry.label('point_geometry'))
                           .where(SpatialObject.id.in_(identities))).mappings()
    result = {}
    for row in rows:
        record = dict(row)
        record['geometry'] = record.pop('point_geometry')
        result[row['id']] = record
    return result


def light_output(record, layer_id=None):
    return {'object_id': record['id'], 'asset': {'asset_id': record['asset_id'], 'version': record['asset_version']},
            'layer_id': layer_id, 'type': record['type'], 'display_kind': record['display_kind'], 'name': record['name'], 'height_m': record['height_m'],
            'level': record['level'], 'semantic_source': record['semantic_source'], 'confidence': record['confidence'],
            'coordinates': record['coordinates'], 'geometry': record['geometry'], 'properties': record['properties'],
            'feature_index': record['feature_index'] if record['feature_index'] >= 0 else None}


def selected_road_groups(body: RoadGroupsInput, session: Session):
    from app.models.render import RenderJob
    from app.services.rendering import RENDER_DIR
    validate_reference(session, body)
    job = session.get(RenderJob, body.render_key)
    if not job or job.status != 'succeeded' or (job.asset_id, job.version) != (body.asset_id, body.version):
        raise ApiProblem(422, 'VALIDATION_ERROR', '显示产物不属于当前资产版本')
    remaining, groups = set(body.object_ids), []
    try:
        with (RENDER_DIR / job.key / 'road_sources.jsonl').open(encoding='utf8') as source:
            for line in source:
                row = json.loads(line)
                matches = remaining.intersection(row['source_object_ids'])
                if matches:
                    groups.append({'group_id': row['group_id'], 'object_ids': sorted(matches)})
                    remaining.difference_update(matches)
                if not remaining:
                    break
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ApiProblem(409, 'RENDER_UNAVAILABLE', '显示道路来源映射不可用') from error
    return {'groups': groups}


def meters_per_pixel(body):
    if body.meters_per_pixel is not None:
        return body.meters_per_pixel
    west, south, east, north = body.bbox
    span = (east - west) % 360 or 360
    return max(1e-6, span * 111320 * max(.01, math.cos(math.radians((south+north)/2))) / body.width)


def feature_for(row, weight=0):
    return {'type':'Feature','id':row.id,'geometry':row.geometry,'properties':row.properties,
            '__display':{'kind':classify(row.geometry, row.properties)},
            '__object':{'object_id':row.id,'feature_index':row.feature_index,
                        'asset':{'asset_id':row.asset_id,'version':row.asset_version},'weight':weight}}


def load_display(session, identity):
    return session.get(SpatialObject,identity,options=[load_only(SpatialObject.id,SpatialObject.asset_id,
        SpatialObject.asset_version,SpatialObject.feature_index,SpatialObject.geometry,SpatialObject.properties)])


def road_batches(groups):
    batch, size = [], 0
    for group in groups:
        if batch and size + len(group) > 256:
            yield batch
            batch, size = [], 0
        batch.append(group)
        size += len(group)
    if batch:
        yield batch


def explicit_road(properties):
    return classify({'type': 'LineString'}, properties) == 'road'


def road_features(session, body, windows, mpp, mask, *, explicit_only=False):
    degrees, segments = Counter(), {}
    for row in candidates(session, body.asset_id, body.version, windows, properties=True, endpoints=True):
        if row.geometry_type not in ('LineString', 'MultiLineString'):
            continue
        endpoints = tuple(tuple(point) for pair in json.loads(row.endpoints) for point in pair)
        degrees.update(endpoints)
        properties = json.loads(row.properties)
        rank = road_rank(properties, mpp, body.road_max_level)
        if rank is not None and (not explicit_only or explicit_road(properties)):
            key = signature({'id': row.id, 'properties': properties})
            segments[row.id] = (rank, key, endpoints if row.geometry_type == 'LineString' else ())

    prepare(mask)
    for batch in road_batches(road_groups(segments, degrees)):
        # The pick endpoint accepts at most 2,000 source IDs per display line.
        identities = [identity for group in batch if len(group) <= 2000 for identity in group]
        rows = {row.id: row for row in session.execute(select(
            SpatialObject.id, SpatialObject.asset_id, SpatialObject.asset_version,
            SpatialObject.feature_index, SpatialObject.geometry, SpatialObject.properties,
        ).where(SpatialObject.id.in_(identities)))} if identities else {}
        for group in batch:
            if len(group) > 2000:
                yield None
                continue
            representative = rows[group[0]]
            line = (line_merge(MultiLineString([rows[identity].geometry['coordinates'] for identity in group]))
                    if len(group) > 1 else shape(representative.geometry))
            if not mask.intersects(line):
                continue
            clipped = line if mask.covers(line) else line.intersection(mask)
            # Intersections at the viewport boundary may contain isolated points.
            if clipped.geom_type == 'GeometryCollection':
                parts = [part for part in clipped.geoms if part.geom_type == 'LineString']
                clipped = MultiLineString(parts)
            if clipped.is_empty or clipped.geom_type not in ('LineString', 'MultiLineString'):
                continue
            feature = feature_for(representative)
            geometry = mapping(clipped)
            lines = [geometry['coordinates']] if clipped.geom_type == 'LineString' else geometry['coordinates']
            # Only exact consecutive duplicates may be removed; keep every bend.
            cleaned = [[point for index, point in enumerate(line) if index == 0 or point != line[index - 1]]
                       for line in lines]
            feature['geometry'] = {**geometry, 'coordinates': cleaned[0] if clipped.geom_type == 'LineString' else cleaned}
            feature['__object']['source_object_ids'] = group
            feature['__display'] = {'kind': 'road', 'road_class': classification(representative.properties), 'road_rank': segments[representative.id][0]}
            yield feature


def extruded_building(geometry_type, properties):
    height = properties.get('map_extrude_height_m')
    return (geometry_type in ('Polygon', 'MultiPolygon') and isinstance(height, (int, float))
            and not isinstance(height, bool) and 0 < height <= 1000)


def viewport(body: ViewportInput, session: Session):
    category = validate_reference(session,body)
    building_layer = category in BUILDING_LAYER_CATEGORIES
    temporal = session.scalar(select(TimeSeriesSnapshot.asset_id).where(
        TimeSeriesSnapshot.asset_id == body.asset_id, TimeSeriesSnapshot.asset_version == body.version,
        TimeSeriesSnapshot.document != {})) is not None
    windows, mpp = bbox_windows(body.bbox), meters_per_pixel(body)
    mask = parse_bbox(','.join(map(str,body.bbox)))
    span = (body.bbox[2]-body.bbox[0]) % 360 or 360
    tolerance = max(span/body.width,(body.bbox[3]-body.bbox[1])/body.height)*.75
    truncated = False
    cells = {}
    buildings_only, has_candidates = True, False
    for row in candidates(session, body.asset_id, body.version, windows, properties=True, endpoints=True):
        has_candidates = True
        properties = json.loads(row.properties)
        buildings_only = buildings_only and (extruded_building(row.geometry_type, properties)
            or (building_layer and model_building_height(row.geometry_type, properties) is not None))
        if row.geometry_type not in ('Point', 'MultiPoint'):
            continue
        kind = classify({'type': row.geometry_type}, properties)
        if not temporal and kind != 'poi':
            continue
        style = point_style(properties, kind, mpp)
        if not style['eligible']:
            continue
        weight = point_weight(properties)
        points = ([row.west, row.south],) if row.geometry_type == 'Point' else load_display(session, row.id).geometry['coordinates']
        for position in points:
            lon, lat = position[:2]
            if not any(west <= lon <= east and south <= lat <= north for west,south,east,north in windows):
                continue
            cell = point_cell(lon, lat, mpp)
            key = (-weight, -style['priority'], row.id, tuple(position))
            previous = cells.get(cell)
            if previous is None or key < previous[0]:
                cells[cell] = (key, row.id, weight, style, kind, position)
    def mixed_features():
        grouped = {}
        for item in sorted(cells.values(), key=lambda item: item[0]):
            grouped.setdefault(item[1], []).append(item)
        for identity, items in grouped.items():
            _, _, weight, style, kind, _ = items[0]
            feature = feature_for(load_display(session, identity), weight)
            if feature['geometry']['type'] == 'MultiPoint':
                feature['geometry'] = {**feature['geometry'], 'coordinates': [item[-1] for item in items]}
            feature['__display'] = {'kind': kind, 'poi_category': style['category'],
                                    'priority': style['priority'], 'name': style['name']}
            yield feature
        yield from road_features(session, body, windows, mpp, mask, explicit_only=True)
        for row in candidates(session, body.asset_id, body.version, windows, properties=True, endpoints=True):
            if row.geometry_type in ('Point', 'MultiPoint'):
                continue
            if classify({'type': row.geometry_type}, json.loads(row.properties)) != 'road':
                yield feature_for(load_display(session,row.id),row.weight)
    display = mixed_features()
    features,vertex_count,byte_count = [],0,128
    for feature in display:
        if feature is None:
            truncated = True
            continue
        geometry = feature['geometry']
        if not geometry:
            continue
        properties = feature['properties']
        if building_layer and not extruded_building(geometry['type'], properties):
            height = model_building_height(geometry['type'], properties)
            if height is not None:
                feature['properties'] = {**properties, 'map_extrude_height_m': height}
        if (feature.get('__display', {}).get('kind') not in ('road', 'poi', 'point')
                and not extruded_building(geometry['type'], feature['properties'])):
            clipped = shape(geometry).intersection(mask).simplify(tolerance,preserve_topology=True)
            if clipped.is_empty:
                continue
            geometry = mapping(clipped)
        if len(features) >= MAX_FEATURES:
            truncated = True
            break
        feature = {**feature,'geometry':geometry}
        size = len(json.dumps(feature,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8'))+1
        amount = vertices(geometry)
        if vertex_count+amount > MAX_VERTICES or byte_count+size > MAX_BYTES:
            truncated = True
            continue
        features.append(feature)
        vertex_count += amount
        byte_count += size
    return {'type':'FeatureCollection','features':features,'truncated':truncated,
            'buildings_only': buildings_only and has_candidates}


def road_source_ids(session, body):
    if body.object_ids:
        return set(body.object_ids)
    from app.models.render import RenderJob
    from app.services.rendering import RENDER_DIR
    job = session.get(RenderJob, body.render_key)
    if not job or job.asset_id != body.asset_id or job.version != body.version or job.status != 'succeeded':
        raise ApiProblem(422, 'VALIDATION_ERROR', '显示道路组不属于当前图层资产版本')
    try:
        with (RENDER_DIR / job.key / 'road_sources.jsonl').open(encoding='utf8') as source:
            for line in source:
                group = json.loads(line)
                if group['group_id'] == body.display_group_id:
                    identities = set(group['source_object_ids'])
                    if identities:
                        return identities
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ApiProblem(409, 'RENDER_UNAVAILABLE', '显示道路来源映射不可用') from error
    raise ApiProblem(422, 'VALIDATION_ERROR', '显示道路组不存在')


def road_pick(body: RoadPickInput, session: Session):
    validate_reference(session,body)
    identities = sorted(road_source_ids(session, body))
    projection = Transformer.from_crs('EPSG:4326',CRS.from_proj4(f'+proj=aeqd +lat_0={body.latitude} +lon_0={body.longitude} +datum=WGS84'),always_xy=True)
    origin = Point(0,0)
    nearest, nearest_key = None, None
    # Groups can exceed the legacy 2,000-ID request bound; keep geometry reads bounded.
    for offset in range(0, len(identities), 256):
        batch = identities[offset:offset + 256]
        rows = session.scalars(select(SpatialObject).where(SpatialObject.id.in_(batch),
            SpatialObject.asset_id==body.asset_id,SpatialObject.asset_version==body.version)).all()
        if len(rows) != len(batch) or any(not row.geometry or row.geometry['type'] not in ('LineString','MultiLineString') for row in rows):
            raise ApiProblem(422,'VALIDATION_ERROR','来源路段不属于当前图层资产版本')
        for row in rows:
            key = (transform(shape(row.geometry),projection.transform,interleaved=False).distance(origin),row.id)
            if nearest_key is None or key < nearest_key:
                nearest, nearest_key = row, key
    from app.services.object_queries import _output
    return _output(nearest,{},preferred_layer=body.layer_id)


def nearby_windows(longitude, latitude, radius):
    # A conservative angular cap; ellipsoidal meridional radius is >= 6,335 km.
    angle = radius / 6_335_000
    delta_lat = math.degrees(angle)
    south, north = max(-90, latitude - delta_lat), min(90, latitude + delta_lat)
    if south == -90 or north == 90:
        return [(-180, south, 180, north)]
    delta_lon = math.degrees(math.asin(min(1, math.sin(angle) / math.cos(math.radians(latitude)))))
    west, east = longitude - delta_lon, longitude + delta_lon
    if west < -180:
        return [(west + 360, south, 180, north), (-180, south, east, north)]
    if east > 180:
        return [(west, south, 180, north), (-180, south, east - 360, north)]
    return [(west, south, east, north)]


def nearby(body: NearbyInput, session: Session):
    if not body.display_kinds:
        return {'items': [], 'unavailable_layers': []}
    windows = nearby_windows(body.longitude, body.latitude, body.radius_m)
    ranked, unavailable, seen = [], [], set()
    for reference in body.layers:
        key = (reference.layer_id, reference.asset_id, reference.version)
        if key in seen:
            continue
        seen.add(key)
        try:
            category = validate_reference(session, reference)
        except ApiProblem as error:
            if error.code in ('OBJECT_INDEX_UNAVAILABLE', 'ASSET_UNAVAILABLE'):
                unavailable.append(reference.layer_id)
                continue
            raise
        for row in candidates(session, reference.asset_id, reference.version, windows, properties=True, endpoints=True):
            props = json.loads(row.properties)
            if row.geometry_type not in ('Point', 'MultiPoint') or classify({'type': row.geometry_type}, props) not in body.display_kinds:
                continue
            point = load_display(session, row.id).geometry
            positions = [point['coordinates']] if point['type'] == 'Point' else point['coordinates']
            distance = min(GEOD.inv(body.longitude, body.latitude, *position[:2])[2] for position in positions)
            # The object is represented once even for a multi-point place.
            if distance <= body.radius_m:
                ranked.append((distance, row.id, reference.layer_id))
                ranked.sort()
                del ranked[body.limit:]
    records = lightweight(session, [identity for _, identity, _ in ranked])
    return {'items': [{**light_output(records[identity], layer_id), 'distance_m': distance}
                      for distance, identity, layer_id in ranked], 'unavailable_layers': unavailable}


def detail(identity: str, session: Session):
    record = lightweight(session, [identity]).get(identity)
    if record is None:
        raise ApiProblem(404, 'OBJECT_NOT_FOUND', '对象不存在')
    _available(session, session.get(Asset, record['asset_id']), record['asset_version'])
    record['display_kind'] = session.scalar(select(SpatialObject.display_kind).where(SpatialObject.id == identity))
    return light_output(record)
