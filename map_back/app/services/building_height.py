"""Display heights stored with the building model's GeoJSON output."""

from sqlalchemy import and_

from app.models import Asset, Layer

BUILDING_LAYER_CATEGORY = '建筑轮廓与高度估计'
BUILDING_LAYER_CATEGORIES = (BUILDING_LAYER_CATEGORY, '建筑轮廓与高度')
MODEL_SOURCE_SUFFIX = ' · RS3DAda'
BUILDING_ASSET_SOURCES = ('SAMPolyBuild WHU-Mix' + MODEL_SOURCE_SUFFIX,
                          'Pix2Poly WHU' + MODEL_SOURCE_SUFFIX, '已有轮廓' + MODEL_SOURCE_SUFFIX)


def is_building_layer(layer):
    return layer.type == 'geojson' and layer.category in BUILDING_LAYER_CATEGORIES and layer.source.endswith(MODEL_SOURCE_SUFFIX)


def building_layer_filter():
    return and_(Layer.type == 'geojson', Layer.category.in_(BUILDING_LAYER_CATEGORIES), Layer.source.endswith(MODEL_SOURCE_SUFFIX))


def is_building_asset(asset):
    return asset.type == 'geojson' and asset.source_kind == 'upload' and asset.source in BUILDING_ASSET_SOURCES


def building_asset_filter():
    return and_(Asset.type == 'geojson', Asset.source_kind == 'upload', Asset.source.in_(BUILDING_ASSET_SOURCES))


def model_building_height(geometry_type, properties):
    if geometry_type in ('Polygon', 'MultiPolygon'):
        value = properties.get('model_height_estimate_m')
        if type(value) in (int, float) and 0 < value <= 1000:
            return value
    return None
