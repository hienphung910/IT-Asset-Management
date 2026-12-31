"""Lưu kết quả quét một máy vào các bảng scan_device* và scan_result (NV-1.1.3).

Không hàm nào ở đây tự commit: services/scan_runs.py gọi `store` cho từng máy rồi commit. Tệp
này chỉ ghi dữ liệu của NGUỒN (thiết bị do quét phát hiện); không đọc và không ghi bảng asset.
Thiết bị mới nhận một dòng scan_device_pending với lý do trung tính; việc so khớp với tài sản và
ghi vào tài sản nằm ở services/scan_merge.py, chạy ngay sau `store` trong cùng transaction.

Nhận ra thiết bị (`find_device`):
1. Kết quả có MAC và đã có thiết bị mang MAC đó: là thiết bị đó, dù lần này nó ở địa chỉ khác.
2. Kết quả có MAC chưa thiết bị nào mang: nếu thiết bị có kết quả gần nhất ở đúng IP này chưa có
   MAC thì coi là cùng một máy và ghi MAC vào nó (lần trước chỉ dò, lần này quét sâu mới biết
   MAC); còn nếu thiết bị đó mang MAC khác thì đây là máy khác vừa nhận IP này, tạo thiết bị mới.
3. Kết quả không có MAC: là thiết bị có kết quả gần nhất ở đúng IP này.
MAC mạnh hơn IP. Khi MAC vừa thấy thuộc thiết bị A mà IP này trước đó là của thiết bị B chưa có
MAC, kết quả thuộc về A; B giữ nguyên, không gộp và không xóa (khóa SSH đã duyệt của B không bao
giờ được chuyển sang thiết bị khác).

Một phiên có nhiều nhất một dòng scan_result cho một thiết bị. Máy có hai địa chỉ trong cùng mục
tiêu (nhận ra bằng MAC) thì giữ kết quả tốt hơn (quét sâu > chưa quét sâu > lỗi) và ghi chú địa
chỉ còn lại vào câu lý do nếu có.
"""
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..models import (
    AUDIT_SCAN_DEVICE, AUDIT_UPDATE, RESULT_DEEP, RESULT_ERROR, RESULT_SHALLOW, ScanDevice, ScanDeviceCompute, ScanDeviceDisk,
    ScanDeviceIdentity, ScanDeviceNic, ScanDeviceNicAddress, ScanDeviceOs, ScanDevicePending,
    ScanDeviceSoftware, ScanDeviceSshKey, ScanDeviceSshKeySeen, ScanResult, ScanResultMessage, User,
)
from ..scanner import DEVICE_TYPES, HostResult
from ..scanner.errors import HOST_KEY
from ..scanner.report import clean_mac
from . import audit
from .custody import BusinessError
from .inventory import meaningful

# Lý do chờ của thiết bị vừa tạo, trước khi bước so khớp (scan_merge.merge) chạy lần đầu
PENDING_REASON = "Chưa so khớp với tài sản nào."
MESSAGE_MAX = 500      # scan_result_message.message
FINGERPRINT_MAX = 120  # scan_device_ssh_key.fingerprint
DELETE_CHUNK = 500

_RANK = {RESULT_ERROR: 0, RESULT_SHALLOW: 1, RESULT_DEEP: 2}

IDENTITY_FIELDS = ("serial_number", "bios_uuid", "manufacturer", "model", "bios_version")
OS_FIELDS = ("os_name", "os_version", "kernel")
COMPUTE_FIELDS = ("cpu_model", "cpu_cores", "cpu_threads", "memory_mb")
DISK_TEXT_FIELDS = ("name", "model", "serial", "kind")


def cut(text: str | None, limit: int = MESSAGE_MAX) -> str | None:
    """Cắt cho vừa cột, kết thúc bằng "…". MySQL ở chế độ strict từ chối chuỗi dài hơn cột."""
    if text is None:
        return None
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _fit(model, field: str, value):
    """Giá trị của một cột: chuỗi được cắt theo độ dài cột, số phải là số, còn lại là trống."""
    if value is None or value == "":
        return None
    length = getattr(model.__table__.c[field].type, "length", None)
    if length is not None:
        return str(value)[:length]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _fingerprint(value) -> str | None:
    """Dấu vân tay dài hơn cột thì bỏ hẳn: cắt bớt thì sẽ không bao giờ khớp với khóa thật."""
    if not value or not isinstance(value, str) or len(value) > FINGERPRINT_MAX:
        return None
    return value


# ----- Khóa máy chủ SSH đã duyệt -----

def _latest_result_ids():
    """Id của dòng scan_result mới nhất ở từng IP."""
    return select(func.max(ScanResult.id)).group_by(ScanResult.ip_address)


def known_host_keys(db: Session) -> dict[str, list[str]]:
    """{IP: [dấu vân tay đã duyệt]} để truyền cho lõi quét. Với mỗi IP chỉ lấy khóa đã duyệt của
    thiết bị có kết quả GẦN NHẤT ở đúng IP đó; IP chưa từng thấy, hoặc thiết bị gần nhất ở đó
    chưa có khóa đã duyệt, thì không có trong kết quả, và lõi quét (chạy với
    require_known_host_key=True) sẽ không gửi bí mật SSH nào tới đó. Mọi nhầm lẫn về việc thiết
    bị nào đang ở IP nào vì thế chỉ dẫn tới "không gửi bí mật"."""
    stmt = (select(ScanResult.ip_address, ScanDeviceSshKey.fingerprint)
            .join(ScanDeviceSshKey, ScanDeviceSshKey.device_id == ScanResult.device_id)
            .where(ScanResult.id.in_(_latest_result_ids())))
    return {ip: [fingerprint] for ip, fingerprint in db.execute(stmt)}


def approved_key_at(db: Session, ip: str) -> str | None:
    """Khóa đã duyệt của thiết bị có kết quả gần nhất ở một IP (cùng quy tắc với known_host_keys)."""
    device = latest_device_at(db, ip)
    if device is None or device.ssh_key is None:
        return None
    return device.ssh_key.fingerprint


def approve_host_key(db: Session, device_id: int, fingerprint: str, *, actor: User, ip: str | None) -> ScanDevice:
    """Duyệt khóa máy chủ SSH đang chờ của một thiết bị (chưa commit): chép dấu vân tay sang
    scan_device_ssh_key (sửa tại chỗ nếu đã có), xóa dòng chờ duyệt và ghi nhật ký kiểm toán.

    `fingerprint` là dấu vân tay người duyệt đang nhìn thấy. Nó phải đúng là khóa đang chờ: nếu
    một phiên quét vừa thấy khóa khác thì từ chối (409), để không ai duyệt nhầm một khóa mình
    chưa xem."""
    device = db.execute(select(ScanDevice).where(ScanDevice.id == device_id).with_for_update()
                        .execution_options(populate_existing=True)).scalar_one_or_none()
    if device is None:
        raise BusinessError("Không tìm thấy thiết bị này.", 404)
    seen = device.ssh_key_seen
    if seen is None or seen.fingerprint != fingerprint:
        raise BusinessError("Khóa máy chủ SSH đang chờ duyệt của thiết bị này đã thay đổi hoặc đã được "
                            "duyệt. Tải lại trang rồi xem lại dấu vân tay.")
    old = device.ssh_key.fingerprint if device.ssh_key is not None else None
    if device.ssh_key is None:
        device.ssh_key = ScanDeviceSshKey(fingerprint=fingerprint)
    else:
        device.ssh_key.fingerprint = fingerprint
    device.ssh_key_seen = None
    audit.add_log(db, actor=actor, ip=ip, object_type=AUDIT_SCAN_DEVICE, object_id=device.id,
                  action=AUDIT_UPDATE, changes=[("ssh_host_key", old, fingerprint)])
    return device


# ----- Nhận ra thiết bị -----

def latest_device_at(db: Session, ip: str) -> ScanDevice | None:
    device_id = db.scalar(select(ScanResult.device_id).where(ScanResult.ip_address == ip)
                          .order_by(ScanResult.id.desc()).limit(1))
    return db.get(ScanDevice, device_id) if device_id is not None else None


def _seen_in_run(db: Session, run_id: int, device: ScanDevice) -> ScanResult | None:
    return db.scalar(select(ScanResult).where(ScanResult.run_id == run_id, ScanResult.device_id == device.id))


def _is_another_machine(db: Session, device: ScanDevice, report: dict | None) -> bool:
    """Thiết bị chỉ nhận ra được nhờ IP: báo cáo quét sâu vừa nhận có mâu thuẫn với định danh đã
    lưu của thiết bị đó không. Mâu thuẫn = cả hai bên đều có serial (hoặc BIOS UUID) có nghĩa mà
    khác nhau. Bên nào thiếu thì không coi là mâu thuẫn."""
    if not isinstance(report, dict):
        return False
    stored = db.execute(select(ScanDeviceIdentity).where(ScanDeviceIdentity.device_id == device.id)
                        .execution_options(populate_existing=True)).scalar_one_or_none()
    if stored is None:
        return False
    for field in ("serial_number", "bios_uuid"):
        old, new = meaningful(getattr(stored, field)), meaningful(_fit(ScanDeviceIdentity, field, report.get(field)))
        if old and new and old.lower() != new.lower():
            return True
    return False


def find_device(db: Session, run_id: int, ip: str, mac: str | None,
                report: dict | None = None) -> ScanDevice | None:
    """Thiết bị đã biết ứng với một kết quả, theo ba quy tắc ở đầu tệp; None = thiết bị mới.

    `report` là báo cáo của kết quả quét sâu (None với kết quả chưa quét sâu). Ở hai nhánh chỉ
    dựa vào IP, thiết bị đang ở IP đó mà serial hoặc BIOS UUID đã lưu khác báo cáo này thì là máy
    khác vừa nhận IP: tạo thiết bị mới, không nhận MAC vào và không ghi đè dữ liệu của thiết bị cũ."""
    at_ip = latest_device_at(db, ip)
    if mac:
        by_mac = db.scalar(select(ScanDevice).where(ScanDevice.mac_address == mac))
        if by_mac is not None:
            return by_mac
        if at_ip is not None and at_ip.mac_address is None and _seen_in_run(db, run_id, at_ip) is None \
                and not _is_another_machine(db, at_ip, report):
            at_ip.mac_address = mac  # cùng một máy, nay mới biết MAC
            return at_ip
        return None
    # Không có MAC thì chỉ còn IP để nhận. Thiết bị đó đã có kết quả ở địa chỉ khác trong chính
    # phiên này thì không đủ căn cứ để nói hai địa chỉ là một máy: coi là thiết bị mới.
    if at_ip is not None and _seen_in_run(db, run_id, at_ip) is not None:
        return None
    if at_ip is not None and _is_another_machine(db, at_ip, report):
        return None
    return at_ip


def lock_device(db: Session, device_id: int) -> None:
    """Khóa dòng scan_device (SELECT … FOR UPDATE; SQLite bỏ qua). Mọi đường ghi vào một thiết bị
    và tài sản của nó đều khóa theo cùng thứ tự: dòng thiết bị trước, dòng asset sau."""
    db.execute(select(ScanDevice.id).where(ScanDevice.id == device_id).with_for_update())


# ----- Dữ liệu quét sâu -----

def _set_row(device: ScanDevice, attr: str, model, fields: tuple[str, ...], report: dict) -> None:
    """Dòng 1:1 của thiết bị: chưa có thì thêm, có rồi thì sửa tại chỗ những cột đã đổi."""
    values = {field: _fit(model, field, report.get(field)) for field in fields}
    row = getattr(device, attr)
    if row is None:
        setattr(device, attr, model(**values))
        return
    for field, value in values.items():
        if getattr(row, field) != value:
            setattr(row, field, value)


def _same_size(a: float | None, b: float | None) -> bool:
    """Dung lượng đĩa đọc lại từ cột FLOAT của MySQL chỉ còn khoảng 6 chữ số có nghĩa."""
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= max(0.05, abs(b) * 1e-5)


def _sync_disks(device: ScanDevice, disks: list[dict]) -> None:
    """Chỉ ghi phần thay đổi: đĩa đã có dòng giống hệt thì giữ dòng đó, thừa thì xóa, thiếu thì thêm."""
    remaining = list(device.disks)
    for disk in disks:
        if not isinstance(disk, dict):
            continue
        texts = tuple(_fit(ScanDeviceDisk, field, disk.get(field)) for field in DISK_TEXT_FIELDS)
        size = _fit(ScanDeviceDisk, "size_gb", disk.get("size_gb"))
        match = next((row for row in remaining
                      if tuple(getattr(row, f) for f in DISK_TEXT_FIELDS) == texts
                      and _same_size(row.size_gb, size)), None)
        if match is not None:
            remaining.remove(match)
        else:
            device.disks.append(ScanDeviceDisk(size_gb=size, **dict(zip(DISK_TEXT_FIELDS, texts))))
    for row in remaining:
        device.disks.remove(row)


def _sync_nics(device: ScanDevice, nics: list[dict]) -> None:
    """Card mạng nhận ra bằng (tên, MAC); địa chỉ của từng card thêm bớt từng dòng."""
    remaining = list(device.nics)
    for nic in nics:
        if not isinstance(nic, dict):
            continue
        name = _fit(ScanDeviceNic, "name", nic.get("name"))
        mac = _fit(ScanDeviceNic, "mac", nic.get("mac"))
        row = next((r for r in remaining if (r.name, r.mac) == (name, mac)), None)
        if row is None:
            row = ScanDeviceNic(name=name, mac=mac)
            device.nics.append(row)
        else:
            remaining.remove(row)
        wanted = list(dict.fromkeys(
            _fit(ScanDeviceNicAddress, "ipv4", ip) for ip in (nic.get("ipv4") or []) if ip))
        for address in list(row.addresses):
            if address.ipv4 not in wanted:
                row.addresses.remove(address)
        have = {address.ipv4 for address in row.addresses}
        for ip in wanted:
            if ip not in have:
                row.addresses.append(ScanDeviceNicAddress(ipv4=ip))
    for row in remaining:
        device.nics.remove(row)


def _sync_software(db: Session, device: ScanDevice, software: list[dict]) -> list[tuple[str, str]]:
    """Phần mềm theo lần quét sâu gần nhất: xóa dòng không còn, thêm dòng mới, dòng không đổi thì
    không đụng tới. Bảng không có unique nên tự bảo đảm không lặp (tên, phiên bản). Trả về danh
    sách (tên, phiên bản) ĐANG LƯU trước lần ghi này."""
    wanted: dict[tuple[str, str], None] = {}
    for item in software:
        if not isinstance(item, dict):
            continue
        name = _fit(ScanDeviceSoftware, "name", item.get("name"))
        if name:
            wanted[(name, _fit(ScanDeviceSoftware, "version", item.get("version")) or "")] = None
    kept: set[tuple[str, str]] = set()
    stale: list[int] = []
    before: list[tuple[str, str]] = []
    rows = db.execute(select(ScanDeviceSoftware.id, ScanDeviceSoftware.name, ScanDeviceSoftware.version)
                      .where(ScanDeviceSoftware.device_id == device.id))
    for row_id, name, version in rows:
        key = (name, version)
        before.append(key)
        if key in wanted and key not in kept:
            kept.add(key)
        else:
            stale.append(row_id)
    for start in range(0, len(stale), DELETE_CHUNK):
        db.execute(delete(ScanDeviceSoftware).where(ScanDeviceSoftware.id.in_(stale[start:start + DELETE_CHUNK])))
    db.add_all(ScanDeviceSoftware(device_id=device.id, name=name, version=version)
               for name, version in wanted if (name, version) not in kept)
    return before


def store_deep(db: Session, device: ScanDevice, report: dict,
               software: list[dict] | None) -> list[tuple[str, str]] | None:
    """Ghi dữ liệu của một lần quét sâu vào bảy bảng scan_device_*. `software is None` nghĩa là
    lần này KHÔNG THU ĐƯỢC danh sách phần mềm: giữ nguyên phần mềm đã lưu. Danh sách rỗng mới
    nghĩa là máy không có phần mềm nào.

    Trả về danh sách phần mềm của thiết bị TRƯỚC lần ghi này (None khi lần này không ghi phần
    mềm): `scan_merge.merge` cần nó để biết phần chênh trên tài sản là cài / gỡ thật hay chỉ là
    chỗ khác nhau giữa hai nguồn."""
    _set_row(device, "identity", ScanDeviceIdentity, IDENTITY_FIELDS, report)
    _set_row(device, "os", ScanDeviceOs, OS_FIELDS, report)
    _set_row(device, "compute", ScanDeviceCompute, COMPUTE_FIELDS, report)
    _sync_disks(device, report.get("disks") or [])
    _sync_nics(device, report.get("nics") or [])
    return _sync_software(db, device, software) if software is not None else None


def deep_report(db: Session, device: ScanDevice, *, software: bool = True) -> dict | None:
    """Dựng lại dict cùng dạng báo cáo của agent (AgentReportIn, kể cả `software`) từ dữ liệu
    quét sâu đã lưu của một thiết bị; None khi thiết bị chưa quét sâu lần nào. scan_merge dùng hàm
    này để so khớp và chép dữ liệu sang tài sản bằng cùng đường với báo cáo của agent. `ip_address`
    không có ở đây: IP gần nhất nằm ở scan_result. `software=False` thì bỏ khóa `software` (một
    máy có hàng nghìn dòng; bước so khớp không cần tới)."""
    if device.identity is None and device.os is None and device.compute is None:
        return None
    report: dict = {"hostname": device.hostname, "mac_address": device.mac_address}
    for row, fields in ((device.identity, IDENTITY_FIELDS), (device.os, OS_FIELDS), (device.compute, COMPUTE_FIELDS)):
        for field in fields:
            report[field] = getattr(row, field) if row is not None else None
    report["disks"] = [{"name": d.name, "model": d.model, "serial": d.serial, "size_gb": d.size_gb, "kind": d.kind}
                       for d in sorted(device.disks, key=lambda d: d.id)]
    report["nics"] = [{"name": n.name, "mac": n.mac, "ipv4": sorted(a.ipv4 for a in n.addresses)}
                      for n in sorted(device.nics, key=lambda n: n.id)]
    if not software:
        return report
    rows = db.execute(select(ScanDeviceSoftware.name, ScanDeviceSoftware.version)
                      .where(ScanDeviceSoftware.device_id == device.id)
                      .order_by(ScanDeviceSoftware.name, ScanDeviceSoftware.version))
    report["software"] = [{"name": name, "version": version or None} for name, version in rows]
    return report


# ----- Khóa máy chủ SSH vừa thấy và câu lý do -----

def _note_host_key(device: ScanDevice, fingerprint: str | None) -> None:
    """Sau một kết quả có dấu vân tay: trùng khóa đã duyệt thì hết chờ duyệt; khác, hoặc chưa có
    khóa đã duyệt, thì khóa vừa thấy là khóa đang chờ duyệt (sửa tại chỗ nếu đã có dòng)."""
    if fingerprint is None:
        return
    if device.ssh_key is not None and device.ssh_key.fingerprint == fingerprint:
        device.ssh_key_seen = None
    elif device.ssh_key_seen is None:
        device.ssh_key_seen = ScanDeviceSshKeySeen(fingerprint=fingerprint)
    elif device.ssh_key_seen.fingerprint != fingerprint:
        device.ssh_key_seen.fingerprint = fingerprint


def _host_key_sentence(device: ScanDevice, fingerprint: str | None, key_was_passed: bool) -> str:
    """Câu nói rõ vì sao SSH bị chặn. Hai trường hợp chính phải khác nhau bằng chữ: người xem
    cần biết đây là máy chưa duyệt lần nào hay là máy vừa đổi khóa."""
    seen = f" (khóa vừa thấy: {fingerprint})" if fingerprint else ""
    if key_was_passed:
        return ("Khóa máy chủ SSH đã đổi so với khóa đã duyệt nên chưa đăng nhập" + seen + ". Nếu máy vừa "
                "được cài lại thì duyệt khóa mới rồi quét lại; nếu không, có thể một máy khác đang dùng địa chỉ này.")
    if fingerprint and device.ssh_key is not None and device.ssh_key.fingerprint == fingerprint:
        return ("Thiết bị này vừa đổi địa chỉ nên phiên này chưa đăng nhập SSH; khóa máy chủ khớp với "
                "khóa đã duyệt, phiên sau sẽ đăng nhập.")
    return ("Chưa duyệt khóa máy chủ SSH nên chưa đăng nhập" + seen + ". Duyệt khóa này rồi quét lại.")


def _message(result: HostResult, device: ScanDevice, fingerprint: str | None, key_was_passed: bool) -> str | None:
    """Câu lý do của một máy chưa quét sâu được hoặc bị lỗi; None với máy đã quét sâu. Câu của lõi
    quét đã nêu lý do và tên các bộ đã thử; riêng câu về khóa máy chủ SSH được thay bằng câu của
    hệ thống này, vì lõi quét không biết khóa nào đã được duyệt."""
    if result.outcome == RESULT_DEEP:
        return None
    text = result.message or "Chưa quét sâu được máy này."
    blocked = [a for a in result.attempts if a.kind == HOST_KEY and a.message]
    if blocked:
        sentence = _host_key_sentence(device, fingerprint, key_was_passed)
        replaced = text
        for attempt in blocked:
            replaced = replaced.replace(attempt.message, sentence, 1)
        text = replaced if replaced != text else f"{sentence} {text}"
    return cut(text)


def _also_at(text: str | None, ip: str) -> str | None:
    if text is None:
        return None
    return cut(f"{text} Thiết bị này còn trả lời ở địa chỉ {ip}.")


# ----- Lưu một kết quả -----

def store(db: Session, run_id: int, result: HostResult, *, key_was_passed: bool,
          now: datetime) -> tuple[ScanResult, list[tuple[str, str]] | None]:
    """Lưu kết quả của một máy đang sống: nhận ra hoặc tạo thiết bị, ghi dữ liệu quét sâu (nếu
    có), ghi khóa máy chủ SSH vừa thấy, rồi ghi dòng scan_result (kèm câu lý do). Trả về dòng
    scan_result và danh sách phần mềm của thiết bị trước lần ghi này (xem `store_deep`; None khi
    lần này không ghi phần mềm), để chuyển cho `scan_merge.merge`.

    `key_was_passed`: phiên này có truyền khóa đã duyệt nào cho IP của kết quả không; quyết định
    câu "chưa duyệt khóa" hay "khóa đã đổi".

    Kết quả chưa quét sâu hoặc lỗi không xóa gì của dữ liệu quét sâu đã có. Hàm có flush và có
    thể ném IntegrityError khi một phiên khác vừa tạo thiết bị cùng MAC: bên gọi rollback rồi gọi
    lại, lần sau sẽ tìm thấy thiết bị đó."""
    outcome = result.outcome if result.outcome in _RANK else RESULT_ERROR
    mac = clean_mac(result.mac_address)
    hostname = _fit(ScanDevice, "hostname", result.hostname)
    device_type = result.device_type if result.device_type in DEVICE_TYPES else "unknown"

    deep = outcome == RESULT_DEEP and isinstance(result.report, dict)
    device = find_device(db, run_id, result.ip, mac, result.report if deep else None)
    if device is not None:
        lock_device(db, device.id)
    if device is None:
        device = ScanDevice(mac_address=mac, hostname=hostname, device_type=device_type)
        device.pending = ScanDevicePending(reason=PENDING_REASON)
        db.add(device)
        db.flush()  # cần id cho scan_result và scan_device_software
    elif outcome == RESULT_DEEP:
        # Máy tự báo: tin hơn những gì đoán được khi dò
        if hostname and device.hostname != hostname:
            device.hostname = hostname
        if device_type != "unknown" and device.device_type != device_type:
            device.device_type = device_type
    else:
        # Chỉ dò: bổ sung chỗ còn trống, không ghi đè những gì một lần quét sâu đã biết
        if hostname and not device.hostname:
            device.hostname = hostname
        if device_type != "unknown" and device.device_type == "unknown":
            device.device_type = device_type

    software_before = store_deep(db, device, result.report, result.software) if deep else None

    fingerprint = _fingerprint(result.ssh_host_key)
    message = _message(result, device, fingerprint, key_was_passed)
    _note_host_key(device, fingerprint)
    protocol = _fit(ScanResult, "protocol", result.protocol)

    row = _seen_in_run(db, run_id, device)
    if row is None:
        row = ScanResult(run_id=run_id, device_id=device.id, ip_address=result.ip, outcome=outcome,
                         protocol=protocol, scanned_at=now)
        if message is not None:
            row.note = ScanResultMessage(message=message)
        db.add(row)
    elif _RANK[outcome] > _RANK[row.outcome]:
        # Cùng thiết bị, địa chỉ thứ hai cho kết quả tốt hơn: dòng của phiên chuyển sang địa chỉ này
        message = _also_at(message, row.ip_address)
        row.ip_address, row.outcome, row.protocol, row.scanned_at = result.ip, outcome, protocol, now
        if message is None:
            row.note = None
        elif row.note is None:
            row.note = ScanResultMessage(message=message)
        else:
            row.note.message = message
    elif row.note is not None:
        row.note.message = _also_at(row.note.message, result.ip)
    db.flush()
    return row, software_before
