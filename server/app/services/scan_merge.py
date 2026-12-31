"""Gắn thiết bị quét với tài sản và ghi dữ liệu quét vào tài sản (NV-1.1.3, đợt 2; NV-1.3.1).

`merge` chạy cho từng kết quả của một phiên quét, ngay sau `scan_results.store` và trong cùng
transaction. Các hàm còn lại là phần dùng chung với ba thao tác bằng tay ở routes/scan_devices.py.
Không hàm nào ở đây tự commit.

Bất biến: mỗi thiết bị có đúng một trong hai dòng scan_device_link / scan_device_pending. Hai dòng
này được đọc và ghi bằng câu truy vấn riêng (không qua quan hệ của ScanDevice): Session của một
phiên quét sống suốt phiên, còn người dùng có thể gắn / bỏ gắn thiết bị ở giữa chừng. Thiết bị
đang chờ có thể kèm một dòng scan_device_hold (một người đã bỏ gắn nó: không tự gắn lại); thiết
bị đã gắn thì không bao giờ có dòng đó.

Thứ tự khóa ở MỌI đường (phiên quét và ba route bằng tay): dòng scan_device trước, dòng asset
sau. Dòng asset được khóa TRƯỚC khi thêm scan_device_link hay custody_log: khóa ngoại của hai
bảng đó tự lấy khóa chia sẻ trên dòng asset, và nâng khóa chia sẻ lên khóa ghi là kiểu deadlock
kinh điển giữa hai transaction. Không bao giờ khóa asset_assignment. Agent cũng khóa dòng asset
trước khi ghi nó và trước khi ghi agent.asset_id (`inventory.apply_report`, `inventory.link`), nên
"tài sản đã có agent chưa" xét sau khi có khóa là câu trả lời chắc chắn.

Quy tắc so khớp (dùng chung `inventory.find_asset` với agent):
- Thiết bị đã có dữ liệu quét sâu: serial > BIOS UUID > MAC (mọi card) > tên máy. Tên máy chỉ được
  dùng khi chính kết quả quét sâu đang xử lý có tên do MÁY TỰ BÁO; tên suy từ DNS ngược không
  bao giờ dùng để tự gắn.
- Thiết bị chỉ quét nông: chỉ theo MAC của thiết bị, đúng một tài sản. Không có MAC thì không
  bao giờ tự gắn.
- Tài sản đang gắn một AGENT không phải là xung đột (cùng một máy vừa có agent vừa trả lời trên
  mạng là bình thường). Xung đột là tài sản đang gắn một THIẾT BỊ QUÉT khác.

Quy tắc ghi vào tài sản ("agent thắng quét mạng"):
- Tài sản đang gắn agent: chỉ đẩy last_seen (và đặt first_seen nếu trống).
- Không có agent, kết quả quét sâu: ghi như báo cáo của agent nhưng không xóa trắng cột nào
  (`inventory.apply_scan`).
- Không có agent, kết quả nông hoặc lỗi: chỉ last_seen.

Ba chốt chống ghi dữ liệu của máy này lên tài sản của máy khác:
1. Trước khi ghi một kết quả quét sâu vào tài sản của thiết bị được gắn TỰ ĐỘNG: serial máy báo
   khác serial đã ghi của tài sản thì không ghi gì, bỏ gắn, đưa thiết bị về chờ xác nhận. Lần
   gắn bằng tay (manual / created) là quyết định của người nên không tự gỡ.
2. (ở scan_results.find_device) Thiết bị chỉ nhận ra nhờ IP mà định danh đã lưu khác báo cáo
   mới là máy khác: tạo thiết bị mới.
3. Kết quả không quét sâu và không có MAC (thiết bị chỉ được nhận ra nhờ IP) không chứng minh
   được đó vẫn là máy cũ: không đẩy last_seen của tài sản.
"""
from datetime import datetime

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from ..models import (
    RESULT_DEEP, Agent, Asset, ScanDevice, ScanDeviceHold, ScanDeviceLink, ScanDevicePending, ScanResult,
)
from ..scanner import HostResult
from ..scanner.report import clean_mac
from . import inventory, scan_results

MANUAL, CREATED = "manual", "created"
# Lần gắn do người quyết: chốt 1 không tự gỡ
HUMAN_LINKS = (MANUAL, CREATED)

NO_MAC = ("Máy này chưa quét sâu được và chưa biết địa chỉ MAC nên chưa so khớp được với tài sản nào. "
          "Quét sâu được máy này, hoặc gắn bằng tay vào tài sản có sẵn.")
SHALLOW_NO_MATCH = ("Không tài sản nào có địa chỉ MAC của máy này. Máy chưa quét sâu được nên chỉ so "
                    "được địa chỉ MAC.")
CHANGED = "Tài sản khớp vừa thay đổi trong lúc so khớp. Phiên quét sau sẽ so khớp lại."
# Câu nhắc ở cuối câu lý do sau khi một NGƯỜI bấm bỏ gắn. Chỉ là lời văn cho người đọc: thiết bị
# có được tự gắn lại hay không do dòng scan_device_hold quyết định (`is_held`), không do câu này.
HELD_NOTE = " Thiết bị này không tự gắn lại; gắn bằng tay khi đã rõ đây là máy nào."


# ----- Dòng link / pending và khóa -----

def link_of(db: Session, device_id: int) -> ScanDeviceLink | None:
    """Dòng gắn hiện tại của thiết bị, đọc thẳng từ database."""
    return db.execute(select(ScanDeviceLink).where(ScanDeviceLink.device_id == device_id)
                      .execution_options(populate_existing=True)).scalar_one_or_none()


def pending_of(db: Session, device_id: int) -> ScanDevicePending | None:
    return db.execute(select(ScanDevicePending).where(ScanDevicePending.device_id == device_id)
                      .execution_options(populate_existing=True)).scalar_one_or_none()


def set_pending(db: Session, device_id: int, reason: str) -> None:
    """Đặt câu lý do chờ của thiết bị: sửa tại chỗ dòng đang có, lý do không đổi thì không ghi gì."""
    reason = scan_results.cut(reason)
    row = pending_of(db, device_id)
    if row is None:
        db.add(ScanDevicePending(device_id=device_id, reason=reason))
    elif row.reason != reason:
        row.reason = reason


def unlinked_by(actor_name: str, asset_tag: str) -> str:
    """Câu lý do sau khi một người bỏ gắn bằng tay. Phần đầu được cắt trước để câu nhắc ở cuối
    luôn còn đủ cho người đọc."""
    head = f"{actor_name} đã bỏ gắn khỏi tài sản {asset_tag}."
    return scan_results.cut(head, scan_results.MESSAGE_MAX - len(HELD_NOTE)) + HELD_NOTE


# Dòng scan_device_hold: một người đã bỏ gắn thiết bị này, phiên quét không tự gắn lại (nếu không,
# phiên kế tiếp sẽ gắn nó vào đúng tài sản người đó vừa gỡ). Như link / pending, dòng này đọc và
# ghi bằng câu lệnh riêng, không qua đối tượng ORM: Session của phiên quét sống suốt phiên. Bên gọi
# phải đang giữ khóa dòng scan_device. Chỉ ba route bằng tay ghi bảng này; `merge` chỉ đọc, và
# chốt 1 (tự bỏ gắn vì serial mâu thuẫn) không giữ thiết bị.

def is_held(db: Session, device_id: int) -> bool:
    """Thiết bị đang chờ vì một người đã bỏ gắn bằng tay: không tự gắn lại."""
    return db.scalar(select(ScanDeviceHold.device_id).where(ScanDeviceHold.device_id == device_id)) is not None


def hold(db: Session, device_id: int) -> None:
    """Giữ thiết bị vừa được một người bỏ gắn (gọi sau `detach`)."""
    if not is_held(db, device_id):
        db.execute(insert(ScanDeviceHold).values(device_id=device_id))


def release(db: Session, device_id: int) -> None:
    """Thôi giữ: một người vừa gắn thiết bị bằng tay hoặc tạo tài sản từ nó."""
    db.execute(delete(ScanDeviceHold).where(ScanDeviceHold.device_id == device_id))


def lock_asset(db: Session, asset_id: int) -> Asset | None:
    """Khóa dòng asset rồi đọc lại nó. Chỉ khóa đúng dòng asset (không join), nên không đụng tới
    asset_assignment; SQLite bỏ qua FOR UPDATE."""
    if db.execute(select(Asset.id).where(Asset.id == asset_id).with_for_update()).first() is None:
        return None
    return db.get(Asset, asset_id, populate_existing=True)


def attach(db: Session, device_id: int, asset: Asset, matched_by: str) -> ScanDeviceLink:
    """Gắn thiết bị đang chờ vào tài sản (dòng asset phải đã khóa): bỏ dòng pending, thêm dòng link."""
    pending = pending_of(db, device_id)
    if pending is not None:
        db.delete(pending)
    link = ScanDeviceLink(device_id=device_id, asset_id=asset.id, matched_by=matched_by)
    db.add(link)
    db.flush()
    return link


def detach(db: Session, link: ScanDeviceLink, reason: str) -> None:
    """Bỏ gắn: xóa dòng link, thiết bị về chờ xác nhận kèm lý do."""
    device_id = link.device_id
    db.delete(link)
    db.flush()
    set_pending(db, device_id, reason)
    db.flush()


# ----- Tên gọi và dữ liệu của một thiết bị -----

def latest_result(db: Session, device_id: int) -> ScanResult | None:
    return db.scalar(select(ScanResult).where(ScanResult.device_id == device_id)
                     .order_by(ScanResult.id.desc()).limit(1))


def device_name(db: Session, device: ScanDevice) -> str:
    """Tên để người đọc nhận ra thiết bị trong câu thông báo: tên máy, không có thì IP gần nhất."""
    if device.hostname:
        return device.hostname
    latest = latest_result(db, device.id)
    return latest.ip_address if latest is not None else f"số {device.id}"


def asset_report(db: Session, device: ScanDevice, ip: str | None, *, software: bool) -> dict | None:
    """Báo cáo dựng lại từ dữ liệu quét sâu đã lưu, thêm hai khóa `deep_report` không có:
    `ip_address` (địa chỉ của kết quả đang xét) và `platform` (suy từ loại thiết bị)."""
    report = scan_results.deep_report(db, device, software=software)
    if report is None:
        return None
    report["ip_address"] = ip
    report["platform"] = device.device_type if device.device_type != "unknown" else None
    return report


def has_agent(db: Session, asset_id: int) -> bool:
    return db.scalar(select(Agent.id).where(Agent.asset_id == asset_id)) is not None


def other_device(db: Session, device_id: int, asset_id: int) -> ScanDevice | None:
    """Thiết bị quét KHÁC đang gắn với tài sản này, đọc thẳng từ database; None khi còn trống."""
    other = db.execute(select(ScanDeviceLink).where(ScanDeviceLink.asset_id == asset_id,
                                                    ScanDeviceLink.device_id != device_id)
                       .execution_options(populate_existing=True)).scalar_one_or_none()
    return db.get(ScanDevice, other.device_id) if other is not None else None


def other_device_reason(db: Session, device_id: int, asset: Asset, label: str) -> str | None:
    """Câu lý do khi tài sản đang gắn một thiết bị quét KHÁC; None khi còn trống."""
    other = other_device(db, device_id, asset.id)
    if other is None:
        return None
    name = device_name(db, other)
    return (
        f"Khớp tài sản {asset.asset_tag} theo {label}, nhưng tài sản này đang gắn với thiết bị quét "
        f"khác ({name}). Nếu đây là cùng một máy thì bỏ gắn thiết bị quét đó trước."
    )


def gives_mac(db: Session, device: ScanDevice, asset: Asset) -> bool:
    """Một NGƯỜI vừa gắn thiết bị này vào tài sản (gắn bằng tay, tạo tài sản): tài sản có nhận địa
    chỉ MAC của thiết bị không. Có, khi thiết bị chưa có dữ liệu quét sâu nhưng đã biết MAC, tài sản
    không gắn agent nào và chưa có MAC. Nhờ vậy agent cài sau trên chính máy đó tự gắn theo MAC vào
    đúng tài sản này thay vì thành một máy chờ xác nhận. Tài sản đã có MAC khác thì giữ nguyên;
    thiết bị đã quét sâu thì `inventory.apply_scan` ghi MAC cùng mọi dữ liệu khác.

    Không, khi một tài sản KHÁC đang mang đúng MAC đó (người dùng chốt 31/12/2026): hai tài sản
    cùng MAC thì không máy nào tự gắn theo MAC được nữa. Tài sản kia giữ nguyên, lần gắn / tạo
    này vẫn thành công, chỉ là tài sản vừa gắn không có MAC. So không phân biệt hoa thường ở cả
    hai vế, như `inventory.find_asset`."""
    if has_deep_data(device) or not device.mac_address or asset.mac_address or has_agent(db, asset.id):
        return False
    # Tài sản đang xét chưa có MAC, nên dòng nào tìm thấy ở đây cũng là một tài sản khác
    elsewhere = select(Asset.id).where(func.lower(Asset.mac_address) == device.mac_address.lower()).limit(1)
    return db.scalar(elsewhere) is None


def takes_mac_back(db: Session, device: ScanDevice, asset: Asset, matched_by: str) -> bool:
    """Một người bỏ gắn thiết bị: có xóa địa chỉ MAC của tài sản không. Có, khi lần gắn là của
    người (`gives_mac` chỉ ghi ở những lần gắn đó), thiết bị vẫn chưa có dữ liệu quét sâu, tài sản
    không gắn agent nào và MAC của tài sản bằng đúng MAC của thiết bị. Không phân biệt được MAC do
    lần gắn ấy ghi với MAC bằng đúng giá trị đó đã có từ trước (không cột nào lưu điều này)."""
    return (matched_by in HUMAN_LINKS and not has_deep_data(device) and bool(device.mac_address)
            and (asset.mac_address or "").lower() == device.mac_address.lower()
            and not has_agent(db, asset.id))


def apply_stored(db: Session, device: ScanDevice, asset: Asset) -> None:
    """Sau một lần gắn bằng tay hoặc tạo tài sản: chép ngay những gì đã biết về thiết bị sang tài
    sản (dòng asset phải đã khóa), theo đúng quy tắc "agent thắng". Thời điểm thấy là của kết quả
    gần nhất. Thiết bị chỉ quét nông thì tài sản nhận địa chỉ MAC của nó (`gives_mac`)."""
    if gives_mac(db, device, asset):
        asset.mac_address = device.mac_address
    latest = latest_result(db, device.id)
    if latest is None:
        return
    report = None if has_agent(db, asset.id) else asset_report(db, device, latest.ip_address, software=True)
    if report is None:
        inventory.touch(asset, latest.scanned_at)
        return
    # Danh sách phần mềm đã lưu rỗng có thể là "chưa lần nào thu được": không lấy đó làm căn cứ
    # để xóa asset_software
    software = report.pop("software") or None
    inventory.apply_scan(db, asset, report, software=software, seen=latest.scanned_at)


def links_of(db: Session, device_ids) -> dict[int, tuple[ScanDeviceLink, Asset]]:
    """Dòng gắn và tài sản của nhiều thiết bị trong một câu truy vấn (cho các API đọc)."""
    ids = list(device_ids)
    if not ids:
        return {}
    rows = db.execute(select(ScanDeviceLink, Asset).join(Asset, Asset.id == ScanDeviceLink.asset_id)
                      .where(ScanDeviceLink.device_id.in_(ids))
                      .execution_options(populate_existing=True))
    return {link.device_id: (link, asset) for link, asset in rows}


def result_links(db: Session, device_ids, *, with_assets: bool) -> dict[int, dict]:
    """Cho trang chi tiết phiên quét: mỗi thiết bị đang gắn hay đang chờ. Tài sản (id, mã, tên)
    chỉ đi kèm khi người xem có asset.view_all; người chỉ có scan.view chỉ biết "đã gắn"."""
    links = links_of(db, device_ids)
    return {device_id: {"link_state": "linked" if device_id in links else "pending",
                        "asset": links[device_id][1] if with_assets and device_id in links else None}
            for device_id in device_ids}


def source_of(db: Session, asset_id: int) -> dict | None:
    """Thiết bị quét đang gắn với một tài sản, cho hồ sơ kỹ thuật của tài sản; None khi không có."""
    link = db.execute(select(ScanDeviceLink).where(ScanDeviceLink.asset_id == asset_id)
                      .execution_options(populate_existing=True)).scalar_one_or_none()
    if link is None:
        return None
    device = db.get(ScanDevice, link.device_id)
    latest = latest_result(db, device.id)
    return {"id": device.id, "hostname": device.hostname, "matched_by": link.matched_by,
            "ip_address": latest.ip_address if latest else None,
            "outcome": latest.outcome if latest else None,
            "last_seen": latest.scanned_at if latest else None}


def has_deep_data(device: ScanDevice) -> bool:
    """Thiết bị đã từng quét sâu được (cùng điều kiện với `scan_results.deep_report`)."""
    return device.identity is not None or device.os is not None or device.compute is not None


# ----- So khớp và ghi tự động -----

def _match_report(db: Session, device: ScanDevice, result: HostResult, deep_now: bool) -> dict | None:
    """Dữ liệu dùng để so khớp. Sâu hay nông xét theo dữ liệu ĐÃ LƯU của thiết bị, không theo kết
    quả lần này: thiết bị từng quét sâu mà lần này chỉ dò được vẫn so theo serial, nếu không nó
    sẽ gắn lại theo MAC vào đúng tài sản mà chốt 1 vừa gỡ. None = không có gì để so."""
    stored = scan_results.deep_report(db, device, software=False)
    if stored is None:
        return {"mac_address": device.mac_address} if device.mac_address else None
    # device.hostname có thể là tên từ DNS ngược; chỉ tên do máy tự báo ở lần này mới được so
    stored["hostname"] = result.report.get("hostname") if deep_now else None
    return stored


def _try_link(db: Session, device: ScanDevice, result: HostResult, deep_now: bool) -> tuple[ScanDeviceLink, Asset] | None:
    report = _match_report(db, device, result, deep_now)
    if report is None:
        set_pending(db, device.id, NO_MAC)
        return None
    shallow = "serial_number" not in report

    def taken(asset: Asset, label: str) -> str | None:
        return other_device_reason(db, device.id, asset, label)

    asset, key, reason = inventory.find_asset(db, report, taken)
    if asset is not None:
        # Khóa tài sản rồi so lại: giữa lần đọc và lúc có khóa, tài sản có thể vừa được gắn với
        # thiết bị khác hoặc vừa đổi serial
        locked = lock_asset(db, asset.id)
        again, key, reason = inventory.find_asset(db, report, taken)
        if locked is None or again is None or again.id != asset.id:
            asset, reason = None, reason or CHANGED
        else:
            asset = locked
    if asset is None:
        if shallow and reason == inventory.NO_MATCH:
            reason = SHALLOW_NO_MATCH
        set_pending(db, device.id, reason)
        return None
    return attach(db, device.id, asset, key), asset


def _serial_changed(link: ScanDeviceLink, asset: Asset, serial: str) -> str:
    label = inventory.MATCH_LABELS.get(link.matched_by)
    if label is None or link.matched_by == "serial":
        return (
            f"Thiết bị này từng tự gắn với tài sản {asset.asset_tag}, nhưng nay máy báo serial {serial} "
            f"còn tài sản ghi {asset.serial_number}. Kiểm tra rồi gắn bằng tay nếu đúng là một máy."
        )
    return inventory.serial_conflict(label, asset, serial)


def merge(db: Session, device: ScanDevice, result: HostResult, *, now: datetime,
          software_before: list[tuple[str, str]] | None) -> None:
    """So khớp và ghi vào tài sản cho một kết quả vừa lưu (gọi ngay sau scan_results.store, khi
    dòng scan_device đã được khóa). Tự gắn không ghi custody_log: không có người thao tác, cách
    khớp nằm ở scan_device_link.matched_by.

    `software_before` là danh sách phần mềm của THIẾT BỊ trước lần lưu vừa rồi, do
    `scan_results.store` trả về (None khi lần này không ghi phần mềm). Lịch sử cài / gỡ chỉ được
    ghi khi danh sách đang nằm trên tài sản đúng là danh sách đó, tức do chính thiết bị này ghi ở
    lần quét trước. Tài sản đang mang danh sách của một nguồn khác (agent vừa bị thu hồi để lại,
    trong khi thiết bị đã gắn từ trước) thì chỗ khác nhau là khác nhau giữa hai nguồn, không phải
    cài hay gỡ: lần quét này chỉ đưa tài sản về danh sách của thiết bị, từ lần sau mới ghi."""
    deep_now = result.outcome == RESULT_DEEP and isinstance(result.report, dict)
    had_mac = clean_mac(result.mac_address) is not None

    link = link_of(db, device.id)
    was_linked = link is not None  # đã gắn từ trước lần quét này (một điều kiện để ghi lịch sử cài / gỡ)
    if link is None:
        if is_held(db, device.id):  # một người đã bỏ gắn: chờ người quyết, giữ nguyên câu lý do
            return
        linked = _try_link(db, device, result, deep_now)
        if linked is None:
            return
        link, asset = linked
    else:
        asset = None

    # Chốt 3: thấy nông chỉ theo IP không chứng minh được đây vẫn là máy đã gắn
    if not deep_now and not had_mac:
        return
    if asset is None:
        asset = lock_asset(db, link.asset_id)
        if asset is None:
            return

    if deep_now:
        # Chốt 1, xét trước mọi lần ghi (kể cả last_seen của tài sản đang gắn agent)
        serial = inventory.meaningful(result.report.get("serial_number"))
        if link.matched_by not in HUMAN_LINKS and serial and asset.serial_number \
                and not inventory.same_serial(asset, serial):
            detach(db, link, _serial_changed(link, asset, serial))
            return

    if not deep_now or has_agent(db, asset.id):
        inventory.touch(asset, now)
        return
    report = asset_report(db, device, result.ip, software=result.software is not None)
    if report is None:  # không thể xảy ra sau store_deep, nhưng đừng ghi gì khi không có dữ liệu
        inventory.touch(asset, now)
        return
    software = report.pop("software", None)
    inventory.apply_scan(db, asset, report, software=software, seen=now,
                         track=was_linked and software_before is not None, same_source=software_before)
