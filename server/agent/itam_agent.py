#!/usr/bin/env python3
"""ITAM agent: đọc cấu hình của máy này và gửi về máy chủ ITAM.

Hai cách dùng:
- Bản đóng gói itam-agent.exe cho Windows (không cần cài Python, đóng gói bằng agent/build.py):
  lệnh install, hoặc bấm đúp tệp exe, cài agent thành dịch vụ "ITAM Agent". Dịch vụ chạy ngầm,
  tự chạy mỗi khi bật máy và tự chạy lại nếu bị lỗi.
- Tệp Python này (Linux, macOS, hoặc Windows có sẵn Python): chỉ cần Python 3.8 trở lên, không cài
  thêm thư viện nào. Muốn chạy lại sau khi khởi động máy thì tự đặt bằng systemd, cron, launchd.

Agent chỉ đọc cấu hình phần cứng, hệ điều hành, card mạng và TÊN + PHIÊN BẢN phần mềm đã cài.
Không đọc nội dung tệp, lịch sử duyệt web hay dữ liệu cá nhân nào.

Nên chạy bằng quyền quản trị (root / Administrator): thiếu quyền thì vẫn chạy, nhưng trên Linux
sẽ không đọc được serial và BIOS UUID của máy. Dịch vụ Windows chạy bằng tài khoản SYSTEM.
"""
import argparse
import base64
import http.client
import json
import logging
import logging.handlers
import os
import platform
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

AGENT_VERSION = "1.1.0"
RETRY_SECONDS = 300        # gửi lỗi (mất mạng...) thì thử lại sau 5 phút
DEFAULT_INTERVAL = 6 * 3600
MAX_SOFTWARE = 10000       # các giới hạn dưới đây khớp với AgentReportIn phía máy chủ
EXIT_REVOKED = 2           # mã thoát khi máy chủ báo agent đã bị thu hồi

# Dịch vụ Windows, chỉ có ở bản đóng gói itam-agent.exe
SERVICE_NAME = "ITAMAgent"
SERVICE_DISPLAY_NAME = "ITAM Agent"
SERVICE_DESCRIPTION = ("Gửi cấu hình phần cứng, hệ điều hành và danh sách phần mềm của máy này "
                       "về máy chủ ITAM theo chu kỳ.")
EXE_NAME = "itam-agent.exe"
LOG_NAME = "agent.log"
CREATE_NO_WINDOW = 0x08000000  # cờ của CreateProcess: không mở cửa sổ console cho tiến trình con


# ============================== Tiện ích ==============================

LOGGER = logging.getLogger("itam-agent")


def setup_logging(log_file=None):
    """Chạy bằng tay thì in ra màn hình; chạy làm dịch vụ (không có cửa sổ) thì ghi ra tệp,
    tối đa 4 tệp 1 MB, tệp cũ nhất tự bị xóa."""
    if log_file:
        handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=1000000, backupCount=3, encoding="utf-8")
    elif sys.stdout is not None:
        handler = logging.StreamHandler(sys.stdout)
    else:  # tiến trình không có console và chưa có tệp log
        handler = logging.NullHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    for old in LOGGER.handlers[:]:
        LOGGER.removeHandler(old)
        old.close()
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False


def log(message):
    if not LOGGER.handlers:
        setup_logging()
    LOGGER.info(message)


def read_text(path):
    """Đọc một tệp nhỏ; không đọc được (không có, thiếu quyền) thì trả None."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip() or None
    except OSError:
        return None


def run(cmd, timeout=60):
    """Chạy một lệnh và trả stdout; lệnh không có hoặc lỗi thì trả None."""
    extra = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        out = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=timeout, check=False, **extra)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.decode("utf-8", errors="replace")


def cut(value, limit):
    """Đưa về chuỗi gọn, cắt cho vừa giới hạn của máy chủ; rỗng thì trả None."""
    if value is None:
        return None
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value[:limit] or None


def to_int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def as_list(value):
    """PowerShell và system_profiler trả một đối tượng thay vì mảng khi chỉ có một phần tử."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def section(report, name, func):
    """Chạy một phần thu thập. Phần nào lỗi thì bỏ qua phần đó, các phần khác vẫn được gửi."""
    try:
        func(report)
    except Exception as exc:  # noqa: BLE001 - agent không được chết vì một máy có cấu hình lạ
        log("Bỏ qua phần %s: %s" % (name, exc))


def primary_ip(server_url):
    """Địa chỉ IP máy này dùng để đi tới máy chủ (không gửi gói tin nào, chỉ hỏi bảng định tuyến).
    Máy chủ nằm ngay trên máy này (chạy thử) thì lấy địa chỉ dùng để ra mạng ngoài."""
    server = urllib.parse.urlparse(server_url or "").hostname
    for target in (server, "8.8.8.8"):
        if not target:
            continue
        for family in (socket.AF_INET, socket.AF_INET6):
            try:
                s = socket.socket(family, socket.SOCK_DGRAM)
                try:
                    s.connect((target, 9))
                    ip = s.getsockname()[0]
                finally:
                    s.close()
            except OSError:
                continue
            if not ip.startswith("127.") and ip != "::1":
                return ip
    return None


def fallback_mac():
    node = uuid.getnode()
    if (node >> 40) & 1:  # bit multicast bật = Python không tìm được MAC thật nên sinh số ngẫu nhiên
        return None
    return ":".join("%02x" % ((node >> shift) & 0xFF) for shift in range(40, -1, -8))


# ============================== Linux ==============================

def linux_identity(r):
    dmi = "/sys/class/dmi/id/"
    r["manufacturer"] = read_text(dmi + "sys_vendor")
    r["model"] = read_text(dmi + "product_name")
    r["serial_number"] = read_text(dmi + "product_serial")  # chỉ root đọc được
    r["bios_uuid"] = read_text(dmi + "product_uuid")        # chỉ root đọc được
    r["bios_version"] = " ".join(filter(None, [read_text(dmi + "bios_version"), read_text(dmi + "bios_date")])) or None


def linux_os(r):
    info = {}
    for line in (read_text("/etc/os-release") or "").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            info[key] = value.strip().strip('"')
    r["os_name"] = info.get("NAME") or platform.system()
    r["os_version"] = info.get("VERSION") or info.get("VERSION_ID")
    r["kernel"] = platform.release()


def linux_cpu_memory(r):
    cores, physical, core = set(), None, None
    for line in (read_text("/proc/cpuinfo") or "").splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key in ("model name", "Model", "Hardware") and not r.get("cpu_model"):
            r["cpu_model"] = value
        elif key == "physical id":
            physical = value
        elif key == "core id":
            core = value
            cores.add((physical, core))
    r["cpu_threads"] = os.cpu_count()
    r["cpu_cores"] = len(cores) or os.cpu_count()
    for line in (read_text("/proc/meminfo") or "").splitlines():
        if line.startswith("MemTotal:"):
            r["memory_mb"] = to_int(line.split()[1]) // 1024


def linux_disks(r):
    disks = []
    for name in sorted(os.listdir("/sys/block")):
        if name.startswith(("loop", "ram", "zram", "dm-", "md", "sr", "fd", "nbd")):
            continue
        base = "/sys/block/%s/" % name
        sectors = to_int(read_text(base + "size")) or 0
        if not sectors:  # khe đọc thẻ đang trống
            continue
        rotational = read_text(base + "queue/rotational")
        disks.append({
            "name": name,
            "model": read_text(base + "device/model"),
            "serial": read_text(base + "device/serial"),
            "size_gb": round(sectors * 512 / 1e9, 1),
            "kind": "hdd" if rotational == "1" else "ssd" if rotational == "0" else None,
        })
    r["disks"] = disks


def linux_nics(r):
    addresses = {}
    try:
        for item in json.loads(run(["ip", "-j", "-4", "addr"]) or "[]"):
            addresses[item.get("ifname")] = [a.get("local") for a in item.get("addr_info", []) if a.get("local")]
    except ValueError:
        pass
    nics = []
    for name in sorted(os.listdir("/sys/class/net")):
        base = "/sys/class/net/%s/" % name
        # Chỉ lấy card thật: card ảo (lo, docker0, veth, tun...) không có thư mục device
        if not os.path.exists(base + "device"):
            continue
        nics.append({"name": name, "mac": read_text(base + "address"), "ipv4": addresses.get(name, [])})
    r["nics"] = nics


def linux_software(r):
    items = []
    out = run(["dpkg-query", "-W", "-f", "${Package}\t${Version}\t${db:Status-Abbrev}\n"])
    if out:
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[2].startswith("ii"):  # chỉ gói đang cài đủ
                items.append({"name": parts[0], "version": parts[1]})
    out = run(["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n"]) if not items else None
    if out:
        for line in out.splitlines():
            name, _, version = line.partition("\t")
            items.append({"name": name, "version": version})
    out = run(["pacman", "-Q"]) if not items else None
    if out:
        for line in out.splitlines():
            name, _, version = line.partition(" ")
            items.append({"name": name, "version": version})
    for cmd, source in ((["snap", "list"], "snap"), (["flatpak", "list", "--app", "--columns=application,version"], "flatpak")):
        out = run(cmd)
        for line in (out or "").splitlines()[1 if source == "snap" else 0:]:
            parts = line.split()
            if parts:
                items.append({"name": "%s (%s)" % (parts[0], source), "version": parts[1] if len(parts) > 1 else None})
    r["software"] = items


def collect_linux(r):
    section(r, "định danh máy", linux_identity)
    section(r, "hệ điều hành", linux_os)
    section(r, "CPU và RAM", linux_cpu_memory)
    section(r, "ổ đĩa", linux_disks)
    section(r, "card mạng", linux_nics)
    section(r, "phần mềm", linux_software)


# ============================== Windows ==============================

# Một lệnh PowerShell duy nhất. Dùng Get-CimInstance vì wmic đã bị gỡ khỏi Windows 11.
# Kết quả là JSON mã hóa base64 để không phụ thuộc bảng mã của console: dịch vụ không có console,
# và tên thiết bị có thể có ký tự ngoài ASCII. Máy khóa PowerShell ở Constrained Language Mode
# (AppLocker, WDAC) không cho gọi [Convert] nên trả JSON thô.
WINDOWS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$media = @{}
Get-PhysicalDisk | ForEach-Object { $media[[string]$_.DeviceId] = [string]$_.MediaType }
$json = @{
  system = Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer, Model, TotalPhysicalMemory
  product = Get-CimInstance Win32_ComputerSystemProduct | Select-Object UUID, IdentifyingNumber
  bios = Get-CimInstance Win32_BIOS | Select-Object SerialNumber, SMBIOSBIOSVersion
  os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber
  cpu = @(Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors)
  disks = @(Get-CimInstance Win32_DiskDrive | Select-Object Index, Model, SerialNumber, Size)
  media = $media
  nics = @(Get-CimInstance Win32_NetworkAdapter -Filter 'PhysicalAdapter=True' | Select-Object Name, MACAddress, InterfaceIndex, PNPDeviceID)
  ips = @(Get-CimInstance Win32_NetworkAdapterConfiguration -Filter 'IPEnabled=True' | Select-Object InterfaceIndex, IPAddress)
} | ConvertTo-Json -Depth 4 -Compress
try { [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json)) } catch { $json }
"""

# Card mạng do phần mềm tạo ra (VPN, VirtualBox, Hyper-V vSwitch, Bluetooth PAN) vẫn được Windows
# đánh dấu PhysicalAdapter. Nhận ra chúng theo mã thiết bị: card thật nằm trên PCI, USB hoặc VMBUS.
VIRTUAL_NIC_PREFIXES = ("ROOT\\", "SWD\\", "BTH")


def windows_hardware(r):
    out = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-Command", WINDOWS_SCRIPT], timeout=180)
    text = (out or "").strip()
    if not text:
        raise RuntimeError("PowerShell không trả dữ liệu (bị chặn hoặc lỗi)")
    if text.startswith("{"):  # JSON thô (Constrained Language Mode)
        data = json.loads(text)
    else:
        data = json.loads(base64.b64decode(text.splitlines()[-1].strip()).decode("utf-8"))
    system, product, bios, osinfo = (data.get(k) or {} for k in ("system", "product", "bios", "os"))

    r["manufacturer"] = system.get("Manufacturer")
    r["model"] = system.get("Model")
    r["memory_mb"] = (to_int(system.get("TotalPhysicalMemory")) or 0) // (1024 * 1024) or None
    r["serial_number"] = bios.get("SerialNumber") or product.get("IdentifyingNumber")
    r["bios_uuid"] = product.get("UUID")
    r["bios_version"] = bios.get("SMBIOSBIOSVersion")
    r["os_name"] = osinfo.get("Caption")
    r["os_version"] = osinfo.get("Version")
    r["kernel"] = osinfo.get("BuildNumber")

    cpus = as_list(data.get("cpu"))
    if cpus:
        r["cpu_model"] = cpus[0].get("Name")
        r["cpu_cores"] = sum(to_int(c.get("NumberOfCores")) or 0 for c in cpus) or None
        r["cpu_threads"] = sum(to_int(c.get("NumberOfLogicalProcessors")) or 0 for c in cpus) or None

    media = data.get("media") or {}
    kinds = {"SSD": "ssd", "HDD": "hdd", "4": "ssd", "3": "hdd"}
    r["disks"] = [{
        "name": "Disk %s" % d.get("Index"),
        "model": d.get("Model"),
        # Serial NVMe do Windows trả kèm dấu chấm ở cuối
        "serial": (str(d.get("SerialNumber") or "").strip().rstrip(".") or None),
        "size_gb": round(to_int(d.get("Size")) / 1e9, 1) or None,
        "kind": kinds.get(str(media.get(str(d.get("Index"))))),
    } for d in as_list(data.get("disks")) if to_int(d.get("Size"))]  # không có dung lượng: khe đọc thẻ đang trống

    ips = {}
    for cfg in as_list(data.get("ips")):
        ips[cfg.get("InterfaceIndex")] = [a for a in as_list(cfg.get("IPAddress")) if a and ":" not in a]
    r["nics"] = [{
        "name": n.get("Name"),
        "mac": n.get("MACAddress"),
        "ipv4": ips.get(n.get("InterfaceIndex"), []),
    } for n in as_list(data.get("nics"))
        if n.get("MACAddress") and not str(n.get("PNPDeviceID") or "").upper().startswith(VIRTUAL_NIC_PREFIXES)]


def windows_software(r):
    """Đọc danh sách ở Apps & Features từ registry (nhanh và đủ hơn Win32_Product).

    Ngoài phần cài cho cả máy (HKLM), đọc cả phần cài riêng cho từng người dùng đang đăng nhập
    (HKEY_USERS). Dịch vụ chạy bằng tài khoản SYSTEM nên HKEY_CURRENT_USER của nó là của SYSTEM,
    không phải của người dùng máy."""
    import winreg  # chỉ có trên Windows

    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    places = [
        (winreg.HKEY_LOCAL_MACHINE, path, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, path, winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, path, 0),
    ]
    try:
        with winreg.OpenKey(winreg.HKEY_USERS, "") as users:
            for index in range(winreg.QueryInfoKey(users)[0]):
                sid = winreg.EnumKey(users, index)
                # S-1-5-21-…: tài khoản máy và domain; S-1-12-1-…: tài khoản Microsoft Entra ID
                if sid.startswith(("S-1-5-21-", "S-1-12-1-")) and not sid.endswith("_Classes"):
                    places.append((winreg.HKEY_USERS, sid + "\\" + path, 0))
    except OSError:
        pass

    items = []
    for hive, subkey, view in places:
        try:
            root = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            for index in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                        def value(name):
                            try:
                                return winreg.QueryValueEx(key, name)[0]
                            except OSError:
                                return None
                        name = value("DisplayName")
                        # Bỏ bản vá và thành phần hệ thống: không hiện ở Apps & Features
                        if not name or value("SystemComponent") == 1 or value("ParentKeyName"):
                            continue
                        items.append({"name": name, "version": value("DisplayVersion")})
                except OSError:
                    continue
    r["software"] = items  # trùng nhau (cùng phần mềm ở nhiều chỗ) được tidy() gộp lại


def collect_windows(r):
    section(r, "phần cứng và hệ điều hành", windows_hardware)
    section(r, "phần mềm", windows_software)


# ============================== macOS ==============================

def profiler(*types):
    out = run(["system_profiler", "-json"] + list(types), timeout=300)
    return json.loads(out) if out else {}


def macos_hardware(r):
    data = profiler("SPHardwareDataType", "SPStorageDataType", "SPNetworkDataType")
    hw = (data.get("SPHardwareDataType") or [{}])[0]
    r["manufacturer"] = "Apple"
    r["model"] = hw.get("machine_model") or hw.get("machine_name")
    r["serial_number"] = hw.get("serial_number")
    r["bios_uuid"] = hw.get("platform_UUID")
    r["bios_version"] = hw.get("boot_rom_version")
    r["cpu_model"] = hw.get("chip_type") or hw.get("cpu_type")
    r["cpu_cores"] = to_int(str(hw.get("number_processors") or "").replace("proc", "").split(":")[0].strip())
    r["cpu_threads"] = os.cpu_count()
    r["cpu_cores"] = r["cpu_cores"] or to_int(run(["sysctl", "-n", "hw.physicalcpu"]))
    r["memory_mb"] = (to_int(run(["sysctl", "-n", "hw.memsize"])) or 0) // (1024 * 1024) or None

    seen, disks = set(), []
    for volume in data.get("SPStorageDataType") or []:
        drive = volume.get("physical_drive") or {}
        name = drive.get("device_name")
        if not name or name in seen:  # nhiều phân vùng nằm trên cùng một ổ
            continue
        seen.add(name)
        medium = str(drive.get("medium_type") or "").lower()
        disks.append({
            "name": name, "model": name, "serial": None,
            "size_gb": round((to_int(volume.get("size_in_bytes")) or 0) / 1e9, 1) or None,
            "kind": "ssd" if "ssd" in medium else "hdd" if "rotational" in medium else None,
        })
    r["disks"] = disks

    nics = []
    for nic in data.get("SPNetworkDataType") or []:
        mac = (nic.get("Ethernet") or {}).get("MAC Address")
        if mac:
            nics.append({"name": nic.get("_name"), "mac": mac,
                         "ipv4": as_list((nic.get("IPv4") or {}).get("Addresses"))})
    r["nics"] = nics


def macos_os(r):
    r["os_name"] = "macOS"
    r["os_version"] = (run(["sw_vers", "-productVersion"]) or "").strip() or platform.mac_ver()[0]
    r["kernel"] = platform.release()


def macos_software(r):
    data = profiler("SPApplicationsDataType")
    r["software"] = [{"name": app.get("_name"), "version": app.get("version")}
                     for app in data.get("SPApplicationsDataType") or [] if app.get("_name")]


def collect_macos(r):
    section(r, "phần cứng", macos_hardware)
    section(r, "hệ điều hành", macos_os)
    section(r, "phần mềm", macos_software)


# ============================== Gom báo cáo ==============================

def collect(server_url=None):
    system = platform.system()
    r = {
        "agent_version": AGENT_VERSION,
        "platform": {"Linux": "linux", "Windows": "windows", "Darwin": "macos"}.get(system, system.lower()),
        "hostname": socket.gethostname(),
        "disks": [], "nics": [], "software": [],
    }
    if system == "Linux":
        collect_linux(r)
    elif system == "Windows":
        collect_windows(r)
    elif system == "Darwin":
        collect_macos(r)
    else:
        log("Chưa hỗ trợ thu thập trên hệ điều hành %s; chỉ gửi tên máy." % system)

    # Card đang dùng để ra mạng: lấy theo địa chỉ IP dẫn tới máy chủ
    ip = primary_ip(server_url)
    r["ip_address"] = ip
    for nic in r.get("nics") or []:
        if ip and ip in (nic.get("ipv4") or []):
            r["mac_address"] = nic.get("mac")
    if not r.get("mac_address"):  # không xác định được: ưu tiên card đang có địa chỉ IP
        nics = [n for n in r.get("nics") or [] if n.get("mac")]
        nics.sort(key=lambda n: not n.get("ipv4"))
        r["mac_address"] = nics[0]["mac"] if nics else fallback_mac()
    return tidy(r)


def tidy(r):
    """Cắt mọi giá trị cho vừa giới hạn của máy chủ, để một dòng quá dài không làm hỏng cả báo cáo."""
    limits = {
        "agent_version": 20, "platform": 50, "hostname": 255, "serial_number": 100, "bios_uuid": 100,
        "manufacturer": 100, "model": 100, "bios_version": 100, "os_name": 150, "os_version": 100,
        "kernel": 100, "cpu_model": 200, "mac_address": 50, "ip_address": 50,
    }
    out = {key: cut(r.get(key), limit) for key, limit in limits.items()}
    for key in ("cpu_cores", "cpu_threads", "memory_mb"):
        out[key] = to_int(r.get(key))
    out["disks"] = [{
        "name": cut(d.get("name"), 100), "model": cut(d.get("model"), 200),
        "serial": cut(d.get("serial"), 100), "size_gb": d.get("size_gb"), "kind": cut(d.get("kind"), 20),
    } for d in (r.get("disks") or [])[:64]]
    out["nics"] = [{
        "name": cut(n.get("name"), 100), "mac": cut(n.get("mac"), 50),
        "ipv4": [cut(a, 50) for a in (n.get("ipv4") or [])[:16] if a],
    } for n in (r.get("nics") or [])[:64]]
    software, seen = [], set()
    for item in r.get("software") or []:
        name, version = cut(item.get("name"), 255), cut(item.get("version"), 100)
        if name and (name.lower(), version) not in seen:
            seen.add((name.lower(), version))
            software.append({"name": name, "version": version})
    software.sort(key=lambda s: s["name"].lower())
    out["software"] = software[:MAX_SOFTWARE]
    return out


# ============================== Cấu hình và gọi máy chủ ==============================

class ConfigError(Exception):
    """Chưa có cấu hình, hoặc tệp cấu hình hỏng."""


def default_config_path():
    if platform.system() == "Windows":
        return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "ITAM-Agent", "config.json")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return "/etc/itam-agent/config.json"
    return os.path.join(os.path.expanduser("~"), ".config", "itam-agent", "config.json")


def load_config(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except (OSError, ValueError):
        raise ConfigError("Chưa có cấu hình ở %s. Kết nạp trước: lệnh enroll, hoặc install với "
                          "bản đóng gói cho Windows (xem --help)." % path)
    if not isinstance(config, dict) or not config.get("server") or not config.get("token"):
        raise ConfigError("Tệp cấu hình %s thiếu địa chỉ máy chủ hoặc token. Kết nạp lại." % path)
    return config


def read_config(path):
    """Như load_config nhưng trả None thay cho báo lỗi."""
    try:
        return load_config(path)
    except ConfigError:
        return None


def save_config(path, config):
    """Tệp cấu hình chứa token của agent nên chỉ chủ tệp đọc được. Trên Windows, lệnh install khóa
    cả thư mục cho SYSTEM và Administrators (xem lock_config_dir).

    Ghi ra tệp tạm rồi mới thay tệp cũ: dịch vụ bị dừng giữa lúc ghi cũng không làm mất token.
    Tệp tạm có tên ngẫu nhiên và luôn là tệp mới tạo (mkstemp), nên không ghi nhầm vào tệp ai đó
    đặt sẵn."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=folder, prefix="config-", suffix=".tmp")  # quyền 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


class ServerError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def post(config, path, body, token=None):
    """Gửi JSON tới máy chủ. Ném ServerError khi máy chủ từ chối, OSError khi không kết nối được."""
    headers = {"Content-Type": "application/json", "User-Agent": "itam-agent/" + AGENT_VERSION}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(config["server"].rstrip("/") + path, method="POST",
                                     data=json.dumps(body).encode("utf-8"), headers=headers)
    context = None
    if config["server"].lower().startswith("https"):
        context = ssl.create_default_context(cafile=config.get("ca_file") or None)
    try:
        with urllib.request.urlopen(request, timeout=60, context=context) as response:
            answer = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            body = json.loads(err.read().decode("utf-8"))
        except (ValueError, OSError, http.client.HTTPException):
            body = None
        detail = body.get("detail") if isinstance(body, dict) else None
        if not isinstance(detail, str):
            detail = "Máy chủ từ chối (HTTP %s): %s" % (err.code, json.dumps(detail, ensure_ascii=False))
        raise ServerError(err.code, detail)
    except urllib.error.URLError as err:
        raise OSError(str(err.reason))
    except (http.client.HTTPException, ValueError) as err:
        # Phản hồi đứt giữa chừng, hoặc không phải của máy chủ ITAM (ví dụ trang đăng nhập Wi-Fi
        # công cộng): coi như chưa kết nối được để thử lại sau, không làm dịch vụ chết.
        raise OSError("phản hồi không hợp lệ (%s)" % (err or err.__class__.__name__))
    if not isinstance(answer, dict):
        raise OSError("phản hồi không hợp lệ (không phải đối tượng JSON)")
    return answer


def check_server(server):
    """Chuẩn hóa địa chỉ máy chủ; sai dạng thì dừng với thông báo."""
    server = (server or "").strip().rstrip("/")
    if not re.match(r"^https?://[^/\s]+", server, re.I):
        sys.exit("Địa chỉ máy chủ phải bắt đầu bằng https:// (hoặc http:// khi chạy thử), "
                 "ví dụ http://192.168.1.10:8000")
    warn_if_plain_http(server)
    return server


def warn_if_plain_http(server):
    host = urllib.parse.urlparse(server).hostname or ""
    if server.lower().startswith("http://") and host not in ("localhost", "127.0.0.1", "::1"):
        log("CẢNH BÁO: đang dùng http://. Token và dữ liệu đi qua mạng không mã hóa; nên dùng https://.")


def enroll_or_exit(server, code, ca_file):
    """Đổi mã kết nạp lấy token riêng của agent. Trả cấu hình (chưa lưu) hoặc dừng với thông báo."""
    config = {"server": server, "ca_file": ca_file}
    try:
        answer = post(config, "/api/agent/enroll", {
            "code": code.strip(), "hostname": cut(socket.gethostname(), 255),
            "platform": platform.system().lower(), "agent_version": AGENT_VERSION,
        })
    except ServerError as err:
        sys.exit("Kết nạp không thành công: %s" % err)
    except OSError as err:
        sys.exit("Không kết nối được máy chủ %s: %s" % (server, err))
    config.update(token=answer["token"], agent_id=answer["agent_id"],
                  interval_seconds=answer.get("interval_seconds") or DEFAULT_INTERVAL)
    return config


def send_report(config):
    answer = post(config, "/api/agent/report", collect(config["server"]), token=config["token"])
    if answer.get("asset_tag"):
        log("Đã gửi báo cáo. Máy này là tài sản %s." % answer["asset_tag"])
    else:
        log("Đã gửi báo cáo. Máy đang chờ được xác nhận ở trang Agent trên máy chủ.")
    return answer


def report_loop(config_path, stop=None, once=False):
    """Gửi báo cáo ngay, rồi theo chu kỳ máy chủ quy định, cho tới khi stop (threading.Event,
    dịch vụ dùng) được bật. Trả 0 khi dừng bình thường, 1 khi once mà không gửi được,
    EXIT_REVOKED khi máy chủ báo agent đã bị thu hồi. Ném ConfigError khi chưa kết nạp."""
    config = load_config(config_path)
    warn_if_plain_http(config["server"])
    while True:
        wait = config.get("interval_seconds") or DEFAULT_INTERVAL
        interval = None
        try:
            interval = send_report(config).get("interval_seconds")
        except ServerError as err:
            log("Máy chủ từ chối báo cáo: %s" % err)
            if err.status == 401:  # agent đã bị thu hồi: thử lại cũng vô ích
                return EXIT_REVOKED
            if once:
                return 1
            wait = min(wait, RETRY_SECONDS)
        except OSError as err:
            # Mỗi báo cáo là ảnh chụp đầy đủ của máy, nên "gửi bù" chỉ cần gửi lại bản mới nhất
            if once:
                log("Chưa gửi được (%s)." % err)
                return 1
            wait = min(wait, RETRY_SECONDS)
            log("Chưa gửi được (%s). Thử lại sau %s giây." % (err, wait))
        if interval and interval != config.get("interval_seconds"):
            config["interval_seconds"] = wait = interval
            try:
                save_config(config_path, config)
            except OSError as err:
                log("Không lưu được chu kỳ mới vào %s: %s" % (config_path, err))
        if once:
            return 0
        if stop is None:
            time.sleep(wait)
        elif wait_or_stop(stop, wait):
            return 0


def wait_or_stop(stop, seconds):
    """Chờ seconds giây hoặc tới khi stop được bật (trả True). Chờ từng đoạn một ngày vì
    Event.wait trên Windows không nhận thời gian chờ quá khoảng 49 ngày."""
    deadline = time.monotonic() + seconds
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        if stop.wait(min(left, 86400)):
            return True


# ============================== Lệnh dùng chung mọi hệ điều hành ==============================

def cmd_enroll(args):
    if platform.system() == "Windows" and same_path(args.config, default_config_path()):
        # Thư mục ProgramData cho mọi người dùng đọc: token phải đi qua lệnh install, lệnh khóa quyền trước
        sys.exit("Trên Windows, kết nạp bằng lệnh install của %s (PowerShell quyền Administrator). "
                 "Lệnh enroll chỉ dùng kèm --config trỏ tới tệp khác, ví dụ khi chạy thử." % EXE_NAME)
    server = check_server(args.server)
    config = enroll_or_exit(server, args.code, args.ca_file)
    save_config(args.config, config)
    log("Đã kết nạp (agent số %s). Cấu hình lưu ở %s" % (config["agent_id"], args.config))
    try:
        send_report(config)
    except (ServerError, OSError) as err:
        log("Chưa gửi được báo cáo đầu tiên: %s. Lệnh run sẽ gửi lại." % err)


def cmd_run(args):
    try:
        code = report_loop(args.config, once=args.once)
    except ConfigError as err:
        sys.exit(str(err))
    if code:
        sys.exit(code)


def cmd_show(args):
    print(json.dumps(collect(args.server), ensure_ascii=False, indent=2))


# ============================== Dịch vụ Windows (bản đóng gói) ==============================
# Các hàm dưới đây cần pywin32, chỉ có trong itam-agent.exe. Import đặt trong hàm để tệp Python
# vẫn chạy được trên Linux và macOS chỉ với thư viện chuẩn.

STATE_LABELS = {1: "Đã dừng", 2: "Đang khởi động", 3: "Đang dừng", 4: "Đang chạy",
                5: "Đang tiếp tục", 6: "Đang tạm dừng", 7: "Đã tạm dừng"}


def is_frozen():
    """Đang chạy từ bản đóng gói (itam-agent.exe) chứ không phải từ tệp .py."""
    return bool(getattr(sys, "frozen", False))


def is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (ImportError, AttributeError, OSError):
        return False


def program_dir():
    return os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "ITAM Agent")


def same_path(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def require_service_support(command, need_admin=True):
    if platform.system() != "Windows":
        sys.exit("Lệnh %s chỉ có ở bản đóng gói cho Windows. Trên Linux và macOS, chạy agent bằng "
                 "lệnh run và đặt cho nó tự chạy bằng systemd, cron hoặc launchd." % command)
    if not is_frozen():
        sys.exit("Lệnh %s cần bản đóng gói %s: tải ở trang Agent trên máy chủ, hoặc tự đóng gói "
                 "bằng python agent/build.py." % (command, EXE_NAME))
    if need_admin and not is_admin():
        sys.exit("Cần quyền Administrator: mở PowerShell bằng \"Run as administrator\" rồi chạy lại lệnh.")


def require_default_config(args, command):
    """Dịch vụ luôn đọc cấu hình ở đường dẫn mặc định, nên install/uninstall/status không nhận --config khác."""
    if not same_path(args.config, default_config_path()):
        sys.exit("Lệnh %s luôn dùng cấu hình ở %s, không dùng được --config." % (command, default_config_path()))
    return default_config_path()


# Chỉ SYSTEM (SY) và nhóm Administrators (BA) được vào thư mục cấu hình, vì trong đó có token của
# agent. "P": không thừa hưởng quyền từ ProgramData (vốn cho mọi người dùng đọc và tạo thư mục con).
CONFIG_DIR_SDDL = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"


def config_dir_trusted(folder):
    """Thư mục cấu hình có phải do bộ cài tạo không. Người dùng thường tạo được thư mục con trong
    ProgramData, nên có thể tạo sẵn thư mục này (kèm cấu hình trỏ tới máy chủ lạ) trước khi cài.
    Chỉ tin thư mục không phải liên kết (junction, symlink), có quyền đã khóa (không thừa hưởng) và
    có chủ sở hữu là SYSTEM, Administrators hoặc chính người đang cài."""
    import pywintypes
    import win32api
    import win32con
    import win32security
    try:
        info = os.lstat(folder)
        if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
        sd = win32security.GetFileSecurity(
            folder, win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION)
    except (OSError, pywintypes.error):  # ví dụ thư mục chặn cả Administrators đọc quyền
        return False
    if not sd.GetSecurityDescriptorControl()[0] & win32security.SE_DACL_PROTECTED:
        return False
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    trusted = [win32security.CreateWellKnownSid(win32security.WinLocalSystemSid),
               win32security.CreateWellKnownSid(win32security.WinBuiltinAdministratorsSid),
               win32security.GetTokenInformation(token, win32security.TokenUser)[0]]
    return sd.GetSecurityDescriptorOwner() in trusted


def lock_config_dir(folder):
    """Chuẩn bị thư mục cấu hình trước khi đọc hay ghi token: dùng tiếp thư mục do bộ cài tạo,
    còn thư mục lạ thì chuyển sang chỗ khác (không dùng cấu hình trong đó) rồi tạo thư mục mới
    đã khóa sẵn quyền ngay lúc tạo."""
    import pywintypes
    import win32file
    import win32security
    sd = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        CONFIG_DIR_SDDL, win32security.SDDL_REVISION_1)
    if os.path.lexists(folder):
        if config_dir_trusted(folder):
            # Đặt lại quyền phòng khi có người sửa bằng tay
            win32security.SetNamedSecurityInfo(
                folder, win32security.SE_FILE_OBJECT,
                win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, sd.GetSecurityDescriptorDacl(), None)
            return
        aside = "%s.khong-dung-%s" % (folder, time.strftime("%Y%m%d-%H%M%S"))
        try:
            os.rename(folder, aside)
        except OSError as err:
            sys.exit("Thư mục %s không do bộ cài tạo nên không dùng được, và không chuyển nó đi được (%s). "
                     "Xóa nó rồi chạy lại install." % (folder, err))
        log("Thư mục %s không do bộ cài tạo (có thể người dùng khác tạo sẵn) nên không dùng cấu hình "
            "trong đó. Đã chuyển nó sang %s." % (folder, aside))
    attributes = win32security.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = sd
    win32file.CreateDirectory(folder, attributes)  # báo lỗi nếu ai đó vừa tạo lại thư mục: không dùng
    try:
        win32security.SetNamedSecurityInfo(
            folder, win32security.SE_FILE_OBJECT, win32security.OWNER_SECURITY_INFORMATION,
            win32security.CreateWellKnownSid(win32security.WinBuiltinAdministratorsSid), None, None, None)
    except pywintypes.error as err:  # chủ sở hữu là người đang cài thì cũng an toàn
        log("Không đặt được nhóm Administrators làm chủ sở hữu %s: %s" % (folder, err.strerror))


def service_state():
    """Trạng thái dịch vụ (số, xem STATE_LABELS), hoặc None nếu chưa cài."""
    import pywintypes
    import win32serviceutil
    try:
        return win32serviceutil.QueryServiceStatus(SERVICE_NAME)[1]
    except pywintypes.error as err:
        if err.winerror == 1060:  # ERROR_SERVICE_DOES_NOT_EXIST
            return None
        raise


def wait_service(states, seconds):
    """Chờ dịch vụ về một trong các trạng thái states; trả trạng thái cuối cùng thấy được."""
    deadline = time.time() + seconds
    state = service_state()
    while state not in states and time.time() < deadline:
        time.sleep(0.5)
        state = service_state()
    return state


def service_pid():
    """Mã tiến trình của dịch vụ đang chạy (0 nếu không chạy)."""
    import win32service
    scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        handle = win32service.OpenService(scm, SERVICE_NAME, win32service.SERVICE_QUERY_STATUS)
        try:
            return win32service.QueryServiceStatusEx(handle)["ProcessId"]
        finally:
            win32service.CloseServiceHandle(handle)
    finally:
        win32service.CloseServiceHandle(scm)


def wait_process_exit(pid, seconds):
    """Chờ tiến trình pid thoát hẳn. Windows báo dịch vụ "đã dừng" khi tiến trình còn đang dọn dẹp
    (bản đóng gói xóa thư mục tạm của nó), lúc đó tệp exe và tệp nhật ký vẫn đang bị giữ."""
    import pywintypes
    import win32api
    import win32con
    import win32event
    if not pid:
        return
    try:
        handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
    except pywintypes.error:  # đã thoát
        return
    try:
        win32event.WaitForSingleObject(handle, int(seconds * 1000))
    finally:
        win32api.CloseHandle(handle)


def stop_service():
    import pywintypes
    import win32service
    import win32serviceutil
    state = service_state()
    if state in (None, win32service.SERVICE_STOPPED):
        return
    pid = service_pid()
    if state != win32service.SERVICE_STOP_PENDING:
        try:
            win32serviceutil.StopService(SERVICE_NAME)
        except pywintypes.error as err:
            if err.winerror != 1062:  # ERROR_SERVICE_NOT_ACTIVE: vừa tự dừng
                raise
    if wait_service((win32service.SERVICE_STOPPED,), 60) != win32service.SERVICE_STOPPED:
        sys.exit("Dịch vụ %s không dừng được sau 60 giây. Thử lại sau." % SERVICE_DISPLAY_NAME)
    wait_process_exit(pid, 30)


def register_service(exe):
    """Tạo (hoặc cập nhật) dịch vụ: tự chạy khi bật máy (trễ một chút để mạng kịp lên), chạy bằng
    SYSTEM, bị lỗi thì Windows chạy lại sau 1 phút."""
    import pywintypes
    import win32service
    binary = '"%s" service' % exe  # đường dẫn có dấu cách (Program Files) nên phải nằm trong ngoặc kép
    scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ALL_ACCESS)
    try:
        try:
            handle = win32service.OpenService(scm, SERVICE_NAME, win32service.SERVICE_ALL_ACCESS)
            win32service.ChangeServiceConfig(
                handle, win32service.SERVICE_WIN32_OWN_PROCESS, win32service.SERVICE_AUTO_START,
                win32service.SERVICE_ERROR_NORMAL, binary, None, 0, None, None, None, SERVICE_DISPLAY_NAME)
        except pywintypes.error as err:
            if err.winerror != 1060:  # ERROR_SERVICE_DOES_NOT_EXIST
                raise
            handle = win32service.CreateService(
                scm, SERVICE_NAME, SERVICE_DISPLAY_NAME, win32service.SERVICE_ALL_ACCESS,
                win32service.SERVICE_WIN32_OWN_PROCESS, win32service.SERVICE_AUTO_START,
                win32service.SERVICE_ERROR_NORMAL, binary, None, 0, None, None, None)
        try:
            win32service.ChangeServiceConfig2(handle, win32service.SERVICE_CONFIG_DESCRIPTION, SERVICE_DESCRIPTION)
            win32service.ChangeServiceConfig2(handle, win32service.SERVICE_CONFIG_DELAYED_AUTO_START_INFO, True)
            win32service.ChangeServiceConfig2(handle, win32service.SERVICE_CONFIG_FAILURE_ACTIONS, {
                "ResetPeriod": 24 * 3600, "RebootMsg": None, "Command": None,
                "Actions": [(win32service.SC_ACTION_RESTART, 60 * 1000)] * 3,
            })
        finally:
            win32service.CloseServiceHandle(handle)
    finally:
        win32service.CloseServiceHandle(scm)


def start_service():
    """Bật dịch vụ; trả trạng thái sau vài giây (dịch vụ có thể tự dừng ngay, ví dụ cấu hình hỏng)."""
    import win32service
    import win32serviceutil
    win32serviceutil.StartService(SERVICE_NAME)
    state = wait_service((win32service.SERVICE_RUNNING, win32service.SERVICE_STOPPED), 30)
    if state == win32service.SERVICE_RUNNING:
        time.sleep(3)
        state = service_state()
    return state


def retire_file(path):
    """Xóa một tệp. Tệp đang chạy (ví dụ ai đó đang mở itam-agent.exe status) thì Windows không cho
    xóa nhưng cho đổi tên: đổi sang tên khác rồi hẹn xóa tên mới lúc khởi động lại máy. Không bao giờ
    hẹn xóa theo tên gốc, vì cài lại trước khi khởi động lại máy sẽ đặt tệp mới đúng ở tên đó.
    Trả True nếu tệp chỉ bị xóa khi khởi động lại máy."""
    import win32api
    import win32con
    for _ in range(4):
        try:
            os.remove(path)
            return False
        except FileNotFoundError:
            return False
        except OSError:
            time.sleep(0.5)
    retired = path  # bản cũ đã đổi tên từ lần trước thì hẹn xóa luôn
    if not path.endswith(".old"):
        retired = "%s.%s.old" % (path, uuid.uuid4().hex[:8])
        os.rename(path, retired)
    try:
        os.remove(retired)
        return False
    except OSError:
        win32api.MoveFileEx(retired, None, win32con.MOVEFILE_DELAY_UNTIL_REBOOT)
        return True


def copy_program(source, folder=None):
    """Chép tệp exe đang chạy vào Program Files (chỉ Administrators sửa được, nên an toàn để
    dịch vụ chạy bằng SYSTEM). Trả đường dẫn bản đã chép."""
    folder = folder or program_dir()
    target = os.path.join(folder, EXE_NAME)
    if same_path(source, target):
        return target
    os.makedirs(folder, exist_ok=True)
    for name in os.listdir(folder):  # bản cũ còn sót từ lần cài hoặc gỡ trước
        if name.endswith(".old"):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
    temp = target + ".new"
    shutil.copyfile(source, temp)  # chép xong hẳn rồi mới thay, để lỗi giữa chừng không làm hỏng bản cũ
    if os.path.lexists(target):
        retire_file(target)
    os.replace(temp, target)
    return target


def remove_program_dir(folder=None):
    """Xóa thư mục cài đặt. Tệp đang chạy (gỡ bằng chính bản trong Program Files) thì bị xóa lúc
    khởi động lại máy, cùng thư mục nếu khi đó thư mục đã trống."""
    import win32api
    import win32con
    folder = folder or program_dir()
    if not os.path.isdir(folder):
        return
    pending = False
    for name in os.listdir(folder):
        pending = retire_file(os.path.join(folder, name)) or pending
    if pending:
        # Cài lại trước khi khởi động lại máy thì thư mục không trống nên không bị xóa
        win32api.MoveFileEx(folder, None, win32con.MOVEFILE_DELAY_UNTIL_REBOOT)
        log("Tệp %s đang chạy nên phần còn lại của %s sẽ được xóa khi khởi động lại máy. "
            "Cài lại trước lúc đó vẫn được." % (EXE_NAME, folder))
    else:
        os.rmdir(folder)


def install_config(args, config_path, ask=None):
    """Phần cấu hình của install: dùng tiếp agent đã kết nạp, hoặc kết nạp mới. ask (nếu có) dùng để
    hỏi địa chỉ máy chủ và mã kết nạp khi thiếu (lúc bấm đúp tệp exe). Trả cấu hình đã lưu."""
    config = read_config(config_path)
    old_ca_file = (config or {}).get("ca_file")
    if config:
        try:  # gửi một báo cáo ngay để biết agent cũ còn dùng được không
            send_report(config)
        except ServerError as err:
            if err.status == 401:
                log("Agent số %s đã bị thu hồi trên máy chủ: cần kết nạp lại bằng một mã kết nạp mới."
                    % config.get("agent_id"))
                config = None
            else:
                log("Máy chủ từ chối báo cáo thử: %s" % err)
        except OSError as err:
            log("Chưa gửi thử được tới máy chủ (%s). Dịch vụ sẽ tự gửi lại sau." % err)
    if config:
        log("Máy này đã kết nạp (agent số %s, máy chủ %s): giữ nguyên, chỉ cài lại phần mềm và dịch vụ."
            % (config.get("agent_id"), config.get("server")))
        ignored = [name for name, value in (("--server", args.server), ("--code", args.code),
                                            ("--ca-file", args.ca_file)) if value]
        if ignored:
            log("Bỏ qua %s. Muốn đổi máy chủ thì chạy uninstall --purge rồi install lại."
                % ", ".join(ignored))
        return config
    if ask and not (args.server and args.code):
        args.server = args.server or ask("Địa chỉ máy chủ ITAM (ví dụ http://192.168.1.10:8000): ")
        args.code = args.code or ask("Mã kết nạp (lấy ở trang Agent): ")
    if not (args.server and args.code):
        sys.exit("Máy này chưa kết nạp: cần --server (địa chỉ máy chủ ITAM) và --code (mã kết nạp lấy ở trang Agent).")
    server = check_server(args.server)
    # Kết nạp lại sau khi agent cũ bị thu hồi: không đưa --ca-file thì dùng tiếp tệp CA cũ
    ca_file = old_ca_file if old_ca_file and os.path.isfile(old_ca_file) else None
    if args.ca_file:  # dịch vụ chạy bằng SYSTEM nên giữ một bản CA ngay cạnh cấu hình
        ca_file = os.path.join(os.path.dirname(config_path), "ca.pem")
        shutil.copyfile(args.ca_file, ca_file)
    config = enroll_or_exit(server, args.code, ca_file)
    save_config(config_path, config)
    log("Đã kết nạp (agent số %s)." % config["agent_id"])
    return config


def cmd_install(args, ask=None):
    require_service_support("install")
    config_path = require_default_config(args, "install")
    config_dir = os.path.dirname(config_path)
    lock_config_dir(config_dir)  # khóa thư mục trước khi đọc cấu hình hay ghi token vào đó
    install_config(args, config_path, ask)

    was_running = service_state() == 4  # SERVICE_RUNNING
    stop_service()  # cài đè bản cũ: phải dừng thì mới chép đè được tệp exe
    try:
        exe = copy_program(sys.executable)
        register_service(exe)
        state = start_service()
    except Exception as err:  # noqa: BLE001 - không để máy mất dịch vụ đang chạy vì một lần cài lỗi
        restarted = False
        if was_running:
            try:
                restarted = start_service() == 4
            except Exception:  # noqa: BLE001
                pass
        sys.exit("Cài không thành công: %s.%s" % (err, " Dịch vụ cũ đã được bật lại." if restarted else ""))
    log_file = os.path.join(config_dir, LOG_NAME)
    if state == 4:  # SERVICE_RUNNING
        log("Đã cài dịch vụ \"%s\": chạy ngầm, tự chạy mỗi khi bật máy và đang gửi báo cáo đầu tiên."
            % SERVICE_DISPLAY_NAME)
    else:
        log("Đã cài dịch vụ \"%s\" nhưng nó đang ở trạng thái: %s. Xem nhật ký để biết lý do."
            % (SERVICE_DISPLAY_NAME, STATE_LABELS.get(state, state)))
    log("Chương trình: %s" % exe)
    log("Nhật ký: %s" % log_file)
    log("Xem trạng thái (PowerShell): & \"%s\" status" % exe)


def cmd_uninstall(args):
    require_service_support("uninstall")
    import win32serviceutil
    config_path = require_default_config(args, "uninstall")
    config = read_config(config_path)
    if service_state() is None:
        log("Dịch vụ %s chưa được cài trên máy này." % SERVICE_DISPLAY_NAME)
    else:
        stop_service()
        win32serviceutil.RemoveService(SERVICE_NAME)
        log("Đã gỡ dịch vụ %s." % SERVICE_DISPLAY_NAME)
    remove_program_dir()
    config_dir = os.path.dirname(config_path)
    if args.purge:
        shutil.rmtree(config_dir, ignore_errors=True)
        if os.path.exists(config_dir):
            log("Chưa xóa hết được %s (có tệp đang mở). Xóa nốt bằng tay." % config_dir)
        else:
            log("Đã xóa cấu hình và nhật ký ở %s." % config_dir)
    elif os.path.isdir(config_dir):
        log("Giữ lại cấu hình ở %s: cài lại sẽ dùng tiếp agent cũ, không phải kết nạp lại. "
            "Thêm --purge để xóa." % config_dir)
    if config:
        log("Trên máy chủ, agent số %s vẫn còn trong danh sách. Nếu máy không dùng nữa, thu hồi nó ở trang Agent."
            % config.get("agent_id"))


def cmd_status(args):
    require_service_support("status", need_admin=False)
    config_path = require_default_config(args, "status")
    state = service_state()
    print("Dịch vụ %s: %s" % (SERVICE_DISPLAY_NAME,
                               "chưa cài" if state is None else STATE_LABELS.get(state, state)))
    if not is_admin():
        print("Chạy bằng quyền Administrator để xem thêm cấu hình và nhật ký.")
        return
    config = read_config(config_path)
    if config:
        print("Máy chủ: %s" % config.get("server"))
        print("Agent số: %s" % config.get("agent_id"))
        print("Chu kỳ báo cáo: %s phút" % ((config.get("interval_seconds") or DEFAULT_INTERVAL) // 60))
    else:
        print("Chưa kết nạp (không có cấu hình ở %s)." % config_path)
    log_file = os.path.join(os.path.dirname(config_path), LOG_NAME)
    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-15:]
        print("\nNhật ký gần nhất (%s):" % log_file)
        print("".join(lines).rstrip())
    except OSError:
        print("Chưa có nhật ký ở %s." % log_file)


def service_main():
    """Điểm vào khi Windows chạy dịch vụ (lệnh "itam-agent.exe service" do register_service đặt)."""
    try:
        import pywintypes
        import servicemanager
        import win32service
        import win32serviceutil
    except ImportError:
        sys.exit("Lệnh service chỉ có ở bản đóng gói %s cho Windows." % EXE_NAME)

    class AgentService(win32serviceutil.ServiceFramework):
        _svc_name_ = SERVICE_NAME
        _svc_display_name_ = SERVICE_DISPLAY_NAME
        _svc_description_ = SERVICE_DESCRIPTION

        def __init__(self, args):
            win32serviceutil.ServiceFramework.__init__(self, args)
            self.stop = threading.Event()

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            self.stop.set()

        # Có hàm này thì Windows báo cho dịch vụ khi tắt máy, để nó dừng gọn thay cho bị giết ngang
        SvcShutdown = SvcStop

        def SvcDoRun(self):
            config_path = default_config_path()
            try:
                setup_logging(os.path.join(os.path.dirname(config_path), LOG_NAME))
            except OSError:
                pass  # không mở được tệp nhật ký thì vẫn chạy, chỉ không ghi lại được
            log("Dịch vụ %s %s bắt đầu chạy." % (SERVICE_DISPLAY_NAME, AGENT_VERSION))
            # Việc thu thập và gửi chạy ở luồng riêng để lệnh dừng (tắt máy, services.msc) có hiệu lực
            # ngay, không phải chờ một lần thu thập hay gửi đang dở.
            threading.Thread(target=self.work, args=(config_path,), daemon=True).start()
            self.stop.wait()
            log("Dịch vụ dừng.")

        def work(self, config_path):
            try:
                if report_loop(config_path, stop=self.stop) == EXIT_REVOKED:
                    log("Agent đã bị thu hồi nên dịch vụ tự dừng. Muốn dùng lại: chạy lại %s install "
                        "với một mã kết nạp mới." % EXE_NAME)
            except ConfigError as err:
                log("%s Dịch vụ tự dừng." % err)
            except Exception:  # noqa: BLE001
                LOGGER.exception("Lỗi không lường trước. Dịch vụ thoát để Windows chạy lại sau 1 phút.")
                logging.shutdown()
                os._exit(1)  # thoát đột ngột thì Windows coi là lỗi và chạy lại theo cấu hình phục hồi
            self.stop.set()

    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(AgentService)
    try:
        servicemanager.StartServiceCtrlDispatcher()
    except pywintypes.error as err:
        if err.winerror == 1063:  # ERROR_FAILED_SERVICE_CONTROLLER_CONNECT: chạy bằng tay, không qua Windows
            sys.exit("Lệnh service chỉ để Windows gọi khi chạy dịch vụ %s. Dùng install để cài, "
                     "status để xem trạng thái." % SERVICE_DISPLAY_NAME)
        raise


def interactive_install():
    """Bấm đúp itam-agent.exe: xin quyền Administrator, hỏi địa chỉ máy chủ và mã kết nạp rồi cài
    như lệnh install."""
    import ctypes
    if not is_admin():
        # Mở lại chính tệp này bằng quyền Administrator (Windows hiện hộp thoại UAC), cửa sổ này đóng
        if ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, "", None, 1) <= 32:
            print("Cần quyền Administrator để cài agent.")
            pause()
        return
    print("ITAM Agent %s: cài agent lên máy này.\n" % AGENT_VERSION)
    args = argparse.Namespace(config=default_config_path(), server=None, code=None, ca_file=None)
    try:
        cmd_install(args, ask=lambda prompt: input(prompt).strip())
    except SystemExit as exc:
        if exc.code not in (None, 0):
            print(exc.code if isinstance(exc.code, str) else "Cài không thành công.")
    except Exception as exc:  # noqa: BLE001 - cửa sổ sắp đóng: phải cho người dùng đọc được lỗi
        print("Cài không thành công: %s" % exc)
    pause()


def pause():
    try:
        input("\nNhấn Enter để đóng cửa sổ...")
    except EOFError:
        pass


# ============================== Dòng lệnh ==============================

def main():
    for stream in (sys.stdout, sys.stderr):  # console Windows mặc định không in được tiếng Việt
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    setup_logging()

    if len(sys.argv) >= 2 and sys.argv[1] == "service":
        return service_main()
    if len(sys.argv) == 1 and is_frozen() and platform.system() == "Windows":
        return interactive_install()

    parser = argparse.ArgumentParser(description="ITAM agent %s: gửi cấu hình máy này về máy chủ ITAM." % AGENT_VERSION)
    parser.add_argument("--config", default=default_config_path(),
                        help="tệp cấu hình của agent (mặc định: %(default)s)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("install", help="Windows, bản đóng gói: kết nạp rồi cài agent thành dịch vụ chạy ngầm khi bật máy")
    p.add_argument("--server", help="địa chỉ máy chủ ITAM, ví dụ https://itam.congty.vn")
    p.add_argument("--code", help="mã kết nạp lấy ở trang Agent (máy đã kết nạp thì không cần)")
    p.add_argument("--ca-file", help="tệp chứng chỉ CA nội bộ, nếu máy chủ dùng chứng chỉ tự ký")
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("uninstall", help="Windows, bản đóng gói: gỡ dịch vụ và chương trình")
    p.add_argument("--purge", action="store_true", help="xóa cả cấu hình (token) và nhật ký")
    p.set_defaults(func=cmd_uninstall)

    p = sub.add_parser("status", help="Windows, bản đóng gói: xem dịch vụ có đang chạy không và nhật ký gần nhất")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("enroll", help="kết nạp agent bằng mã kết nạp rồi gửi báo cáo đầu tiên")
    p.add_argument("--server", required=True, help="địa chỉ máy chủ ITAM, ví dụ https://itam.congty.vn")
    p.add_argument("--code", required=True, help="mã kết nạp lấy ở trang Agent")
    p.add_argument("--ca-file", help="tệp chứng chỉ CA nội bộ, nếu máy chủ dùng chứng chỉ tự ký")
    p.set_defaults(func=cmd_enroll)

    p = sub.add_parser("run", help="gửi báo cáo định kỳ (chạy ở cửa sổ hiện tại, không phải dịch vụ)")
    p.add_argument("--once", action="store_true", help="gửi một lần rồi thoát")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("show", help="in ra dữ liệu sẽ gửi, không gửi đi")
    p.add_argument("--server", help="địa chỉ máy chủ, chỉ để xác định card mạng đang dùng")
    p.set_defaults(func=cmd_show)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
