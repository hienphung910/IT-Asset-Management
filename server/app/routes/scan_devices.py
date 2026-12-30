"""API thiết bị quét (NV-1.1.3 đợt 2, NV-1.3.1): gắn bằng tay một thiết bị do quét mạng phát hiện
vào tài sản, bỏ gắn, tạo tài sản từ nó.

Mọi route ở đây cần asset.view_all (như danh sách agent), không cần scan.view: người quản lý tài
sản xử lý máy chờ xác nhận mà không cần xem phiên quét. Route ghi tự gắn thêm agent.link (gắn, bỏ
gắn) hoặc asset.write (tạo tài sản). Không route nào trả khóa máy chủ SSH hay câu lý do của một kết
quả quét (câu đó nêu tên các bộ thông tin xác thực đã thử, thuộc quyền scan.view).

Ba route ghi khóa theo đúng thứ tự của phiên quét: dòng scan_device trước, dòng asset sau, rồi
kiểm tra lại mọi điều kiện sau khi có khóa. Mỗi thao tác ghi một dòng custody_log trong cùng
transaction. Không route nào xóa scan_device.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Asset, ScanDevice, ScanDevicePending, ScanResult, User
from ..permissions import AGENT_LINK, ASSET_WRITE, VIEW_ALL
from ..schemas import AgentLinkIn, AssetIn, ScanDeviceOut
from ..services import custody, inventory, scan_merge, scan_results
from ..services.auth import require_perm
from .assets import add_asset

router = APIRouter(prefix="/api", tags=["scan-devices"], dependencies=[Depends(require_perm(VIEW_ALL))])

RACED = "Thiết bị hoặc tài sản này vừa được gắn ở một thao tác khác. Tải lại trang rồi thử lại."


# ----- Dựng dữ liệu trả về -----

def _latest_results(db: Session, device_ids: list[int]) -> dict[int, ScanResult]:
    """Kết quả gần nhất của từng thiết bị: IP, mức quét và thời điểm thấy không lưu ở thiết bị."""
    if not device_ids:
        return {}
    newest = (select(func.max(ScanResult.id)).where(ScanResult.device_id.in_(device_ids))
              .group_by(ScanResult.device_id))
    return {r.device_id: r for r in db.scalars(select(ScanResult).where(ScanResult.id.in_(newest)))}


def outs(db: Session, devices: list[ScanDevice]) -> list[dict]:
    """Các thiết bị ở dạng ScanDeviceOut, với số câu truy vấn không phụ thuộc số thiết bị."""
    ids = [d.id for d in devices]
    latest = _latest_results(db, ids)
    links = scan_merge.links_of(db, ids)
    reasons = dict(db.execute(select(ScanDevicePending.device_id, ScanDevicePending.reason)
                              .where(ScanDevicePending.device_id.in_(ids))).all()) if ids else {}
    rows = []
    for device in devices:
        last = latest.get(device.id)
        link, asset = links.get(device.id, (None, None))
        rows.append({
            "id": device.id, "mac_address": device.mac_address, "hostname": device.hostname,
            "device_type": device.device_type,
            "ip_address": last.ip_address if last else None,
            "outcome": last.outcome if last else None,
            "protocol": last.protocol if last else None,
            "last_seen": last.scanned_at if last else None,
            "last_run_id": last.run_id if last else None,
            "has_deep_data": scan_merge.has_deep_data(device),
            "state": "linked" if link is not None else "pending",
            "pending_reason": reasons.get(device.id) if link is None else None,
            "asset": asset, "matched_by": link.matched_by if link is not None else None,
        })
    return rows


def _out(db: Session, device: ScanDevice) -> dict:
    return outs(db, [device])[0]


# ----- Gắn, bỏ gắn, tạo tài sản -----

def _get_device(db: Session, device_id: int, *, lock: bool = False) -> ScanDevice:
    """Thiết bị theo id; `lock=True` thì khóa dòng trước rồi đọc lại (dòng thiết bị luôn được khóa
    trước dòng asset)."""
    if lock:
        scan_results.lock_device(db, device_id)
    device = db.get(ScanDevice, device_id, populate_existing=True)
    if device is None:
        raise HTTPException(404, "Không tìm thấy thiết bị này.")
    return device


def _require_pending(db: Session, device: ScanDevice) -> None:
    """Thiết bị phải đang chờ xác nhận (gọi sau khi đã khóa dòng thiết bị)."""
    link = scan_merge.link_of(db, device.id)
    if link is not None:
        asset = db.get(Asset, link.asset_id)
        raise HTTPException(409, f"Thiết bị này đã gắn với tài sản {asset.asset_tag}.")


@router.post("/scan-devices/{device_id}/link", response_model=ScanDeviceOut)
def link_device(device_id: int, data: AgentLinkIn, db: Session = Depends(get_db),
                actor: User = Depends(require_perm(AGENT_LINK))):
    """Người xử lý xác nhận thiết bị quét thấy chính là một tài sản đã có. Tài sản đang gắn agent
    vẫn gắn được (cùng một máy vừa có agent vừa trả lời trên mạng); tài sản đang gắn một thiết bị
    quét khác thì không."""
    _get_device(db, device_id)
    found = db.scalar(select(Asset.id).where(func.lower(Asset.asset_tag) == data.asset_tag.lower()))
    if found is None:
        raise HTTPException(404, {"message": f"Không có tài sản nào mang mã {data.asset_tag}.", "field": "asset_tag"})
    device = _get_device(db, device_id, lock=True)
    _require_pending(db, device)
    asset = scan_merge.lock_asset(db, found)
    if asset is None:
        raise HTTPException(404, {"message": f"Không có tài sản nào mang mã {data.asset_tag}.", "field": "asset_tag"})
    other = scan_merge.other_device(db, device.id, asset.id)
    if other is not None:
        raise HTTPException(409, {
            "message": f"Tài sản {asset.asset_tag} đang gắn với thiết bị quét khác "
                       f"({scan_merge.device_name(db, other)}). Bỏ gắn thiết bị quét đó trước.",
            "field": "asset_tag",
        })
    name = scan_merge.device_name(db, device)
    try:
        scan_merge.attach(db, device.id, asset, scan_merge.MANUAL)
        scan_merge.apply_stored(db, device, asset)
        custody.add_log(db, asset, actor, "scan_link", None, None,
                        note=f"Gắn với thiết bị {name} do quét mạng phát hiện")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, RACED)
    return _out(db, device)


@router.post("/scan-devices/{device_id}/unlink", response_model=ScanDeviceOut)
def unlink_device(device_id: int, db: Session = Depends(get_db),
                  actor: User = Depends(require_perm(AGENT_LINK))):
    """Sửa một lần gắn nhầm: thiết bị về chờ xác nhận và không tự gắn lại. Dữ liệu kỹ thuật trên
    tài sản chỉ bị xóa khi nó do chính quét mạng ghi: tài sản không gắn agent nào (agent thắng
    quét mạng, nên có agent thì dữ liệu là của agent) VÀ thiết bị đã từng quét sâu được."""
    device = _get_device(db, device_id, lock=True)
    link = scan_merge.link_of(db, device.id)
    if link is None:
        raise HTTPException(409, "Thiết bị này chưa gắn với tài sản nào.")
    asset = scan_merge.lock_asset(db, link.asset_id)
    clear = not scan_merge.has_agent(db, asset.id) and scan_merge.has_deep_data(device)
    name = scan_merge.device_name(db, device)
    scan_merge.detach(db, link, scan_merge.unlinked_by(actor.full_name, asset.asset_tag))
    if clear:
        inventory.clear_technical(db, asset)
    custody.add_log(db, asset, actor, "scan_unlink", None, None,
                    note=f"Bỏ gắn thiết bị {name} do quét mạng phát hiện"
                         + (", xóa dữ liệu kỹ thuật do quét mạng ghi" if clear else ""))
    db.commit()
    return _out(db, device)


@router.post("/scan-devices/{device_id}/asset", response_model=ScanDeviceOut, status_code=201)
def create_asset_from_device(device_id: int, db: Session = Depends(get_db),
                             actor: User = Depends(require_perm(ASSET_WRITE))):
    """Tạo tài sản mới từ một thiết bị đang chờ xác nhận rồi gắn thiết bị vào đó. Quét mạng không
    bao giờ tự tạo tài sản; đây là "thêm tài sản" nên cần asset.write. Serial, hãng và model lấy từ
    dữ liệu quét sâu, sửa lại được như mọi tài sản. Thiết bị chỉ quét nông vẫn tạo được nếu đã
    biết địa chỉ MAC (tài sản khi đó chỉ có tên; hồ sơ kỹ thuật có từ lần quét sâu đầu tiên)."""
    device = _get_device(db, device_id, lock=True)
    _require_pending(db, device)
    stored = scan_results.deep_report(db, device, software=False)
    if stored is None and not device.mac_address:
        raise HTTPException(409, "Thiết bị này chưa quét sâu được và chưa biết địa chỉ MAC nên chưa đủ căn cứ "
                                 "để tạo tài sản. Quét sâu được máy này, hoặc gắn bằng tay vào tài sản có sẵn.")
    stored = stored or {}
    serial = inventory.meaningful(stored.get("serial_number"))
    if serial:
        same = db.scalar(select(Asset).where(func.lower(Asset.serial_number) == serial.lower()))
        if same is not None:
            raise HTTPException(409, f"Serial {serial} đã thuộc về tài sản {same.asset_tag}. "
                                     "Gắn thiết bị vào tài sản đó thay vì tạo tài sản mới.")
    # Như khi tạo từ agent: hãng và model chỉ lưu khi có cả hai và không phải giá trị mặc định
    maker, model = inventory.meaningful(stored.get("manufacturer")), inventory.meaningful(stored.get("model"))
    if not (maker and model):
        maker = model = None
    latest = scan_merge.latest_result(db, device.id)
    name = (" ".join(filter(None, [maker, model])) or device.hostname
            or (f"Thiết bị tại {latest.ip_address}" if latest is not None else f"Thiết bị quét số {device.id}"))
    values = AssetIn(name=name[:200], serial_number=serial, manufacturer=maker, model=model).model_dump()
    try:
        asset = add_asset(db, actor, values,
                          log_note=f"Tạo từ thiết bị {scan_merge.device_name(db, device)} do quét mạng phát hiện")
        scan_merge.attach(db, device.id, asset, scan_merge.CREATED)
        scan_merge.apply_stored(db, device, asset)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Serial của máy này vừa được dùng cho một tài sản khác, hoặc thiết bị vừa "
                                 "được gắn ở một thao tác khác. Tải lại trang rồi thử lại.")
    return _out(db, device)
