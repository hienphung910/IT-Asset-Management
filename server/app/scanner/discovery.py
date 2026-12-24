"""Dò máy đang hoạt động mà không cần quyền root.

Không dùng socket thô: chỉ thử kết nối TCP thường tới các cổng quản trị, gọi lệnh `ping` của hệ
điều hành, rồi đọc bảng hàng xóm (ARP) của chính máy chủ để lấy MAC. Module này chỉ gửi gói tin
tới đúng địa chỉ được truyền vào.
"""
from __future__ import annotations

import errno
import platform
import re
import selectors
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable

from .parallel import run_parallel
from .report import clean_mac

# Cổng quản trị hay gặp: SSH, Telnet, web, RPC và SMB của Windows, in ấn, RDP, WinRM
DEFAULT_PORTS = (22, 23, 80, 135, 139, 443, 445, 515, 631, 3389, 5985, 5986, 9100)
DEFAULT_TIMEOUT = 1.0
DEFAULT_WORKERS = 64

WINDOWS = "windows"
LINUX = "linux"
MACOS = "macos"
NETWORK = "network"
PRINTER = "printer"
UPS = "ups"
UNKNOWN = "unknown"
DEVICE_TYPES = (WINDOWS, LINUX, MACOS, NETWORK, PRINTER, UPS, UNKNOWN)

_IN_PROGRESS = {errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035}  # 10035 = WSAEWOULDBLOCK
_REFUSED = {errno.ECONNREFUSED, 10061}                                         # 10061 = WSAECONNREFUSED
_SYSTEM = platform.system()


@dataclass
class ProbeResult:
    """Kết quả dò một địa chỉ.

    `alive` đúng khi có ít nhất một dấu hiệu ở `seen_by`: `tcp` (có cổng mở, hoặc máy chủ động từ
    chối kết nối), `ping` (trả lời ping), `arp` (bảng hàng xóm của máy chủ vừa xác nhận địa chỉ này).
    """

    ip: str
    alive: bool = False
    open_ports: list[int] = field(default_factory=list)
    seen_by: list[str] = field(default_factory=list)
    mac_address: str | None = None
    hostname: str | None = None
    device_type: str = UNKNOWN

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def guess_device_type(open_ports: Iterable[int]) -> str:
    """Đoán loại thiết bị chỉ từ các cổng TCP đang mở. Đây là phỏng đoán: quét sâu được thì loại
    lấy từ hệ điều hành hoặc dữ liệu SNMP mới là giá trị đúng."""
    ports = set(open_ports)
    if ports & {135, 3389, 5985, 5986}:
        return WINDOWS
    if 22 in ports:
        return LINUX  # macOS mở SSH cũng rơi vào đây; chỉ phân biệt được sau khi đăng nhập
    if ports & {9100, 515, 631}:
        return PRINTER
    if ports & {445, 139}:
        return WINDOWS
    if 23 in ports:
        return NETWORK
    return UNKNOWN


def tcp_probe(ip: str, ports: Iterable[int] = DEFAULT_PORTS, timeout: float = DEFAULT_TIMEOUT) -> tuple[list[int], bool]:
    """Thử kết nối TCP tới mọi cổng cùng lúc. Trả (các cổng mở, có cổng nào chủ động từ chối không).

    Bị từ chối (RST) nghĩa là máy đang bật nhưng không nghe ở cổng đó, khác với im lặng.
    """
    open_ports: list[int] = []
    refused = False
    selector = selectors.DefaultSelector()
    try:
        for port in ports:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setblocking(False)
            try:
                code = sock.connect_ex((ip, port))
            except OSError:
                sock.close()
                continue
            if code == 0:
                open_ports.append(port)
                sock.close()
            elif code in _IN_PROGRESS:
                selector.register(sock, selectors.EVENT_WRITE, port)
            else:
                refused = refused or code in _REFUSED
                sock.close()
        deadline = time.monotonic() + timeout
        while selector.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                break
            for key, _ in selector.select(left):
                sock = key.fileobj
                code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)  # type: ignore[union-attr]
                if code == 0:
                    open_ports.append(key.data)
                elif code in _REFUSED:
                    refused = True
                selector.unregister(sock)
                sock.close()  # type: ignore[union-attr]
    finally:
        for key in list(selector.get_map().values()):
            key.fileobj.close()  # type: ignore[union-attr]
        selector.close()
    return sorted(open_ports), refused


def _ping_command(ip: str, timeout: float) -> list[str] | None:
    exe = shutil.which("ping")
    if not exe:
        return None
    seconds = max(1, int(round(timeout)))
    if _SYSTEM == "Windows":
        return [exe, "-n", "1", "-w", str(seconds * 1000), ip]
    if _SYSTEM == "Darwin":
        return [exe, "-c", "1", "-t", str(seconds), ip]
    return [exe, "-n", "-c", "1", "-W", str(seconds), ip]


def _start_ping(ip: str, timeout: float) -> subprocess.Popen | None:
    command = _ping_command(ip, timeout)
    if not command:
        return None
    try:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
    except OSError:
        return None


def _finish_ping(process: subprocess.Popen | None, timeout: float) -> bool:
    if process is None:
        return False
    try:
        out, _ = process.communicate(timeout=timeout + 2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return False
    if process.returncode != 0:
        return False
    # ping của Windows trả 0 cả khi router báo "Destination host unreachable"
    return _SYSTEM != "Windows" or b"TTL=" in out.upper()


def ping(ip: str, timeout: float = DEFAULT_TIMEOUT) -> bool:
    """Gọi lệnh `ping` của hệ điều hành một lần. Không có lệnh `ping` thì coi như không trả lời."""
    return _finish_ping(_start_ping(ip, timeout), timeout)


# ---------- Bảng hàng xóm (ARP) của máy chủ ----------

def parse_ip_neigh(text: str, ip: str) -> tuple[str | None, str | None]:
    """Đọc đầu ra `ip neigh show` (Linux). Trả (MAC, trạng thái) của `ip`."""
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0] != ip:
            continue
        mac = clean_mac(parts[parts.index("lladdr") + 1]) if "lladdr" in parts[:-1] else None
        return mac, parts[-1].upper()
    return None, None


def parse_proc_arp(text: str, ip: str) -> str | None:
    """Đọc /proc/net/arp (Linux): chỉ lấy dòng có cờ 0x2 (đã có MAC)."""
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4 and parts[0] == ip and int(parts[2], 16) & 0x2:
            return clean_mac(parts[3])
    return None


def parse_arp_command(text: str, ip: str) -> str | None:
    """Đọc đầu ra `arp -a` của Windows (`192.168.1.1  00-0c-29-43-44-5a  dynamic`) và `arp -n` của
    macOS (`? (192.168.1.1) at 0:c:29:43:44:5a on en0`, số 0 đứng đầu bị lược)."""
    for line in text.splitlines():
        if not re.search(r"(^|[\s(])%s($|[\s)])" % re.escape(ip), line):
            continue
        found = re.search(r"\b([0-9a-fA-F]{1,2}(?:[:-][0-9a-fA-F]{1,2}){5})\b", line)
        if found:
            groups = re.split(r"[:-]", found.group(1))
            return clean_mac("".join(g.zfill(2) for g in groups))
    return None


def _run(command: list[str]) -> str:
    try:
        out = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.decode("utf-8", errors="replace")


def lookup_neighbor(ip: str) -> tuple[str | None, bool]:
    """Tra `ip` trong bảng hàng xóm của máy chủ. Trả (MAC, vừa được xác nhận còn sống hay không).

    Chỉ đọc bảng, không gửi gói tin. Máy khác mạng con (đi qua router) không có trong bảng. Dấu
    "vừa được xác nhận" chỉ có trên Linux (trạng thái REACHABLE); dòng cũ (STALE) vẫn cho MAC nhưng
    không chứng tỏ máy còn bật.
    """
    if _SYSTEM == "Linux":
        exe = shutil.which("ip")
        if exe:
            mac, state = parse_ip_neigh(_run([exe, "-4", "neigh", "show", "to", ip]), ip)
            if state is not None:
                return mac, bool(mac) and state == "REACHABLE"
        try:
            with open("/proc/net/arp", "r", encoding="ascii", errors="replace") as handle:
                return parse_proc_arp(handle.read(), ip), False
        except (OSError, ValueError):
            return None, False
    exe = shutil.which("arp")
    if not exe:
        return None, False
    return parse_arp_command(_run([exe, "-a", ip] if _SYSTEM == "Windows" else [exe, "-n", ip]), ip), False


def reverse_dns(ip: str, timeout: float = 2.0) -> str | None:
    """Tên máy theo DNS ngược. `gethostbyaddr` không có tham số thời gian chờ, nên hỏi trên một
    luồng phụ và bỏ mặc nó nếu quá `timeout` giây."""
    box: list[str] = []

    def ask() -> None:
        try:
            box.append(socket.gethostbyaddr(ip)[0])
        except (OSError, UnicodeError):
            pass

    thread = threading.Thread(target=ask, name="itam-rdns", daemon=True)
    thread.start()
    thread.join(timeout)
    name = box[0].strip().rstrip(".") if box else ""
    if not name or name == ip:
        return None
    return name[:255]


def probe_host(ip: str, *, ports: Iterable[int] = DEFAULT_PORTS, timeout: float = DEFAULT_TIMEOUT,
               use_ping: bool = True, resolve_names: bool = True) -> ProbeResult:
    """Dò một địa chỉ: cổng TCP và `ping` chạy cùng lúc, rồi tra MAC và tên máy nếu máy sống."""
    result = ProbeResult(ip=ip)
    process = _start_ping(ip, timeout) if use_ping else None
    try:
        result.open_ports, refused = tcp_probe(ip, ports, timeout)
    finally:
        answered = _finish_ping(process, timeout)
    if result.open_ports or refused:
        result.seen_by.append("tcp")
    if answered:
        result.seen_by.append("ping")
    result.mac_address, confirmed = lookup_neighbor(ip)
    if confirmed:
        result.seen_by.append("arp")
    result.alive = bool(result.seen_by)
    if not result.alive:
        result.mac_address = None  # dòng ARP cũ của một máy đã tắt: không báo MAC cho máy không thấy
        return result
    result.device_type = guess_device_type(result.open_ports)
    if resolve_names:
        result.hostname = reverse_dns(ip)
    return result


def discover(ips: Iterable[str], *, ports: Iterable[int] = DEFAULT_PORTS, timeout: float = DEFAULT_TIMEOUT,
             workers: int = DEFAULT_WORKERS, use_ping: bool = True, resolve_names: bool = True,
             on_host: Callable[[ProbeResult], None] | None = None,
             should_stop: Callable[[], bool] | None = None) -> list[ProbeResult]:
    """Dò nhiều địa chỉ song song (tối đa `workers` địa chỉ cùng lúc). Trả các máy đang sống.

    `on_host` được gọi trên luồng gọi cho từng máy sống ngay khi có kết quả; `should_stop` được hỏi
    giữa các máy.
    """
    ports = tuple(ports)
    alive: list[ProbeResult] = []

    def work(ip: str) -> ProbeResult:
        return probe_host(ip, ports=ports, timeout=timeout, use_ping=use_ping, resolve_names=resolve_names)

    def done(ip: str, result: Any) -> None:
        if isinstance(result, ProbeResult) and result.alive:
            alive.append(result)
            if on_host is not None:
                on_host(result)

    run_parallel(ips, work, workers=workers, on_done=done, should_stop=should_stop)
    return alive
