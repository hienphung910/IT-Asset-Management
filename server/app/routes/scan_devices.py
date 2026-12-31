"""API thiết bị quét (NV-1.1.3 đợt 2, NV-1.3.1): danh sách và chi tiết thiết bị do quét mạng phát
hiện, gắn bằng tay một thiết bị vào tài sản, bỏ gắn, tạo tài sản từ nó.

Mọi route ở đây cần asset.view_all (như danh sách agent), không cần scan.view: người quản lý tài
sản xử lý máy chờ xác nhận mà không cần xem phiên quét. Route ghi tự gắn thêm agent.link (gắn, bỏ
gắn) hoặc asset.write (tạo tài sản). Không route nào trả khóa máy chủ SSH hay câu lý do của một kết
quả quét (câu đó nêu tên các bộ thông tin xác thực đã thử, thuộc quyền scan.view).

Ba route ghi khóa theo đúng thứ tự của phiên quét: dòng scan_device trước, dòng asset sau, rồi
kiểm tra lại mọi điều kiện sau khi có khóa. Mỗi thao tác ghi một dòng custody_log trong cùng
transaction. Không route nào xóa scan_device.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..database import get_db
from ..models import (
    Asset, ScanDevice, ScanDeviceLink, ScanDevicePending, ScanDeviceSoftware, ScanResult, User,
)
from ..permissions import AGENT_LINK, ASSET_WRITE, VIEW_ALL
from ..schemas import (
    AgentLinkIn, AssetIn, ScanDeviceDetailOut, ScanDeviceLinkedAsset, ScanDeviceOut, ScanDevicePage,
    ScanDeviceSoftwarePage, ScanDeviceState,
)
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


def _get_device(db: Session, device_id: int, *, lock: bool = False) -> ScanDevice:
    """Thiết bị theo id; `lock=True` thì khóa dòng trước rồi đọc lại (dòng thiết bị luôn được khóa
    trước dòng asset)."""
    if lock:
        scan_results.lock_device(db, device_id)
    device = db.get(ScanDevice, device_id, populate_existing=True)
    if device is None:
        raise HTTPException(404, "Không tìm thấy thiết bị này.")
    return device


def _like(text: str) -> str:
    """Mẫu LIKE "có chứa", coi % và _ người dùng gõ là chữ thường. Ký tự thoát là "|" chứ không
    phải dấu gạch chéo ngược, vì MySQL và SQLite hiểu dấu đó trong chuỗi theo hai cách khác nhau."""
    for char in ("|", "%", "_"):
        text = text.replace(char, "|" + char)
    return "%" + text + "%"


# ----- Đọc -----

DEEP_ROWS = (selectinload(ScanDevice.identity), selectinload(ScanDevice.os), selectinload(ScanDevice.compute))
SEEN_LIMIT = 20  # số lần thấy gần nhất hiện ở trang chi tiết


@router.get("/scan-devices", response_model=ScanDevicePage)
def list_devices(state: ScanDeviceState | None = Query(None), q: str | None = Query(None, max_length=100),
                 limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                 db: Session = Depends(get_db)):
    """Các thiết bị do quét mạng phát hiện, máy vừa thấy gần nhất đứng trước. `state` lọc máy chờ
    xác nhận / đã gắn; `q` tìm theo tên máy, MAC hoặc một địa chỉ IP máy từng trả lời."""
    linked = select(ScanDeviceLink.device_id)
    where = []
    if state == "linked":
        where.append(ScanDevice.id.in_(linked))
    elif state == "pending":
        where.append(ScanDevice.id.not_in(linked))
    if q and q.strip():
        pattern = _like(q.strip().lower())
        where.append(or_(
            func.lower(ScanDevice.hostname).like(pattern, escape="|"),
            func.lower(ScanDevice.mac_address).like(pattern, escape="|"),
            ScanDevice.id.in_(select(ScanResult.device_id).where(ScanResult.ip_address.like(pattern, escape="|"))),
        ))
    total = db.scalar(select(func.count()).select_from(ScanDevice).where(*where))
    newest = select(func.max(ScanResult.id)).where(ScanResult.device_id == ScanDevice.id).scalar_subquery()
    devices = db.scalars(select(ScanDevice).where(*where).order_by(newest.desc(), ScanDevice.id.desc())
                         .limit(limit).offset(offset).options(*DEEP_ROWS)).all()
    everything = db.scalar(select(func.count()).select_from(ScanDevice))
    n_linked = db.scalar(select(func.count()).select_from(ScanDeviceLink))
    return {"items": outs(db, devices), "total": total,
            "counts": {"linked": n_linked, "pending": everything - n_linked}}


@router.get("/scan-devices/links", response_model=list[ScanDeviceLinkedAsset])
def list_links(db: Session = Depends(get_db)):
    """Mọi tài sản đang gắn một thiết bị quét, để hộp chọn tài sản đánh dấu những tài sản không
    chọn được. Khai báo trước /scan-devices/{device_id}."""
    rows = db.execute(select(ScanDeviceLink.asset_id, ScanDevice).join(ScanDevice, ScanDevice.id == ScanDeviceLink.device_id)
                      .order_by(ScanDeviceLink.asset_id)).all()
    latest = _latest_results(db, [device.id for _, device in rows if not device.hostname])
    return [{"asset_id": asset_id, "device_id": device.id,
             "device_name": device.hostname or (latest[device.id].ip_address if device.id in latest
                                                else f"số {device.id}")}
            for asset_id, device in rows]


@router.get("/scan-devices/{device_id}", response_model=ScanDeviceDetailOut)
def device_detail(device_id: int, db: Session = Depends(get_db)):
    """Một thiết bị kèm dữ liệu quét sâu đã lưu và các lần thấy gần nhất. Là dữ liệu của NGUỒN, như
    trang chi tiết một agent: xem được cả khi thiết bị đang chờ xác nhận."""
    device = _get_device(db, device_id)
    identity, os_row, compute = device.identity, device.os, device.compute
    seen = db.scalars(select(ScanResult).where(ScanResult.device_id == device.id)
                      .order_by(ScanResult.id.desc()).limit(SEEN_LIMIT)).all()
    seen_total, first_seen = db.execute(
        select(func.count(), func.min(ScanResult.scanned_at)).where(ScanResult.device_id == device.id)).one()
    return {
        **_out(db, device),
        "first_seen": first_seen,
        "serial_number": identity.serial_number if identity else None,
        "bios_uuid": identity.bios_uuid if identity else None,
        "manufacturer": identity.manufacturer if identity else None,
        "model": identity.model if identity else None,
        "bios_version": identity.bios_version if identity else None,
        "os_name": os_row.os_name if os_row else None,
        "os_version": os_row.os_version if os_row else None,
        "kernel": os_row.kernel if os_row else None,
        "cpu_model": compute.cpu_model if compute else None,
        "cpu_cores": compute.cpu_cores if compute else None,
        "cpu_threads": compute.cpu_threads if compute else None,
        "memory_mb": compute.memory_mb if compute else None,
        "disks": sorted(device.disks, key=lambda d: d.id),
        "nics": [{"name": n.name, "mac": n.mac, "ipv4": sorted(a.ipv4 for a in n.addresses)}
                 for n in sorted(device.nics, key=lambda n: n.id)],
        "software_count": db.scalar(select(func.count()).select_from(ScanDeviceSoftware)
                                    .where(ScanDeviceSoftware.device_id == device.id)),
        "seen": [{"run_id": r.run_id, "ip_address": r.ip_address, "outcome": r.outcome, "protocol": r.protocol,
                  "scanned_at": r.scanned_at} for r in seen],
        "seen_total": seen_total,
    }


@router.get("/scan-devices/{device_id}/software", response_model=ScanDeviceSoftwarePage)
def device_software(device_id: int, q: str | None = Query(None, max_length=100),
                    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                    db: Session = Depends(get_db)):
    """Phần mềm trên thiết bị theo lần quét sâu gần nhất, theo trang (một máy có thể tới hàng nghìn dòng)."""
    device = _get_device(db, device_id)
    where = [ScanDeviceSoftware.device_id == device.id]
    if q and q.strip():
        where.append(func.lower(ScanDeviceSoftware.name).like(_like(q.strip().lower()), escape="|"))
    total = db.scalar(select(func.count()).select_from(ScanDeviceSoftware).where(*where))
    rows = db.scalars(select(ScanDeviceSoftware).where(*where)
                      .order_by(func.lower(ScanDeviceSoftware.name), ScanDeviceSoftware.version, ScanDeviceSoftware.id)
                      .limit(limit).offset(offset)).all()
    return {"items": rows, "total": total}


# ----- Gắn, bỏ gắn, tạo tài sản -----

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
        scan_merge.release(db, device.id)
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
    """Sửa một lần gắn nhầm: thiết bị về chờ xác nhận và không tự gắn lại (dòng scan_device_hold,
    cho tới khi một người gắn bằng tay hoặc tạo tài sản từ nó). Dữ liệu kỹ thuật trên
    tài sản chỉ bị xóa khi nó do chính quét mạng ghi: tài sản không gắn agent nào (agent thắng
    quét mạng, nên có agent thì dữ liệu là của agent) VÀ thiết bị đã từng quét sâu được. Thiết bị
    chỉ quét nông do một người gắn thì chỉ để lại địa chỉ MAC trên tài sản
    (`scan_merge.gives_mac`); MAC đó được xóa theo `scan_merge.takes_mac_back`."""
    device = _get_device(db, device_id, lock=True)
    link = scan_merge.link_of(db, device.id)
    if link is None:
        raise HTTPException(409, "Thiết bị này chưa gắn với tài sản nào.")
    asset = scan_merge.lock_asset(db, link.asset_id)
    clear = not scan_merge.has_agent(db, asset.id) and scan_merge.has_deep_data(device)
    drop_mac = scan_merge.takes_mac_back(db, device, asset, link.matched_by)  # đọc trước khi gỡ link
    name = scan_merge.device_name(db, device)
    scan_merge.detach(db, link, scan_merge.unlinked_by(actor.full_name, asset.asset_tag))
    scan_merge.hold(db, device.id)
    if clear:
        inventory.clear_technical(db, asset)
    elif drop_mac:
        asset.mac_address = None
    custody.add_log(db, asset, actor, "scan_unlink", None, None,
                    note=f"Bỏ gắn thiết bị {name} do quét mạng phát hiện"
                         + (", xóa dữ liệu kỹ thuật do quét mạng ghi" if clear else "")
                         + (", xóa địa chỉ MAC của thiết bị khỏi tài sản" if drop_mac else ""))
    db.commit()
    return _out(db, device)


@router.post("/scan-devices/{device_id}/asset", response_model=ScanDeviceOut, status_code=201)
def create_asset_from_device(device_id: int, db: Session = Depends(get_db),
                             actor: User = Depends(require_perm(ASSET_WRITE))):
    """Tạo tài sản mới từ một thiết bị đang chờ xác nhận rồi gắn thiết bị vào đó. Quét mạng không
    bao giờ tự tạo tài sản; đây là "thêm tài sản" nên cần asset.write. Serial, hãng và model lấy từ
    dữ liệu quét sâu, sửa lại được như mọi tài sản. Thiết bị chỉ quét nông vẫn tạo được nếu đã
    biết địa chỉ MAC (tài sản khi đó chỉ có tên và địa chỉ MAC của thiết bị; cấu hình và phần mềm
    có từ lần quét sâu đầu tiên). Một tài sản khác đang mang đúng MAC đó thì tài sản mới không
    nhận MAC (`scan_merge.gives_mac`)."""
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
        scan_merge.release(db, device.id)
        scan_merge.attach(db, device.id, asset, scan_merge.CREATED)
        scan_merge.apply_stored(db, device, asset)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Serial của máy này vừa được dùng cho một tài sản khác, hoặc thiết bị vừa "
                                 "được gắn ở một thao tác khác. Tải lại trang rồi thử lại.")
    return _out(db, device)
