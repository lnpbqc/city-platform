"""Independent asset/layer trees and server-side scoped selection."""
import base64
import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import func, or_, select

from app.cruds.transactions import reserve_writer
from app.errors import ApiProblem
from app.models import Asset, BuildingTask, Layer, OemBatch, OemTask, ThematicGroup
from app.services.assets import asset_record, delete_asset, references
from app.services.building_height import BUILDING_LAYER_CATEGORY, building_asset_filter, building_layer_filter, is_building_asset
from app.services.builtin_assets import RETIRED_ASSET_IDS

ROLES = {'original': '原始上传文件', 'input': '配准影像', 'result': '分类栅格', 'classification': '分类 GeoJSON'}
TYPES = {'geojson': 'GeoJSON', '3dtiles': '3D Tiles', 'raster': '影像与栅格', 'unknown': '其他资产', 'network': '网络数据'}
SCOPE_KEYS = {'origin', 'topic', 'task_id', 'role', 'asset_type', 'category', 'id'}


def node_id(scope):
    return base64.urlsafe_b64encode(json.dumps(scope, sort_keys=True).encode()).decode().rstrip('=')


def scope_for(identity):
    if not identity:
        return {}
    try:
        scope = json.loads(base64.urlsafe_b64decode(identity + '=' * (-len(identity) % 4)))
        if not isinstance(scope, dict) or not set(scope).issubset(SCOPE_KEYS) or any(not isinstance(v, str) for v in scope.values()):
            raise ValueError()
        if scope.get('origin') not in (None, 'ordinary', 'simulation'):
            raise ValueError()
        return scope
    except (ValueError, TypeError):
        raise ApiProblem(422, 'TREE_NODE_INVALID', '管理树节点无效，请刷新列表') from None


def query_for(kind, scope, filters):
    if kind == 'layers':
        model = Layer
        statement = (select(Layer).outerjoin(ThematicGroup, Layer.group_id == ThematicGroup.id)
                     .outerjoin(Asset, Layer.asset_id == Asset.id).outerjoin(BuildingTask, Layer.asset_id == BuildingTask.asset_id))
        oem = Layer.group_id.is_not(None)
        buildings = building_layer_filter()
        origin = or_(oem, buildings)
        if scope.get('topic') == 'oem':
            statement = statement.where(oem)
        elif scope.get('topic') == 'buildings':
            statement = statement.where(buildings)
        task = func.coalesce(ThematicGroup.task_id, BuildingTask.id)
        search = (Layer.name, Layer.category, ThematicGroup.name, BuildingTask.name)
        if filters.get('source') == 'local':
            statement = statement.where(Layer.asset_id.is_not(None), Asset.source_kind != 'external')
        elif filters.get('source') == 'external':
            statement = statement.where(or_(Layer.asset_id.is_(None), Asset.source_kind == 'external'))
    else:
        model = Asset
        statement = select(Asset).outerjoin(BuildingTask, Asset.id == BuildingTask.asset_id).where(Asset.id.not_in(RETIRED_ASSET_IDS))
        oem = Asset.origin == 'simulation'
        buildings = building_asset_filter()
        origin = or_(oem, buildings)
        if scope.get('topic') == 'oem':
            statement = statement.where(oem, ~buildings)
        elif scope.get('topic') == 'buildings':
            statement = statement.where(buildings)
        task = func.coalesce(Asset.oem_task_id, BuildingTask.id)
        search = (Asset.name, Asset.original_name, Asset.id, Asset.oem_task_name, BuildingTask.name)
        if scope.get('role'):
            statement = statement.where(Asset.oem_role == scope['role'])
        if filters.get('status'):
            statement = statement.where(Asset.status == ('active' if filters['status'] == 'ready' else filters['status']))
        if filters.get('source_kind'):
            statement = statement.where(Asset.source_kind == filters['source_kind'])
        created = func.coalesce(Asset.uploaded_at, Asset.discovered_at)
        times = {}
        for key, comparison in (('from', created.__ge__), ('to', created.__le__)):
            if filters.get(key):
                try:
                    value = datetime.fromisoformat(filters[key].replace('Z', '+00:00'))
                    if value.utcoffset() is None:
                        raise ValueError('时间必须带时区')
                    value = value.astimezone(timezone.utc).replace(tzinfo=None)
                except (ValueError, OverflowError) as error:
                    raise ApiProblem(422, 'VALIDATION_ERROR', '日期必须为带时区的有效时间') from error
                times[key] = value
                statement = statement.where(comparison(value))
        if 'from' in times and 'to' in times and times['from'] > times['to']:
            raise ApiProblem(422, 'VALIDATION_ERROR', 'from 不能晚于 to')
    if scope.get('origin'):
        statement = statement.where(origin if scope['origin'] == 'simulation' else ~origin)
    if scope.get('task_id') == 'unassigned' and scope.get('topic') == 'buildings':
        statement = statement.where(BuildingTask.id.is_(None))
    elif scope.get('task_id'):
        statement = statement.where(task == scope['task_id'])
    if filters.get('task_id'):
        statement = statement.where(task == filters['task_id'])
    if scope.get('category') and kind == 'layers':
        statement = statement.where(Layer.category == scope['category'])
    if scope.get('id'):
        statement = statement.where(model.id == scope['id'])
    kind_filter = scope.get('asset_type') or filters.get('type')
    if kind_filter and kind_filter != 'all':
        statement = statement.where(model.type == kind_filter)
    if filters.get('q', '').strip():
        statement = statement.where(or_(*(column.icontains(filters['q'].strip(), autoescape=True) for column in search)))
    return statement


def size(session, statement):
    return session.scalar(select(func.count()).select_from(statement.subquery()))


def children(session, kind, parent, filters, page, page_size):
    scope = scope_for(parent)
    statement = query_for(kind, scope, filters)
    folders = []
    if not scope:
        folders = [('普通图层' if kind == 'layers' else '普通资产', {'origin': 'ordinary'}), ('仿真推演', {'origin': 'simulation'})]
    elif scope.get('origin') == 'simulation' and 'topic' not in scope:
        folders = [('遥感解译', {**scope, 'topic': 'oem'}), (BUILDING_LAYER_CATEGORY, {**scope, 'topic': 'buildings'})]
    elif scope.get('origin') == 'simulation' and scope.get('topic') == 'oem' and 'task_id' not in scope:
        if kind == 'layers':
            for identity, name in session.execute(statement.with_only_columns(ThematicGroup.task_id, ThematicGroup.name).distinct()):
                folders.append((name, {**scope, 'task_id': identity}))
        else:
            for identity, name in session.execute(statement.with_only_columns(Asset.oem_task_id, Asset.oem_task_name).distinct()):
                title = name or '未命名任务'
                if session.get(OemTask, identity) is None:
                    title += ' · 历史保留资产'
                folders.append((title, {**scope, 'task_id': identity}))
    elif scope.get('topic') == 'buildings' and 'task_id' not in scope:
        folders = [(name, {**scope, 'task_id': identity}) for identity, name in session.execute(
            statement.with_only_columns(BuildingTask.id, BuildingTask.name).where(BuildingTask.id.is_not(None)).distinct())]
        if folders and size(session, statement.where(BuildingTask.id.is_(None))):
            folders.append(('历史未归档', {**scope, 'task_id': 'unassigned'}))
    elif scope.get('origin') == 'ordinary' and kind == 'layers' and 'category' not in scope:
        folders = [(category, {**scope, 'category': category}) for category in session.scalars(statement.with_only_columns(Layer.category).distinct())]
    elif scope.get('origin') == 'ordinary' and kind == 'assets' and 'asset_type' not in scope:
        folders = [(TYPES.get(value, value), {**scope, 'asset_type': value}) for value in session.scalars(statement.with_only_columns(Asset.type).distinct())]
    elif scope.get('topic') == 'oem' and kind == 'assets' and 'role' not in scope:
        folders = [(ROLES.get(role, role or '其他资产'), {**scope, 'role': role}) for role in session.scalars(statement.with_only_columns(Asset.oem_role).distinct()) if role]
    if folders or not scope or (scope.get('origin') == 'simulation' and scope.get('topic') != 'buildings' and 'task_id' not in scope):
        nodes = []
        for name, child_scope in sorted(folders, key=lambda item: item[0]):
            count = size(session, query_for(kind, child_scope, filters))
            if count or not scope:
                nodes.append({'id': node_id(child_scope), 'name': name, 'node_type': 'folder', 'count': count, 'scope': child_scope,
                    'historical': (child_scope.get('task_id') == 'unassigned' if child_scope.get('topic') == 'buildings'
                                   else bool(child_scope.get('task_id') and session.get(OemTask, child_scope['task_id']) is None))})
        return {'items': nodes, 'total': len(nodes), 'page': 1, 'page_size': page_size}
    model = Layer if kind == 'layers' else Asset
    ordering = [Layer.class_id, Layer.created_at, Layer.id] if kind == 'layers' else [Asset.discovered_at.desc(), Asset.id]
    if kind == 'assets' and filters.get('sort') in ('byte_size', '-byte_size'):
        ordering = [Asset.byte_size.desc() if filters['sort'].startswith('-') else Asset.byte_size, Asset.id]
    total = size(session, statement)
    records = session.scalars(statement.order_by(*ordering).offset((page-1)*page_size).limit(page_size))
    nodes = []
    for record in records:
        child_scope = {**scope, 'id': record.id}
        data = asset_record(session, record, inspect_files=False) if kind == 'assets' else {
            'id': record.id, 'name': record.name, 'category': record.category, 'group_id': record.group_id,
            'class_id': record.class_id, 'type': record.type, 'map_attached': record.map_attached,
            'map_visible': record.map_visible, 'map_opacity': record.map_opacity, 'asset_id': record.asset_id,
            'asset_version': record.asset_version}
        historical = kind == 'assets' and bool(record.oem_task_id and session.get(OemTask, record.oem_task_id) is None)
        if kind == 'assets' and record.oem_batch_id:
            batch = session.get(OemBatch, record.oem_batch_id)
            historical = historical or batch is None or batch.deleted_at is not None
        if kind == 'assets' and record.oem_result_id:
            from app.models import OemResult
            result = session.get(OemResult, record.oem_result_id)
            historical = historical or result is None or result.deleted_at is not None
        nodes.append({'id': node_id(child_scope), 'name': record.name or record.original_name or record.id,
            'node_type': 'layer' if kind == 'layers' else 'asset', 'count': 1, 'scope': child_scope,
            'record_id': record.id, 'record': data, 'historical': historical})
    return {'items': nodes, 'total': total, 'page': page, 'page_size': page_size}


def selected_ids(session, body):
    kind = body.kind
    model = Layer if kind == 'layers' else Asset
    selected = set()
    for rule in body.rules:
        scope = scope_for(rule.node)
        matches = set(session.scalars(query_for(kind, scope, body.query).with_only_columns(model.id)))
        selected = selected | matches if rule.selected else selected - matches
    return selected


def selection_preview(session, body):
    identities = selected_ids(session, body)
    model = Layer if body.kind == 'layers' else Asset
    records = [session.get(model, identity) for identity in sorted(identities)]
    blocked = []
    task_ids = set()
    for record in records:
        if body.kind == 'assets':
            links = references(session, record.id)
            if links or record.protected:
                blocked.append({'id': record.id, 'node': node_id({'id': record.id}), 'name': record.name, 'references': links, 'protected': record.protected})
            if record.oem_task_id and session.get(OemTask, record.oem_task_id):
                task_ids.add(record.oem_task_id)
        elif record.group_id:
            task_ids.add(session.get(ThematicGroup, record.group_id).task_id)
    ordinary_count = (sum(not row.group_id for row in records) if body.kind == 'layers'
                      else sum(row.origin != 'simulation' and not is_building_asset(row) for row in records))
    if body.kind == 'layers':
        task_ids = {identity for identity in task_ids if set(session.scalars(select(Layer.id)
            .join(ThematicGroup, Layer.group_id == ThematicGroup.id).where(ThematicGroup.task_id == identity))) <= identities}
    result = {'count': len(identities), 'ids': sorted(identities), 'task_ids': sorted(task_ids), 'ordinary_count': ordinary_count, 'blocked': blocked}
    result['preview_token'] = hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    result['node_counts'] = {node: len(identities & set(session.scalars(query_for(body.kind, scope_for(node), body.query)
        .with_only_columns(model.id)))) for node in body.nodes}
    return result


def apply_selection(session, body):
    reserve_writer(session)
    preview = selection_preview(session, body)
    if body.preview_token != preview['preview_token']:
        raise ApiProblem(409, 'TREE_SELECTION_CHANGED', '选择范围或引用已变化，请重新确认')
    identities = preview['ids']
    if body.kind == 'layers' and body.action in ('attach', 'detach', 'show', 'hide'):
        for identity in identities:
            layer = session.get(Layer, identity)
            if body.action in ('attach', 'detach'):
                layer.map_attached = body.action == 'attach'
            else:
                layer.map_visible = body.action == 'show'
        session.commit()
        return {'count': len(identities)}
    if body.kind == 'assets' and body.action == 'delete':
        if preview['blocked']:
            raise ApiProblem(409, 'ASSETS_REFERENCED', '选中资产仍有引用或受保护，请先调整选择', {'blocked': preview['blocked']})
        session.commit()
        completed, failures = [], []
        for identity in identities:
            try:
                delete_asset(session, identity)
                completed.append(identity)
            except Exception:
                session.rollback()
                failures.append(identity)
        return {'count': len(completed), 'deleted': completed, 'failed': failures}
    raise ApiProblem(422, 'TREE_ACTION_INVALID', '此树不支持所选操作')
