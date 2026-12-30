from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Bookmark
from app.schemas.bookmarks import BookmarkInput, BookmarkRename

def create_bookmark(body: BookmarkInput, session: Session):
    bookmark = Bookmark(id=str(uuid4()), **body.model_dump(mode="json", exclude={"state"}))
    session.add(bookmark)
    session.commit()
    session.refresh(bookmark)
    return bookmark


def rename_bookmark(bookmark_id: str, body: BookmarkRename, session: Session):
    bookmark = session.get(Bookmark, bookmark_id)
    if bookmark is None:
        raise HTTPException(404, "位置收藏不存在")
    bookmark.name = body.name
    session.commit()
    session.refresh(bookmark)
    return bookmark


def delete_bookmark(bookmark_id: str, session: Session):
    bookmark = session.get(Bookmark, bookmark_id)
    if bookmark is None:
        raise HTTPException(404, "位置收藏不存在")
    session.delete(bookmark)
    session.commit()
