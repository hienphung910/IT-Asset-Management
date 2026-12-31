"""Hợp nhất dữ liệu của các nguồn tự động vào tài sản (NV-1.3.1).

Ba việc: tìm tài sản khớp với một máy vừa báo cáo, chép dữ liệu kỹ thuật của báo cáo vào tài
sản, và gắn / bỏ gắn một agent với một tài sản. Không hàm nào ở đây commit: người gọi commit
một lần để mọi thay đổi nằm cùng transaction.

Có hai nguồn: agent (find_match, apply_report, link, unlink) và thiết bị do quét mạng phát hiện
(services/scan_merge.py, dùng lại find_asset, apply_scan, touch, clear_technical ở đây). Agent
thắng quét mạng: tài sản đang gắn một agent thì quét mạng chỉ đẩy last_seen.

Không nguồn nào ghi vào các trường do người quản lý: mã tài sản, tên, serial_number,
model_id (hãng, model, danh mục), người giữ, vị trí, trạng thái, ghi chú. Serial, hãng và model
mà máy tự báo nằm trong asset.hardware, để đối chiếu với phần người nhập.
"""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Agent, Asset, AssetSoftware
from . import software_watch

# Thứ tự ưu tiên khi so khớp, theo FR-1.3 của SRS: (khóa, nhãn để ghép vào câu thông báo)
MATCH_LABELS = {
    "serial": "serial",
    "bios_uuid": "BIOS UUID",
    "mac": "địa chỉ MAC",
    "hostname": "tên máy",
}

# Các cột của asset lấy thẳng từ báo cáo
_COLUMNS = ["hostname", "bios_uuid", "mac_address", "ip_address", "os_name", "os_version"]
# Phần còn lại của báo cáo gom vào asset.hardware
_HARDWARE_KEYS = [
    "platform", "serial_number", "manufacturer", "model", "bios_version", "kernel",
    "cpu_model", "cpu_cores", "cpu_threads", "memory_mb", "disks", "nics",
]

# Giá trị nhà sản xuất để mặc định khi không ghi serial / tên máy thật. Coi như không có,
# nếu không hàng loạt máy lắp ráp sẽ "trùng serial" với nhau.
_JUNK = {
    "0", "none", "null", "n/a", "na", "unknown", "default", "default string", "not specified",
    "not available", "not applicable", "to be filled by o.e.m.", "to be filled by oem",
    "system serial number", "system product name", "system manufacturer", "system version",
    "chassis serial number", "base board serial number", "oem", "o.e.m.", "empty", "invalid",
    "123456789", "0123456789", "1234567890", "serial", "xxxxxxxx",
    "localhost", "localhost.localdomain",
    # UUID mẫu của một số bo mạch chủ
    "03000200-0400-0500-0006-000700080009",
}


def now() -> datetime:
    """Giờ của máy chủ, không kèm múi giờ: cùng kiểu với CURRENT_TIMESTAMP mà MySQL ghi vào
    các cột created_at, để hai loại thời điểm hiện cạnh nhau không lệch múi giờ."""
    return datetime.now().replace(microsecond=0)


def meaningful(value: str | None) -> str | None:
    """Trả về giá trị nếu nó dùng được để nhận ra một máy, ngược lại trả None."""
    if not value:
        return None
    value = value.strip()
    low = value.lower()
    if not value or low in _JUNK:
        return None
    # Toàn một ký tự lặp lại (000000, FFFFFFFF, 00000000-0000-...) cũng là giá trị mặc định
    if len(set(low.replace("-", "").replace(":", "").replace(" ", ""))) <= 1:
        return None
    return value


def _macs(report: dict) -> list[str]:
    """Mọi địa chỉ MAC của máy. Laptop đổi giữa Wi-Fi và dây mạng nên không chỉ so card đang dùng."""
    found = [report.get("mac_address")] + [n.get("mac") for n in report.get("nics") or []]
    return list(dict.fromkeys(m for m in found if m))


NO_MATCH = "Không khớp tài sản nào đã có."


def serial_conflict(label: str, asset: Asset, serial: str) -> str:
    """Câu lý do khi một khóa yếu hơn serial khớp nhưng serial máy báo khác serial đã ghi."""
    return (
        f"Trùng {label} với tài sản {asset.asset_tag} nhưng serial khác nhau (máy báo "
        f"{serial}, tài sản ghi {asset.serial_number}). Kiểm tra rồi gắn bằng tay nếu "
        "đúng là một máy."
    )


def same_serial(asset: Asset, serial: str) -> bool:
    """Serial máy báo có trùng serial đã ghi của tài sản không (không phân biệt hoa thường)."""
    return (asset.serial_number or "").strip().lower() == serial.lower()


def find_asset(db: Session, report: dict, taken) -> tuple[Asset | None, str | None, str | None]:
    """Tìm tài sản ứng với một máy theo thứ tự serial > BIOS UUID > MAC > tên máy. Dùng chung cho
    mọi nguồn tự động: `report` là dict cùng dạng báo cáo của agent (khóa nào thiếu hoặc vô nghĩa
    thì bỏ qua khóa đó).

    `taken(asset, label)` là phần riêng của từng nguồn: trả câu lý do khi tài sản vừa khớp đang
    bị một máy khác CÙNG NGUỒN giữ (agent khác, thiết bị quét khác), None khi còn trống.

    Trả về (tài sản, khớp theo khóa nào, None) khi chắc chắn; còn không thì (None, None, lý do)."""
    serial = meaningful(report.get("serial_number"))
    uuid = meaningful(report.get("bios_uuid"))
    hostname = meaningful(report.get("hostname"))
    # So bằng lower() ở cả hai vế: MySQL so không phân biệt hoa thường, SQLite thì có
    checks = [
        ("serial", serial, func.lower(Asset.serial_number) == (serial or "").lower()),
        ("bios_uuid", uuid, func.lower(Asset.bios_uuid) == (uuid or "").lower()),
        ("mac", ", ".join(_macs(report)), Asset.mac_address.in_(_macs(report))),
        ("hostname", hostname, func.lower(Asset.hostname) == (hostname or "").lower()),
    ]
    for key, value, condition in checks:
        if not value:
            continue
        found = db.scalars(select(Asset).where(condition).order_by(Asset.id).limit(4)).all()
        if not found:
            continue
        label = MATCH_LABELS[key]
        if len(found) > 1:
            tags = ", ".join(a.asset_tag for a in found[:3]) + ("…" if len(found) > 3 else "")
            return None, None, (
                f"Có nhiều tài sản cùng {label} với máy này ({tags}). "
                "Kiểm tra rồi gắn bằng tay vào đúng tài sản."
            )
        asset = found[0]
        reason = taken(asset, label)
        if reason is not None:
            return None, None, reason
        if key != "serial" and serial and asset.serial_number and not same_serial(asset, serial):
            return None, None, serial_conflict(label, asset, serial)
        return asset, key, None
    return None, None, NO_MATCH


def find_match(db: Session, agent: Agent) -> tuple[Asset | None, str | None, str | None]:
    """Tìm tài sản ứng với máy của agent (xem find_asset). Không tự gắn khi tài sản khớp đang gắn
    với một agent khác; máy khi đó nằm lại ở danh sách chờ người xác nhận."""
    def taken(asset: Asset, label: str) -> str | None:
        other = db.scalar(select(Agent).where(Agent.asset_id == asset.id, Agent.id != agent.id))
        if other is None:
            return None
        return (
            f"Khớp tài sản {asset.asset_tag} theo {label}, nhưng tài sản này đang gắn với agent "
            f"khác ({other.hostname or f'số {other.id}'}). Nếu đây là cùng một máy vừa cài lại "
            "agent thì thu hồi agent cũ."
        )

    return find_asset(db, agent.report or {}, taken)


def hardware_of(report: dict | None) -> dict:
    """Phần cấu hình của một báo cáo, đúng dạng cột asset.hardware."""
    report = report or {}
    return {k: report.get(k) for k in _HARDWARE_KEYS}


def unique_software(software: list[dict]) -> list[dict]:
    """Bỏ các dòng lặp (cùng tên và phiên bản, không phân biệt hoa thường) trong danh sách phần
    mềm agent gửi lên, giữ thứ tự và cách viết của lần xuất hiện đầu. Cùng cách so với
    _sync_software, nên số phần mềm của agent khớp với số dòng của tài sản đã gắn."""
    seen, out = set(), []
    for item in software:
        k = (item["name"].casefold(), (item.get("version") or "").casefold())
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out


def _sync_software(db: Session, asset: Asset, software: list[dict], *, at: datetime | None = None,
                   track: bool = False, same_source: list[tuple[str, str]] | None = None) -> None:
    """Đưa bảng asset_software về đúng danh sách vừa báo: chỉ thêm dòng mới và xóa dòng không
    còn, để một báo cáo không đổi gì thì không ghi gì.

    Phần chênh lệch được chuyển cho software_watch.on_sync (lịch sử cài / gỡ, thông báo phần mềm
    bị cấm). `track=True` chỉ khi đây là một lần kiểm kê LẶP LẠI của nguồn đang gắn với tài sản:
    lần gắn đầu tiên, gắn bằng tay và bỏ gắn không phải là cài hay gỡ phần mềm. `at` để trống
    (lúc xóa dữ liệu kỹ thuật) thì không chuyển gì.

    `same_source` (quét mạng truyền) là danh sách (tên, phiên bản) của chính nguồn này ở lần kiểm
    kê trước. Lịch sử chỉ được ghi khi danh sách đang nằm trên tài sản đúng là danh sách đó; khác
    đi nghĩa là tài sản đang mang dữ liệu của một nguồn khác (agent đã rời tài sản để lại) và
    phần chênh là khác nhau giữa hai nguồn. Agent không cần truyền: tài sản đang gắn agent thì
    chỉ agent đó ghi asset_software, nên danh sách trên tài sản luôn là báo cáo trước của nó."""
    def key(name: str, version: str) -> tuple[str, str]:
        return name.casefold(), version.casefold()

    wanted: dict[tuple[str, str], tuple[str, str]] = {}
    for item in software:
        name, version = item["name"], item.get("version") or ""
        wanted.setdefault(key(name, version), (name, version))

    rows = db.scalars(select(AssetSoftware).where(AssetSoftware.asset_id == asset.id)).all()
    have, known, before, removed = set(), set(), [], []
    for row in rows:
        k = key(row.name, row.version)
        if k not in known:  # dòng lặp (nếu có) chỉ tính một lần
            known.add(k)
            before.append((row.name, row.version))
            if k not in wanted:
                removed.append((row.name, row.version))
        if k in wanted and k not in have:
            have.add(k)
        else:
            db.delete(row)
    added = [item for k, item in wanted.items() if k not in have]
    db.add_all(AssetSoftware(asset_id=asset.id, name=name, version=version) for name, version in added)
    if track and same_source is not None and known != {key(name, version) for name, version in same_source}:
        track = False
    if at is not None:
        software_watch.on_sync(db, asset, before=before, added=added, removed=removed, at=at, track=track)


# Phần dữ liệu kỹ thuật của asset mà hai nguồn tự động cùng ghi
_TECHNICAL = [*_COLUMNS, "hardware", "first_seen", "last_seen"]


def _lock_technical(db: Session, asset: Asset) -> None:
    """Khóa dòng asset và đọc lại phần dữ liệu kỹ thuật của nó trước khi agent ghi.

    Phiên quét cũng ghi phần này (scan_merge khóa dòng asset rồi mới xét "tài sản đã có agent
    chưa"). Báo cáo của agent tới đúng lúc một phiên quét đang ghi mà không chờ thì sai ở hai
    chỗ: asset_software giữ lẫn dòng của cả hai nguồn, và cột nào agent báo trống thì vẫn mang
    giá trị quét mạng vừa ghi (SQLAlchemy so với giá trị đã nạp từ trước, thấy "không đổi" nên
    không UPDATE). Chỉ đọc lại các cột kỹ thuật: thay đổi chưa flush ở cột khác (mã tài sản vừa
    sinh trong add_asset) phải còn nguyên. SQLite bỏ qua FOR UPDATE."""
    db.refresh(asset, attribute_names=_TECHNICAL, with_for_update=True)


def apply_report(db: Session, asset: Asset, agent: Agent, *, track: bool = False) -> None:
    """Chép báo cáo gần nhất của agent vào phần dữ liệu kỹ thuật của tài sản. `track=True` khi
    agent đã gắn với tài sản này từ trước (một báo cáo định kỳ): thay đổi của danh sách phần mềm
    khi đó được ghi vào lịch sử cài / gỡ."""
    if not agent.report:  # agent vừa kết nạp, chưa báo cáo lần nào
        return
    _lock_technical(db, asset)
    _write_report(db, asset, agent, track=track)


def _write_report(db: Session, asset: Asset, agent: Agent, *, track: bool = False) -> None:
    """Phần ghi của apply_report. Dòng asset phải đã được khóa (`_lock_technical`)."""
    report = agent.report
    for column in _COLUMNS:
        setattr(asset, column, report.get(column))
    asset.hardware = hardware_of(report)
    seen = agent.last_seen or now()
    asset.first_seen = asset.first_seen or seen
    asset.last_seen = seen
    _sync_software(db, asset, agent.software or [], at=seen, track=track)


def touch(asset: Asset, seen: datetime) -> None:
    """Ghi nhận một lần vừa thấy máy mà không đổi dữ liệu kỹ thuật nào: đẩy last_seen lên nếu
    `seen` mới hơn, đặt first_seen nếu còn trống."""
    if asset.first_seen is None:
        asset.first_seen = seen
    if asset.last_seen is None or seen > asset.last_seen:
        asset.last_seen = seen


def _has_value(value) -> bool:
    return value is not None and value != "" and value != []


def apply_scan(db: Session, asset: Asset, report: dict, *, software: list[dict] | None,
               seen: datetime, track: bool = False,
               same_source: list[tuple[str, str]] | None = None) -> None:
    """Chép kết quả một lần quét sâu qua mạng vào phần dữ liệu kỹ thuật của tài sản. Chỉ gọi cho
    tài sản KHÔNG gắn agent nào (agent thắng quét mạng).

    Khác apply_report ở một điểm: quét mạng chỉ thấy một phần của máy (tùy giao thức), nên khóa
    nào báo cáo không có hoặc trống thì cột của tài sản GIỮ NGUYÊN chứ không về trống. Với
    asset.hardware cũng vậy, xét từng khóa. `software is None` (lần này không thu được) thì giữ
    nguyên asset_software; danh sách rỗng mới là máy không có phần mềm nào. `track=True` khi
    thiết bị quét đã gắn với tài sản này từ trước lần quét đang xử lý, kèm `same_source` là danh
    sách phần mềm của thiết bị trước lần quét này (xem _sync_software)."""
    for column in _COLUMNS:
        value = report.get(column)
        if _has_value(value) and getattr(asset, column) != value:
            setattr(asset, column, value)
    hardware = {key: (asset.hardware or {}).get(key) for key in _HARDWARE_KEYS}
    for key in _HARDWARE_KEYS:
        if _has_value(report.get(key)):
            hardware[key] = report[key]
    if asset.hardware != hardware:
        asset.hardware = hardware
    touch(asset, seen)
    if software is not None:
        _sync_software(db, asset, software, at=seen, track=track, same_source=same_source)


def clear_technical(db: Session, asset: Asset) -> None:
    """Xóa toàn bộ dữ liệu kỹ thuật một nguồn tự động đã ghi lên tài sản (dùng khi bỏ một lần
    gắn nhầm: dữ liệu đang ghi là của máy khác). Lịch sử cài / gỡ phần mềm của tài sản cũng là
    của máy khác đó nên xóa theo."""
    for column in _COLUMNS:
        setattr(asset, column, None)
    asset.hardware = None
    asset.first_seen = asset.last_seen = None
    _sync_software(db, asset, [])
    software_watch.forget(db, asset)


def link(db: Session, agent: Agent, asset: Asset, matched_by: str) -> None:
    """Gắn agent với tài sản và chép ngay báo cáo gần nhất sang.

    Dòng asset được khóa ghi TRƯỚC khi agent.asset_id được đặt, kể cả khi agent chưa có báo cáo
    nào để chép: khóa ngoại của agent.asset_id tự lấy khóa chia sẻ trên dòng asset lúc câu UPDATE
    agent được gửi đi, và khóa ghi tới sau đó là nâng khóa chia sẻ lên khóa ghi, kiểu deadlock
    giữa lần gắn này và một phiên quét đang ghi cùng tài sản. Đừng dời lần khóa xuống dưới: thứ tự
    này không được dựa vào việc Session có tự flush hay không (tests/test_agent_lock_order.py)."""
    _lock_technical(db, asset)
    agent.asset = asset
    agent.matched_by = matched_by
    agent.pending_reason = None
    if agent.report:
        _write_report(db, asset, agent)


def unlink(db: Session, agent: Agent, reason: str) -> Asset | None:
    """Bỏ gắn vì gắn nhầm: dữ liệu kỹ thuật đang ghi trên tài sản là của máy khác nên xóa đi.
    Agent quay về danh sách chờ xác nhận."""
    asset = agent.asset
    if asset is not None:
        clear_technical(db, asset)
    agent.asset = None
    agent.matched_by = None
    agent.pending_reason = reason
    return asset
