from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.routers.dependencies import SessionDep
from app.services import management_tree

router = APIRouter(prefix='/api/management', tags=['management'])


class SelectionRule(BaseModel):
    node: str = Field(max_length=4000)
    selected: bool


class TreeSelection(BaseModel):
    kind: Literal['layers', 'assets']
    rules: list[SelectionRule] = Field(max_length=1000)
    query: dict[str, str] = Field(default_factory=dict)
    action: str = ''
    preview_token: str = ''
    nodes: list[str] = Field(default_factory=list)


@router.get('/tree')
def tree(session: SessionDep, kind: Literal['layers', 'assets'], parent: str | None = None,
         q: str = '', type: str | None = None, status: str | None = None, source_kind: str | None = None, source: str | None = None, task_id: str | None = None,
         sort: str | None = None, from_time: str | None = Query(None, alias='from'),
         to_time: str | None = Query(None, alias='to'), page: int = Query(1, ge=1),
         page_size: int = Query(20, ge=1, le=100)):
    filters = {key: value for key, value in dict(q=q, type=type, status=status, source_kind=source_kind, source=source, task_id=task_id,
        sort=sort, **{'from': from_time, 'to': to_time}).items() if value}
    return management_tree.children(session, kind, parent, filters, page, page_size)


@router.post('/selection-preview')
def preview(body: TreeSelection, session: SessionDep):
    result = management_tree.selection_preview(session, body)
    return {key: value for key, value in result.items() if key != 'ids'}


@router.post('/selection')
def apply(body: TreeSelection, session: SessionDep):
    return management_tree.apply_selection(session, body)
