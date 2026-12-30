"""Thông báo trong ứng dụng (NT-6, phần xem và đánh dấu đã đọc).

Một thông báo là một dòng `notification`, không gắn sẵn với người nhận: tài khoản nào có quyền
ứng với loại thông báo (bảng AUDIENCE dưới đây) thì thấy nó, và việc "đã đọc" của từng tài khoản
nằm ở `notification_read`. Nhờ vậy lúc sinh thông báo không phải biết ai đang có quyền gì, và đổi
vai trò của một tài khoản có hiệu lực ngay với cả thông báo cũ.

Không hàm nào ở đây tự commit. `add` được gọi ngay trong transaction của một báo cáo agent hoặc
một kết quả quét, nên nó chỉ `db.add` (không truy vấn, không flush) và tự cắt câu cho vừa cột:
một thông báo không bao giờ được làm hỏng báo cáo sinh ra nó.
"""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    NOTIFY_BANNED_FOUND, NOTIFY_BANNED_MARKED, Asset, Notification, NotificationAsset, NotificationRead, User,
)
from ..permissions import SOFTWARE_POLICY_MANAGE, has_permission

MESSAGE_MAX = 500  # notification.message

# Loại thông báo → quyền phải có để thấy nó. Loại không có ở đây thì không ai thấy.
AUDIENCE = {
    NOTIFY_BANNED_FOUND: SOFTWARE_POLICY_MANAGE,
    NOTIFY_BANNED_MARKED: SOFTWARE_POLICY_MANAGE,
}


def cut(text: str, limit: int = MESSAGE_MAX) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def add(db: Session, *, kind: str, message: str, at: datetime, asset: Asset | None = None) -> Notification:
    """Thêm một thông báo. `at` là giờ máy chủ (inventory.now()). Có `asset` thì thông báo nói
    về tài sản đó."""
    row = Notification(kind=kind, message=cut(message), created_at=at)
    if asset is not None:
        row.about_asset = NotificationAsset(asset_id=asset.id)
    db.add(row)
    return row


def kinds_for(user: User) -> list[str]:
    """Các loại thông báo tài khoản này được thấy, theo vai trò hiện tại của nó."""
    return [kind for kind, perm in AUDIENCE.items() if has_permission(user.role, perm)]


def _read_ids(user: User):
    return select(NotificationRead.notification_id).where(NotificationRead.user_id == user.id)


def unread_count(db: Session, user: User) -> int:
    kinds = kinds_for(user)
    if not kinds:
        return 0
    return db.scalar(select(func.count()).select_from(Notification)
                     .where(Notification.kind.in_(kinds), Notification.id.not_in(_read_ids(user)))) or 0


def page(db: Session, user: User, *, unread_only: bool, limit: int, offset: int) -> tuple[list[tuple[Notification, bool]], int]:
    """Một trang thông báo của tài khoản, mới nhất trước: [(thông báo, đã đọc chưa)], tổng số."""
    kinds = kinds_for(user)
    if not kinds:
        return [], 0
    where = [Notification.kind.in_(kinds)]
    if unread_only:
        where.append(Notification.id.not_in(_read_ids(user)))
    total = db.scalar(select(func.count()).select_from(Notification).where(*where)) or 0
    rows = db.scalars(select(Notification).where(*where)
                      .order_by(Notification.created_at.desc(), Notification.id.desc())
                      .limit(limit).offset(offset)).all()
    read = set(db.scalars(_read_ids(user).where(NotificationRead.notification_id.in_([r.id for r in rows])))) \
        if rows else set()
    return [(row, row.id in read) for row in rows], total


def visible(db: Session, user: User, notification_id: int) -> Notification | None:
    """Thông báo theo id nếu tài khoản được thấy nó; None nếu không có hoặc không được thấy."""
    row = db.get(Notification, notification_id)
    return row if row is not None and row.kind in kinds_for(user) else None


def mark_read(db: Session, user: User, ids: list[int], at: datetime) -> int:
    """Đánh dấu đã đọc các thông báo trong `ids` (đã lọc theo quyền) mà tài khoản chưa đọc."""
    if not ids:
        return 0
    done = set(db.scalars(_read_ids(user).where(NotificationRead.notification_id.in_(ids))))
    fresh = [i for i in ids if i not in done]
    db.add_all(NotificationRead(notification_id=i, user_id=user.id, read_at=at) for i in fresh)
    return len(fresh)


def unread_ids(db: Session, user: User) -> list[int]:
    kinds = kinds_for(user)
    if not kinds:
        return []
    return list(db.scalars(select(Notification.id)
                           .where(Notification.kind.in_(kinds), Notification.id.not_in(_read_ids(user)))))


def forget_user(db: Session, user_id: int) -> None:
    """Xóa dấu "đã đọc" của một tài khoản sắp bị xóa (notification_read.user_id là khóa ngoại)."""
    for row in db.scalars(select(NotificationRead).where(NotificationRead.user_id == user_id)):
        db.delete(row)
