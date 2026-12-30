"""API thông báo trong ứng dụng (NT-6): xem thông báo của mình, đánh dấu đã đọc.

Mọi tài khoản đã đăng nhập gọi được, nhưng mỗi tài khoản chỉ thấy các loại thông báo mà vai trò
hiện tại của nó được nhận (services/notifications.AUDIENCE); vai trò không nhận loại nào thì danh
sách rỗng. Thông báo của loại không được nhận trả 404, như thể nó không tồn tại.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import User
from ..permissions import VIEW_ALL, has_permission
from ..schemas import NotificationPage
from ..services import inventory, notifications
from ..services.auth import current_user

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("", response_model=NotificationPage)
def list_notifications(unread: bool = Query(False), limit: int = Query(20, ge=1, le=100),
                       offset: int = Query(0, ge=0), db: Session = Depends(get_db),
                       user: User = Depends(current_user)):
    """Thông báo của tài khoản đang đăng nhập, mới nhất trước. `unread=true` chỉ lấy thông báo
    chưa đọc; `unread` trong kết quả luôn là tổng số chưa đọc."""
    rows, total = notifications.page(db, user, unread_only=unread, limit=limit, offset=offset)
    sees_assets = has_permission(user.role, VIEW_ALL)
    items = []
    for row, read in rows:
        asset = row.about_asset.asset if row.about_asset is not None and sees_assets else None
        items.append({"id": row.id, "kind": row.kind, "message": row.message, "created_at": row.created_at,
                      "read": read,
                      "asset": {"id": asset.id, "asset_tag": asset.asset_tag, "name": asset.name} if asset else None})
    return {"items": items, "total": total, "unread": notifications.unread_count(db, user)}


def _commit_marks(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:  # cùng tài khoản đánh dấu từ hai tab: dấu đã có là đủ
        db.rollback()


@router.post("/read-all")
def read_all(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Đánh dấu đã đọc mọi thông báo chưa đọc của tài khoản."""
    marked = notifications.mark_read(db, user, notifications.unread_ids(db, user), inventory.now())
    _commit_marks(db)
    return {"marked": marked}


@router.post("/{notification_id}/read", status_code=204)
def read_one(notification_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if notifications.visible(db, user, notification_id) is None:
        raise HTTPException(404, "Không tìm thấy thông báo này.")
    notifications.mark_read(db, user, [notification_id], inventory.now())
    _commit_marks(db)
    return Response(status_code=204)
