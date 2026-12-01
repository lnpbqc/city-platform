"""Content-based display rules shared by indexing, viewport queries and tiling."""
import math

from app.services.poi_style import poi_name, poi_style
from app.services.road_style import RANK

KINDS = ('poi', 'road', 'point', 'geometry', 'empty')
DISPLAY_RULE_VERSION = 2
POI_KEYS = ('amenity', 'shop', 'tourism', 'railway', 'aeroway', 'leisure', 'historic')
POINT_HIGHWAYS = {'bus_stop', 'platform', 'elevator', 'rest_area', 'services'}


def normalize_geometry(geometry):
    """Remove empty members without changing valid coordinates or member order."""
    if geometry is None:
        return None, 0
    if not isinstance(geometry, dict):
        raise ValueError('Feature几何必须是对象或null')
    kind, coords = geometry.get('type'), geometry.get('coordinates')
    if 'crs' in geometry:
        raise ValueError('几何须使用 WGS84 经纬度，不接受旧式 crs 声明')
    if kind not in ('Point', 'MultiPoint', 'LineString', 'MultiLineString', 'Polygon', 'MultiPolygon', 'GeometryCollection'):
        raise ValueError('不支持的几何类型')
    if kind == 'GeometryCollection':
        return geometry, 0
    if not isinstance(coords, list):
        return geometry, 0
    if not coords:
        return None, 1
    removed = 0
    if kind in ('MultiPoint', 'MultiLineString', 'MultiPolygon'):
        child_kind = {'MultiPoint': 'Point', 'MultiLineString': 'LineString', 'MultiPolygon': 'Polygon'}[kind]
        cleaned = []
        for child in coords:
            part, count = normalize_geometry({'type': child_kind, 'coordinates': child})
            removed += count
            if part is not None:
                cleaned.append(part['coordinates'])
        return ({**geometry, 'coordinates': cleaned} if cleaned else None), removed
    if kind == 'Polygon':
        if not coords[0] and any(coords[1:]):
            raise ValueError('多边形外环不能为空')
        cleaned = [ring for ring in coords if ring != []]
        removed = len(coords) - len(cleaned)
        return ({**geometry, 'coordinates': cleaned} if cleaned else None), removed
    return geometry, removed


def classify(geometry, properties):
    kind = (geometry or {}).get('type')
    if not geometry:
        return 'empty'
    if kind in ('Point', 'MultiPoint'):
        semantic = any(isinstance(properties.get(key), str) and properties[key].strip() for key in POI_KEYS)
        named_category = any(properties.get(key) for key in ('category', '类别', '類別', 'fclass')) and poi_style(properties, 0)['category'] != '其他'
        highway = properties.get('highway')
        place = semantic or named_category or (isinstance(highway, str) and highway in POINT_HIGHWAYS) or properties.get('object_type') == 'poi'
        return 'poi' if place and poi_name(properties) else 'point'
    if kind in ('LineString', 'MultiLineString'):
        road = str(properties.get('highway') or properties.get('fclass') or '').lower() in RANK
        return 'road' if road or properties.get('object_type') == 'road' else 'geometry'
    return 'geometry'


def point_weight(properties):
    for key in ('importance', 'weight', 'priority'):
        value = properties.get(key)
        try:
            if not isinstance(value, bool) and value is not None and math.isfinite(float(value)):
                return float(value)
        except (ValueError, TypeError, OverflowError):
            pass
    return 0


def point_style(properties, kind, mpp):
    if kind == 'poi':
        tags = properties
        highway = properties.get('highway')
        if isinstance(highway, str) and highway in POINT_HIGHWAYS and not any(properties.get(key) for key in POI_KEYS):
            tags = {**properties, 'category': '交通'}
        return poi_style(tags, mpp)
    return {'eligible': True, 'priority': 0, 'name': '', 'category': '其他'}


def point_cell(lon, lat, mpp):
    """Stable 32px Web Mercator cells, wrapped at the date line."""
    latitude = max(-85.05112878, min(85.05112878, lat))
    size = 32 * max(mpp, 1e-6)
    world = 2 * math.pi * 6378137
    x = ((lon + 180) % 360) / 360 * world
    y = (1 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2 * world
    # Convert ground resolution to Mercator resolution at the point latitude.
    size /= max(.01, math.cos(math.radians(latitude)))
    return math.floor(x / size), math.floor(y / size)
