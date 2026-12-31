"""Nhật ký kiểm toán (NT-5): ghi audit_log và audit_log_change.

Không hàm nào ở đây tự commit: người gọi ghi nhật ký trong cùng transaction với thay đổi, nên
không có thay đổi nào thiếu nhật ký và không có dòng nhật ký nào cho một thay đổi bị hủy.
Nhật ký chỉ có thêm, không có hàm sửa hay xóa.

Phần đọc cho các bảng nhật ký trên giao diện (read_page, object_names, row) dùng chung cho ba màn:
Thông tin xác thực, Agent, Mục tiêu và lịch quét. Đọc nhật ký không ghi dòng nào.
"""
from datetime import datetime

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AuditLog, AuditLogChange, User

# Tên trường dùng khi giá trị bí mật của một đối tượng bị đổi. Dòng này không bao giờ mang giá trị.
SECRET_FIELD = "secret"
NAME_FIELD = "name"
VALUE_MAX = 255  # độ dài cột old_value / new_value

# Một thay đổi: (tên trường, giá trị cũ, giá trị mới); None = trống
Change = tuple[str, object, object]


def _now() -> datetime:
    """Giờ của máy chủ, không kèm múi giờ và không có phần lẻ của giây: cùng kiểu với các cột
    thời điểm khác (xem inventory.now)."""
    return datetime.now().replace(microsecond=0)


def client_ip(request: Request) -> str | None:
    """Địa chỉ mà server thấy ở đầu kia của kết nối. Không đọc header X-Forwarded-For: header đó
    do bên gửi tự điền, tin nó thì ai cũng giả được địa chỉ trong nhật ký."""
    host = request.client.host if request.client else None
    return host[:45] if host else None


def _text(value) -> str | None:
    """Giá trị để ghi vào cột old_value / new_value. Dài quá cột thì cắt và kết thúc bằng "…";
    vì vậy hãy so giá trị cũ và mới (audit.diff) trên chuỗi đầy đủ, trước khi tới đây."""
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= VALUE_MAX else text[:VALUE_MAX - 1] + "…"


def secret_changed() -> Change:
    """Dòng thay đổi cho giá trị bí mật: chỉ ghi là đã đổi, không ghi giá trị."""
    return (SECRET_FIELD, None, None)


def diff(before: dict, after: dict) -> list[Change]:
    """Các trường có giá trị khác nhau giữa hai dict, theo thứ tự khóa của after."""
    return [(k, before.get(k), after[k]) for k in after if before.get(k) != after[k]]


def add_log(db: Session, *, actor: User | None, ip: str | None, object_type: str, object_id: int,
            action: str, changes: list[Change] = ()) -> AuditLog:
    """Thêm một dòng nhật ký (chưa commit). actor=None nghĩa là hệ thống tự làm (ví dụ phiên quét
    chạy theo lịch); tham số này bắt buộc truyền để không ai quên người thao tác."""
    log = AuditLog(
        created_at=_now(), actor_id=actor.id if actor else None, actor_ip=ip,
        object_type=object_type, object_id=object_id, action=action,
    )
    for field, old, new in changes:
        if field == SECRET_FIELD:  # dù người gọi truyền gì, bí mật không bao giờ được ghi
            old = new = None
        log.changes.append(AuditLogChange(field=field, old_value=_text(old), new_value=_text(new)))
    db.add(log)
    return log


def last_times(db: Session, object_type: str, action: str) -> dict[int, datetime]:
    """Thời điểm gần nhất của một hành động trên từng đối tượng, ví dụ lần "use" gần nhất của
    từng bộ thông tin xác thực."""
    stmt = (select(AuditLog.object_id, func.max(AuditLog.created_at))
            .where(AuditLog.object_type == object_type, AuditLog.action == action)
            .group_by(AuditLog.object_id))
    return {object_id: at for object_id, at in db.execute(stmt)}


def last_known_names(db: Session, object_type: str, object_ids: set[int]) -> dict[int, str]:
    """Tên gần nhất đã ghi trong nhật ký của từng đối tượng. Dùng để gọi tên đối tượng đã bị xóa:
    dòng "delete" ghi name: X → trống, nên lấy giá trị mới nếu có, không thì giá trị cũ."""
    if not object_ids:
        return {}
    stmt = (select(AuditLog.object_id, AuditLogChange.old_value, AuditLogChange.new_value)
            .join(AuditLogChange, AuditLogChange.audit_log_id == AuditLog.id)
            .where(AuditLog.object_type == object_type, AuditLog.object_id.in_(object_ids),
                   AuditLogChange.field == NAME_FIELD)
            .order_by(AuditLog.id.desc()))
    names: dict[int, str] = {}
    for object_id, old, new in db.execute(stmt):
        if object_id not in names and (new or old):
            names[object_id] = new or old
    return names


# ---------- Đọc nhật ký cho các bảng trên giao diện ----------

def read_page(db: Session, object_types, limit: int, offset: int) -> tuple[list[AuditLog], int]:
    """Một trang nhật ký của các loại đối tượng đã cho, mới nhất trước, kèm tổng số dòng của các
    loại đó. Chỉ lọc theo loại đối tượng: nhật ký của loại khác không bao giờ lẫn vào."""
    mine = AuditLog.object_type.in_(list(object_types))
    total = db.scalar(select(func.count()).select_from(AuditLog).where(mine))
    logs = db.scalars(select(AuditLog).where(mine).order_by(AuditLog.id.desc())
                      .limit(limit).offset(offset)).all()
    return logs, total


def object_names(db: Session, object_type: str, object_ids: set[int], name_column) -> tuple[dict[int, str], set[int]]:
    """Tên để gọi các đối tượng của MỘT loại: tên hiện tại (cột `name_column` của bảng đối tượng),
    còn đối tượng đã bị xóa thì lấy tên cuối cùng ghi trong nhật ký. Trả (tên theo id, các id đã bị
    xóa). Hai loại đối tượng đánh số riêng nên trùng id được: gọi hàm này riêng cho từng loại."""
    if not object_ids:
        return {}, set()
    id_column = name_column.class_.id
    current = dict(db.execute(select(id_column, name_column).where(id_column.in_(object_ids))).all())
    deleted = object_ids - set(current)
    return {**last_known_names(db, object_type, deleted), **current}, deleted


def row(log: AuditLog, *, name: str | None, deleted: bool) -> dict:
    """Một dòng nhật ký theo hình dạng các schema *AuditLogOut trả ra."""
    return {
        "id": log.id, "created_at": log.created_at, "actor": log.actor, "actor_ip": log.actor_ip,
        "action": log.action, "object_type": log.object_type, "object_id": log.object_id,
        "object_name": name, "object_deleted": deleted, "changes": log.changes,
    }
