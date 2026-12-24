"""API thông tin xác thực dùng để quét (NV-1.1.1).

Mọi route cần quyền scan.credential.manage. Giá trị bí mật chỉ đi một chiều: nhận từ form, mã hóa
rồi lưu; không response nào chứa bí mật hay bản mã. Mỗi lần xem chi tiết, thêm, sửa, xóa ghi một
dòng audit_log trong cùng transaction.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    AUDIT_CREATE, AUDIT_DELETE, AUDIT_SCAN_CREDENTIAL, AUDIT_UPDATE, AUDIT_USE, AUDIT_VIEW,
    CRED_KINDS_WITH_ACCOUNT, CRED_SNMP_V3, CRED_SSH, AuditLog, ScanCredential,
    ScanCredentialAccount, ScanCredentialSecret, ScanCredentialSnmpV3, ScanTarget,
    ScanTargetCredential, User,
)
from ..permissions import SCAN_CREDENTIAL_MANAGE
from ..schemas import (
    AuditLogPage, ScanCredentialDetailOut, ScanCredentialIn, ScanCredentialOut,
)
from ..services import audit, scan_secrets
from ..services.auth import require_perm

can_manage = require_perm(SCAN_CREDENTIAL_MANAGE)
router = APIRouter(prefix="/api/scan-credentials", tags=["scan-credentials"],
                   dependencies=[Depends(can_manage)])

# Ô để giao diện đánh dấu khi thiếu bí mật, theo loại
MAIN_SECRET_FIELD = {"winrm": "password", "ssh": "password", "snmp_v2c": "community",
                     "snmp_v3": "auth_password"}


def _name_taken(name: str) -> HTTPException:
    return HTTPException(409, {"message": f'Đã có bộ thông tin xác thực tên "{name}".', "field": "name"})


def _get_credential(db: Session, credential_id: int, lock: bool = False) -> ScanCredential:
    cred = db.get(ScanCredential, credential_id, with_for_update=lock)
    if cred is None:
        raise HTTPException(404, "Không tìm thấy bộ thông tin xác thực này.")
    return cred


def _check_name_unique(db: Session, name: str, exclude_id: int | None = None) -> None:
    # So không phân biệt hoa thường ở cả hai vế: MySQL coi "AD" và "ad" là trùng, SQLite thì không
    other = db.scalar(select(ScanCredential.id).where(func.lower(ScanCredential.name) == name.lower()))
    if other is not None and other != exclude_id:
        raise _name_taken(name)


def _target_names(db: Session, credential_id: int | None = None) -> dict[int, list[str]]:
    """Tên các mục tiêu quét đang dùng từng bộ (hoặc chỉ một bộ)."""
    stmt = (select(ScanTargetCredential.credential_id, ScanTarget.name)
            .join(ScanTarget, ScanTarget.id == ScanTargetCredential.target_id)
            .order_by(ScanTarget.name))
    if credential_id is not None:
        stmt = stmt.where(ScanTargetCredential.credential_id == credential_id)
    names: dict[int, list[str]] = {}
    for cred_id, target_name in db.execute(stmt):
        names.setdefault(cred_id, []).append(target_name)
    return names


def _public_fields(cred: ScanCredential) -> dict:
    """Các giá trị không bí mật của một bộ: phần trả ra ngoài và phần ghi vào nhật ký khi đổi."""
    return {"name": cred.name, "kind": cred.kind, "username": cred.username,
            "auth_protocol": cred.auth_protocol, "priv_protocol": cred.priv_protocol}


def _out(cred: ScanCredential, targets: list[str], last_used_at=None, **extra) -> dict:
    return {"id": cred.id, **_public_fields(cred), "targets": targets,
            "last_used_at": last_used_at, **extra}


def _apply(cred: ScanCredential, data: ScanCredentialIn) -> None:
    """Chép phần không bí mật của form vào bộ. Dòng con 1:1 đang có thì sửa tại chỗ, không thay
    bằng đối tượng mới; loại mới không dùng dòng con nào thì gán None để xóa dòng đó."""
    cred.name = data.name
    cred.kind = data.kind
    if data.kind not in CRED_KINDS_WITH_ACCOUNT:
        cred.account = None
    elif cred.account is None:
        cred.account = ScanCredentialAccount(username=data.username)
    else:
        cred.account.username = data.username
    if data.kind != CRED_SNMP_V3:
        cred.snmp_v3 = None
    elif cred.snmp_v3 is None:
        cred.snmp_v3 = ScanCredentialSnmpV3(auth_protocol=data.auth_protocol, priv_protocol=data.priv_protocol)
    else:
        cred.snmp_v3.auth_protocol = data.auth_protocol
        cred.snmp_v3.priv_protocol = data.priv_protocol


def _commit(db: Session, name: str) -> None:
    try:
        db.commit()
    except IntegrityError:  # hai người lưu cùng một tên cùng lúc
        db.rollback()
        raise _name_taken(name)


@router.get("", response_model=list[ScanCredentialOut])
def list_credentials(db: Session = Depends(get_db)):
    """Danh sách các bộ, kèm mục tiêu đang dùng và lần dùng gần nhất. Xem danh sách không ghi
    nhật ký; mở chi tiết một bộ thì có."""
    creds = db.scalars(select(ScanCredential).order_by(ScanCredential.name)).all()
    targets = _target_names(db)
    last_used = audit.last_times(db, AUDIT_SCAN_CREDENTIAL, AUDIT_USE)
    return [_out(c, targets.get(c.id, []), last_used.get(c.id)) for c in creds]


# Khai báo trước "/{credential_id}" để đường dẫn này không bị hiểu là một id
@router.get("/audit-log", response_model=AuditLogPage)
def credential_audit_log(limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0),
                         db: Session = Depends(get_db)):
    """Nhật ký truy cập thông tin xác thực, mới nhất trước. Bộ đã xóa vẫn hiện tên: lấy từ chính
    nhật ký (dòng xóa ghi name: X → trống)."""
    mine = AuditLog.object_type == AUDIT_SCAN_CREDENTIAL
    total = db.scalar(select(func.count()).select_from(AuditLog).where(mine))
    logs = db.scalars(select(AuditLog).where(mine).order_by(AuditLog.id.desc())
                      .limit(limit).offset(offset)).all()
    ids = {log.object_id for log in logs}
    current = dict(db.execute(select(ScanCredential.id, ScanCredential.name)
                              .where(ScanCredential.id.in_(ids))).all()) if ids else {}
    deleted = audit.last_known_names(db, AUDIT_SCAN_CREDENTIAL, ids - set(current))
    items = [{
        "id": log.id, "created_at": log.created_at, "actor": log.actor, "actor_ip": log.actor_ip,
        "action": log.action, "object_id": log.object_id,
        "object_name": current.get(log.object_id) or deleted.get(log.object_id),
        "object_deleted": log.object_id not in current,
        "changes": log.changes,
    } for log in logs]
    return {"items": items, "total": total}


@router.get("/{credential_id}", response_model=ScanCredentialDetailOut)
def get_credential(credential_id: int, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(can_manage)):
    """Chi tiết một bộ để xem hoặc sửa. Mỗi lần mở ghi một dòng "view" vào nhật ký kiểm toán."""
    cred = _get_credential(db, credential_id)
    audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_CREDENTIAL,
                  object_id=cred.id, action=AUDIT_VIEW)
    db.commit()
    ssh_auth = None
    if cred.kind == CRED_SSH and cred.secret is not None:
        # Mật khẩu hay khóa riêng chỉ biết được từ bên trong bản mã. Chỉ lấy ra đúng thông tin đó;
        # máy chủ thiếu khóa thì bỏ qua, form vẫn mở được.
        try:
            stored = scan_secrets.decrypt(cred.id, cred.secret.ciphertext)
            ssh_auth = "key" if "private_key" in stored else "password"
        except scan_secrets.SecretError:
            pass
    targets = _target_names(db, cred.id).get(cred.id, [])
    last_used = audit.last_times(db, AUDIT_SCAN_CREDENTIAL, AUDIT_USE).get(cred.id)
    return _out(cred, targets, last_used, ssh_auth=ssh_auth)


@router.post("", response_model=ScanCredentialOut, status_code=201)
def create_credential(data: ScanCredentialIn, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(can_manage)):
    scan_secrets.require_key()  # thiếu khóa thì từ chối ngay, chưa ghi gì
    secrets = data.secret_values()
    if secrets is None:
        raise HTTPException(422, {"message": "Chưa nhập giá trị bí mật của bộ thông tin xác thực.",
                                  "field": MAIN_SECRET_FIELD[data.kind]})
    _check_name_unique(db, data.name)
    cred = ScanCredential()
    _apply(cred, data)
    db.add(cred)
    try:
        db.flush()  # cần id trước khi mã hóa: id là dữ liệu xác thực kèm theo của bản mã
    except IntegrityError:
        db.rollback()
        raise _name_taken(data.name)
    cred.secret = ScanCredentialSecret(ciphertext=scan_secrets.encrypt(cred.id, secrets))
    changes = [(k, None, v) for k, v in _public_fields(cred).items() if v is not None]
    audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_CREDENTIAL,
                  object_id=cred.id, action=AUDIT_CREATE, changes=changes + [audit.secret_changed()])
    _commit(db, data.name)
    return _out(cred, [])


@router.put("/{credential_id}", response_model=ScanCredentialOut)
def update_credential(credential_id: int, data: ScanCredentialIn, request: Request,
                      db: Session = Depends(get_db), user: User = Depends(can_manage)):
    """Sửa một bộ. Để trống hết các ô bí mật thì giữ bí mật đang lưu, trừ khi bí mật đang lưu
    không còn dùng được cho cấu hình mới: đổi loại, hoặc bật / tắt mã hóa của SNMP v3."""
    cred = _get_credential(db, credential_id, lock=True)
    before = _public_fields(cred)
    secrets = data.secret_values()
    if secrets is None:
        if data.kind != cred.kind:
            raise HTTPException(422, {"message": "Đổi loại thì phải nhập giá trị bí mật mới.",
                                      "field": MAIN_SECRET_FIELD[data.kind]})
        if data.kind == CRED_SNMP_V3 and bool(data.priv_protocol) != bool(cred.priv_protocol):
            raise HTTPException(422, {
                "message": "Bật hoặc tắt mã hóa của SNMP v3 thì phải nhập lại mật khẩu xác thực"
                           + (" và mật khẩu mã hóa." if data.priv_protocol else "."),
                "field": "auth_password"})
    else:
        scan_secrets.require_key()
    _check_name_unique(db, data.name, exclude_id=cred.id)

    _apply(cred, data)
    changes = audit.diff(before, _public_fields(cred))
    if secrets is not None:
        ciphertext = scan_secrets.encrypt(cred.id, secrets)
        if cred.secret is None:
            cred.secret = ScanCredentialSecret(ciphertext=ciphertext)
        else:
            cred.secret.ciphertext = ciphertext  # sửa tại chỗ
        changes.append(audit.secret_changed())
    if changes:  # bấm Lưu mà không đổi gì thì không ghi nhật ký
        audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_CREDENTIAL,
                      object_id=cred.id, action=AUDIT_UPDATE, changes=changes)
    _commit(db, data.name)
    targets = _target_names(db, cred.id).get(cred.id, [])
    last_used = audit.last_times(db, AUDIT_SCAN_CREDENTIAL, AUDIT_USE).get(cred.id)
    return _out(cred, targets, last_used)


@router.delete("/{credential_id}", status_code=204)
def delete_credential(credential_id: int, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(can_manage)):
    """Xóa một bộ cùng các dòng con. Còn mục tiêu quét dùng thì từ chối: phải gỡ khỏi mục tiêu trước."""
    cred = _get_credential(db, credential_id, lock=True)
    targets = _target_names(db, cred.id).get(cred.id, [])
    if targets:
        listed = ", ".join(f'"{t}"' for t in targets)
        raise HTTPException(409, (
            f'Không xóa được: bộ "{cred.name}" đang được mục tiêu quét {listed} dùng. '
            "Gỡ bộ này khỏi mục tiêu đó trước."
        ))
    # Ghi tên vào dòng xóa (name: X → trống) để nhật ký còn gọi được tên bộ đã xóa
    audit.add_log(db, actor=user, ip=audit.client_ip(request), object_type=AUDIT_SCAN_CREDENTIAL,
                  object_id=cred.id, action=AUDIT_DELETE, changes=[(audit.NAME_FIELD, cred.name, None)])
    name = cred.name
    db.delete(cred)  # cascade xóa scan_credential_secret / _account / _snmp_v3
    try:
        db.commit()
    except IntegrityError:  # vừa có mục tiêu gắn bộ này
        db.rollback()
        raise HTTPException(409, f'Không xóa được: bộ "{name}" vừa được gắn vào một mục tiêu quét. '
                                 "Gỡ bộ này khỏi mục tiêu đó trước.")
