"""API mục tiêu quét, danh sách loại trừ và lịch quét (NV-1.1.2).

Route đọc cần quyền scan.view, route ghi cần scan.manage; quyền gắn ở từng route, không dựa vào
việc hai quyền đang nằm chung vai trò. Mỗi thao tác ghi sinh một dòng audit_log trong cùng
transaction; người có scan.view đọc lại các dòng đó ở GET /api/scan-targets/audit-log. Ở đây không
tạo phiên quét và không gọi mạng: địa chỉ chỉ được kiểm tra cú pháp (schemas.ScanTargetIn), không
hỏi DNS.

Về bộ thông tin xác thực, các route này chỉ trả id, tên và loại (ScanCredentialBrief): đủ để
Kiểm toán biết mục tiêu dùng bộ nào, và để người có scan.manage chọn bộ khi sửa mục tiêu mà
không cần scan.credential.manage. Không route nào ở đây đọc bảng bí mật.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    AUDIT_CREATE, AUDIT_DELETE, AUDIT_SCAN_EXCLUSION, AUDIT_SCAN_TARGET, AUDIT_UPDATE,
    ScanCredential, ScanExclusion, ScanRun, ScanTarget, User,
)
from ..permissions import SCAN_MANAGE, SCAN_VIEW
from ..scanner import DEFAULT_LIMIT, check_address, count_addresses
from ..schemas import (
    ScanCredentialBrief, ScanExclusionIn, ScanExclusionOut, ScanTargetEnabledIn, ScanTargetIn,
    ScanTargetOut, TypedAuditLogPage,
)
from ..services import audit, scan_runs, scan_schedule, scan_targets
from ..services.auth import require_perm

can_view = require_perm(SCAN_VIEW)
can_manage = require_perm(SCAN_MANAGE)
router = APIRouter(prefix="/api", tags=["scan-targets"])

CHANGED_MEANWHILE = "Dữ liệu vừa bị người khác thay đổi. Tải lại trang rồi thử lại."
# Hai loại đối tượng của bảng "Nhật ký thay đổi" và cột mang tên của từng loại (dòng loại trừ không
# có tên: địa chỉ đóng vai tên, như chính nhật ký đã ghi)
AUDITED = {AUDIT_SCAN_TARGET: ScanTarget.name, AUDIT_SCAN_EXCLUSION: ScanExclusion.address}


def _now() -> datetime:
    """Giờ máy chủ, không kèm múi giờ: cùng kiểu với các thời điểm của lịch."""
    return datetime.now()


def _name_taken(name: str) -> HTTPException:
    return HTTPException(409, {"message": f'Đã có mục tiêu quét tên "{name}".', "field": "name"})


def _get_target(db: Session, target_id: int, lock: bool = False) -> ScanTarget:
    target = db.get(ScanTarget, target_id, with_for_update=lock)
    if target is None:
        raise HTTPException(404, "Không tìm thấy mục tiêu quét này.")
    return target


def _check_name_unique(db: Session, name: str, exclude_id: int | None = None) -> None:
    # So không phân biệt hoa thường ở cả hai vế: MySQL coi "VP" và "vp" là trùng, SQLite thì không
    other = db.scalar(select(ScanTarget.id).where(func.lower(ScanTarget.name) == name.lower()))
    if other is not None and other != exclude_id:
        raise _name_taken(name)


def _load_credentials(db: Session, ids: list[int]) -> list[ScanCredential]:
    """Các bộ theo đúng thứ tự của `ids`. Bộ không còn tồn tại thì từ chối tại ô chọn bộ."""
    if not ids:
        return []
    found = {c.id: c for c in db.scalars(select(ScanCredential).where(ScanCredential.id.in_(ids)))}
    if len(found) != len(ids):
        raise HTTPException(422, {
            "message": "Có bộ thông tin xác thực đã chọn không còn tồn tại. Tải lại trang rồi chọn lại.",
            "field": "credential_ids"})
    return [found[i] for i in ids]


def _address_count(addresses: list[str]) -> int:
    try:
        return count_addresses(addresses, DEFAULT_LIMIT)
    except ValueError:  # dòng lưu từ trước khi quy tắc đổi: vẫn trả mục tiêu ra để người dùng sửa
        return 0


def _out(target: ScanTarget, last_scheduled_for: datetime | None, now: datetime,
         schedule_set_at: datetime | None, last_run: dict | None) -> dict:
    addresses = scan_targets.addresses_of(target)
    schedule = scan_schedule.of_target(target)
    out = {"kind": scan_schedule.kind_of(schedule)}
    if isinstance(schedule, scan_schedule.Once):
        out["run_at"] = schedule.run_at
    elif isinstance(schedule, scan_schedule.Interval):
        out["starts_at"] = schedule.starts_at
        out["every_minutes"] = schedule.every_minutes
    elif isinstance(schedule, scan_schedule.Weekly):
        out["weekly"] = [{"weekday": weekday, "at_time": at} for weekday, at in schedule.slots]
    return {
        "id": target.id, "name": target.name, "enabled": target.enabled,
        "addresses": addresses, "address_count": _address_count(addresses),
        "credentials": scan_targets.credentials_of(target),
        "schedule": out, "schedule_text": scan_schedule.describe(schedule),
        # Mục tiêu đang tắt không chạy theo lịch, nên không có lần chạy kế tiếp
        "next_run_at": scan_schedule.next_run(schedule, now, last_scheduled_for,
                                              not_before=schedule_set_at) if target.enabled else None,
        "last_run": last_run,
    }


def _out_one(db: Session, target: ScanTarget) -> dict:
    return _out(target, scan_runs.last_scheduled(db, target.id).get(target.id), _now(),
                scan_targets.schedule_set_at(db, target.id).get(target.id),
                scan_runs.latest_runs(db, target.id).get(target.id))


def _check_once_is_upcoming(db: Session, data: ScanTargetIn, target: ScanTarget | None) -> None:
    """Lịch chạy một lần vừa đặt hoặc vừa đổi giờ thì phải còn chạy được: giờ đã qua nghĩa là mục
    tiêu không bao giờ chạy mà người dùng không biết. Lịch cũ giữ nguyên giờ thì không xét, để
    vẫn sửa được tên hay địa chỉ của một mục tiêu đã chạy xong."""
    schedule = data.schedule()
    if not isinstance(schedule, scan_schedule.Once):
        return
    if target is not None and target.schedule_once is not None and target.schedule_once.run_at == schedule.run_at:
        return
    last = scan_runs.last_scheduled(db, target.id).get(target.id) if target is not None else None
    now = _now()
    # not_before = lúc này: lịch đang được đặt ngay bây giờ, nên thời điểm vừa qua vài phút cũng
    # không bao giờ chạy (xem scan_schedule.next_run)
    if scan_schedule.next_run(schedule, now, last, not_before=now) is None:
        raise HTTPException(422, {
            "message": "Thời điểm chạy một lần đã qua nên mục tiêu sẽ không chạy. Chọn một thời điểm sắp tới.",
            "field": "run_at"})


def _apply(db: Session, target: ScanTarget, data: ScanTargetIn, credentials: list[ScanCredential]) -> None:
    target.name = data.name
    scan_targets.set_addresses(target, data.addresses)
    scan_targets.set_schedule(target, data.schedule())
    scan_targets.set_credentials(db, target, credentials)


def _conflict(db: Session, name: str, exclude_id: int | None) -> HTTPException:
    """Lỗi trả về khi database từ chối lúc flush / commit: trùng tên do hai người lưu cùng lúc,
    hoặc một bộ thông tin xác thực vừa bị xóa."""
    db.rollback()
    try:
        _check_name_unique(db, name, exclude_id)
    except HTTPException as exc:
        return exc
    return HTTPException(409, CHANGED_MEANWHILE)


# ----- Mục tiêu quét -----

@router.get("/scan-targets", response_model=list[ScanTargetOut])
def list_targets(db: Session = Depends(get_db), _: User = Depends(can_view)):
    targets = db.scalars(select(ScanTarget).order_by(ScanTarget.name)).all()
    last, set_at, now = scan_runs.last_scheduled(db), scan_targets.schedule_set_at(db), _now()
    runs = scan_runs.latest_runs(db)
    return [_out(t, last.get(t.id), now, set_at.get(t.id), runs.get(t.id)) for t in targets]


# Khai báo trước "/scan-targets/{target_id}" để đường dẫn này không bị hiểu là một id
@router.get("/scan-targets/credential-options", response_model=list[ScanCredentialBrief])
def credential_options(db: Session = Depends(get_db), _: User = Depends(can_manage)):
    """Các bộ thông tin xác thực để chọn khi thêm / sửa mục tiêu: chỉ id, tên, loại. Cần
    scan.manage, không cần scan.credential.manage, và không ghi dòng "view" vào nhật ký: ở đây
    không có gì của bộ được xem ngoài tên và loại."""
    return db.scalars(select(ScanCredential).order_by(ScanCredential.name)).all()


# Khai báo trước "/scan-targets/{target_id}", cùng lý do
@router.get("/scan-targets/audit-log", response_model=TypedAuditLogPage)
def target_audit_log(limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0),
                     db: Session = Depends(get_db), _: User = Depends(can_view)):
    """Nhật ký thay đổi của mục tiêu quét và danh sách loại trừ, mới nhất trước. Chỉ đọc: gọi route
    này không ghi dòng nhật ký nào. Chỉ có hai loại đối tượng trong AUDITED; nhật ký của thông tin
    xác thực và nhật ký duyệt khóa máy chủ SSH không nằm ở đây. Mục tiêu hay dòng loại trừ đã xóa
    vẫn hiện tên: lấy từ chính nhật ký (dòng xóa ghi name: X → trống)."""
    logs, total = audit.read_page(db, AUDITED, limit, offset)
    # Mục tiêu và dòng loại trừ đánh số riêng nên trùng id được: tên và "đã xóa" xét theo từng loại
    names, deleted = {}, {}
    for object_type, name_column in AUDITED.items():
        ids = {log.object_id for log in logs if log.object_type == object_type}
        names[object_type], deleted[object_type] = audit.object_names(db, object_type, ids, name_column)
    items = [audit.row(log, name=names[log.object_type].get(log.object_id),
                       deleted=log.object_id in deleted[log.object_type]) for log in logs]
    return {"items": items, "total": total}


@router.get("/scan-targets/{target_id}", response_model=ScanTargetOut)
def get_target(target_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    return _out_one(db, _get_target(db, target_id))


@router.post("/scan-targets", response_model=ScanTargetOut, status_code=201)
def create_target(data: ScanTargetIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(can_manage)):
    """Thêm một mục tiêu. Mục tiêu mới luôn ở trạng thái bật."""
    _check_name_unique(db, data.name)
    _check_once_is_upcoming(db, data, None)
    credentials = _load_credentials(db, data.credential_ids)
    target = ScanTarget(enabled=True)
    try:
        _apply(db, target, data, credentials)
        db.add(target)
        db.flush()  # cần id cho dòng nhật ký
        changes = [(k, None, v) for k, v in scan_targets.audit_fields(target).items() if v is not None]
        audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_TARGET,
                      object_id=target.id, action=AUDIT_CREATE, changes=changes)
        db.commit()
    except IntegrityError:
        raise _conflict(db, data.name, None)
    return _out_one(db, target)


@router.put("/scan-targets/{target_id}", response_model=ScanTargetOut)
def update_target(target_id: int, data: ScanTargetIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(can_manage)):
    """Sửa tên, địa chỉ, các bộ thông tin xác thực (kèm thứ tự) và lịch. Đổi kiểu lịch thì dòng
    của kiểu cũ bị xóa trong cùng transaction. Bật / tắt đi qua route riêng."""
    target = _get_target(db, target_id, lock=True)
    _check_name_unique(db, data.name, exclude_id=target.id)
    _check_once_is_upcoming(db, data, target)
    credentials = _load_credentials(db, data.credential_ids)
    before = scan_targets.audit_fields(target)
    try:
        _apply(db, target, data, credentials)
        db.flush()
        changes = audit.diff(before, scan_targets.audit_fields(target))
        if changes:  # bấm Lưu mà không đổi gì thì không ghi nhật ký
            audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_TARGET,
                          object_id=target.id, action=AUDIT_UPDATE, changes=changes)
        db.commit()
    except IntegrityError:
        raise _conflict(db, data.name, target_id)
    return _out_one(db, target)


@router.put("/scan-targets/{target_id}/enabled", response_model=ScanTargetOut)
def set_target_enabled(target_id: int, data: ScanTargetEnabledIn, request: Request,
                       db: Session = Depends(get_db), user: User = Depends(can_manage)):
    """Bật hoặc tắt một mục tiêu. Mục tiêu đang tắt không chạy theo lịch."""
    target = _get_target(db, target_id, lock=True)
    if target.enabled != data.enabled:
        before = scan_targets.audit_fields(target)
        target.enabled = data.enabled
        audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_TARGET,
                      object_id=target.id, action=AUDIT_UPDATE,
                      changes=audit.diff(before, scan_targets.audit_fields(target)))
        db.commit()
    return _out_one(db, target)


@router.delete("/scan-targets/{target_id}", status_code=204)
def delete_target(target_id: int, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(can_manage)):
    """Xóa một mục tiêu cùng địa chỉ, lịch và các dòng gắn bộ thông tin xác thực của nó. Mục tiêu
    đã có phiên quét thì không xóa được (lịch sử phiên trỏ về nó), chỉ tắt."""
    target = _get_target(db, target_id, lock=True)
    has_runs = 'Không xóa được: mục tiêu "{}" đã có phiên quét. Tắt mục tiêu để nó không chạy theo lịch nữa.'
    if db.scalar(select(ScanRun.id).where(ScanRun.target_id == target.id).limit(1)) is not None:
        raise HTTPException(409, has_runs.format(target.name))
    name = target.name
    # Ghi tên vào dòng xóa (name: X → trống) để nhật ký còn gọi được tên mục tiêu đã xóa
    audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_TARGET,
                  object_id=target.id, action=AUDIT_DELETE, changes=[(audit.NAME_FIELD, name, None)])
    db.delete(target)  # cascade xóa scan_target_address, scan_target_credential và ba bảng lịch
    try:
        db.commit()
    except IntegrityError:  # vừa có phiên quét được tạo cho mục tiêu này
        db.rollback()
        raise HTTPException(409, has_runs.format(name))


# ----- Danh sách loại trừ -----

def _exclusion_key(exclusion: ScanExclusion):
    try:
        return (0, check_address(exclusion.address).first or 0, exclusion.address)
    except ValueError:
        return (1, 0, exclusion.address)


@router.get("/scan-exclusions", response_model=list[ScanExclusionOut])
def list_exclusions(db: Session = Depends(get_db), _: User = Depends(can_view)):
    return sorted(db.scalars(select(ScanExclusion)).all(), key=_exclusion_key)


@router.post("/scan-exclusions", response_model=ScanExclusionOut, status_code=201)
def create_exclusion(data: ScanExclusionIn, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(can_manage)):
    """Thêm một địa chỉ không được quét, áp cho mọi mục tiêu. Địa chỉ đã được schema chuẩn hóa,
    nên 10.10.3.7/24 và 10.10.3.0/24 là một dòng."""
    taken = HTTPException(409, {"message": f'Địa chỉ "{data.address}" đã có trong danh sách loại trừ.',
                                "field": "address"})
    if db.scalar(select(ScanExclusion.id).where(ScanExclusion.address == data.address)) is not None:
        raise taken
    exclusion = ScanExclusion(address=data.address, note=data.note)
    db.add(exclusion)
    try:
        db.flush()
        # Dòng loại trừ không có tên: địa chỉ đóng vai tên trong nhật ký (field = "name"), để
        # audit.last_known_names gọi lại được dòng đã xóa như mọi đối tượng khác.
        changes = [(audit.NAME_FIELD, None, exclusion.address)]
        if exclusion.note is not None:
            changes.append(("note", None, exclusion.note))
        audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_EXCLUSION,
                      object_id=exclusion.id, action=AUDIT_CREATE, changes=changes)
        db.commit()
    except IntegrityError:  # hai người thêm cùng một địa chỉ cùng lúc
        db.rollback()
        raise taken
    return exclusion


@router.delete("/scan-exclusions/{exclusion_id}", status_code=204)
def delete_exclusion(exclusion_id: int, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(can_manage)):
    exclusion = db.get(ScanExclusion, exclusion_id, with_for_update=True)
    if exclusion is None:
        raise HTTPException(404, "Không tìm thấy dòng loại trừ này.")
    audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_EXCLUSION,
                  object_id=exclusion.id, action=AUDIT_DELETE,
                  changes=[(audit.NAME_FIELD, exclusion.address, None)])
    db.delete(exclusion)
    db.commit()
