"""API tài sản: thêm/sửa/xem, cấp phát, thu hồi, đổi trạng thái, lịch sử, hồ sơ kỹ thuật, QR."""
import io
from uuid import uuid4

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import false, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    READY, STATUSES, Agent, Asset, AssetAssignment, AssetModel, AssetSoftware, Category,
    CustodyLog, Employee, Manufacturer, User,
)
from ..schemas import (
    AssetIn, AssetOut, AssetPage, CheckinIn, CheckoutIn, InventoryOut, LogOut, StatusIn,
)
from ..services import custody, inventory, scan_merge, software_watch
from ..permissions import ASSET_CUSTODY, ASSET_STATUS, ASSET_WRITE, VIEW_ALL, has_permission
from ..services.auth import current_user, require_perm

# Mọi route ở đây đều cần đăng nhập. Route ghi cần đúng quyền (xem permissions.py).
# Route đọc phải giới hạn theo người xem: tài khoản không có quyền xem toàn bộ (vai trò
# Nhân viên) chỉ thấy tài sản đang giao cho hồ sơ nhân viên của mình (_only_visible, _get_visible_asset).
router = APIRouter(prefix="/api/assets", tags=["assets"], dependencies=[Depends(current_user)])

DUPLICATE_MESSAGE = "Mã tài sản hoặc serial bị trùng với một tài sản khác."


def _get_asset(db: Session, asset_id: int, lock: bool = False) -> Asset:
    # lock=True: khóa dòng (SELECT ... FOR UPDATE) để 2 người không cấp phát cùng lúc
    asset = db.get(Asset, asset_id, with_for_update=lock)
    if asset is None:
        raise HTTPException(404, "Không tìm thấy tài sản này.")
    return asset


def _only_visible(stmt, viewer: User):
    """Thu hẹp một câu truy vấn tài sản về những gì người xem được thấy."""
    if has_permission(viewer.role, VIEW_ALL):
        return stmt
    if viewer.employee_id is None:  # chưa nối hồ sơ nhân viên thì chưa có "tài sản của tôi"
        return stmt.where(false())
    # EXISTS trên bảng đang sử dụng: không thêm join nên không đụng tới group_by của /stats
    return stmt.where(Asset.assignment.has(AssetAssignment.employee_id == viewer.employee_id))


def _get_visible_asset(db: Session, asset_id: int, viewer: User) -> Asset:
    """Như _get_asset, nhưng tài sản của người khác thì báo như không tồn tại (không lộ là có)."""
    asset = _get_asset(db, asset_id)
    held = asset.assignment
    own = viewer.employee_id is not None and held is not None and held.employee_id == viewer.employee_id
    if not (has_permission(viewer.role, VIEW_ALL) or own):
        raise HTTPException(404, "Không tìm thấy tài sản này.")
    return asset


def _check_category(db: Session, category_id: int | None) -> None:
    if category_id is not None and db.get(Category, category_id) is None:
        raise HTTPException(404, "Không tìm thấy danh mục đã chọn.")


def _get_or_create(db: Session, model, where: list, **values):
    """Tìm một dòng theo điều kiện, chưa có thì tạo. Dùng SAVEPOINT để nếu request khác
    vừa tạo trùng thì chỉ hủy bước chèn này rồi đọc lại, không hỏng phần còn lại của transaction."""
    obj = db.scalar(select(model).where(*where))
    if obj is None:
        try:
            with db.begin_nested():
                obj = model(**values)
                db.add(obj)
                db.flush()
        except IntegrityError:
            obj = db.scalar(select(model).where(*where))
    return obj


def _resolve_model(db: Session, manufacturer: str | None, model: str | None,
                   category_id: int | None) -> AssetModel | None:
    """Đổi hãng + model người dùng nhập thành một dòng asset_model, kèm danh mục của model.
    So tên không phân biệt hoa thường, để "dell" và "Dell" là cùng một hãng.

    Danh mục thuộc về model: gửi category_id khác với danh mục hiện tại của model thì đổi
    danh mục của model đó (tức là của mọi tài sản cùng model); không gửi thì giữ nguyên."""
    if not manufacturer and not model:
        if category_id is not None:
            raise HTTPException(422, {
                "message": "Danh mục đi theo model: nhập hãng sản xuất và model trước khi chọn danh mục.",
                "field": "category_id",
            })
        return None
    if not manufacturer or not model:
        # Hãng chỉ được lưu thông qua model, nên không lưu được một trong hai
        raise HTTPException(422, {
            "message": "Hãng sản xuất và model đi cùng nhau: nhập cả hai hoặc để trống cả hai.",
            "field": "manufacturer" if not manufacturer else "model",
        })
    maker = _get_or_create(
        db, Manufacturer, [func.lower(Manufacturer.name) == manufacturer.lower()], name=manufacturer,
    )
    row = _get_or_create(
        db, AssetModel,
        [AssetModel.manufacturer_id == maker.id, func.lower(AssetModel.name) == model.lower()],
        manufacturer_id=maker.id, name=model, category_id=category_id,
    )
    if category_id is not None and row.category_id != category_id:
        # Gán qua quan hệ (không chỉ category_id) để dữ liệu trả về ngay sau đó đã là danh mục mới
        row.category = db.get(Category, category_id)
    return row


def _check_unique(db: Session, tag: str | None, serial: str | None, exclude_id: int | None = None) -> None:
    """Báo rõ trường nào bị trùng thay vì một câu lỗi chung."""
    if tag:
        other = db.scalar(select(Asset).where(Asset.asset_tag == tag))
        if other and other.id != exclude_id:
            raise HTTPException(409, {"message": f"Mã tài sản {tag} đã có trong hệ thống.", "field": "asset_tag"})
    if serial:
        other = db.scalar(select(Asset).where(Asset.serial_number == serial))
        if other and other.id != exclude_id:
            raise HTTPException(409, {"message": f"Serial {serial} đã gắn với tài sản {other.asset_tag}.", "field": "serial_number"})


def _contains(text: str) -> str:
    """Mẫu LIKE "có chứa", coi % và _ người dùng gõ là chữ thường. Ký tự thoát là "|" chứ không
    phải dấu gạch chéo ngược, vì MySQL và SQLite hiểu dấu đó trong chuỗi theo hai cách khác nhau."""
    for char in ("|", "%", "_"):
        text = text.replace(char, "|" + char)
    return "%" + text + "%"


@router.get("", response_model=AssetPage)
def list_assets(
    q: str | None = None,
    status: str | None = None,
    category_id: int | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    viewer: User = Depends(current_user),
):
    # asset_assignment.asset_id là unique, các join còn lại là nhiều-một, nên không nhân đôi dòng tài sản
    stmt = _only_visible(
        select(Asset)
        .outerjoin(AssetAssignment, AssetAssignment.asset_id == Asset.id)
        .outerjoin(Employee, AssetAssignment.employee_id == Employee.id)
        .outerjoin(AssetModel, Asset.model_id == AssetModel.id)
        .outerjoin(Manufacturer, AssetModel.manufacturer_id == Manufacturer.id),
        viewer,
    )
    # Tên máy và IP thuộc hồ sơ kỹ thuật, vai trò Nhân viên không được thấy kể cả với máy của mình.
    # Thiếu quyền thì hai trường này không có mặt trong câu truy vấn, nên tổng số, phân trang và
    # các bộ lọc khác cũng không cho đoán ra chúng bằng cách gõ thử.
    technical = has_permission(viewer.role, VIEW_ALL)
    # Tách từ khóa theo khoảng trắng; mỗi từ phải khớp ít nhất một trường, không cần liền nhau
    # (gõ "dell 5420" vẫn ra Dell Latitude 5420). Giới hạn số từ để câu truy vấn không phình ra.
    for word in (q or "").split()[:8]:
        like = f"%{word}%"
        fields = [
            Asset.asset_tag.like(like),
            Asset.name.like(like),
            Asset.serial_number.like(like),
            Employee.full_name.like(like),
            Manufacturer.name.like(like),
            AssetModel.name.like(like),
        ]
        if technical:
            # Chỉ tên máy và IP đang dùng của tài sản (cột của bảng asset, không thêm join nên
            # không nhân đôi dòng); địa chỉ của các card khác nằm trong asset.hardware, không tìm.
            pattern = _contains(word.lower())
            fields += [
                func.lower(Asset.hostname).like(pattern, escape="|"),
                func.lower(Asset.ip_address).like(pattern, escape="|"),
            ]
        stmt = stmt.where(or_(*fields))
    if status:
        stmt = stmt.where(Asset.status == status)
    if category_id:
        stmt = stmt.where(AssetModel.category_id == category_id)

    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Asset.id.desc()).offset((page - 1) * size).limit(size)).all()
    return AssetPage(
        items=[AssetOut.model_validate(a) for a in rows], total=total, page=page, size=size
    )


@router.get("/stats")
def asset_stats(db: Session = Depends(get_db), viewer: User = Depends(current_user)):
    """Đếm số tài sản theo trạng thái (cho các thẻ thống kê), trong phạm vi người xem được thấy."""
    counts = {s: 0 for s in STATUSES}
    stmt = _only_visible(select(Asset.status, func.count()).group_by(Asset.status), viewer)
    for status, n in db.execute(stmt):
        counts[status] = n
    return {"total": sum(counts.values()), **counts}


def add_asset(db: Session, actor: User, values: dict, log_note: str | None = None) -> Asset:
    """Chèn một tài sản mới từ dữ liệu của AssetIn (đã model_dump) và ghi dòng nhật ký "create".
    CHƯA commit: người gọi commit, để gộp được thêm việc khác vào cùng transaction (ví dụ gắn
    agent khi tạo tài sản từ một máy do agent báo cáo)."""
    values = dict(values)
    _check_category(db, values.get("category_id"))
    tag = values.pop("asset_tag")
    manufacturer, model = values.pop("manufacturer"), values.pop("model")
    category_id = values.pop("category_id")
    _check_unique(db, tag, values.get("serial_number"))
    asset_model = _resolve_model(db, manufacturer, model, category_id)

    # Chưa có id thì chưa sinh được mã TS-xxxxxx → dùng mã tạm rồi đổi sau khi flush
    asset = Asset(**values, status=READY, asset_tag=tag or f"TMP-{uuid4().hex[:20]}",
                  asset_model=asset_model)
    db.add(asset)
    db.flush()
    if not tag:
        asset.asset_tag = f"TS-{asset.id:06d}"
    custody.add_log(db, asset, actor, "create", None, READY, note=log_note)
    return asset


@router.post("", response_model=AssetOut, status_code=201)
def create_asset(data: AssetIn, db: Session = Depends(get_db),
                 actor: User = Depends(require_perm(ASSET_WRITE))):
    try:
        asset = add_asset(db, actor, data.model_dump())
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, DUPLICATE_MESSAGE)
    db.refresh(asset)
    return asset


@router.get("/{asset_id}", response_model=AssetOut)
def get_asset(asset_id: int, db: Session = Depends(get_db), viewer: User = Depends(current_user)):
    return _get_visible_asset(db, asset_id, viewer)


@router.put("/{asset_id}", response_model=AssetOut)
def update_asset(asset_id: int, data: AssetIn, db: Session = Depends(get_db),
                 actor: User = Depends(require_perm(ASSET_WRITE))):
    """Sửa thông tin. Không đổi trạng thái / người giữ qua đây."""
    asset = _get_asset(db, asset_id)
    _check_category(db, data.category_id)
    values = data.model_dump()
    if not values["asset_tag"]:
        values.pop("asset_tag")  # để trống thì giữ mã cũ
    manufacturer, model = values.pop("manufacturer"), values.pop("model")
    category_id = values.pop("category_id")
    _check_unique(db, values.get("asset_tag"), data.serial_number, exclude_id=asset.id)
    asset.asset_model = _resolve_model(db, manufacturer, model, category_id)
    for key, value in values.items():
        setattr(asset, key, value)
    custody.add_log(db, asset, actor, "update", None, None, note="Cập nhật thông tin")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, DUPLICATE_MESSAGE)
    db.refresh(asset)
    return asset


@router.post("/{asset_id}/checkout", response_model=AssetOut)
def checkout_asset(asset_id: int, data: CheckoutIn, db: Session = Depends(get_db),
                   actor: User = Depends(require_perm(ASSET_CUSTODY))):
    asset = _get_asset(db, asset_id, lock=True)
    return custody.checkout(db, asset, actor, data.employee_id, data.location_id, data.note)


@router.post("/{asset_id}/checkin", response_model=AssetOut)
def checkin_asset(asset_id: int, data: CheckinIn, db: Session = Depends(get_db),
                  actor: User = Depends(require_perm(ASSET_CUSTODY))):
    asset = _get_asset(db, asset_id, lock=True)
    return custody.checkin(db, asset, actor, data.status, data.note)


@router.post("/{asset_id}/status", response_model=AssetOut)
def change_asset_status(asset_id: int, data: StatusIn, db: Session = Depends(get_db),
                        actor: User = Depends(require_perm(ASSET_STATUS))):
    asset = _get_asset(db, asset_id, lock=True)
    return custody.change_status(db, asset, actor, data.status, data.note)


@router.get("/{asset_id}/history", response_model=list[LogOut],
            dependencies=[Depends(require_perm(VIEW_ALL))])
def asset_history(asset_id: int, db: Session = Depends(get_db)):
    # Lịch sử có tên những người từng giữ máy, nên vai trò Nhân viên không xem được
    _get_asset(db, asset_id)
    stmt = (select(CustodyLog).where(CustodyLog.asset_id == asset_id)
            .order_by(CustodyLog.id.desc()))
    return db.scalars(stmt).all()


@router.get("/{asset_id}/inventory", response_model=InventoryOut,
            dependencies=[Depends(require_perm(VIEW_ALL))])
def asset_inventory(asset_id: int, db: Session = Depends(get_db)):
    """Hồ sơ kỹ thuật do agent báo cáo hoặc do quét mạng ghi: cấu hình phần cứng, hệ điều hành,
    phần mềm đã cài, kèm nguồn đang gắn (`agent`, `scan_device`; có cả hai thì dữ liệu là của agent).
    Như lịch sử lưu ký, vai trò Nhân viên không xem được (NV-1.4.2 chỉ nêu Quản trị hạ tầng,
    Helpdesk, Kiểm toán)."""
    asset = _get_asset(db, asset_id)
    reported = inventory.meaningful((asset.hardware or {}).get("serial_number"))
    software = db.scalars(
        select(AssetSoftware).where(AssetSoftware.asset_id == asset.id)
        .order_by(func.lower(AssetSoftware.name), AssetSoftware.version)
    ).all()
    return {
        "hostname": asset.hostname, "ip_address": asset.ip_address,
        "mac_address": asset.mac_address, "bios_uuid": asset.bios_uuid,
        "os_name": asset.os_name, "os_version": asset.os_version, "hardware": asset.hardware,
        "first_seen": asset.first_seen, "last_seen": asset.last_seen,
        "agent": db.scalar(select(Agent).where(Agent.asset_id == asset.id)),
        "scan_device": scan_merge.source_of(db, asset.id),
        "software": software,
        "banned_software": software_watch.banned_on(db, asset),
        "serial_differs": bool(reported and asset.serial_number
                               and reported.lower() != asset.serial_number.strip().lower()),
    }


@router.get("/{asset_id}/qr")
def asset_qr(asset_id: int, request: Request, db: Session = Depends(get_db),
             viewer: User = Depends(current_user)):
    """Ảnh QR chứa link tới trang chi tiết tài sản."""
    asset = _get_visible_asset(db, asset_id, viewer)
    url = f"{str(request.base_url).rstrip('/')}/#/assets/{asset.id}"
    img = qrcode.make(url, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/png")
