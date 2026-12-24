"""Địa chỉ của mục tiêu quét và danh sách loại trừ.

Một dòng địa chỉ là một trong bốn dạng: CIDR (`192.168.1.0/24`), dải (`192.168.1.10-192.168.1.50`
hoặc viết gọn `192.168.1.10-50`), một IPv4, hoặc một tên máy. Chưa hỗ trợ IPv6.

`check_address` chỉ xem cú pháp (không đụng mạng), dùng cho ô nhập ở form. `expand_addresses` mở
thành danh sách máy cần dò: phân giải tên máy, bỏ trùng theo IP, trừ danh sách loại trừ.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass, field
from typing import Callable, Iterable

DEFAULT_LIMIT = 4096

CIDR = "cidr"
RANGE = "range"
IP = "ip"
HOSTNAME = "hostname"

_LABEL_RE = re.compile(r"[A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?")
_DOTTED_DIGITS_RE = re.compile(r"[0-9.]+")

Resolver = Callable[[str], Iterable[str]]


@dataclass(frozen=True)
class Address:
    """Một dòng địa chỉ đã kiểm tra.

    `text` là dạng chuẩn để lưu. Với ba dạng IP, `first` / `last` là hai đầu của khoảng (số
    nguyên, tính cả hai đầu, với CIDR là cả mạng kể cả địa chỉ mạng và broadcast). `count` là số
    địa chỉ sẽ dò: CIDR từ /30 trở lên bỏ địa chỉ mạng và broadcast. Tên máy tính là một địa chỉ.
    """

    text: str
    kind: str
    first: int | None = None
    last: int | None = None
    count: int = 1

    def scan_range(self) -> tuple[int, int]:
        """Khoảng địa chỉ sẽ dò (đã bỏ địa chỉ mạng và broadcast của CIDR)."""
        assert self.first is not None and self.last is not None
        if self.kind == CIDR and self.last - self.first >= 3:
            return self.first + 1, self.last - 1
        return self.first, self.last


def _ipv4(text: str, whole: str) -> int:
    """Đổi một IPv4 viết đủ bốn số thành số nguyên; sai thì báo lỗi kèm nguyên văn dòng nhập."""
    parts = text.split(".")
    if len(parts) != 4 or not all(p.isdigit() and len(p) <= 3 and int(p) <= 255 for p in parts):
        raise ValueError(f"Địa chỉ «{whole}» không đúng dạng: «{text}» không phải địa chỉ IPv4 "
                         "(bốn số từ 0 đến 255, cách nhau bằng dấu chấm).")
    value = 0
    for part in parts:
        value = value * 256 + int(part)
    return value


def _check_usable(first: int, last: int, whole: str) -> None:
    if first >> 24 == 0 or last >> 24 >= 224:
        raise ValueError(f"Địa chỉ «{whole}» nằm ngoài vùng địa chỉ của máy (0.x.x.x, hoặc từ "
                         "224.0.0.0 trở lên là địa chỉ multicast và dành riêng).")


def _text(value: int) -> str:
    return str(ipaddress.IPv4Address(value))


def check_address(text: str) -> Address:
    """Kiểm tra một dòng địa chỉ. Sai dạng thì ném `ValueError` với thông báo tiếng Việt.

    Không phân giải tên máy và không gửi gói tin nào.
    """
    whole = (text or "").strip()
    if not whole:
        raise ValueError("Địa chỉ không được để trống.")
    if len(whole) > 255:
        raise ValueError("Địa chỉ quá dài (tối đa 255 ký tự).")
    if re.search(r"\s", whole.replace(" - ", "-")):
        raise ValueError(f"Địa chỉ «{whole}» không được chứa khoảng trắng; mỗi dòng chỉ một địa chỉ.")
    if ":" in whole:
        raise ValueError(f"Địa chỉ «{whole}» không đúng dạng: chưa hỗ trợ IPv6 và không nhập kèm cổng.")

    if "/" in whole:
        base, _, prefix = whole.partition("/")
        if not prefix.isdigit() or int(prefix) > 32:
            raise ValueError(f"Địa chỉ «{whole}» không đúng dạng CIDR: phần sau dấu / phải là số từ 0 đến 32.")
        size = 1 << (32 - int(prefix))
        first = _ipv4(base, whole) & ~(size - 1)  # nhập 192.168.1.10/24 vẫn hiểu là mạng 192.168.1.0/24
        last = first + size - 1
        _check_usable(first, last, whole)
        return Address(f"{_text(first)}/{int(prefix)}", CIDR, first, last, size - 2 if size >= 4 else size)

    if "-" in whole and _DOTTED_DIGITS_RE.fullmatch(whole.replace("-", "").replace(" ", "")):
        left, _, right = (part.strip() for part in whole.partition("-"))
        first = _ipv4(left, whole)
        if right.isdigit():  # dạng gọn 192.168.1.10-50: chỉ đổi số cuối
            if int(right) > 255:
                raise ValueError(f"Địa chỉ «{whole}» không đúng dạng: số cuối của dải phải từ 0 đến 255.")
            last = (first & ~0xFF) | int(right)
        else:
            last = _ipv4(right, whole)
        if last < first:
            raise ValueError(f"Địa chỉ «{whole}» không đúng dạng: đầu dải phải nhỏ hơn hoặc bằng cuối dải.")
        _check_usable(first, last, whole)
        return Address(f"{_text(first)}-{_text(last)}", RANGE, first, last, last - first + 1)

    if _DOTTED_DIGITS_RE.fullmatch(whole):
        value = _ipv4(whole, whole)
        _check_usable(value, value, whole)
        return Address(_text(value), IP, value, value, 1)

    name = whole.rstrip(".")
    labels = name.split(".")
    if len(name) > 253 or not all(_LABEL_RE.fullmatch(label) for label in labels):
        raise ValueError(f"Địa chỉ «{whole}» không đúng dạng. Nhập một CIDR (192.168.1.0/24), một dải "
                         "(192.168.1.10-192.168.1.50), một địa chỉ IPv4 hoặc một tên máy.")
    if labels[-1].isdigit():
        raise ValueError(f"Địa chỉ «{whole}» không đúng dạng: không phải địa chỉ IPv4 đủ bốn số, "
                         "cũng không phải tên máy.")
    return Address(name.lower(), HOSTNAME)


def count_addresses(addresses: Iterable[str], limit: int = DEFAULT_LIMIT) -> int:
    """Số địa chỉ (không lặp) của một mục tiêu, không phân giải tên máy: dùng ở form của mục tiêu.

    Ném `ValueError` khi một dòng sai dạng hoặc tổng vượt `limit`.
    """
    parsed = [check_address(a) for a in addresses]
    return len(_materialize(parsed, limit)[0]) + len({a.text for a in parsed if a.kind == HOSTNAME})


def _too_many(limit: int) -> ValueError:
    return ValueError(f"Mục tiêu có quá nhiều địa chỉ: tối đa {limit} địa chỉ cho một mục tiêu. "
                      "Chia nhỏ dải địa chỉ thành nhiều mục tiêu.")


def _materialize(parsed: list[Address], limit: int) -> tuple[dict[int, str], list[Address]]:
    """Mở các dòng dạng IP thành {địa chỉ: dòng nguồn}, giữ thứ tự nhập. Dừng ngay khi vượt giới
    hạn, nên một dải /8 bị từ chối mà không phải liệt kê 16 triệu địa chỉ."""
    for item in parsed:
        if item.count > limit:
            raise _too_many(limit)
    hosts: dict[int, str] = {}
    names: list[Address] = []
    for item in parsed:
        if item.kind == HOSTNAME:
            names.append(item)
            continue
        first, last = item.scan_range()
        for value in range(first, last + 1):
            hosts.setdefault(value, item.text)
        if len(hosts) > limit:
            raise _too_many(limit)
    return hosts, names


@dataclass(frozen=True)
class PlannedHost:
    """Một máy cần dò. `source` là dòng địa chỉ đã sinh ra nó (tên máy, dải, CIDR hoặc chính IP)."""

    ip: str
    source: str


@dataclass
class ScanPlan:
    """Kết quả mở rộng địa chỉ của một mục tiêu.

    - `hosts`: các máy sẽ dò, không lặp IP, đã trừ danh sách loại trừ.
    - `excluded_count`: số địa chỉ của mục tiêu bị danh sách loại trừ bỏ ra.
    - `unresolved`: tên máy của mục tiêu không phân giải được (không làm hỏng phiên).
    """

    hosts: list[PlannedHost] = field(default_factory=list)
    excluded_count: int = 0
    unresolved: list[str] = field(default_factory=list)

    @property
    def address_count(self) -> int:
        """Số địa chỉ sẽ dò sau khi trừ loại trừ: giá trị của `scan_run.address_count`."""
        return len(self.hosts)


def system_resolver(name: str) -> list[str]:
    """Phân giải tên máy ra các IPv4 bằng bộ phân giải của hệ điều hành."""
    try:
        infos = socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    result: list[str] = []
    for info in infos:
        ip = info[4][0]
        if ip not in result:
            result.append(ip)
    return result


def expand_addresses(addresses: Iterable[str], exclusions: Iterable[str] = (),
                     limit: int = DEFAULT_LIMIT, resolver: Resolver | None = None) -> ScanPlan:
    """Mở danh sách địa chỉ của mục tiêu thành các máy cần dò, trừ đi danh sách loại trừ.

    - Giới hạn `limit` đếm số địa chỉ không lặp của mục tiêu TRƯỚC khi trừ loại trừ; vượt thì ném
      `ValueError`. Dòng sai dạng (ở địa chỉ hay loại trừ) cũng ném `ValueError`.
    - Tên máy được phân giải ngay tại đây; việc bỏ trùng và loại trừ tính trên IP đã phân giải,
      nên tên máy trỏ tới một IP bị loại trừ cũng bị loại.
    - Tên máy trong danh sách loại trừ mà không phân giải được thì ném `ValueError`: không biết
      IP của nó thì không bảo đảm được là không quét nó.
    - Tên máy của mục tiêu không phân giải được thì nằm ở `ScanPlan.unresolved`.

    `resolver(name)` trả các IPv4 của một tên máy (rỗng nếu không có); mặc định hỏi hệ điều hành.
    """
    resolve = resolver or system_resolver
    parsed = [check_address(a) for a in addresses]
    excluded = [check_address(a) for a in exclusions]

    spans: list[tuple[int, int]] = []
    excluded_names: set[str] = set()
    for item in excluded:
        if item.kind != HOSTNAME:
            assert item.first is not None and item.last is not None
            spans.append((item.first, item.last))
            continue
        excluded_names.add(item.text)
        ips = _valid_ips(resolve(item.text))
        if not ips:
            raise ValueError(f"Không phân giải được tên máy «{item.text}» trong danh sách loại trừ, nên "
                             "không bảo đảm được là không quét nó. Sửa dòng loại trừ này thành địa chỉ IP, "
                             "hoặc xóa nó, rồi chạy lại.")
        spans.extend((ip, ip) for ip in ips)

    hosts, names = _materialize(parsed, limit)
    plan = ScanPlan()
    removed: set[int] = set()
    for item in names:
        if item.text in excluded_names:
            removed.add(-len(removed) - 1)  # tên bị loại trừ đích danh: tính là một địa chỉ bị loại
            continue
        ips = _valid_ips(resolve(item.text))
        if not ips:
            plan.unresolved.append(item.text)
            continue
        for ip in ips:
            hosts.setdefault(ip, item.text)
        if len(hosts) > limit:
            raise _too_many(limit)

    for value, source in hosts.items():
        if any(first <= value <= last for first, last in spans):
            removed.add(value)
        else:
            plan.hosts.append(PlannedHost(_text(value), source))
    plan.excluded_count = len(removed)
    return plan


def _valid_ips(values: Iterable[str]) -> list[int]:
    result: list[int] = []
    for value in values or []:
        try:
            number = int(ipaddress.IPv4Address(value))
        except ValueError:
            continue
        if number not in result:
            result.append(number)
    return result
