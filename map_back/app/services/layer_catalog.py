from time import perf_counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.assets import check_published_entries, local_parts, lock_catalog, published_files
from app.services.building_height import BUILDING_LAYER_CATEGORY, is_building_layer
from app.services.builtin_assets import BUILTIN_LAYERS, CAMPUS_KEYS, RETIRED_LAYER_IDS, builtin_asset_id, ensure_builtin_assets
from app.errors import ApiProblem, logger
from app.models import Asset, AssetVersion, BuiltinLayerState, Layer, ThematicGroup
from app.schemas.layers import LayerCatalogStateInput
from app.services.object_index import index_asset, object_counts
from app.schemas.layers import Campus

BASEMAP = {"id": "basemap", "name": "底图", "type": "basemap", "category": "底图", "unit": None,
           "color": "#c9dbe8", "orderable": False, "map_attached": True}


DEFAULTS = [BASEMAP, *(spec for spec in BUILTIN_LAYERS if spec["id"] not in RETIRED_LAYER_IDS)]


GROUPS = {"底图", "建筑", "道路", "POI", "水体", "专题", "仿真结果"}


def initialize_catalog(session: Session):
    from app.services.tiles_calibration import recover_tiles_publications

    started = perf_counter()
    lock_catalog(session)
    recover_tiles_publications(session)
    ensure_catalog(session)
    logger.info("startup stage=catalog_bootstrap duration_ms=%.2f", (perf_counter() - started) * 1000)
    started = perf_counter()
    check_published_entries(session)
    session.commit()
    logger.info("startup stage=asset_entry_check duration_ms=%.2f", (perf_counter() - started) * 1000)


def layer_orderable(session: Session, layer: Layer):
    if layer.type != "geojson" or not layer.asset_id:
        return False
    asset = session.get(Asset, layer.asset_id)
    if asset is None or asset.source_kind == "external" or asset.status != "active":
        return False
    try:
        from app.services.rendering import expired_source
        if expired_source(session, asset.id, layer.asset_version):
            from app.services.geojson_snapshot import iter_members
            data = (value for key, value in iter_members(session, asset.id, layer.asset_version) if key is None)
        else:
            root, files, entry = published_files(asset)
            parts = local_parts(layer.url)
            entry = parts[1] if parts else entry
            if entry not in {item["path"] for item in files}:
                return False
            from app.services.geojson_stream import features
            data = features(root / entry)
        def has_z(coordinates):
            if not isinstance(coordinates, list):
                return False
            if coordinates and isinstance(coordinates[0], (int, float)):
                return len(coordinates) > 2
            return any(has_z(child) for child in coordinates)

        for feature in data:
            geometry = feature.get("geometry") or {}
            if has_z(geometry.get("coordinates")) or geometry.get("type") == "GeometryCollection":
                return False
            if geometry.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            height = (feature.get("properties") or {}).get("map_extrude_height_m")
            if isinstance(height, (int, float)) and not isinstance(height, bool) and 0 < height <= 1000:
                return False
        return True
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def ensure_catalog(session: Session):
    if any(session.get(Asset, builtin_asset_id(campus, spec["id"])) is None
           for campus in CAMPUS_KEYS for spec in BUILTIN_LAYERS):
        ensure_builtin_assets(session)
        for campus in CAMPUS_KEYS:
            for spec in BUILTIN_LAYERS:
                index_asset(session, session.get(Asset, builtin_asset_id(campus, spec["id"])))
    for index, spec in enumerate(DEFAULTS):
        if session.get(BuiltinLayerState, spec["id"]) is None:
            session.add(BuiltinLayerState(id=spec["id"], map_attached=spec["map_attached"],
                                         map_visible=True, map_opacity=1, map_order=index))
    session.flush()


def catalog_rows(session: Session, campus: Campus):
    from app.services.timeseries import catalog_timeseries

    result = []
    counts = object_counts(session)
    for spec in DEFAULTS:
        state = session.get(BuiltinLayerState, spec["id"])
        asset = session.get(Asset, builtin_asset_id(campus, spec["id"])) if spec["id"] != "basemap" else None
        result.append({"id": spec["id"], "name": spec["name"], "category": spec["category"], "type": spec["type"],
                       "asset": {"asset_id": asset.id, "version": asset.current_version} if asset else None,
                       "url": asset.entry_url if asset else None, "builtin": True, "campus": campus,
                       "static": True, "orderable": spec["orderable"], "object_count": counts.get((asset.id, asset.current_version)) if asset else 0, "unit": spec["unit"],
                       "legend": [{"label": spec["name"], "color": spec["color"]}], "source": asset.source if asset else "底图服务",
                       "map_attached": state.map_attached, "map_visible": state.map_visible,
                       "map_opacity": state.map_opacity, "road_max_level": state.road_max_level, "order": state.map_order,
                       **(state.tiles_placements or {}).get(campus, {})})
    from app.services.assets import can_calibrate

    from app.models import BuildingTask
    building_tasks = {task.asset_id: task for task in session.scalars(
        select(BuildingTask).where(BuildingTask.asset_id.is_not(None)))}
    for layer in session.scalars(select(Layer)):
        building = is_building_layer(layer)
        task = building_tasks.get(layer.asset_id) if building else None
        model = (session.get(AssetVersion, (layer.asset_id, layer.asset_version))
                 if layer.type == "3dtiles" and layer.asset_id and layer.asset_version else None)
        result.append({"id": layer.id, "name": layer.name, "building_display": layer.building_display,
                       "origin": 'simulation' if layer.group_id or building else 'ordinary',
                       "task_id": session.get(ThematicGroup, layer.group_id).task_id if layer.group_id else task.id if task else None,
                       "task_name": task.name if task else None,
                       "category": BUILDING_LAYER_CATEGORY if building else layer.category,
                       "group_id": layer.group_id, "class_id": layer.class_id,
                       "group_name": session.get(ThematicGroup, layer.group_id).name if layer.group_id else None,
                       "type": layer.type, "asset": {"asset_id": layer.asset_id, "version": layer.asset_version} if layer.asset_id else None,
                       "url": layer.url, "builtin": False, "campus": None, "source": layer.source,
                       "static": True, "orderable": layer.orderable, "object_count": counts.get((layer.asset_id, layer.asset_version)), "unit": None, "legend": [],
                       "map_attached": layer.map_attached, "map_visible": layer.map_visible,
                       "map_opacity": layer.map_opacity, "road_max_level": layer.road_max_level, "order": layer.map_order,
                       "tiles_height_offset_m": layer.tiles_height_offset_m, "tiles_ground_anchor": layer.tiles_ground_anchor,
                       "tiles_align_to_terrain": layer.tiles_align_to_terrain,
                       "tiles_calibrated": bool(model and model.tiles_calibrated),
                       "tiles_revision": model.revision if model else 0,
                       "tiles_terrain_anchor": model.tiles_terrain_anchor if model else None,
                       "tiles_calibration_allowed": can_calibrate(session.get(Asset, layer.asset_id))
                       if layer.type == "3dtiles" and layer.asset_id else False})
    from app.services.rendering import describe

    temporal = catalog_timeseries(session)
    for row in result:
        if row.get('class_id'):
            from app.services.oem.assets import CLASSES
            item = CLASSES[row['class_id'] - 1]
            row['legend'] = [{'label': item['name'], 'color': item['color'], 'value': item['id']}]
        if row["asset"]:
            from app.services.object_index import ensure_display_summary
            row["display_summary"] = ensure_display_summary(session, row["asset"]["asset_id"], row["asset"]["version"])
            row.update(temporal.get((row["asset"]["asset_id"], row["asset"]["version"]), {}))
            row["render"] = describe(session, row["asset"]["asset_id"], row["asset"]["version"], row["category"]) if row["static"] else None
    return sorted(result, key=lambda row: (row["order"], row["id"]))


def list_catalog(session: Session, campus: Campus):
    ensure_catalog(session)
    rows = catalog_rows(session, campus)
    session.commit()
    return rows


def update_catalog_state(layer_id: str, body: LayerCatalogStateInput, session: Session, campus: Campus):
    lock_catalog(session)
    ensure_catalog(session)
    states = {state.id: state for state in session.scalars(select(BuiltinLayerState))}
    states.update({layer.id: layer for layer in session.scalars(select(Layer))})
    state = states.get(layer_id)
    if state is None:
        raise ApiProblem(404, "LAYER_NOT_FOUND", "图层不存在")
    rows = catalog_rows(session, campus)
    current = next((row for row in rows if row["id"] == layer_id), None)
    if current is None:
        raise ApiProblem(404, "LAYER_NOT_FOUND", "图层不存在")
    if "order" in body.model_fields_set:
        if not current["orderable"]:
            raise ApiProblem(422, "ORDER_UNSUPPORTED", "顺序调整适用于已核对的二维图层，三维对象按深度遮挡")
        if body.order >= len(rows):
            raise ApiProblem(422, "VALIDATION_ERROR", "顺序超出当前目录范围")
        rows.remove(current)
        rows.insert(body.order, current)
        for index, row in enumerate(rows):
            states[row["id"]].map_order = index
    changes = body.model_dump(exclude_unset=True, exclude={"order"})
    if current.get("tiles_calibrated"):
        from app.services.assets import TILES_HEIGHT_FIELDS
        changes = {key: value for key, value in changes.items() if key not in TILES_HEIGHT_FIELDS}
    if isinstance(state, BuiltinLayerState):
        placement = {key: changes.pop(key) for key in ("tiles_height_offset_m", "tiles_ground_anchor", "tiles_align_to_terrain") if key in changes}
        if placement:
            placements = state.tiles_placements or {}
            state.tiles_placements = {**placements, campus: {**placements.get(campus, {}), **placement}}
    for key, value in changes.items():
        setattr(state, key, value)
    session.commit()
    return next(row for row in catalog_rows(session, campus) if row["id"] == layer_id)
