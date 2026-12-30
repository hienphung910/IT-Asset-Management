"""Module 2 APIs: Kiểm kê (NV-2.4.3, NV-2.4.4), Thanh lý (NV-2.2.4), Điều khoản & Biên bản bàn giao (NV-2.3.1..2.3.3)."""
from datetime import datetime
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    Accessory,
    AccessoryHolding,
    AccessoryLog,
    Asset,
    Category,
    CheckoutRequest,
    Component,
    ComponentInstall,
    ComponentLog,
    Consumable,
    ConsumableLog,
    CustodyLog,
    Disposal,
    Employee,
    FurnitureBatch,
    FurnitureLog,
    Handover,
    Location,
    Notification,
    Stocktake,
    StocktakeItem,
    SupportRequest,
    TermsOfUse,
    User,
)
from ..permissions import ASSET_CUSTODY, ASSET_STATUS, ASSET_WRITE, VIEW_ALL, has_permission
from ..services import custody
from ..services.auth import current_user as get_current_user, require_perm
from ..services.custody import BusinessError

router = APIRouter(prefix="/api", tags=["module2"])


# ---------- Schemas ----------


class StocktakeCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    location_id: int | None = None
    category_id: int | None = None
    due_date: str = ""
    assignee: str = ""


class StocktakeScan(BaseModel):
    asset_tag: str = Field(..., min_length=1)
    location_id: int | None = None
    condition_note: str = ""


class DiscrepancyResolve(BaseModel):
    resolution: str = Field(..., min_length=1, max_length=255)
    update_location: bool = False


class DisposalCreate(BaseModel):
    asset_id: int
    disposal_date: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=1, max_length=500)
    method: str = Field(..., min_length=1, max_length=64)
    recovery_value: int = 0
    notes: str = ""


class TermsCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    category_id: int | None = None
    content: str = Field(..., min_length=1)


class HandoverCreate(BaseModel):
    kind: str = "issue"
    employee_id: int
    asset_ids: list[int] = Field(..., min_length=1)
    notes: str = ""


class HandoverReject(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class CheckoutRequestCreate(BaseModel):
    asset_id: int
    employee_id: int
    reason: str = ""


# ---------- Stocktakes (NV-2.4.3, NV-2.4.4) ----------


@router.get("/stocktakes")
def list_stocktakes(
    user: User = Depends(require_perm(VIEW_ALL)),
    db: Session = Depends(get_db),
):
    try:
        Stocktake.__table__.create(bind=db.get_bind(), checkfirst=True)
        StocktakeItem.__table__.create(bind=db.get_bind(), checkfirst=True)
        for col_def in [
            "code VARCHAR(32) DEFAULT ''",
            "location_id INT NULL",
            "category_id INT NULL",
            "due_date VARCHAR(32) DEFAULT ''",
            "assignee VARCHAR(120) DEFAULT ''",
            "status VARCHAR(24) DEFAULT 'open'",
            "created_by VARCHAR(64) DEFAULT ''",
            "created_at DATETIME NULL",
            "closed_at DATETIME NULL",
        ]:
            try:
                db.execute(text(f"ALTER TABLE stocktake ADD COLUMN {col_def}"))
                db.commit()
            except Exception:
                db.rollback()
        rows = db.query(Stocktake).order_by(Stocktake.id.desc()).all()
        out = []
        for s in rows:
            items = db.query(StocktakeItem).filter(StocktakeItem.stocktake_id == s.id).all()
            in_scope = [i for i in items if i.in_scope]
            scanned = [i for i in in_scope if i.scanned]
            discrepancies = [i for i in items if i.discrepancy_type]
            unresolved = [i for i in discrepancies if not i.resolved_at]
            out.append({
                "id": s.id,
                "code": s.code,
                "name": s.name,
                "location_id": s.location_id,
                "category_id": s.category_id,
                "due_date": s.due_date,
                "assignee": s.assignee,
                "status": s.status,
                "created_by": s.created_by,
                "created_at": s.created_at.isoformat() if s.created_at else "",
                "total_count": len(in_scope),
                "scanned_count": len(scanned),
                "discrepancy_count": len(discrepancies),
                "unresolved_count": len(unresolved),
            })
        return out
    except Exception as exc:
        raise BusinessError(f"Lỗi tải kiểm kê: {exc}", 400)


@router.post("/stocktakes", status_code=201)
def create_stocktake(
    body: StocktakeCreate,
    user: User = Depends(require_perm(ASSET_WRITE)),
    db: Session = Depends(get_db),
):
    Stocktake.__table__.create(bind=db.get_bind(), checkfirst=True)
    StocktakeItem.__table__.create(bind=db.get_bind(), checkfirst=True)
    for col_def in [
        "in_scope TINYINT(1) DEFAULT 1",
        "scanned TINYINT(1) DEFAULT 0",
        "scanned_location_id INT NULL",
        "condition_note VARCHAR(255) DEFAULT ''",
        "scanned_by VARCHAR(64) NULL",
        "scanned_at DATETIME NULL",
        "discrepancy_type VARCHAR(32) NULL",
        "resolution VARCHAR(255) NULL",
        "resolved_by VARCHAR(64) NULL",
        "resolved_at DATETIME NULL",
    ]:
        try:
            db.execute(text(f"ALTER TABLE stocktake_item ADD COLUMN {col_def}"))
            db.commit()
        except Exception:
            db.rollback()
    for tbl, known in [
        ("stocktake", {"id", "code", "name", "location_id", "category_id", "due_date", "assignee", "status", "created_by", "created_at", "closed_at"}),
        ("stocktake_item", {"id", "stocktake_id", "asset_id", "in_scope", "scanned", "scanned_location_id", "condition_note", "scanned_by", "scanned_at", "discrepancy_type", "resolution", "resolved_by", "resolved_at"}),
    ]:
        try:
            cols = db.execute(text(f"SHOW COLUMNS FROM {tbl}")).fetchall()
            for col_name, col_type, is_null, _key, default_val, extra in cols:
                if is_null == "NO" and default_val is None and "auto_increment" not in (extra or "") and col_name not in known:
                    try:
                        db.execute(text(f"ALTER TABLE {tbl} MODIFY COLUMN `{col_name}` {col_type} NULL"))
                        db.commit()
                    except Exception:
                        db.rollback()
        except Exception:
            db.rollback()
    try:
        count = db.query(Stocktake).count() + 1
        code = f"KK-2026-{count:03d}"
        s = Stocktake(
            code=code,
            name=body.name.strip(),
            location_id=body.location_id,
            category_id=body.category_id,
            due_date=body.due_date.strip(),
            assignee=body.assignee.strip() or user.username,
            status="open",
            created_by=user.username,
        )
        db.add(s)
        db.flush()

        matched_assets = db.query(Asset).filter(Asset.status != "archived").all()
        if body.category_id:
            cat_obj = db.get(Category, body.category_id)
            cat_name_low = (getattr(cat_obj, "name", "") or "").strip().lower()
            if cat_obj and cat_name_low:
                cat_ids = {
                    c.id
                    for c in db.query(Category).all()
                    if (c.name or "").strip().lower() == cat_name_low
                    or (getattr(c, "code", "") or "").strip().lower() == cat_name_low
                }
            else:
                cat_ids = {body.category_id}
            matched_assets = [
                a for a in matched_assets
                if getattr(a, "category_id", None) in cat_ids
                or (cat_name_low and cat_name_low in (getattr(a, "name", "") or "").lower())
            ]
        if body.location_id:
            matched_assets = [
                a for a in matched_assets
                if (getattr(a, "assigned_location_id", None) or getattr(a, "location_id", None)) == body.location_id
            ]
        print(f"[stocktake] create scope cat={body.category_id} loc={body.location_id} matched={len(matched_assets)}")
        if not matched_assets:
            raise BusinessError("Không có tài sản nào khớp phạm vi vị trí / danh mục đã chọn (0 tài sản).", 400)
        for a in matched_assets:
            db.add(StocktakeItem(stocktake_id=s.id, asset_id=a.id, in_scope=True))
        db.commit()
        return {"id": s.id, "code": s.code}
    except Exception as exc:
        db.rollback()
        raise BusinessError(f"Lỗi tạo đợt kiểm kê: {exc}", 400)


@router.get("/stocktakes/{stocktake_id}")
def get_stocktake(
    stocktake_id: int,
    user: User = Depends(require_perm(VIEW_ALL)),
    db: Session = Depends(get_db),
):
    s = db.get(Stocktake, stocktake_id)
    if not s:
        raise BusinessError("Không tìm thấy đợt kiểm kê.", 404)
    items = db.query(StocktakeItem).filter(StocktakeItem.stocktake_id == s.id).all()
    asset_ids = [i.asset_id for i in items]
    assets = {a.id: a for a in db.query(Asset).filter(Asset.id.in_(asset_ids)).all()} if asset_ids else {}
    loc_ids = {getattr(a, "assigned_location_id", None) or getattr(a, "location_id", None) for a in assets.values() if getattr(a, "assigned_location_id", None) or getattr(a, "location_id", None)}
    locs = {l.id: l.name for l in db.query(Location).filter(Location.id.in_(loc_ids)).all()} if loc_ids else {}
    def _holder_id(a):
        return (
            getattr(a, "assigned_to_user_id", None)
            or getattr(a, "assigned_user_id", None)
            or getattr(a, "custodian_id", None)
        )
    def _emp_id(a):
        return getattr(a, "assigned_employee_id", None) or getattr(a, "assigned_to_employee_id", None) or getattr(a, "employee_id", None)
    user_ids = {
        uid
        for uid in (
            [_holder_id(a) for a in assets.values()]
            + [i.scanned_by for i in items]
        )
        if uid
    }
    users = {u.id: (u.full_name or u.username) for u in db.query(User).filter(User.id.in_(user_ids)).all()} if user_ids else {}
    emp_ids = {_emp_id(a) for a in assets.values() if _emp_id(a)}
    emps = {}
    if emp_ids:
        try:
            from app.models import Employee
            emps = {e.id: (getattr(e, "full_name", None) or getattr(e, "name", "") or "") for e in db.query(Employee).filter(Employee.id.in_(emp_ids)).all()}
        except Exception:
            emps = {}
    return {
        "id": s.id,
        "code": s.code,
        "name": s.name,
        "location_id": s.location_id,
        "category_id": s.category_id,
        "due_date": s.due_date,
        "assignee": s.assignee,
        "status": s.status,
        "created_by": s.created_by,
        "created_at": s.created_at.isoformat(),
        "items": [
            {
                "id": i.id,
                "asset_id": i.asset_id,
                "asset_tag": assets[i.asset_id].asset_tag if i.asset_id in assets else "",
                "asset_name": assets[i.asset_id].name if i.asset_id in assets else "",
                "asset_status": assets[i.asset_id].status if i.asset_id in assets else "",
                "location_name": locs.get(getattr(assets[i.asset_id], "assigned_location_id", None) or getattr(assets[i.asset_id], "location_id", None), "") if i.asset_id in assets else "",
                "holder_name": (users.get(_holder_id(assets[i.asset_id]), "") or emps.get(_emp_id(assets[i.asset_id]), "")) if i.asset_id in assets else "",
                "in_scope": i.in_scope,
                "scanned": i.scanned,
                "scanned_location_id": i.scanned_location_id,
                "condition_note": i.condition_note,
                "scanned_by": i.scanned_by,
                "scanned_by_name": users.get(i.scanned_by, "") if i.scanned_by else "",
                "scanned_at": i.scanned_at.isoformat() if i.scanned_at else None,
                "discrepancy_type": i.discrepancy_type,
                "resolution": i.resolution,
                "resolved_by": i.resolved_by,
                "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
            }
            for i in items
        ],
    }


@router.post("/stocktakes/{stocktake_id}/scan")
def scan_stocktake(
    stocktake_id: int,
    body: StocktakeScan,
    user: User = Depends(require_perm(VIEW_ALL)),
    db: Session = Depends(get_db),
):
    s = db.get(Stocktake, stocktake_id)
    if not s:
        raise BusinessError("Không tìm thấy đợt kiểm kê.", 404)
    if s.status != "open":
        raise BusinessError("Đợt kiểm kê đã đóng, không thể quét thêm.")

    tag = body.asset_tag.strip()
    asset = db.query(Asset).filter(Asset.asset_tag == tag).first()
    if not asset and tag.isdigit():
        asset = db.get(Asset, int(tag))
    if not asset:
        raise BusinessError(f"Không tìm thấy tài sản {tag}.", 404)

    item = (
        db.query(StocktakeItem)
        .filter(StocktakeItem.stocktake_id == s.id, StocktakeItem.asset_id == asset.id)
        .first()
    )
    now = datetime.utcnow()
    wrong_loc = bool(body.location_id and asset.location_id != body.location_id)
    if item:
        item.scanned = True
        item.scanned_location_id = body.location_id
        item.condition_note = body.condition_note.strip()
        item.scanned_by = user.username
        item.scanned_at = now
        if wrong_loc:
            item.discrepancy_type = "wrong_location"
        elif item.in_scope:
            item.discrepancy_type = None
    else:
        item = StocktakeItem(
            stocktake_id=s.id,
            asset_id=asset.id,
            in_scope=False,
            scanned=True,
            scanned_location_id=body.location_id,
            condition_note=body.condition_note.strip(),
            scanned_by=user.username,
            scanned_at=now,
            discrepancy_type="out_of_scope",
        )
        db.add(item)
    db.commit()
    return {"ok": True, "asset_tag": asset.asset_tag, "in_scope": item.in_scope}


@router.post("/stocktakes/{stocktake_id}/close")
def close_stocktake(
    stocktake_id: int,
    user: User = Depends(require_perm(ASSET_WRITE)),
    db: Session = Depends(get_db),
):
    s = db.get(Stocktake, stocktake_id)
    if not s:
        raise BusinessError("Không tìm thấy đợt kiểm kê.", 404)
    if s.status != "open":
        raise BusinessError("Đợt kiểm kê đã đóng trước đó.")
    items = db.query(StocktakeItem).filter(StocktakeItem.stocktake_id == s.id).all()
    for i in items:
        if i.in_scope and not i.scanned:
            i.discrepancy_type = "missing"
    s.status = "closed"
    s.closed_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


# ---------- Kho phụ trợ: Phụ kiện, Linh kiện, Vật tư tiêu hao, Nhập tệp ----------


class WarehouseItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    category_name: str = "Chung"
    serial_number: str = ""
    unit: str = "Cái"
    quantity: int = 1
    min_threshold: int = 5


class AssetImportRow(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    serial_number: str = ""
    notes: str = ""


class AssetImportBatch(BaseModel):
    rows: list[AssetImportRow] = Field(..., min_length=1)


@router.get("/accessories")
def list_accessories(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    Accessory.__table__.create(bind=db.get_bind(), checkfirst=True)
    return [
        {"id": x.id, "name": x.name, "category_name": x.category_name, "total_qty": x.total_qty, "available_qty": x.available_qty}
        for x in db.query(Accessory).order_by(Accessory.id.desc()).all()
    ]


@router.post("/accessories", status_code=201)
def create_accessory(body: WarehouseItemCreate, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    Accessory.__table__.create(bind=db.get_bind(), checkfirst=True)
    x = Accessory(name=body.name.strip(), category_name=body.category_name.strip(), total_qty=body.quantity, available_qty=body.quantity)
    db.add(x)
    db.commit()
    return {"id": x.id}


def _ensure_component_columns(db: Session):
    Component.__table__.create(bind=db.get_bind(), checkfirst=True)
    ComponentInstall.__table__.create(bind=db.get_bind(), checkfirst=True)
    for col_def in [
        "category_name VARCHAR(120) DEFAULT 'Linh kiện'",
        "serial_number VARCHAR(120) NULL",
        "total_qty INT DEFAULT 0",
        "available_qty INT DEFAULT 0",
        "created_at DATETIME NULL",
    ]:
        try:
            db.execute(text(f"ALTER TABLE component ADD COLUMN {col_def}"))
            db.commit()
        except Exception:
            db.rollback()
    ComponentLog.__table__.create(bind=db.get_bind(), checkfirst=True)
    try:
        cols = db.execute(text("SHOW COLUMNS FROM component_log")).fetchall()
        known = {"id", "component_id", "action", "quantity", "asset_id", "note", "actor", "created_at"}
        for col_name, col_type, is_null, _key, default_val, extra in cols:
            if is_null == "NO" and default_val is None and "auto_increment" not in (extra or "") and col_name not in known:
                try:
                    db.execute(text(f"ALTER TABLE component_log MODIFY COLUMN `{col_name}` {col_type} NULL"))
                    db.commit()
                except Exception:
                    db.rollback()
    except Exception:
        db.rollback()


@router.get("/components")
def list_components(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    _ensure_component_columns(db)
    return [
        {"id": x.id, "name": x.name, "category_name": x.category_name, "serial_number": x.serial_number, "total_qty": x.total_qty, "available_qty": x.available_qty}
        for x in db.query(Component).order_by(Component.id.desc()).all()
    ]


@router.post("/components", status_code=201)
def create_component(body: WarehouseItemCreate, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    try:
        _ensure_component_columns(db)
        x = Component(
            name=body.name.strip(),
            category_name=body.category_name.strip(),
            serial_number=body.serial_number.strip(),
            total_qty=body.quantity,
            available_qty=body.quantity,
        )
        db.add(x)
        db.commit()
        db.refresh(x)
        return {"id": int(x.id)}
    except Exception as exc:
        db.rollback()
        raise BusinessError(f"Lỗi tạo linh kiện: {exc}", 400)


class ComponentInstallCreate(BaseModel):
    asset_id: int
    quantity: int = Field(..., gt=0)
    note: str = ""


class ComponentRestock(BaseModel):
    quantity: int = Field(..., gt=0)
    note: str = ""


class ComponentUninstall(BaseModel):
    quantity: int | None = None
    note: str = ""


@router.get("/components/installs")
def list_component_installs(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    try:
        _ensure_component_columns(db)
        for col_def in ["quantity INT DEFAULT 1", "installed_by VARCHAR(64) DEFAULT ''", "installed_at DATETIME NULL"]:
            try:
                db.execute(text(f"ALTER TABLE component_install ADD COLUMN {col_def}"))
                db.commit()
            except Exception:
                db.rollback()
        rows = db.query(ComponentInstall).order_by(ComponentInstall.id.desc()).all()
        comps = {c.id: c.name for c in db.query(Component).all()}
        assets = {a.id: a for a in db.query(Asset).all()}
        return [
            {
                "id": r.id,
                "component_id": r.component_id,
                "component_name": comps.get(r.component_id, ""),
                "asset_id": r.asset_id,
                "asset_tag": assets[r.asset_id].asset_tag if r.asset_id in assets else "",
                "asset_name": assets[r.asset_id].name if r.asset_id in assets else "",
                "quantity": r.quantity,
                "installed_by": r.installed_by,
                "installed_at": r.installed_at.isoformat() if r.installed_at else "",
            }
            for r in rows
        ]
    except Exception as exc:
        raise BusinessError(f"Lỗi tải linh kiện đang lắp: {exc}", 400)


@router.post("/components/{comp_id}/install")
def install_component(comp_id: int, body: ComponentInstallCreate, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    try:
        _ensure_component_columns(db)
        ComponentLog.__table__.create(bind=db.get_bind(), checkfirst=True)
        c = db.get(Component, comp_id)
        if not c:
            raise BusinessError("Không tìm thấy linh kiện.", 404)
        if c.available_qty < body.quantity:
            raise BusinessError("Số lượng linh kiện tồn kho không đủ.")
        asset = db.get(Asset, body.asset_id)
        if not asset:
            raise BusinessError("Không tìm thấy tài sản.", 404)
        if asset.status == "archived":
            raise BusinessError("Không thể lắp linh kiện vào tài sản đã thanh lý.")
        res = db.execute(
            text("UPDATE component SET available_qty = available_qty - :qty WHERE id = :cid AND available_qty >= :qty"),
            {"qty": body.quantity, "cid": comp_id},
        )
        if res.rowcount == 0:
            raise BusinessError("Số lượng linh kiện tồn kho không đủ.", 409)
        db.add(ComponentInstall(component_id=c.id, asset_id=asset.id, quantity=body.quantity, installed_by=user.username))
        db.add(ComponentLog(component_id=c.id, action="install", quantity=body.quantity, asset_id=asset.id, note=body.note.strip(), actor=user.username))
        db.commit()
        return {"ok": True}
    except BusinessError:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise BusinessError(f"Lỗi lắp linh kiện: {exc}", 400)


@router.post("/components/installs/{install_id}/uninstall")
def uninstall_component(install_id: int, body: ComponentUninstall | None = None, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    inst = db.get(ComponentInstall, install_id)
    if not inst:
        raise BusinessError("Không tìm thấy bản ghi lắp đặt.", 404)
    qty = body.quantity if (body and body.quantity is not None) else inst.quantity
    if qty <= 0 or qty > inst.quantity:
        raise BusinessError("Số lượng tháo không hợp lệ.")
    c = db.get(Component, inst.component_id)
    if c:
        c.available_qty += qty
    ComponentLog.__table__.create(bind=db.get_bind(), checkfirst=True)
    note = (body.note.strip() if body and body.note else "") or "Tháo linh kiện về kho"
    db.add(ComponentLog(component_id=inst.component_id, action="uninstall", quantity=qty, asset_id=inst.asset_id, note=note, actor=user.username))
    if qty == inst.quantity:
        db.delete(inst)
    else:
        inst.quantity -= qty
    db.commit()
    return {"ok": True}


@router.post("/components/{comp_id}/restock")
def restock_component(comp_id: int, body: ComponentRestock, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    _ensure_component_columns(db)
    ComponentLog.__table__.create(bind=db.get_bind(), checkfirst=True)
    c = db.get(Component, comp_id)
    if not c:
        raise BusinessError("Không tìm thấy linh kiện.", 404)
    c.total_qty += body.quantity
    c.available_qty += body.quantity
    db.add(ComponentLog(component_id=c.id, action="in", quantity=body.quantity, asset_id=None, note=body.note.strip() or "Nhập thêm kho", actor=user.username))
    db.commit()
    return {"ok": True}


@router.get("/components/logs")
def list_component_logs(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    try:
        _ensure_component_columns(db)
        ComponentLog.__table__.create(bind=db.get_bind(), checkfirst=True)
        for col_def in ["quantity INT DEFAULT 1", "asset_id INT NULL", "note VARCHAR(255) DEFAULT ''", "actor VARCHAR(64) DEFAULT ''", "created_at DATETIME NULL"]:
            try:
                db.execute(text(f"ALTER TABLE component_log ADD COLUMN {col_def}"))
                db.commit()
            except Exception:
                db.rollback()
        logs = db.query(ComponentLog).order_by(ComponentLog.id.desc()).limit(200).all()
        comps = {c.id: c.name for c in db.query(Component).all()}
        assets = {a.id: a for a in db.query(Asset).all()}
        return [
            {
                "id": l.id,
                "component_name": comps.get(l.component_id, ""),
                "action": l.action,
                "quantity": l.quantity,
                "asset_tag": assets[l.asset_id].asset_tag if l.asset_id and l.asset_id in assets else "",
                "note": l.note,
                "actor": l.actor,
                "created_at": l.created_at.isoformat() if l.created_at else "",
            }
            for l in logs
        ]
    except Exception as exc:
        raise BusinessError(f"Lỗi tải lịch sử linh kiện: {exc}", 400)


@router.get("/consumables")
def list_consumables(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    Consumable.__table__.create(bind=db.get_bind(), checkfirst=True)
    for col_def in ["unit VARCHAR(64) DEFAULT 'Cái'", "quantity INT DEFAULT 0", "min_threshold INT DEFAULT 5", "created_at DATETIME NULL"]:
        try:
            db.execute(text(f"ALTER TABLE consumable ADD COLUMN {col_def}"))
            db.commit()
        except Exception:
            db.rollback()
    return [
        {"id": x.id, "name": x.name, "unit": x.unit, "quantity": x.quantity, "min_threshold": x.min_threshold}
        for x in db.query(Consumable).order_by(Consumable.id.desc()).all()
    ]


@router.post("/consumables", status_code=201)
def create_consumable(body: WarehouseItemCreate, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    Consumable.__table__.create(bind=db.get_bind(), checkfirst=True)
    ConsumableLog.__table__.create(bind=db.get_bind(), checkfirst=True)
    x = Consumable(name=body.name.strip(), unit=body.unit.strip(), quantity=body.quantity, min_threshold=body.min_threshold)
    db.add(x)
    db.flush()
    if body.quantity > 0:
        db.add(ConsumableLog(consumable_id=x.id, action="in", quantity=body.quantity, balance_after=body.quantity, note="Khởi tạo tồn kho", actor=user.username))
    db.commit()
    return {"id": x.id}


class ConsumableAdjust(BaseModel):
    action: str = Field(..., pattern="^(in|out)$")
    quantity: int = Field(..., gt=0)
    recipient: str = ""
    note: str = ""


@router.post("/consumables/{item_id}/adjust")
def adjust_consumable(item_id: int, body: ConsumableAdjust, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    Consumable.__table__.create(bind=db.get_bind(), checkfirst=True)
    ConsumableLog.__table__.create(bind=db.get_bind(), checkfirst=True)
    for col_def in [
        "quantity INT DEFAULT 0",
        "balance_after INT DEFAULT 0",
        "recipient VARCHAR(120) DEFAULT ''",
        "receipt_status VARCHAR(24) DEFAULT 'received'",
        "note VARCHAR(255) DEFAULT ''",
        "actor VARCHAR(64) DEFAULT ''",
        "created_at DATETIME NULL",
    ]:
        try:
            db.execute(text(f"ALTER TABLE consumable_log ADD COLUMN {col_def}"))
            db.commit()
        except Exception:
            db.rollback()
    try:
        cols = db.execute(text("SHOW COLUMNS FROM consumable_log")).fetchall()
        known = {"id", "consumable_id", "action", "quantity", "balance_after", "recipient", "receipt_status", "note", "actor", "created_at"}
        for col_name, col_type, is_null, _key, default_val, extra in cols:
            if is_null == "NO" and default_val is None and "auto_increment" not in (extra or "") and col_name not in known:
                try:
                    db.execute(text(f"ALTER TABLE consumable_log MODIFY COLUMN `{col_name}` {col_type} NULL"))
                    db.commit()
                except Exception:
                    db.rollback()
    except Exception:
        db.rollback()
    x = db.get(Consumable, item_id)
    if not x:
        raise BusinessError("Không tìm thấy vật tư tiêu hao.", 404)
    if body.action == "out":
        res = db.execute(
            text("UPDATE consumable SET quantity = quantity - :qty WHERE id = :iid AND quantity >= :qty"),
            {"qty": body.quantity, "iid": item_id},
        )
        if res.rowcount == 0:
            raise BusinessError("Số lượng xuất vượt quá tồn kho hiện tại.", 409)
        db.refresh(x)
    else:
        x.quantity += body.quantity
    try:
        db.add(ConsumableLog(
            consumable_id=x.id,
            action=body.action,
            quantity=body.quantity,
            balance_after=x.quantity,
            recipient=body.recipient.strip(),
            receipt_status="pending" if body.action == "out" else "received",
            note=body.note.strip(),
            actor=user.username,
        ))
        db.commit()
        return {"ok": True, "quantity": x.quantity}
    except Exception as exc:
        db.rollback()
        raise BusinessError(f"Lỗi xuất/nhập vật tư: {exc}", 400)


@router.get("/consumables/logs")
def list_consumable_logs(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    Consumable.__table__.create(bind=db.get_bind(), checkfirst=True)
    ConsumableLog.__table__.create(bind=db.get_bind(), checkfirst=True)
    for col_def in [
        "quantity INT DEFAULT 0",
        "balance_after INT DEFAULT 0",
        "recipient VARCHAR(120) DEFAULT ''",
        "receipt_status VARCHAR(24) DEFAULT 'received'",
        "note VARCHAR(255) DEFAULT ''",
        "actor VARCHAR(64) DEFAULT ''",
        "created_at DATETIME NULL",
    ]:
        try:
            db.execute(text(f"ALTER TABLE consumable_log ADD COLUMN {col_def}"))
            db.commit()
        except Exception:
            db.rollback()
    try:
        cols = db.execute(text("SHOW COLUMNS FROM consumable_log")).fetchall()
        known = {"id", "consumable_id", "action", "quantity", "balance_after", "recipient", "receipt_status", "note", "actor", "created_at"}
        for col_name, col_type, is_null, _key, default_val, extra in cols:
            if is_null == "NO" and default_val is None and "auto_increment" not in (extra or "") and col_name not in known:
                try:
                    db.execute(text(f"ALTER TABLE consumable_log MODIFY COLUMN `{col_name}` {col_type} NULL"))
                    db.commit()
                except Exception:
                    db.rollback()
    except Exception:
        db.rollback()
    logs = db.query(ConsumableLog).order_by(ConsumableLog.id.desc()).limit(200).all()
    items = {c.id: c.name for c in db.query(Consumable).all()}
    return [
        {
            "id": l.id,
            "consumable_id": l.consumable_id,
            "consumable_name": items.get(l.consumable_id, ""),
            "action": l.action,
            "quantity": l.quantity,
            "balance_after": l.balance_after,
            "recipient": l.recipient,
            "receipt_status": l.receipt_status,
            "note": l.note,
            "voucher_code": f"{ {'in': 'NK', 'out': 'XK', 'return': 'TH', 'adjust': 'DC', 'stocktake': 'KK', 'repair_done': 'PT', 'dispose_damaged': 'TL'}.get(l.action, 'GD') }-{l.id:04d}",
            "actor": l.actor,
            "created_at": l.created_at.isoformat() if l.created_at else "",
        }
        for l in logs
    ]


@router.get("/furniture/{batch_id}/holdings")
def list_furniture_holdings(batch_id: int, user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    _ensure_furniture_tables(db)
    b = db.get(FurnitureBatch, batch_id)
    if not b:
        raise BusinessError("Không tìm thấy lô nội thất.", 404)
    logs = db.query(FurnitureLog).filter(FurnitureLog.batch_id == batch_id).order_by(FurnitureLog.id.asc()).all()
    emps = {e.id: e.full_name for e in db.query(Employee).all()}
    held = {}
    for l in logs:
        key = (l.employee_id or 0, l.location_name or b.location_name or "")
        if key not in held:
            held[key] = {
                "employee_id": l.employee_id,
                "employee_name": emps.get(l.employee_id, "") if l.employee_id else "",
                "location_name": l.location_name or b.location_name or "",
                "quantity": 0,
                "voucher_code": "",
                "last_at": "",
            }
        if l.action == "out":
            held[key]["quantity"] += l.quantity
            held[key]["voucher_code"] = f"XK-{l.id:04d}"
            held[key]["last_at"] = l.created_at.isoformat() if l.created_at else ""
        elif l.action == "return":
            held[key]["quantity"] = max(0, held[key]["quantity"] - l.quantity)
    return [v for v in held.values() if v["quantity"] > 0]


@router.post("/consumables/logs/{log_id}/confirm")
def confirm_consumable_receipt(log_id: int, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    log = db.get(ConsumableLog, log_id)
    if not log:
        raise BusinessError("Không tìm thấy bản ghi lịch sử.", 404)
    log.receipt_status = "received"
    db.commit()
    return {"ok": True}


class ImportPreviewPayload(BaseModel):
    filename: str
    content_base64: str


@router.get("/assets/import/template")
def download_import_template(user: User = Depends(require_perm(ASSET_WRITE))):
    csv_text = "\ufeffTên tài sản,Serial,Ghi chú\nLaptop Dell Latitude 5440,SN-DEMO-001,Nhập kho mới\nMàn hình Dell 24 inch,SN-DEMO-002,\n"
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="mau-nhap-tai-san.csv"'},
    )


@router.post("/assets/import/preview")
def preview_import_file(
    body: ImportPreviewPayload,
    user: User = Depends(require_perm(ASSET_WRITE)),
    db: Session = Depends(get_db),
):
    import base64, csv, io
    content = base64.b64decode(body.content_base64)
    fname = body.filename or "upload"
    raw_rows = []
    if fname.lower().endswith(".xlsx"):
        try:
            import zipfile, xml.etree.ElementTree as ET
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                shared = []
                if "xl/sharedStrings.xml" in zf.namelist():
                    root_ss = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                    for si in root_ss.iter():
                        if si.tag.endswith("}si"):
                            shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")))
                sheet_names = [n for n in sorted(zf.namelist()) if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
                best_rows = []
                for sname in sheet_names:
                    root_sh = ET.fromstring(zf.read(sname))
                    s_rows = []
                    for row_el in root_sh.iter():
                        if not row_el.tag.endswith("}row"):
                            continue
                        vals = []
                        for c_el in row_el:
                            if not c_el.tag.endswith("}c"):
                                continue
                            t_attr = c_el.attrib.get("t", "")
                            v_el = next((ch for ch in c_el if ch.tag.endswith("}v")), None)
                            is_el = next((ch for ch in c_el if ch.tag.endswith("}is")), None)
                            val = ""
                            if t_attr == "s" and v_el is not None and v_el.text and v_el.text.isdigit():
                                si_i = int(v_el.text)
                                val = shared[si_i] if si_i < len(shared) else ""
                            elif t_attr == "inlineStr" and is_el is not None:
                                val = "".join(t.text or "" for t in is_el.iter() if t.tag.endswith("}t"))
                            elif v_el is not None and v_el.text:
                                val = v_el.text
                            vals.append(val.strip())
                        if any(vals):
                            s_rows.append(vals)
                    hdr_i = next((i for i, r in enumerate(s_rows) if any("tên tài sản" in c.lower() for c in r) and any("serial" in c.lower() or "hãng" in c.lower() or "model" in c.lower() for c in r)), None)
                    if hdr_i is not None:
                        hdr = [c.lower() for c in s_rows[hdr_i]]
                        ni = next((i for i, c in enumerate(hdr) if "tên tài sản" in c), 0)
                        si = next((i for i, c in enumerate(hdr) if "serial" in c), 1)
                        gi = next((i for i, c in enumerate(hdr) if "ghi chú" in c or "mô tả" in c), 2)
                        best_rows = [[r[ni] if ni < len(r) else "", r[si] if si < len(r) else "", r[gi] if gi < len(r) else ""] for r in s_rows[hdr_i + 1:]]
                        break
                raw_rows = best_rows or []
        except Exception as exc:
            raise BusinessError(f"Không đọc được file Excel: {exc}", 400)
    else:
        text_data = content.decode("utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(text_data))
        csv_rows = [ [c.strip() for c in r] for r in reader if any(c.strip() for c in r) ]
        if csv_rows:
            hdr = [c.lower() for c in csv_rows[0]]
            ni = next((i for i, c in enumerate(hdr) if c in ("name", "ten", "tên", "tên tài sản", "ten_tai_san")), 0)
            si = next((i for i, c in enumerate(hdr) if "serial" in c or "seri" in c), 1)
            gi = next((i for i, c in enumerate(hdr) if any(k in c for k in ("ghi chú", "ghi_chu", "note", "mô tả", "brand_model", "location"))), 2)
            for vals in csv_rows[1:]:
                raw_rows.append([
                    vals[ni] if ni < len(vals) else "",
                    vals[si] if si < len(vals) else "",
                    vals[gi] if gi < len(vals) else "",
                ])

    existing_sns = {
        a.serial_number.strip().lower()
        for a in db.query(Asset).filter(Asset.serial_number.isnot(None)).all()
        if a.serial_number
    }
    seen_sns = set()
    out_rows = []
    valid_count = 0
    error_count = 0
    for idx, vals in enumerate(raw_rows, start=1):
        name = vals[0] if len(vals) > 0 else ""
        sn = vals[1] if len(vals) > 1 else ""
        notes = vals[2] if len(vals) > 2 else ""
        if (not name and not sn and not notes) or name.lower().startswith("tổng"):
            continue
        err = ""
        if not name:
            err = "Thiếu tên tài sản"
        elif sn:
            sn_low = sn.lower()
            if sn_low in seen_sns:
                err = "Trùng serial trong tệp"
            elif sn_low in existing_sns:
                err = "Serial đã tồn tại trong hệ thống"
            else:
                seen_sns.add(sn_low)
        if err:
            error_count += 1
        else:
            valid_count += 1
        out_rows.append({
            "row_num": idx,
            "name": name,
            "serial_number": sn,
            "notes": notes,
            "status": "error" if err else "ok",
            "error": err,
        })
    return {
        "filename": fname,
        "total": len(out_rows),
        "valid_count": valid_count,
        "error_count": error_count,
        "rows": out_rows,
    }


@router.post("/assets/import", status_code=201)
def import_assets_batch(body: AssetImportBatch, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    try:
        created = []
        seq = db.query(Asset).count() + 1
        for row in body.rows:
            while True:
                tag = f"TS-{seq:06d}"
                seq += 1
                if not db.query(Asset).filter(Asset.asset_tag == tag).first():
                    break
            sn = row.serial_number.strip() or None
            if sn and db.query(Asset).filter(Asset.serial_number == sn).first():
                continue
            a = Asset(
                asset_tag=tag,
                name=row.name.strip(),
                serial_number=sn,
                status="ready",
                notes=row.notes.strip(),
            )
            db.add(a)
            db.flush()
            db.add(CustodyLog(
                asset_id=a.id,
                action="create",
                from_status=None,
                to_status="ready",
                note="Nhập từ tệp hàng loạt",
                actor_id=user.id,
            ))
            created.append(tag)
        db.commit()
        return {"created_count": len(created), "tags": created}
    except Exception as exc:
        db.rollback()
        raise BusinessError(f"Lỗi nhập tài sản: {exc}", 400)


@router.post("/stocktakes/{stocktake_id}/discrepancies/{item_id}/resolve")
def resolve_discrepancy(
    stocktake_id: int,
    item_id: int,
    body: DiscrepancyResolve,
    user: User = Depends(require_perm(ASSET_WRITE)),
    db: Session = Depends(get_db),
):
    s = db.get(Stocktake, stocktake_id)
    item = db.get(StocktakeItem, item_id)
    if not s or not item or item.stocktake_id != s.id:
        raise BusinessError("Không tìm thấy chênh lệch.", 404)
    if body.update_location and item.scanned_location_id:
        asset = db.get(Asset, item.asset_id)
        if asset:
            old_loc = asset.assigned_location_id
            asset.assigned_location_id = item.scanned_location_id
            db.add(CustodyLog(
                asset_id=asset.id,
                action="update",
                from_status=asset.status,
                to_status=asset.status,
                location_id=item.scanned_location_id,
                note=f"Cập nhật vị trí sau kiểm kê {s.code} (từ vị trí #{old_loc})",
                actor_id=user.id,
            ))
    item.resolution = body.resolution.strip()
    item.resolved_by = user.username
    item.resolved_at = datetime.utcnow()
    unresolved = (
        db.query(StocktakeItem)
        .filter(
            StocktakeItem.stocktake_id == s.id,
            StocktakeItem.discrepancy_type.isnot(None),
            StocktakeItem.resolved_at.is_(None),
        )
        .count()
    )
    if s.status == "closed" and unresolved == 0:
        s.status = "completed"
    db.commit()
    return {"ok": True, "status": s.status}


# ---------- Disposals (NV-2.2.4) ----------


@router.get("/disposals")
def list_disposals(
    user: User = Depends(require_perm(VIEW_ALL)),
    db: Session = Depends(get_db),
):
    rows = db.query(Disposal).order_by(Disposal.id.desc()).all()
    asset_ids = [r.asset_id for r in rows]
    assets = {a.id: a for a in db.query(Asset).filter(Asset.id.in_(asset_ids)).all()} if asset_ids else {}
    return [
        {
            "id": r.id,
            "code": r.code,
            "asset_id": r.asset_id,
            "asset_tag": assets[r.asset_id].asset_tag if r.asset_id in assets else "",
            "asset_name": assets[r.asset_id].name if r.asset_id in assets else "",
            "disposal_date": r.disposal_date,
            "reason": r.reason,
            "method": r.method,
            "recovery_value": r.recovery_value,
            "notes": r.notes,
            "state": r.state,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat(),
            "decided_by": r.decided_by,
        }
        for r in rows
    ]


@router.post("/disposals", status_code=201)
def create_disposal(
    body: DisposalCreate,
    user: User = Depends(require_perm(ASSET_STATUS)),
    db: Session = Depends(get_db),
):
    asset = db.get(Asset, body.asset_id)
    if not asset:
        raise BusinessError("Không tìm thấy tài sản.", 404)
    if asset.status == "disposed":
        raise BusinessError("Tài sản đã thanh lý nên không thể lập phiếu mới.")
    count = db.query(Disposal).count() + 1
    d = Disposal(
        code=f"TL-2026-{count:03d}",
        asset_id=asset.id,
        disposal_date=body.disposal_date.strip(),
        reason=body.reason.strip(),
        method=body.method.strip(),
        recovery_value=body.recovery_value,
        notes=body.notes.strip(),
        state="pending",
        created_by=user.username,
    )
    db.add(d)
    db.commit()
    return {"id": d.id, "code": d.code}


@router.post("/disposals/{disposal_id}/approve")
def approve_disposal(
    disposal_id: int,
    user: User = Depends(require_perm(ASSET_STATUS)),
    db: Session = Depends(get_db),
):
    d = db.get(Disposal, disposal_id)
    if not d:
        raise BusinessError("Không tìm thấy phiếu thanh lý.", 404)
    if getattr(d, "requester_id", None) == user.id or getattr(d, "created_by", None) == user.username:
        raise BusinessError("Không được tự duyệt phiếu của chính mình.", 403)
    if d.state != "pending":
        raise BusinessError("Phiếu thanh lý đã được xử lý.", 409)
    asset = db.get(Asset, d.asset_id)
    if not asset:
        raise BusinessError("Không tìm thấy tài sản.", 404)
    custody.change_status(
        db,
        asset,
        actor=user,
        new_status="archived",
        note=f"Duyệt thanh lý {d.code} ({d.method}): {d.reason}",
    )
    d.state = "approved"
    d.decided_by = user.username
    d.decided_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


# ---------- Kho phụ trợ: Phụ kiện, Linh kiện, Vật tư tiêu hao, Nhập tệp ----------


class WarehouseItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    category_name: str = "Chung"
    serial_number: str = ""
    unit: str = "Cái"
    quantity: int = 1
    min_threshold: int = 5


class AssetImportRow(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    serial_number: str = ""
    notes: str = ""


class AssetImportBatch(BaseModel):
    rows: list[AssetImportRow] = Field(..., min_length=1)


@router.post("/disposals/{disposal_id}/reject")
def reject_disposal(
    disposal_id: int,
    user: User = Depends(require_perm(ASSET_STATUS)),
    db: Session = Depends(get_db),
):
    d = db.get(Disposal, disposal_id)
    if not d:
        raise BusinessError("Không tìm thấy phiếu thanh lý.", 404)
    if getattr(d, "requester_id", None) == user.id or getattr(d, "created_by", None) == user.username:
        raise BusinessError("Không được tự duyệt phiếu của chính mình.", 403)
    if d.state != "pending":
        raise BusinessError("Phiếu thanh lý đã được xử lý.", 409)
    d.state = "rejected"
    d.decided_by = user.username
    d.decided_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


# ---------- Kho phụ trợ: Phụ kiện, Linh kiện, Vật tư tiêu hao, Nhập tệp ----------


class WarehouseItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    category_name: str = "Chung"
    serial_number: str = ""
    unit: str = "Cái"
    quantity: int = 1
    min_threshold: int = 5


class AssetImportRow(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    serial_number: str = ""
    notes: str = ""


class AssetImportBatch(BaseModel):
    rows: list[AssetImportRow] = Field(..., min_length=1)


# ---------- Terms of Use (NV-2.3.3) & Handovers (NV-2.3.1, NV-2.3.2) ----------


@router.get("/terms")
def list_terms(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    TermsOfUse.__table__.create(bind=db.get_bind(), checkfirst=True)
    if db.query(TermsOfUse).count() == 0:
        db.add(TermsOfUse(
            title="Điều khoản sử dụng tài sản công ty",
            category_id=None,
            version=1,
            content="Nhân viên có trách nhiệm bảo quản, sử dụng đúng mục đích và hoàn trả tài sản khi kết thúc công việc.",
            created_by="system",
        ))
        db.commit()
    rows = db.query(TermsOfUse).order_by(TermsOfUse.id.desc()).all()
    return [
        {
            "id": t.id,
            "title": t.title,
            "category_id": t.category_id,
            "version": t.version,
            "content": t.content,
            "created_by": t.created_by,
            "created_at": t.created_at.isoformat(),
        }
        for t in rows
    ]


@router.post("/terms", status_code=201)
def create_terms(
    body: TermsCreate,
    user: User = Depends(require_perm(ASSET_WRITE)),
    db: Session = Depends(get_db),
):
    latest = (
        db.query(TermsOfUse)
        .filter(TermsOfUse.category_id == body.category_id)
        .order_by(TermsOfUse.version.desc())
        .first()
    )
    version = (latest.version + 1) if latest else 1
    t = TermsOfUse(
        title=body.title.strip(),
        category_id=body.category_id,
        version=version,
        content=body.content.strip(),
        created_by=user.username,
    )
    db.add(t)
    db.commit()
    return {"id": t.id, "version": t.version}


@router.get("/handovers")
def list_handovers(
    mine: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Handover).order_by(Handover.id.desc())
    if mine or not has_permission(user.role, VIEW_ALL):
        if not user.employee_id:
            return []
        q = q.filter(Handover.employee_id == user.employee_id)
    rows = q.all()
    emp_ids = [r.employee_id for r in rows]
    emps = {e.id: e for e in db.query(Employee).filter(Employee.id.in_(emp_ids)).all()} if emp_ids else {}
    return [
        {
            "id": r.id,
            "code": r.code,
            "kind": r.kind,
            "employee_id": r.employee_id,
            "employee_name": emps[r.employee_id].full_name if r.employee_id in emps else "",
            "assets": json.loads(r.asset_ids_json or "[]"),
            "terms_title": r.terms_title,
            "terms_version": r.terms_version,
            "terms_content": r.terms_content,
            "notes": r.notes,
            "status": r.status,
            "reject_reason": r.reject_reason,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat(),
            "signed_by": r.signed_by,
            "signed_at": r.signed_at.isoformat() if r.signed_at else None,
            "signer_ip": r.signer_ip,
        }
        for r in rows
    ]


@router.post("/handovers", status_code=201)
def create_handover(
    body: HandoverCreate,
    user: User = Depends(require_perm(ASSET_CUSTODY)),
    db: Session = Depends(get_db),
):
    emp = db.get(Employee, body.employee_id)
    if not emp:
        raise BusinessError("Không tìm thấy nhân viên.", 404)
    assets = db.query(Asset).filter(Asset.id.in_(body.asset_ids)).all()
    if not assets:
        raise BusinessError("Không tìm thấy tài sản để lập biên bản.")

    cat_ids = [a.category_id for a in assets if a.category_id]
    terms = None
    if cat_ids:
        terms = (
            db.query(TermsOfUse)
            .filter(TermsOfUse.category_id.in_(cat_ids))
            .order_by(TermsOfUse.version.desc())
            .first()
        )
    if not terms:
        terms = db.query(TermsOfUse).order_by(TermsOfUse.id.desc()).first()

    snapshot = [
        {"id": a.id, "asset_tag": a.asset_tag, "name": a.name, "serial_number": a.serial_number}
        for a in assets
    ]
    count = db.query(Handover).count() + 1
    h = Handover(
        code=f"BB-2026-{count:03d}",
        kind=body.kind,
        employee_id=emp.id,
        asset_ids_json=json.dumps(snapshot, ensure_ascii=False),
        terms_title=terms.title if terms else "Điều khoản sử dụng tài sản công ty",
        terms_version=terms.version if terms else 1,
        terms_content=terms.content if terms else "Nhân viên có trách nhiệm bảo quản tài sản được giao.",
        notes=body.notes.strip(),
        status="pending",
        created_by=user.username,
    )
    db.add(h)
    db.commit()
    return {"id": h.id, "code": h.code}


@router.post("/handovers/{handover_id}/sign")
def sign_handover(
    handover_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    h = db.get(Handover, handover_id)
    if not h:
        raise BusinessError("Không tìm thấy biên bản.", 404)
    if h.status != "pending":
        raise BusinessError("Biên bản này không còn ở trạng thái chờ ký.")
    if not user.employee_id or user.employee_id != h.employee_id:
        raise BusinessError("Chỉ nhân viên có tên trong biên bản mới được ký xác nhận.", 403)
    h.status = "signed"
    h.signed_by = user.username
    h.signed_at = datetime.utcnow()
    h.signer_ip = request.client.host if request.client else ""
    for a in json.loads(h.asset_ids_json or "[]"):
        if a.get("id"):
            asset = db.get(Asset, a["id"])
            if asset:
                db.add(CustodyLog(
                    asset_id=asset.id,
                    action="handover_sign",
                    from_status=asset.status,
                    to_status=asset.status,
                    employee_id=h.employee_id,
                    note=f"Nhân viên ký xác nhận biên bản {h.code}",
                    actor_id=user.id,
                ))
    db.commit()
    return {"ok": True}


# ---------- Kho phụ trợ: Phụ kiện, Linh kiện, Vật tư tiêu hao, Nhập tệp ----------


class WarehouseItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    category_name: str = "Chung"
    serial_number: str = ""
    unit: str = "Cái"
    quantity: int = 1
    min_threshold: int = 5


class AssetImportRow(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    serial_number: str = ""
    notes: str = ""


class AssetImportBatch(BaseModel):
    rows: list[AssetImportRow] = Field(..., min_length=1)


@router.post("/handovers/{handover_id}/reject")
def reject_handover(
    handover_id: int,
    body: HandoverReject,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    h = db.get(Handover, handover_id)
    if not h:
        raise BusinessError("Không tìm thấy biên bản.", 404)
    if h.status != "pending":
        raise BusinessError("Biên bản này không còn ở trạng thái chờ ký.")
    if not user.employee_id or user.employee_id != h.employee_id:
        raise BusinessError("Chỉ nhân viên có tên trong biên bản mới được từ chối.", 403)
    h.status = "rejected"
    h.reject_reason = body.reason.strip()
    for a in json.loads(h.asset_ids_json or "[]"):
        if a.get("id"):
            asset = db.get(Asset, a["id"])
            if asset:
                db.add(CustodyLog(
                    asset_id=asset.id,
                    action="handover_reject",
                    from_status=asset.status,
                    to_status=asset.status,
                    employee_id=h.employee_id,
                    note=f"Nhân viên từ chối biên bản {h.code}: {h.reject_reason}",
                    actor_id=user.id,
                ))
    db.commit()
    return {"ok": True}


# ---------- Kho phụ trợ: Phụ kiện, Linh kiện, Vật tư tiêu hao, Nhập tệp ----------


class WarehouseItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    category_name: str = "Chung"
    serial_number: str = ""
    unit: str = "Cái"
    quantity: int = 1
    min_threshold: int = 5


class AssetImportRow(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    serial_number: str = ""
    notes: str = ""


class AssetImportBatch(BaseModel):
    rows: list[AssetImportRow] = Field(..., min_length=1)


# ---------- Checkout Requests & Reservation ----------


@router.get("/checkout-requests/recipients")
def list_checkout_recipients(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Tự động nối các tài khoản active chưa có hồ sơ nhân viên để luôn chọn được khi cấp phát
    unlinked_users = db.query(User).filter(User.status == "active", User.employee_id.is_(None)).all()
    for u in unlinked_users:
        emp = db.query(Employee).filter(Employee.code == u.username).first()
        if not emp:
            emp = Employee(
                full_name=u.full_name or u.username,
                code=u.username,
                email=f"{u.username}@local",
                department="",
            )
            db.add(emp)
            db.flush()
        u.employee_id = emp.id
    if unlinked_users:
        db.commit()
    emps = db.query(Employee).order_by(Employee.full_name.asc()).all()
    return [
        {
            "id": e.id,
            "full_name": e.full_name,
            "label": f"{e.full_name} ({e.code or e.department or 'NV'})",
        }
        for e in emps
    ]


@router.get("/checkout-requests")
def list_checkout_requests(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    CheckoutRequest.__table__.create(bind=db.get_bind(), checkfirst=True)
    q = db.query(CheckoutRequest).order_by(CheckoutRequest.id.desc())
    if not has_permission(user.role, VIEW_ALL):
        if not user.employee_id:
            return []
        q = q.filter(CheckoutRequest.employee_id == user.employee_id)
    rows = q.all()
    asset_ids = [r.asset_id for r in rows]
    emp_ids = [r.employee_id for r in rows]
    assets = {a.id: a for a in db.query(Asset).filter(Asset.id.in_(asset_ids)).all()} if asset_ids else {}
    emps = {e.id: e for e in db.query(Employee).filter(Employee.id.in_(emp_ids)).all()} if emp_ids else {}
    return [
        {
            "id": r.id,
            "code": r.code,
            "asset_id": r.asset_id,
            "asset_tag": assets[r.asset_id].asset_tag if r.asset_id in assets else "",
            "asset_name": assets[r.asset_id].name if r.asset_id in assets else "",
            "employee_id": r.employee_id,
            "employee_name": emps[r.employee_id].full_name if r.employee_id in emps else "",
            "created_at": (r.created_at.isoformat() if getattr(r, "created_at", None) else (r.requested_at.isoformat() if getattr(r, "requested_at", None) else None)),
            "reason": r.reason,
            "status": r.status,
            "reject_reason": r.reject_reason,
            "requested_by": r.requested_by,
            "requested_at": r.requested_at.isoformat(),
            "decided_by": r.decided_by,
        }
        for r in rows
    ]


@router.post("/checkout-requests", status_code=201)
def create_checkout_request(
    body: CheckoutRequestCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    CheckoutRequest.__table__.create(bind=db.get_bind(), checkfirst=True)
    asset = db.get(Asset, body.asset_id)
    if not asset:
        raise BusinessError("Không tìm thấy tài sản.", 404)
    if asset.status != "ready":
        raise BusinessError("Chỉ tài sản ở trạng thái Sẵn sàng cấp phát mới có thể yêu cầu cấp phát.")
    existing = (
        db.query(CheckoutRequest)
        .filter(CheckoutRequest.asset_id == asset.id, CheckoutRequest.status == "pending")
        .first()
    )
    if existing:
        raise BusinessError(f"Tài sản đang được giữ chỗ cho yêu cầu {existing.code}.")
    emp = db.get(Employee, body.employee_id)
    if not emp:
        raise BusinessError("Không tìm thấy nhân viên.", 404)

    if asset.status != "ready":
        raise BusinessError(
            f"Chỉ cấp phát được tài sản đang Sẵn sàng cấp phát. Tài sản {asset.asset_tag} đang ở trạng thái {asset.status}.",
            409,
        )
    try:
        count = db.query(CheckoutRequest).count() + 1
        req = CheckoutRequest(
            code=f"YC-2026-{count:03d}",
            asset_id=asset.id,
            employee_id=emp.id,
            reason=body.reason.strip(),
            status="pending",
            requested_by=user.username,
        )
        db.add(req)
        db.flush()
        db.add(CustodyLog(
            asset_id=asset.id,
            action="reserve",
            from_status=asset.status,
            to_status=asset.status,
            employee_id=emp.id,
            note=f"Giữ chỗ chờ duyệt cấp phát ({req.code}): {req.reason}",
            actor_id=user.id,
        ))
        db.commit()
        return {"id": req.id, "code": req.code}
    except Exception as exc:
        db.rollback()
        raise BusinessError(f"Không thể tạo yêu cầu: {exc}", 400)


@router.post("/checkout-requests/{req_id}/approve")
def approve_checkout_request(
    req_id: int,
    user: User = Depends(require_perm(ASSET_CUSTODY)),
    db: Session = Depends(get_db),
):
    Handover.__table__.create(bind=db.get_bind(), checkfirst=True)
    TermsOfUse.__table__.create(bind=db.get_bind(), checkfirst=True)
    for col_def in [
        "kind VARCHAR(24) NOT NULL DEFAULT 'issue'",
        "asset_ids_json TEXT",
        "terms_title VARCHAR(200) DEFAULT ''",
        "terms_version INT DEFAULT 1",
        "terms_content TEXT",
        "notes VARCHAR(500) DEFAULT ''",
        "status VARCHAR(24) DEFAULT 'pending'",
        "reject_reason VARCHAR(500) DEFAULT ''",
        "created_by VARCHAR(64) DEFAULT ''",
        "signed_by VARCHAR(64) NULL",
        "signed_at DATETIME NULL",
        "signer_ip VARCHAR(64) NULL",
    ]:
        try:
            db.execute(text(f"ALTER TABLE handover ADD COLUMN {col_def}"))
            db.commit()
        except Exception:
            db.rollback()
    try:
        cols = db.execute(text("SHOW COLUMNS FROM handover")).fetchall()
        known = {"id", "code", "kind", "employee_id", "asset_ids_json", "terms_title", "terms_version", "terms_content", "notes", "status", "reject_reason", "created_by", "created_at", "signed_by", "signed_at", "signer_ip"}
        for col_name, col_type, is_null, _key, default_val, extra in cols:
            if is_null == "NO" and default_val is None and "auto_increment" not in (extra or "") and col_name not in known:
                try:
                    db.execute(text(f"ALTER TABLE handover MODIFY COLUMN `{col_name}` {col_type} NULL"))
                    db.commit()
                except Exception:
                    db.rollback()
    except Exception:
        db.rollback()
    req = db.get(CheckoutRequest, req_id)
    if not req:
        raise BusinessError("Không tìm thấy yêu cầu cấp phát.", 404)
    if getattr(req, "requester_id", None) == user.id or getattr(req, "created_by", None) == user.username:
        raise BusinessError("Không được tự duyệt phiếu của chính mình.", 403)
    if getattr(req, "requester_id", None) == user.id or getattr(req, "created_by", None) == user.username:
        raise BusinessError("Kh?ng ???c t? duy?t phi?u c?a ch?nh m?nh.", 403)
    if req.status != "pending":
        raise BusinessError("Yêu cầu này đã được xử lý.", 409)
    asset = db.get(Asset, req.asset_id)
    if not asset:
        raise BusinessError("Không tìm thấy tài sản.", 404)

    if asset.status != "ready":
        raise BusinessError(
            f"Chỉ cấp phát được tài sản đang Sẵn sàng cấp phát. Tài sản {asset.asset_tag} đang ở trạng thái {asset.status}.",
            409,
        )
    try:
        custody.checkout(
            db,
            asset,
            actor=user,
            employee_id=req.employee_id,
            location_id=None,
            note=f"Duyệt yêu cầu cấp phát {req.code}",
        )
        req.status = "approved"
        req.decided_by = user.username
        req.decided_at = datetime.utcnow()

        terms = None
        if asset.category_id:
            terms = (
                db.query(TermsOfUse)
                .filter(TermsOfUse.category_id == asset.category_id)
                .order_by(TermsOfUse.version.desc())
                .first()
            )
        if not terms:
            terms = db.query(TermsOfUse).order_by(TermsOfUse.id.desc()).first()
        snapshot = [{"id": asset.id, "asset_tag": asset.asset_tag, "name": asset.name, "serial_number": asset.serial_number}]
        ho_count = db.query(Handover).count() + 1
        db.add(Handover(
            code=f"BB-2026-{ho_count:03d}",
            kind="issue",
            employee_id=req.employee_id,
            asset_ids_json=json.dumps(snapshot, ensure_ascii=False),
            terms_title=terms.title if terms else "Điều khoản sử dụng tài sản công ty",
            terms_version=terms.version if terms else 1,
            terms_content=terms.content if terms else "Nhân viên có trách nhiệm bảo quản tài sản được giao.",
            notes=f"Sinh từ yêu cầu {req.code}",
            status="pending",
            created_by=user.username,
        ))
        db.commit()
        return {"ok": True}
    except BusinessError:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise BusinessError(f"Lỗi duyệt cấp phát: {exc}", 400)


# ---------- Kho phụ trợ: Phụ kiện, Linh kiện, Vật tư tiêu hao, Nhập tệp ----------


class WarehouseItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    category_name: str = "Chung"
    serial_number: str = ""
    unit: str = "Cái"
    quantity: int = 1
    min_threshold: int = 5


class AssetImportRow(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    serial_number: str = ""
    notes: str = ""


class AssetImportBatch(BaseModel):
    rows: list[AssetImportRow] = Field(..., min_length=1)


@router.post("/checkout-requests/{req_id}/reject")
def reject_checkout_request(
    req_id: int,
    body: HandoverReject,
    user: User = Depends(require_perm(ASSET_CUSTODY)),
    db: Session = Depends(get_db),
):
    req = db.get(CheckoutRequest, req_id)
    if not req:
        raise BusinessError("Không tìm thấy yêu cầu cấp phát.", 404)
    if getattr(req, "requester_id", None) == user.id or getattr(req, "created_by", None) == user.username:
        raise BusinessError("Không được tự duyệt phiếu của chính mình.", 403)
    if req.status != "pending":
        raise BusinessError("Yêu cầu này đã được xử lý.", 409)
    asset = db.get(Asset, req.asset_id)
    req.status = "rejected"
    req.reject_reason = body.reason.strip()
    req.decided_by = user.username
    req.decided_at = datetime.utcnow()
    if asset:
        db.add(CustodyLog(
            asset_id=asset.id,
            action="unreserve",
            from_status=asset.status,
            to_status=asset.status,
            employee_id=req.employee_id,
            note=f"Từ chối yêu cầu cấp phát {req.code}: {req.reject_reason}",
            actor_id=user.id,
        ))
    db.commit()
    return {"ok": True}


# ---------- Kho phụ trợ: Phụ kiện, Linh kiện, Vật tư tiêu hao, Nhập tệp ----------


class WarehouseItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    category_name: str = "Chung"
    serial_number: str = ""
    unit: str = "Cái"
    quantity: int = 1
    min_threshold: int = 5


class AssetImportRow(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    serial_number: str = ""
    notes: str = ""


class AssetImportBatch(BaseModel):
    rows: list[AssetImportRow] = Field(..., min_length=1)


# ---------- Phụ kiện: Cấp, Thu hồi, Nhập thêm, Điều chỉnh, Nhật ký ----------


class AccessoryIssue(BaseModel):
    employee_id: int
    quantity: int = Field(1, gt=0)
    note: str = ""


class AccessoryReturn(BaseModel):
    quantity: int | None = None
    condition: str = Field(default="ok", pattern="^(ok|broken|lost)$")
    note: str = ""


class AccessoryAdjust(BaseModel):
    action: str = Field(..., pattern="^(in|adjust)$")
    quantity: int = Field(..., ge=0)
    note: str = ""


def _ensure_accessory_tables(db: Session):
    Accessory.__table__.create(bind=db.get_bind(), checkfirst=True)
    AccessoryHolding.__table__.create(bind=db.get_bind(), checkfirst=True)
    AccessoryLog.__table__.create(bind=db.get_bind(), checkfirst=True)
    for col_def in ["quantity INT DEFAULT 1", "employee_id INT NULL", "note VARCHAR(255) DEFAULT ''", "actor VARCHAR(64) DEFAULT ''", "created_at DATETIME NULL"]:
        try:
            db.execute(text(f"ALTER TABLE accessory_log ADD COLUMN {col_def}"))
            db.commit()
        except Exception:
            db.rollback()
    try:
        cols = db.execute(text("SHOW COLUMNS FROM accessory_log")).fetchall()
        known = {"id", "accessory_id", "action", "quantity", "employee_id", "note", "actor", "created_at"}
        for col_name, col_type, is_null, _key, default_val, extra in cols:
            if is_null == "NO" and default_val is None and "auto_increment" not in (extra or "") and col_name not in known:
                try:
                    db.execute(text(f"ALTER TABLE accessory_log MODIFY COLUMN `{col_name}` {col_type} NULL"))
                    db.commit()
                except Exception:
                    db.rollback()
    except Exception:
        db.rollback()


@router.get("/accessories/holdings")
def list_accessory_holdings(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _ensure_accessory_tables(db)
    q = db.query(AccessoryHolding).order_by(AccessoryHolding.id.desc())
    if not has_permission(user.role, VIEW_ALL):
        if not user.employee_id:
            return []
        q = q.filter(AccessoryHolding.employee_id == user.employee_id)
    rows = q.all()
    accs = {a.id: a for a in db.query(Accessory).all()}
    emps = {e.id: e for e in db.query(Employee).all()}
    return [
        {
            "id": r.id,
            "accessory_id": r.accessory_id,
            "accessory_name": accs[r.accessory_id].name if r.accessory_id in accs else "",
            "sku": (getattr(accs.get(r.accessory_id), "sku", None) or getattr(accs.get(r.accessory_id), "code", None) or ""),
            "batch_code": (getattr(r, "batch_code", None) or getattr(r, "lot_code", None) or getattr(accs.get(r.accessory_id), "batch_code", None) or ""),
            "serial_no": (getattr(r, "serial_no", None) or getattr(r, "serial_number", None) or ""),
            "employee_id": r.employee_id,
            "employee_name": emps[r.employee_id].full_name if r.employee_id in emps else "",
            "employee_status": (getattr(emps.get(r.employee_id), "status", None) or "active"),
            "quantity": r.quantity,
            "issued_by": r.issued_by,
            "issued_at": r.issued_at.isoformat() if r.issued_at else "",
        }
        for r in rows
    ]


@router.get("/accessories/logs")
def list_accessory_logs(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    try:
        _ensure_accessory_tables(db)
        logs = db.query(AccessoryLog).order_by(AccessoryLog.id.desc()).limit(200).all()
        accs = {a.id: a for a in db.query(Accessory).all()}
        emps = {e.id: e.full_name for e in db.query(Employee).all()}
        return [
            {
                "id": l.id,
                "accessory_name": accs[l.accessory_id].name if l.accessory_id in accs else "",
                "sku": (getattr(accs.get(l.accessory_id), "sku", None) or getattr(accs.get(l.accessory_id), "code", None) or ""),
                "batch_code": (getattr(accs.get(l.accessory_id), "batch_code", None) or getattr(accs.get(l.accessory_id), "lot_code", None) or ""),
                "serial_no": (getattr(accs.get(l.accessory_id), "serial_no", None) or getattr(accs.get(l.accessory_id), "serial_number", None) or ""),
                "action": l.action,
                "quantity": l.quantity,
                "employee_name": emps.get(l.employee_id, "") if l.employee_id else "",
                "note": l.note,
                "actor": l.actor,
                "created_at": l.created_at.isoformat() if l.created_at else "",
            }
            for l in logs
        ]
    except Exception as exc:
        raise BusinessError(f"Lỗi tải nhật ký phụ kiện: {exc}", 400)


@router.post("/accessories/{acc_id}/issue")
def issue_accessory(acc_id: int, body: AccessoryIssue, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    _ensure_accessory_tables(db)
    a = db.get(Accessory, acc_id)
    if not a:
        raise BusinessError("Không tìm thấy phụ kiện.", 404)
    if a.available_qty < body.quantity:
        raise BusinessError("Số lượng phụ kiện tồn kho không đủ.")
    emp = db.get(Employee, body.employee_id)
    if not emp:
        raise BusinessError("Không tìm thấy nhân viên.", 404)
    a.available_qty -= body.quantity
    b_code = (getattr(body, "batch_code", None) or getattr(body, "lot_code", None) or "").strip()
    s_no = (getattr(body, "serial_no", None) or "").strip()
    h = db.query(AccessoryHolding).filter(AccessoryHolding.accessory_id == a.id, AccessoryHolding.employee_id == emp.id).first()
    if h:
        h.quantity += body.quantity
    else:
        h = AccessoryHolding(accessory_id=a.id, employee_id=emp.id, quantity=body.quantity, issued_by=user.username)
        db.add(h)
    if b_code and hasattr(h, "batch_code"):
        h.batch_code = b_code
    if s_no and hasattr(h, "serial_no"):
        h.serial_no = s_no
    id_suffix = " · ".join([x for x in (b_code, s_no) if x])
    base_note = body.note.strip() or "Cấp phát phụ kiện"
    full_note = f"{base_note} ({id_suffix})" if id_suffix else base_note
    db.add(AccessoryLog(accessory_id=a.id, action="issue", quantity=body.quantity, employee_id=emp.id, note=full_note, actor=user.username))
    db.commit()
    return {"ok": True}


@router.post("/accessories/holdings/{holding_id}/return")
def return_accessory(holding_id: int, body: AccessoryReturn | None = None, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    _ensure_accessory_tables(db)
    h = db.get(AccessoryHolding, holding_id)
    if not h:
        raise BusinessError("Không tìm thấy bản ghi đang giữ.", 404)
    qty = body.quantity if (body and body.quantity is not None) else h.quantity
    if qty <= 0 or qty > h.quantity:
        raise BusinessError("Số lượng thu hồi không hợp lệ.")
    cond = body.condition if (body and body.condition in ("ok", "broken", "lost")) else "ok"
    a = db.get(Accessory, h.accessory_id)
    if a:
        if cond == "ok":
            a.available_qty += qty
        else:
            a.total_qty = max(0, a.total_qty - qty)
    cond_label = {"ok": "Tốt - Nhập lại kho", "broken": "Hỏng - Không nhập lại kho", "lost": "Mất - Giảm tổng tồn"}[cond]
    raw_note = body.note.strip() if body and body.note else ""
    log_note = f"{cond_label}" + (f" ({raw_note})" if raw_note else "")
    db.add(AccessoryLog(accessory_id=h.accessory_id, action="return", quantity=qty, employee_id=h.employee_id, note=log_note, actor=user.username))
    if qty == h.quantity:
        db.delete(h)
    else:
        h.quantity -= qty
    db.commit()
    return {"ok": True}


@router.post("/accessories/{acc_id}/adjust")
def adjust_accessory(acc_id: int, body: AccessoryAdjust, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    _ensure_accessory_tables(db)
    a = db.get(Accessory, acc_id)
    if not a:
        raise BusinessError("Không tìm thấy phụ kiện.", 404)
    issued = max(0, a.total_qty - a.available_qty)
    if body.action == "in":
        a.total_qty += body.quantity
        a.available_qty += body.quantity
    else:
        if body.quantity < issued:
            raise BusinessError(f"Tổng số lượng không thể nhỏ hơn số đang cấp ({issued}).")
        a.total_qty = body.quantity
        a.available_qty = body.quantity - issued
    db.add(AccessoryLog(accessory_id=a.id, action=body.action, quantity=body.quantity, employee_id=None, note=body.note.strip() or ("Nhập thêm kho" if body.action == "in" else "Điều chỉnh tồn kho"), actor=user.username))
    db.commit()
    return {"ok": True}


# ---------- Quản lý bàn ghế & nội thất theo lô ----------


class FurnitureBatchCreate(BaseModel):
    batch_code: str = ""
    name: str = Field(..., min_length=1, max_length=200)
    unit: str = "Cái"
    quantity: int = Field(..., ge=0)
    location_name: str = "Kho tổng"
    notes: str = ""


class FurnitureAdjust(BaseModel):
    action: str = Field(..., pattern="^(in|out|return|adjust)$")
    quantity: int = Field(..., ge=0)
    employee_id: int | None = None
    location_name: str = ""
    note: str = ""


def _ensure_furniture_tables(db: Session):
    FurnitureBatch.__table__.create(bind=db.get_bind(), checkfirst=True)
    FurnitureLog.__table__.create(bind=db.get_bind(), checkfirst=True)


@router.get("/furniture")
def list_furniture(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    _ensure_furniture_tables(db)
    rows = db.query(FurnitureBatch).order_by(FurnitureBatch.id.desc()).all()
    return [
        {
            "id": r.id,
            "batch_code": r.batch_code,
            "name": r.name,
            "unit": r.unit,
            "total_qty": r.total_qty,
            "available_qty": r.available_qty,
            "damaged_qty": getattr(r, "damaged_qty", 0) or 0,
            "min_qty": getattr(r, "min_qty", 3) or 3,
            "location_name": r.location_name,
            "notes": r.notes,
        }
        for r in rows
    ]


@router.post("/furniture", status_code=201)
def create_furniture(body: FurnitureBatchCreate, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    _ensure_furniture_tables(db)
    code = body.batch_code.strip() or f"NT-{db.query(FurnitureBatch).count() + 1:03d}"
    if db.query(FurnitureBatch).filter(FurnitureBatch.batch_code == code).first():
        raise BusinessError(f"Mã lô {code} đã tồn tại.")
    b = FurnitureBatch(
        batch_code=code,
        name=body.name.strip(),
        unit=body.unit.strip() or "Cái",
        total_qty=body.quantity,
        available_qty=body.quantity,
        location_name=body.location_name.strip() or "Kho tổng",
        notes=body.notes.strip(),
    )
    db.add(b)
    db.flush()
    if body.quantity > 0:
        db.add(FurnitureLog(batch_id=b.id, action="in", quantity=body.quantity, balance_after=body.quantity, location_name=b.location_name, note="Khởi tạo lô nội thất", actor=user.username))
    db.commit()
    return {"id": b.id, "batch_code": b.batch_code}


@router.post("/furniture/{batch_id}/adjust")
def adjust_furniture(batch_id: int, body: FurnitureAdjust, user: User = Depends(require_perm(ASSET_WRITE)), db: Session = Depends(get_db)):
    _ensure_furniture_tables(db)
    b = db.get(FurnitureBatch, batch_id)
    if not b:
        raise BusinessError("Không tìm thấy lô nội thất.", 404)
    if body.action in ("in", "out", "return") and body.quantity <= 0:
        raise BusinessError("Số lượng phải lớn hơn 0.")
    if body.action == "out":
        if b.available_qty < body.quantity:
            raise BusinessError("Số lượng xuất vượt quá tồn kho khả dụng.")
        b.available_qty -= body.quantity
    elif body.action == "return":
        if b.available_qty + body.quantity > b.total_qty:
            raise BusinessError("Số lượng thu hồi vượt quá tổng số lượng của lô.")
        is_bad = (body.note or "").strip().startswith(("[Hỏng]", "[Cần sửa]"))
        if is_bad and hasattr(b, "damaged_qty"):
            b.damaged_qty = (getattr(b, "damaged_qty", 0) or 0) + body.quantity
        elif is_bad:
            b.total_qty = max(0, b.total_qty - body.quantity)
        else:
            b.available_qty += body.quantity
    elif body.action == "repair_done":
        cur_dmg = getattr(b, "damaged_qty", 0) or 0
        if body.quantity > cur_dmg:
            raise BusinessError(f"Số lượng sửa xong vượt quá số chờ sửa ({cur_dmg}).")
        if hasattr(b, "damaged_qty"):
            b.damaged_qty = cur_dmg - body.quantity
        b.available_qty += body.quantity
    elif body.action == "dispose_damaged":
        cur_dmg = getattr(b, "damaged_qty", 0) or 0
        if body.quantity > cur_dmg:
            raise BusinessError(f"Số lượng thanh lý vượt quá số chờ sửa ({cur_dmg}).")
        if hasattr(b, "damaged_qty"):
            b.damaged_qty = cur_dmg - body.quantity
        b.total_qty = max(0, b.total_qty - body.quantity)
    elif body.action == "stocktake":
        diff = body.quantity - b.available_qty
        b.available_qty = body.quantity
        b.total_qty = max(0, b.total_qty + diff)
    elif body.action == "in":
        b.total_qty += body.quantity
        b.available_qty += body.quantity
    else:
        issued = max(0, b.total_qty - b.available_qty)
        if body.quantity < issued:
            raise BusinessError(f"Tổng số lượng không thể nhỏ hơn số đang cấp ({issued}).")
        b.total_qty = body.quantity
        b.available_qty = body.quantity - issued
    db.add(FurnitureLog(
        batch_id=b.id,
        action=body.action,
        quantity=body.quantity,
        balance_after=b.available_qty,
        employee_id=body.employee_id,
        location_name=body.location_name.strip() or b.location_name,
        note=body.note.strip(),
        actor=user.username,
    ))
    db.commit()
    return {"ok": True, "available_qty": b.available_qty}


@router.get("/furniture/logs")
def list_furniture_logs(user: User = Depends(require_perm(VIEW_ALL)), db: Session = Depends(get_db)):
    _ensure_furniture_tables(db)
    logs = db.query(FurnitureLog).order_by(FurnitureLog.id.desc()).limit(200).all()
    batches = {b.id: b for b in db.query(FurnitureBatch).all()}
    emps = {e.id: e.full_name for e in db.query(Employee).all()}
    return [
        {
            "id": l.id,
            "batch_code": batches[l.batch_id].batch_code if l.batch_id in batches else "",
            "batch_name": batches[l.batch_id].name if l.batch_id in batches else "",
            "action": l.action,
            "quantity": l.quantity,
            "balance_after": l.balance_after,
            "employee_name": emps.get(l.employee_id, "") if l.employee_id else "",
            "location_name": l.location_name,
            "note": l.note,
            "voucher_code": f"{ {'in': 'NK', 'out': 'XK', 'return': 'TH', 'adjust': 'DC', 'stocktake': 'KK', 'repair_done': 'PT', 'dispose_damaged': 'TL'}.get(l.action, 'GD') }-{l.id:04d}",
            "actor": l.actor,
            "created_at": l.created_at.isoformat() if l.created_at else "",
        }
        for l in logs
    ]


@router.get("/furniture/my")
def my_furniture(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _ensure_furniture_tables(db)
    if not user.employee_id:
        return []
    logs = db.query(FurnitureLog).filter(FurnitureLog.employee_id == user.employee_id).all()
    net = {}
    for l in logs:
        if l.action == "out":
            net[l.batch_id] = net.get(l.batch_id, 0) + l.quantity
        elif l.action == "return":
            net[l.batch_id] = net.get(l.batch_id, 0) - l.quantity
    batches = {b.id: b for b in db.query(FurnitureBatch).all()}
    return [
        {
            "batch_id": bid,
            "batch_code": batches[bid].batch_code if bid in batches else "",
            "name": batches[bid].name if bid in batches else "",
            "unit": batches[bid].unit if bid in batches else "Cái",
            "quantity": qty,
        }
        for bid, qty in net.items() if qty > 0
    ]


# ---------- Yêu cầu hỗ trợ & Thông báo ----------


class SupportRequestCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    kind: str = "Hỗ trợ"
    asset_tag: str = ""


def _ensure_support_tables(db: Session):
    SupportRequest.__table__.create(bind=db.get_bind(), checkfirst=True)
    Notification.__table__.create(bind=db.get_bind(), checkfirst=True)


@router.get("/requests")
def list_support_requests(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _ensure_support_tables(db)
    q = db.query(SupportRequest).order_by(SupportRequest.id.desc())
    if not has_permission(user.role, VIEW_ALL):
        q = q.filter(SupportRequest.requester == user.username)
    return [
        {
            "id": r.id,
            "code": r.code,
            "title": r.title,
            "description": r.description,
            "kind": r.kind,
            "asset_tag": r.asset_tag,
            "requester": r.requester,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in q.all()
    ]


@router.post("/requests", status_code=201)
def create_support_request(body: SupportRequestCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _ensure_support_tables(db)
    code = f"HT-{db.query(SupportRequest).count() + 1:04d}"
    r = SupportRequest(
        code=code,
        title=body.title.strip(),
        description=body.description.strip(),
        kind=body.kind.strip() or "Hỗ trợ",
        asset_tag=body.asset_tag.strip(),
        requester=user.username,
        status="open",
    )
    db.add(r)
    db.add(Notification(
        title=f"Yêu cầu hỗ trợ mới {code}",
        body=f"{user.full_name or user.username}: {r.title}",
        target_role="admin",
        target_user="",
        is_read=False,
    ))
    db.commit()
    return {"id": r.id, "code": r.code}


@router.get("/notifications")
def list_notifications(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _ensure_support_tables(db)
    rows = (
        db.query(Notification)
        .filter((Notification.target_role == user.role) | (Notification.target_user == user.username))
        .order_by(Notification.id.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": n.id,
            "title": n.title,
            "body": n.body,
            "is_read": n.is_read,
            "created_at": n.created_at.isoformat() if n.created_at else "",
        }
        for n in rows
    ]


@router.post("/notifications/{notif_id}/read")
def mark_notification_read(notif_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _ensure_support_tables(db)
    n = db.get(Notification, notif_id)
    if not n:
        raise BusinessError("Không tìm thấy thông báo.", 404)
    n.is_read = True
    db.commit()
    return {"ok": True}


class SupportRequestStatusUpdate(BaseModel):
    status: str = Field(..., pattern="^(open|in_progress|resolved|closed)$")


@router.patch("/requests/{req_id}/status")
def update_support_request_status(
    req_id: int,
    body: SupportRequestStatusUpdate,
    user: User = Depends(require_perm(VIEW_ALL)),
    db: Session = Depends(get_db),
):
    _ensure_support_tables(db)
    r = db.get(SupportRequest, req_id)
    if not r:
        raise BusinessError("Không tìm thấy yêu cầu hỗ trợ.", 404)
    r.status = body.status
    db.commit()
    return {"ok": True, "status": r.status}
