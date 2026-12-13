"""Display heights stored with the building model's GeoJSON output."""

from sqlalchemy import and_

from app.models import Layer

BUILDING_LAYER_CATEGORY = '建筑轮廓与高度'
MODEL_SOURCE_SUFFIX = ' · RS3DAda'


def is_building_layer(layer):
    return layer.type == 'geojson' and layer.category == BUILDING_LAYER_CATEGORY and layer.source.endswith(MODEL_SOURCE_SUFFIX)


def building_layer_filter():
    return and_(Layer.type == 'geojson', Layer.category == BUILDING_LAYER_CATEGORY, Layer.source.endswith(MODEL_SOURCE_SUFFIX))


def model_building_height(geometry_type, properties):
    if geometry_type in ('Polygon', 'MultiPolygon'):
        value = properties.get('model_height_estimate_m')
        if type(value) in (int, float) and 0 < value <= 1000:
            return value
    return None
