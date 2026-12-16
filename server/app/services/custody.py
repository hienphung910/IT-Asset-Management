"""Quy tắc cấp phát / thu hồi / đổi trạng thái.

Mỗi hàm đổi tài sản + ghi custody_log rồi commit một lần (cùng 1 transaction). Người giữ nằm
ở bảng asset_assignment và chỉ đổi qua đây: cấp phát thêm dòng, thu hồi xóa dòng.

Route gọi các hàm này phải lấy tài sản với khóa dòng (_get_asset(..., lock=True) trong
routes/assets.py). Kết nối MySQL chạy READ COMMITTED (database.py) nên asset.assignment đọc sau
khóa là bản mới nhất.
"""
from sqlalchemy.orm import Session

from ..models import (
    ARCHIVED, DEPLOYED, READY, Asset, AssetAssignment, CustodyLog, Employee, Location, User,
)

STATUS_LABELS = {
    "ready": "Sẵn sàng cấp phát",
    "deployed": "Đang sử dụng",
    "maintenance": "Đang sửa chữa",
    "broken": "Hỏng / Chờ thanh lý",
    "archived": "Đã thanh lý",
}


class BusinessError(Exception):
    """Lỗi vi phạm quy tắc nghiệp vụ → trả về cho client kèm thông báo."""

    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def add_log(db: Session, asset: Asset, actor: User, action: str, from_status: str | None,
            to_status: str | None, employee_id: int | None = None,
            location_id: int | None = None, note: str | None = None) -> None:
    """actor là tài khoản đang thao tác; bắt buộc để nhật ký luôn biết ai đã làm."""
    db.add(CustodyLog(
        asset_id=asset.id, action=action, from_status=from_status, to_status=to_status,
        employee_id=employee_id, location_id=location_id, note=note, actor_id=actor.id,
    ))


def checkout(db: Session, asset: Asset, actor: User, employee_id: int | None,
             location_id: int | None, note: str | None) -> Asset:
    if asset.status != READY:
        raise BusinessError(
            "Chỉ cấp phát được tài sản đang Sẵn sàng cấp phát. "
            f"Tài sản này đang ở trạng thái {STATUS_LABELS[asset.status]}."
        )
    employee = db.get(Employee, employee_id) if employee_id is not None else None
    if employee_id is not None and employee is None:
        raise BusinessError("Không tìm thấy nhân viên đã chọn.", 404)
    location = db.get(Location, location_id) if location_id is not None else None
    if location_id is not None and location is None:
        raise BusinessError("Không tìm thấy vị trí đã chọn.", 404)

    asset.status = DEPLOYED
    # Gán qua quan hệ (không db.add riêng) để tài sản trả về ngay sau đó đã có người giữ
    asset.assignment = AssetAssignment(employee=employee, location=location)
    add_log(db, asset, actor, "checkout", READY, DEPLOYED, employee_id, location_id, note)
    db.commit()
    db.refresh(asset)
    return asset


def checkin(db: Session, asset: Asset, actor: User, new_status: str, note: str | None) -> Asset:
    if asset.status != DEPLOYED:
        raise BusinessError("Tài sản này chưa được cấp phát nên không thu hồi được.")

    # Lưu lại ai/vị trí nào vừa trả tài sản trước khi xóa dòng đang sử dụng
    held = asset.assignment
    prev_employee = held.employee_id if held else None
    prev_location = held.location_id if held else None
    asset.status = new_status
    asset.assignment = None  # delete-orphan: dòng asset_assignment bị xóa khi commit
    add_log(db, asset, actor, "checkin", DEPLOYED, new_status, prev_employee, prev_location, note)
    db.commit()
    db.refresh(asset)
    return asset


def change_status(db: Session, asset: Asset, actor: User, new_status: str, note: str | None) -> Asset:
    if asset.status == DEPLOYED:
        raise BusinessError("Tài sản đang được cấp phát. Thu hồi trước rồi mới đổi trạng thái.")
    if asset.status == ARCHIVED:
        raise BusinessError("Tài sản đã thanh lý nên không đổi được trạng thái nữa.")
    if new_status == asset.status:
        raise BusinessError(f"Tài sản đang ở trạng thái {STATUS_LABELS[new_status]} rồi.")

    old_status = asset.status
    asset.status = new_status
    add_log(db, asset, actor, "status", old_status, new_status, note=note)
    db.commit()
    db.refresh(asset)
    return asset
