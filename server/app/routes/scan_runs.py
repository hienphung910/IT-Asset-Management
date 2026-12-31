"""API phiên quét (NV-1.1.3): quét ngay, danh sách và chi tiết phiên, dừng phiên, duyệt khóa máy
chủ SSH của một thiết bị quét.

Route đọc cần scan.view, route ghi cần scan.manage; quyền gắn ở từng route. Không route nào ở
đây nhận thông số của lõi quét (cổng, thời gian chờ…) từ người dùng: chúng nằm ở đối tượng
`runner` bên dưới. Không route nào xóa phiên, kết quả hay thiết bị quét.
"""
import ipaddress

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..database import SessionLocal, get_db
from ..models import ScanDevice, ScanResult, ScanRun, User
from ..permissions import SCAN_MANAGE, SCAN_VIEW, VIEW_ALL, has_permission
from ..schemas import ScanRunDetailOut, ScanRunOut, ScanRunPage, ScanSshKeyApproveIn, ScanSshKeyOut
from ..services import audit, scan_merge, scan_results, scan_runs
from ..services.auth import require_perm

can_view = require_perm(SCAN_VIEW)
can_manage = require_perm(SCAN_MANAGE)
router = APIRouter(prefix="/api", tags=["scan-runs"])

# Đối tượng chạy phiên của tiến trình máy chủ này. main.py khởi động luồng nền của nó trong
# lifespan; routes/scan_credentials.py mượn `options` / `connect` của nó cho "Thử kết nối".
runner = scan_runs.Runner(SessionLocal)


def _get_run(db: Session, run_id: int) -> ScanRun:
    run = db.scalar(select(ScanRun).where(ScanRun.id == run_id).options(*scan_runs.with_details()))
    if run is None:
        raise HTTPException(404, "Không tìm thấy phiên quét này.")
    return run


def _out_one(db: Session, run_id: int) -> dict:
    run = _get_run(db, run_id)
    return scan_runs.out(run, scan_runs.counts(db, [run.id])[run.id])


def _ip_key(result: ScanResult):
    try:
        return (0, int(ipaddress.ip_address(result.ip_address)))
    except ValueError:
        return (1, 0)


@router.post("/scan-targets/{target_id}/run", response_model=ScanRunOut, status_code=201)
def run_target_now(target_id: int, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(can_manage)):
    """"Quét ngay": nhận một phiên cho mục tiêu rồi chạy nó ở luồng nền; trả về ngay, không chờ
    phiên xong. Mục tiêu đang có phiên chạy thì từ chối (409). Mục tiêu đang tắt vẫn quét được:
    tắt chỉ có nghĩa là không chạy theo lịch."""
    run = runner.claim_manual(db, target_id, user)
    runner.start(run.id, actor_ip=audit.client_ip(request))
    return _out_one(db, run.id)


@router.get("/scan-runs", response_model=ScanRunPage)
def list_runs(target_id: int | None = Query(None), limit: int = Query(50, ge=1, le=200),
              offset: int = Query(0, ge=0), db: Session = Depends(get_db), _: User = Depends(can_view)):
    """Các phiên quét, mới nhất trước; lọc theo mục tiêu nếu cần."""
    where = [ScanRun.target_id == target_id] if target_id is not None else []
    total = db.scalar(select(func.count()).select_from(ScanRun).where(*where))
    runs = db.scalars(select(ScanRun).where(*where).order_by(ScanRun.id.desc())
                      .limit(limit).offset(offset).options(*scan_runs.with_details())).all()
    numbers = scan_runs.counts(db, [run.id for run in runs])
    return {"items": [scan_runs.out(run, numbers[run.id]) for run in runs], "total": total}


@router.get("/scan-runs/{run_id}", response_model=ScanRunDetailOut)
def get_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(can_view)):
    """Một phiên kèm kết quả từng máy. Khóa máy chủ SSH đã duyệt / đang chờ duyệt, và việc thiết
    bị đã gắn với tài sản hay chưa, là trạng thái hiện tại của thiết bị, không phải lúc phiên
    chạy. Tài sản đã gắn chỉ nêu ra cho người có asset.view_all."""
    run = _get_run(db, run_id)
    results = db.scalars(
        select(ScanResult).where(ScanResult.run_id == run.id)
        .options(selectinload(ScanResult.note),
                 selectinload(ScanResult.device).selectinload(ScanDevice.ssh_key),
                 selectinload(ScanResult.device).selectinload(ScanDevice.ssh_key_seen))).all()
    out = scan_runs.out(run, scan_runs.counts(db, [run.id])[run.id])
    links = scan_merge.result_links(db, [r.device_id for r in results],
                                    with_assets=has_permission(user.role, VIEW_ALL))
    out["results"] = [{
        "id": r.id, "ip_address": r.ip_address, "outcome": r.outcome, "protocol": r.protocol,
        "scanned_at": r.scanned_at, "message": r.note.message if r.note is not None else None,
        "device": r.device,
        "ssh_key_approved": r.device.ssh_key.fingerprint if r.device.ssh_key is not None else None,
        "ssh_key_pending": r.device.ssh_key_seen.fingerprint if r.device.ssh_key_seen is not None else None,
        **links[r.device_id],
    } for r in sorted(results, key=_ip_key)]
    return out


@router.post("/scan-runs/{run_id}/stop", response_model=ScanRunOut)
def stop_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(can_manage)):
    """Yêu cầu dừng một phiên đang chạy. Phiên làm nốt máy đang quét dở rồi kết thúc với kết quả
    stopped; dữ liệu của các máy chưa quét lại không bị đụng tới. Phiên đã kết thúc thì 409."""
    run = _get_run(db, run_id)
    if not scan_runs.request_stop(db, run, user):
        raise HTTPException(409, "Phiên quét này đã kết thúc nên không dừng được nữa.")
    db.expire_all()
    return _out_one(db, run_id)


@router.post("/scan-devices/{device_id}/ssh-key", response_model=ScanSshKeyOut)
def approve_ssh_key(device_id: int, data: ScanSshKeyApproveIn, request: Request,
                    db: Session = Depends(get_db), user: User = Depends(can_manage)):
    """Duyệt khóa máy chủ SSH đang chờ của một thiết bị. Từ phiên quét sau, thiết bị này nhận
    thông tin xác thực SSH khi đưa ra đúng khóa vừa duyệt. Dấu vân tay gửi lên phải trùng với
    khóa đang chờ (409 nếu khóa đã đổi trong lúc người dùng xem)."""
    device = scan_results.approve_host_key(db, device_id, data.fingerprint, actor=user,
                                           ip=audit.client_ip(request))
    db.commit()
    return {"device_id": device.id, "fingerprint": data.fingerprint}
