"""API phần mềm (NV-3.1.5 và lịch sử cài / gỡ): phần mềm đang cài trên các tài sản, phân loại
được phép / bị cấm, các máy vi phạm, lịch sử cài và gỡ.

Mọi route đọc cần asset.view_all (cùng mức với hồ sơ kỹ thuật của tài sản: dữ liệu ở đây là phần
mềm của mọi máy trong công ty). Route ghi duy nhất, phân loại một tên phần mềm, cần thêm
software.policy.manage và ghi audit_log.

Phân loại gắn với TÊN phần mềm máy báo về, so không phân biệt hoa thường (lower() ở cả hai vế, vì
MySQL không phân biệt còn SQLite thì có) và áp cho mọi phiên bản. "Chưa phân loại" là tên chưa có
dòng software_policy; danh sách máy vi phạm là kết quả truy vấn, không bảng nào lưu nó. Chỉ tính
phần mềm trên TÀI SẢN (asset_software): máy chờ xác nhận của agent và thiết bị quét chưa gắn với
tài sản nào không nằm trong các danh sách này.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    AUDIT_CREATE, AUDIT_DELETE, AUDIT_SOFTWARE_POLICY, AUDIT_UPDATE, NOTIFY_BANNED_MARKED, POLICY_ALLOWED,
    POLICY_BANNED, SOFTWARE_INSTALL, Asset, AssetSoftware, AssetSoftwareChange, SoftwarePolicy, User,
)
from ..permissions import SOFTWARE_POLICY_MANAGE, VIEW_ALL
from ..schemas import (
    SoftwareAction, SoftwareChangePage, SoftwareNamePage, SoftwarePolicyChoice, SoftwarePolicyIn,
    SoftwarePolicyOut, SoftwarePolicyPage, SoftwareViolationPage,
)
from ..services import audit, inventory, notifications, software_watch
from ..services.auth import require_perm

router = APIRouter(prefix="/api", tags=["software"], dependencies=[Depends(require_perm(VIEW_ALL))])

UNCLASSIFIED = "unclassified"
POLICY_LABELS = {POLICY_ALLOWED: "Được phép", POLICY_BANNED: "Bị cấm"}  # chữ ghi vào nhật ký kiểm toán


def _like(text: str) -> str:
    """Mẫu LIKE "có chứa", coi % và _ người dùng gõ là chữ thường. Ký tự thoát là "|" (xem
    routes/scan_devices.py)."""
    for char in ("|", "%", "_"):
        text = text.replace(char, "|" + char)
    return "%" + text + "%"


def _asset_ref(asset_id: int, asset_tag: str, name: str) -> dict:
    return {"id": asset_id, "asset_tag": asset_tag, "name": name}


def _machines(db: Session, name: str) -> int:
    """Số tài sản đang cài phần mềm mang tên này (mọi phiên bản)."""
    return db.scalar(select(func.count(func.distinct(AssetSoftware.asset_id)))
                     .where(func.lower(AssetSoftware.name) == name.lower())) or 0


# ----- Phần mềm đang cài -----

@router.get("/software", response_model=SoftwareNamePage)
def list_software(q: str | None = Query(None, max_length=100), policy: SoftwarePolicyChoice | None = Query(None),
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                  db: Session = Depends(get_db)):
    """Các tên phần mềm đang cài trên ít nhất một tài sản, theo thứ tự chữ cái, kèm số máy, số
    phiên bản và phân loại. `policy=unclassified` là danh sách chờ xem xét."""
    key = func.lower(AssetSoftware.name)
    names = (select(key.label("key"), func.min(AssetSoftware.name).label("name"),
                    func.count(func.distinct(AssetSoftware.asset_id)).label("machines"),
                    func.count(func.distinct(AssetSoftware.version)).label("versions"))
             .group_by(key)).subquery()
    marks = select(func.lower(SoftwarePolicy.name).label("key"), SoftwarePolicy.policy).subquery()
    stmt = select(names.c.name, names.c.machines, names.c.versions, marks.c.policy) \
        .outerjoin(marks, marks.c.key == names.c.key)
    if q and q.strip():
        stmt = stmt.where(names.c.key.like(_like(q.strip().lower()), escape="|"))
    if policy == UNCLASSIFIED:
        stmt = stmt.where(marks.c.policy.is_(None))
    elif policy is not None:
        stmt = stmt.where(marks.c.policy == policy)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(names.c.key).limit(limit).offset(offset)).all()
    return {"items": [{"name": name, "machines": machines, "versions": versions, "policy": mark or UNCLASSIFIED}
                      for name, machines, versions, mark in rows],
            "total": total}


# ----- Được phép / bị cấm -----

@router.get("/software-policies", response_model=SoftwarePolicyPage)
def list_policies(q: str | None = Query(None, max_length=100),
                  policy: SoftwarePolicyChoice | None = Query(None),
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                  db: Session = Depends(get_db)):
    """Các tên đã phân loại, tên bị cấm đứng trước, kể cả tên chưa máy nào cài (cấm trước khi
    nó xuất hiện)."""
    installs = (select(func.lower(AssetSoftware.name).label("key"),
                       func.count(func.distinct(AssetSoftware.asset_id)).label("machines"))
                .group_by(func.lower(AssetSoftware.name))).subquery()
    where = []
    if q and q.strip():
        where.append(func.lower(SoftwarePolicy.name).like(_like(q.strip().lower()), escape="|"))
    if policy == UNCLASSIFIED:
        where.append(SoftwarePolicy.id.is_(None))  # tên chưa phân loại không có dòng nào ở đây
    elif policy is not None:
        where.append(SoftwarePolicy.policy == policy)
    total = db.scalar(select(func.count()).select_from(SoftwarePolicy).where(*where)) or 0
    rows = db.execute(
        select(SoftwarePolicy, installs.c.machines)
        .outerjoin(installs, installs.c.key == func.lower(SoftwarePolicy.name))
        .where(*where)
        .order_by(SoftwarePolicy.policy.desc(), func.lower(SoftwarePolicy.name), SoftwarePolicy.id)
        .limit(limit).offset(offset)).all()
    counts = dict(db.execute(select(SoftwarePolicy.policy, func.count()).group_by(SoftwarePolicy.policy)).all())
    return {"items": [{"id": row.id, "name": row.name, "policy": row.policy, "machines": machines or 0}
                      for row, machines in rows],
            "total": total,
            "counts": {"allowed": counts.get(POLICY_ALLOWED, 0), "banned": counts.get(POLICY_BANNED, 0)}}


@router.put("/software-policies", response_model=SoftwarePolicyOut)
def set_policy(data: SoftwarePolicyIn, request: Request, db: Session = Depends(get_db),
               actor: User = Depends(require_perm(SOFTWARE_POLICY_MANAGE))):
    """Phân loại một tên phần mềm: được phép, bị cấm, hoặc bỏ phân loại. Tên đã có (không phân
    biệt hoa thường) thì đổi phân loại của nó. Tên đang cài trên máy nào đó mà vừa bị cấm thì sinh
    một thông báo cho những người quản lý danh sách."""
    row = software_watch.find_policy(db, data.name)
    old = row.policy if row is not None else None
    new = None if data.policy == UNCLASSIFIED else data.policy
    name = row.name if row is not None else data.name
    machines = _machines(db, name)
    if old == new:  # lưu mà không đổi gì thì không ghi nhật ký
        return {"id": row.id if row is not None else None, "name": name, "policy": data.policy, "machines": machines}

    log = dict(actor=actor, ip=audit.client_ip(request), object_type=AUDIT_SOFTWARE_POLICY)
    if row is None:
        row = SoftwarePolicy(name=name, policy=new)
        db.add(row)
        try:
            db.flush()
        except IntegrityError:
            # Phòng khi unique của database coi là trùng một tên mà phép so lower() ở trên coi là khác
            db.rollback()
            raise HTTPException(409, {"message": "Tên này trùng với một phần mềm đã phân loại.", "field": "name"})
        audit.add_log(db, **log, object_id=row.id, action=AUDIT_CREATE,
                      changes=[("name", None, name), ("policy", None, POLICY_LABELS[new])])
    elif new is None:
        audit.add_log(db, **log, object_id=row.id, action=AUDIT_DELETE,
                      changes=[("name", name, None), ("policy", POLICY_LABELS[old], None)])
        db.delete(row)
        row = None
    else:
        row.policy = new
        audit.add_log(db, **log, object_id=row.id, action=AUDIT_UPDATE,
                      changes=[("policy", POLICY_LABELS[old], POLICY_LABELS[new])])

    if new == POLICY_BANNED and machines:
        now = inventory.now()
        note = notifications.add(db, kind=NOTIFY_BANNED_MARKED, at=now,
                                 message=f"Phần mềm {name} vừa bị cấm và đang cài trên {machines} máy.")
        db.flush()
        notifications.mark_read(db, actor, [note.id], now)  # người vừa bấm cấm không cần được báo lại
    try:
        db.commit()
    except IntegrityError:  # hai người cùng phân loại một tên mới
        db.rollback()
        raise HTTPException(409, {"message": "Tên này vừa được người khác phân loại. Tải lại trang rồi thử lại.",
                                  "field": "name"})
    return {"id": row.id if row is not None else None, "name": name, "policy": data.policy, "machines": machines}


# ----- Máy vi phạm -----

@router.get("/software-violations", response_model=SoftwareViolationPage)
def list_violations(q: str | None = Query(None, max_length=100),
                    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                    db: Session = Depends(get_db)):
    """Các tài sản đang cài phần mềm bị cấm, mỗi dòng một phần mềm trên một máy. `q` tìm theo
    tên phần mềm, mã hoặc tên tài sản."""
    banned = select(func.lower(SoftwarePolicy.name)).where(SoftwarePolicy.policy == POLICY_BANNED)
    where = [func.lower(AssetSoftware.name).in_(banned)]
    if q and q.strip():
        pattern = _like(q.strip().lower())
        where.append(or_(func.lower(AssetSoftware.name).like(pattern, escape="|"),
                         func.lower(Asset.asset_tag).like(pattern, escape="|"),
                         func.lower(Asset.name).like(pattern, escape="|")))
    base = select(AssetSoftware).join(Asset, Asset.id == AssetSoftware.asset_id).where(*where)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    machines = db.scalar(select(func.count(func.distinct(AssetSoftware.asset_id)))
                         .join(Asset, Asset.id == AssetSoftware.asset_id).where(*where)) or 0
    installed = (select(func.max(AssetSoftwareChange.detected_at))
                 .where(AssetSoftwareChange.asset_id == AssetSoftware.asset_id,
                        func.lower(AssetSoftwareChange.name) == func.lower(AssetSoftware.name),
                        AssetSoftwareChange.version == AssetSoftware.version,
                        AssetSoftwareChange.action == SOFTWARE_INSTALL)
                 .correlate(AssetSoftware).scalar_subquery())
    rows = db.execute(
        select(AssetSoftware.name, AssetSoftware.version, installed, Asset)
        .join(Asset, Asset.id == AssetSoftware.asset_id).where(*where)
        .order_by(Asset.asset_tag, func.lower(AssetSoftware.name), AssetSoftware.version, AssetSoftware.id)
        .limit(limit).offset(offset)).all()
    items = []
    for name, version, detected_at, asset in rows:
        holder = asset.assigned_employee.full_name if asset.assigned_employee else \
            asset.assigned_location.name if asset.assigned_location else None
        items.append({"asset": _asset_ref(asset.id, asset.asset_tag, asset.name), "holder": holder, "name": name,
                      "version": version, "detected_at": detected_at, "last_seen": asset.last_seen})
    return {"items": items, "total": total, "machines": machines}


# ----- Lịch sử cài / gỡ -----

@router.get("/software-changes", response_model=SoftwareChangePage)
def list_changes(asset_id: int | None = Query(None, ge=1), action: SoftwareAction | None = Query(None),
                 q: str | None = Query(None, max_length=100),
                 limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                 db: Session = Depends(get_db)):
    """Lịch sử cài và gỡ phần mềm, mới nhất trước: của mọi tài sản, hoặc của một tài sản khi có
    `asset_id`. `q` tìm theo tên phần mềm, mã hoặc tên tài sản."""
    where = []
    if asset_id is not None:
        where.append(AssetSoftwareChange.asset_id == asset_id)
    if action is not None:
        where.append(AssetSoftwareChange.action == action)
    if q and q.strip():
        pattern = _like(q.strip().lower())
        where.append(or_(func.lower(AssetSoftwareChange.name).like(pattern, escape="|"),
                         func.lower(Asset.asset_tag).like(pattern, escape="|"),
                         func.lower(Asset.name).like(pattern, escape="|")))
    joined = select(AssetSoftwareChange).join(Asset, Asset.id == AssetSoftwareChange.asset_id).where(*where)
    total = db.scalar(select(func.count()).select_from(joined.subquery())) or 0
    rows = db.execute(
        select(AssetSoftwareChange, Asset.asset_tag, Asset.name)
        .join(Asset, Asset.id == AssetSoftwareChange.asset_id).where(*where)
        .order_by(AssetSoftwareChange.detected_at.desc(), AssetSoftwareChange.id.desc())
        .limit(limit).offset(offset)).all()
    return {"items": [{"id": row.id, "asset": _asset_ref(row.asset_id, tag, name), "name": row.name,
                       "version": row.version, "action": row.action, "detected_at": row.detected_at}
                      for row, tag, name in rows],
            "total": total}
