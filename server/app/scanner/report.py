"""Đưa dữ liệu thu được về đúng dạng báo cáo của agent.

Kết quả quét sâu dùng chung tên trường và giới hạn độ dài với `AgentReportIn` trong
`app/schemas.py` (lặp lại ở hàm `tidy` của `agent/itam_agent.py`): sửa giới hạn ở một bên thì sửa
cả ở đây. Module này không import `app.schemas` để lõi quét không phụ thuộc vào server.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

MAX_SOFTWARE = 10000
MAX_DISKS = 64
MAX_NICS = 64
MAX_NIC_IPV4 = 16

# Giới hạn độ dài các trường chuỗi của AgentReportIn
STRING_LIMITS = {
    "agent_version": 20, "platform": 50, "hostname": 255, "serial_number": 100, "bios_uuid": 100,
    "manufacturer": 100, "model": 100, "bios_version": 100, "os_name": 150, "os_version": 100,
    "kernel": 100, "cpu_model": 200, "mac_address": 50, "ip_address": 50,
}
# Khoảng giá trị các trường số của AgentReportIn
INT_LIMITS = {"cpu_cores": 4096, "cpu_threads": 4096, "memory_mb": 100_000_000}
MAX_DISK_GB = 10_000_000

REPORT_FIELDS = tuple(STRING_LIMITS) + tuple(INT_LIMITS) + ("disks", "nics")

_MAC_RE = re.compile(r"[0-9a-f]{12}")


def cut(value: Any, limit: int) -> str | None:
    """Đưa về chuỗi gọn một dòng, cắt cho vừa giới hạn; rỗng thì trả None."""
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text[:limit] or None


def to_int(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def as_list(value: Any) -> list:
    """PowerShell và system_profiler trả một đối tượng thay vì mảng khi chỉ có một phần tử."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def clean_mac(value: Any) -> str | None:
    """Đưa MAC về dạng aa:bb:cc:dd:ee:ff; giá trị không phải MAC (hoặc toàn số 0) thì bỏ."""
    if not value:
        return None
    digits = re.sub(r"[^0-9a-f]", "", str(value).lower())
    if not _MAC_RE.fullmatch(digits) or digits == "0" * 12:
        return None
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


def _bounded_int(value: Any, maximum: int) -> int | None:
    number = to_int(value)
    if number is None or number < 0 or number > maximum:
        return None
    return number


def _size_gb(value: Any) -> float | None:
    try:
        number = round(float(value), 1)
    except (TypeError, ValueError, OverflowError):
        return None
    if number != number or number < 0 or number > MAX_DISK_GB:  # NaN hoặc ngoài khoảng
        return None
    return number


def tidy_report(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Dựng dict báo cáo đủ mọi trường của `AgentReportIn` trừ `software`.

    Trường không có thì là None (danh sách thì rỗng). Chuỗi và danh sách bị cắt cho vừa giới hạn,
    số ngoài khoảng cho phép bị bỏ, MAC đưa về dạng chuẩn, BIOS UUID viết thường.
    """
    out: dict[str, Any] = {key: cut(raw.get(key), limit) for key, limit in STRING_LIMITS.items()}
    out["mac_address"] = clean_mac(out["mac_address"])
    if out["bios_uuid"]:
        out["bios_uuid"] = out["bios_uuid"].lower()
    for key, maximum in INT_LIMITS.items():
        out[key] = _bounded_int(raw.get(key), maximum)
    out["disks"] = [{
        "name": cut(d.get("name"), 100), "model": cut(d.get("model"), 200),
        "serial": cut(d.get("serial"), 100), "size_gb": _size_gb(d.get("size_gb")),
        "kind": cut(d.get("kind"), 20),
    } for d in list(raw.get("disks") or [])[:MAX_DISKS] if isinstance(d, Mapping)]
    out["nics"] = [{
        "name": cut(n.get("name"), 100), "mac": clean_mac(n.get("mac")),
        "ipv4": [a for a in (cut(a, 50) for a in list(n.get("ipv4") or [])[:MAX_NIC_IPV4]) if a],
    } for n in list(raw.get("nics") or [])[:MAX_NICS] if isinstance(n, Mapping)]
    return out


def tidy_software(items: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]] | None:
    """Danh sách phần mềm `[{"name", "version"}]`: bỏ dòng trùng, xếp theo tên, cắt cho vừa giới hạn.

    `None` nghĩa là KHÔNG THU ĐƯỢC danh sách và được giữ nguyên là `None`; danh sách rỗng nghĩa là
    đã hỏi được máy và máy không có phần mềm nào. Bên gọi không được xóa phần mềm đã lưu khi nhận `None`.
    """
    if items is None:
        return None
    software: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None]] = set()
    for item in items:
        if not isinstance(item, Mapping):
            continue
        name, version = cut(item.get("name"), 255), cut(item.get("version"), 100)
        if name and (name.lower(), version) not in seen:
            seen.add((name.lower(), version))
            software.append({"name": name, "version": version})
    software.sort(key=lambda s: s["name"].lower())
    return software[:MAX_SOFTWARE]


def pick_primary_nic(report: dict[str, Any], scanned_ip: str | None, arp_mac: str | None = None) -> None:
    """Đặt `ip_address` và `mac_address` của báo cáo (card đang dùng để ra mạng).

    Agent lấy card có địa chỉ dẫn tới máy chủ; quét từ xa thì đó là card mang địa chỉ vừa quét.
    Không thấy card nào mang địa chỉ này thì lấy MAC từ bảng ARP của máy chủ, rồi mới tới card đầu
    tiên có địa chỉ IP.
    """
    report["ip_address"] = cut(scanned_ip, 50)
    nics = [n for n in report.get("nics") or [] if n.get("mac")]
    for nic in nics:
        if scanned_ip and scanned_ip in (nic.get("ipv4") or []):
            report["mac_address"] = nic["mac"]
            return
    if clean_mac(arp_mac):
        report["mac_address"] = clean_mac(arp_mac)
        return
    nics.sort(key=lambda n: not n.get("ipv4"))
    report["mac_address"] = nics[0]["mac"] if nics else None


@dataclass
class DeepData:
    """Dữ liệu một lần quét sâu, do module của từng giao thức trả về.

    - `report`: dict đã qua `tidy_report` (mọi trường của `AgentReportIn` trừ `software`).
    - `software`: danh sách `[{"name", "version"}]`, hoặc `None` khi KHÔNG thu được (SNMP không
      bao giờ thu phần mềm; SSH / WinRM trả `None` khi lệnh liệt kê lỗi).
    - `device_type`: windows / linux / macos / network / printer / ups / unknown.
    - `notes`: câu tiếng Việt về phần không thu được (để hiện cho người xem, không phải lỗi).
    """

    report: dict[str, Any]
    software: list[dict[str, Any]] | None
    device_type: str
    notes: list[str] = field(default_factory=list)
