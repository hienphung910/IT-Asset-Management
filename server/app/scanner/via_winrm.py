"""Quét sâu máy Windows qua WinRM (pywinrm, xác thực NTLM).

Thu cùng dữ liệu với phần Windows của agent (`agent/itam_agent.py`): một lệnh PowerShell đọc CIM cho
phần cứng, hệ điều hành và card mạng; một lệnh đọc registry cho danh sách ở "Apps & Features". Agent
đọc registry bằng `winreg` của Python, ở đây phải đọc bằng PowerShell vì máy đích không có Python.
Sửa cách thu thập ở một bên thì sửa bên kia.

KHÔNG KIỂM TRA DANH TÍNH MÁY ĐÍCH:
- Cổng 5986 (HTTPS): chứng chỉ của máy đích không được kiểm tra (`server_cert_validation="ignore"`),
  vì máy trạm Windows thường dùng chứng chỉ tự ký.
- Cổng 5985 (HTTP): NTLM mã hóa nội dung nhưng không chứng thực máy chủ.
Trong cả hai trường hợp, một máy giả mạo địa chỉ có thể nhận lượt đăng nhập. NTLM không gửi mật
khẩu đi (chỉ gửi lời đáp cho một thử thách), nhưng lời đáp đó có thể bị chuyển tiếp tới máy khác.

CHƯA CHẠY VỚI MÁY WINDOWS NÀO. Đường đi qua pywinrm (NTLM, mã hóa nội dung, mở shell, chạy lệnh, đọc
đầu ra) đã chạy với máy chủ thử nghiệm `tests/winrm_server.py`; hai đoạn PowerShell dưới đây thì chưa
chạy lần nào, mới chỉ kiểm phần đọc kết quả bằng dữ liệu mẫu.
"""
from __future__ import annotations

import base64
import json
import time
from typing import Any, Iterable

import requests
import winrm
from winrm.exceptions import (
    InvalidCredentialsError, WinRMError, WinRMOperationTimeoutError, WinRMTransportError, WSManFaultError,
)

from . import errors
from .credentials import Credential
from .errors import ScanError
from .report import DeepData, as_list, tidy_report, tidy_software, to_int

HTTP_PORT = 5985
HTTPS_PORT = 5986
DEFAULT_PORTS = (HTTP_PORT, HTTPS_PORT)
CONNECT_TIMEOUT = 15.0
COMMAND_TIMEOUT = 180.0
MAX_COMMAND_LINE = 8191  # giới hạn độ dài dòng lệnh của cmd.exe, lệnh WinRM chạy qua cmd.exe

_POWERSHELL = "powershell.exe"
_POWERSHELL_ARGS = ("-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand")

# Như WINDOWS_SCRIPT của agent, thêm DNSHostName / Name để lấy tên máy (agent lấy bằng socket.gethostname()).
# Kết quả là JSON mã hóa base64 để không phụ thuộc bảng mã; máy khóa PowerShell ở Constrained
# Language Mode không cho gọi [Convert] nên trả JSON thô.
HARDWARE_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$media = @{}
Get-PhysicalDisk | ForEach-Object { $media[[string]$_.DeviceId] = [string]$_.MediaType }
$json = @{
  system = Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer, Model, TotalPhysicalMemory, DNSHostName, Name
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

# Danh sách ở Apps & Features, cùng các nhánh registry mà `windows_software` của agent đọc: HKLM bản
# 64 bit và 32 bit, HKCU, và nhánh của từng người dùng đang đăng nhập trong HKEY_USERS. Bỏ bản vá và
# thành phần hệ thống. `ok` cho biết có đọc được nhánh Uninstall của HKLM không, để phân biệt
# "không có phần mềm" với "không thu được".
SOFTWARE_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$u = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
$w = 'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'
$paths = @("Registry::HKEY_LOCAL_MACHINE\$u\*", "Registry::HKEY_LOCAL_MACHINE\$w\*", "Registry::HKEY_CURRENT_USER\$u\*")
Get-ChildItem Registry::HKEY_USERS | ForEach-Object {
  $s = $_.PSChildName
  if ($s -match '^S-1-(5-21|12-1)-' -and $s -notmatch '_Classes$') { $paths += "Registry::HKEY_USERS\$s\$u\*" }
}
$ok = Test-Path "Registry::HKEY_LOCAL_MACHINE\$u"
$items = @(Get-ItemProperty -Path $paths | Where-Object { $_.DisplayName -and $_.SystemComponent -ne 1 -and -not $_.ParentKeyName } | Select-Object DisplayName, DisplayVersion)
$json = @{ ok = [bool]$ok; items = $items } | ConvertTo-Json -Depth 3 -Compress
try { [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json)) } catch { $json }
"""

# Card mạng do phần mềm tạo ra (VPN, VirtualBox, Hyper-V vSwitch, Bluetooth PAN) vẫn được Windows
# đánh dấu PhysicalAdapter. Nhận ra chúng theo mã thiết bị: card thật nằm trên PCI, USB hoặc VMBUS.
VIRTUAL_NIC_PREFIXES = ("ROOT\\", "SWD\\", "BTH")


# ============================== Hàm thuần ==============================

def encode_script(script: str) -> str:
    """Mã hóa một đoạn PowerShell cho tham số -EncodedCommand (base64 của UTF-16LE)."""
    compact = "\n".join(line.strip() for line in script.strip().splitlines() if line.strip())
    return base64.b64encode(compact.encode("utf-16-le")).decode("ascii")


def command_line_length(script: str) -> int:
    """Độ dài dòng lệnh mà cmd.exe trên máy đích sẽ nhận; phải nhỏ hơn MAX_COMMAND_LINE."""
    return len(" ".join((_POWERSHELL,) + _POWERSHELL_ARGS + (encode_script(script),)))


def decode_output(stdout: bytes | str) -> Any:
    """Đọc JSON mà script trả về: dòng cuối là base64 của JSON, hoặc JSON thô. Không đọc được thì None."""
    text = stdout.decode("utf-8", errors="replace") if isinstance(stdout, bytes) else stdout
    text = text.strip().lstrip("\ufeff")
    if not text:
        return None
    try:
        if text.startswith("{"):
            return json.loads(text)
        return json.loads(base64.b64decode(text.splitlines()[-1].strip()).decode("utf-8"))
    except (ValueError, UnicodeError):
        return None


def parse_hardware(data: Any) -> dict[str, Any]:
    """Đổi JSON của HARDWARE_SCRIPT thành báo cáo thô, theo đúng cách `windows_hardware` của agent."""
    if not isinstance(data, dict):
        raise ScanError(errors.COLLECT, "PowerShell trên máy đích không trả dữ liệu phần cứng "
                                        "(bị chặn hoặc lỗi).")
    system, product, bios, osinfo = (data.get(k) if isinstance(data.get(k), dict) else {}
                                     for k in ("system", "product", "bios", "os"))
    r: dict[str, Any] = {"platform": "windows"}
    r["hostname"] = system.get("DNSHostName") or system.get("Name")
    r["manufacturer"] = system.get("Manufacturer")
    r["model"] = system.get("Model")
    r["memory_mb"] = (to_int(system.get("TotalPhysicalMemory")) or 0) // (1024 * 1024) or None
    r["serial_number"] = bios.get("SerialNumber") or product.get("IdentifyingNumber")
    r["bios_uuid"] = product.get("UUID")
    r["bios_version"] = bios.get("SMBIOSBIOSVersion")
    r["os_name"] = osinfo.get("Caption")
    r["os_version"] = osinfo.get("Version")
    r["kernel"] = osinfo.get("BuildNumber")

    cpus = [c for c in as_list(data.get("cpu")) if isinstance(c, dict)]
    if cpus:
        r["cpu_model"] = cpus[0].get("Name")
        r["cpu_cores"] = sum(to_int(c.get("NumberOfCores")) or 0 for c in cpus) or None
        r["cpu_threads"] = sum(to_int(c.get("NumberOfLogicalProcessors")) or 0 for c in cpus) or None

    media = data.get("media") if isinstance(data.get("media"), dict) else {}
    kinds = {"SSD": "ssd", "HDD": "hdd", "4": "ssd", "3": "hdd"}
    r["disks"] = [{
        "name": "Disk %s" % d.get("Index"),
        "model": d.get("Model"),
        # Serial NVMe do Windows trả kèm dấu chấm ở cuối
        "serial": (str(d.get("SerialNumber") or "").strip().rstrip(".") or None),
        "size_gb": round((to_int(d.get("Size")) or 0) / 1e9, 1) or None,
        "kind": kinds.get(str(media.get(str(d.get("Index"))))),
    } for d in as_list(data.get("disks")) if isinstance(d, dict) and to_int(d.get("Size"))]  # không dung lượng: khe thẻ trống

    ips: dict[Any, list[str]] = {}
    for cfg in as_list(data.get("ips")):
        if isinstance(cfg, dict):
            ips[cfg.get("InterfaceIndex")] = [a for a in as_list(cfg.get("IPAddress")) if a and ":" not in str(a)]
    r["nics"] = [{
        "name": n.get("Name"),
        "mac": n.get("MACAddress"),
        "ipv4": ips.get(n.get("InterfaceIndex"), []),
    } for n in as_list(data.get("nics")) if isinstance(n, dict)
        and n.get("MACAddress") and not str(n.get("PNPDeviceID") or "").upper().startswith(VIRTUAL_NIC_PREFIXES)]
    return r


def parse_software(data: Any) -> list[dict[str, Any]] | None:
    """Đổi JSON của SOFTWARE_SCRIPT thành danh sách phần mềm; None khi không thu được."""
    if not isinstance(data, dict) or not data.get("ok"):
        return None
    return [{"name": item.get("DisplayName"), "version": item.get("DisplayVersion")}
            for item in as_list(data.get("items")) if isinstance(item, dict) and item.get("DisplayName")]


# ============================== Kết nối ==============================

class WinrmConnection:
    """Một shell WinRM đã mở (tức đã đăng nhập được). Không giữ lại bộ thông tin xác thực."""

    protocol = "winrm"
    host_key = None

    def __init__(self, protocol: Any, shell_id: str, host: str, port: int):
        self._protocol = protocol
        self._shell_id = shell_id
        self.host = host
        self.port = port

    def __repr__(self) -> str:
        return f"WinrmConnection(host={self.host!r}, port={self.port})"

    def close(self) -> None:
        try:
            self._protocol.close_shell(self._shell_id)
        except Exception:  # noqa: BLE001
            pass

    def _run(self, command: str, arguments: Iterable[str] = (), timeout: float = COMMAND_TIMEOUT) -> tuple[int, bytes]:
        deadline = time.monotonic() + timeout
        try:
            command_id = self._protocol.run_command(self._shell_id, command, list(arguments))
            chunks: list[bytes] = []
            code, done = -1, False
            try:
                while not done:
                    if time.monotonic() > deadline:
                        raise ScanError(errors.TIMEOUT, "Hết thời gian chờ khi chạy lệnh thu thập qua WinRM.")
                    try:
                        out, _, code, done = self._protocol.get_command_output_raw(self._shell_id, command_id)
                        chunks.append(out)
                    except WinRMOperationTimeoutError:
                        continue  # lệnh vẫn chạy, chưa có thêm đầu ra
            finally:
                try:
                    self._protocol.cleanup_command(self._shell_id, command_id)
                except Exception:  # noqa: BLE001
                    pass
            return code, b"".join(chunks)
        except ScanError:
            raise
        except (requests.exceptions.Timeout,):
            raise ScanError(errors.TIMEOUT, "Hết thời gian chờ khi chạy lệnh thu thập qua WinRM.") from None
        except (WinRMError, WinRMTransportError, requests.exceptions.RequestException, OSError):
            raise ScanError(errors.COLLECT, "Kết nối WinRM lỗi khi đang chạy lệnh thu thập.") from None

    def _powershell(self, script: str, timeout: float = COMMAND_TIMEOUT) -> Any:
        _, out = self._run(_POWERSHELL, _POWERSHELL_ARGS + (encode_script(script),), timeout)
        return decode_output(out)

    def describe(self) -> str:
        try:
            _, out = self._run("hostname", timeout=30.0)
        except ScanError:
            return "Windows"
        name = out.decode("utf-8", errors="replace").strip().splitlines()
        return f"Windows, tên máy «{name[0].strip()[:255]}»" if name and name[0].strip() else "Windows"

    def collect(self) -> DeepData:
        notes: list[str] = []
        report = parse_hardware(self._powershell(HARDWARE_SCRIPT))
        try:
            software = parse_software(self._powershell(SOFTWARE_SCRIPT))
        except ScanError:
            software = None
        if software is None:
            notes.append("Không thu được danh sách phần mềm (không đọc được registry của máy đích).")
        return DeepData(tidy_report(report), tidy_software(software), "windows", notes)


def _open(host: str, port: int, credential: Credential, timeout: float, tls: bool) -> WinrmConnection:
    scheme = "https" if tls else "http"
    seconds = max(2, int(timeout))
    try:
        protocol = winrm.Protocol(
            endpoint=f"{scheme}://{host}:{port}/wsman", transport="ntlm",
            username=credential.username, password=credential.secret("password"),
            server_cert_validation="ignore",  # xem cảnh báo ở đầu tệp
            read_timeout_sec=seconds + 5, operation_timeout_sec=seconds,  # pywinrm đòi read > operation
            proxy=None,  # không đi qua proxy khai trong biến môi trường của máy chủ
        )
        shell_id = protocol.open_shell(codepage=65001)
    except InvalidCredentialsError:
        raise ScanError(errors.AUTH, "Sai thông tin xác thực WinRM (máy đích từ chối tên đăng nhập hoặc mật khẩu).") from None
    except WSManFaultError as exc:
        if exc.wsman_fault_code == 5 or exc.code == 403:
            raise ScanError(errors.REFUSED, "Đăng nhập WinRM được nhưng tài khoản không có quyền mở phiên từ xa "
                                             "(cần thuộc nhóm Administrators của máy đích).") from None
        raise ScanError(errors.PROTOCOL, f"Máy đích từ chối mở phiên WinRM ở cổng {port}.") from None
    except PermissionError:
        # requests-ntlm: máy đích không đưa ra thử thách NTLM, tức mật khẩu chưa hề được kiểm tra
        raise ScanError(errors.REFUSED, f"Máy đích không nhận xác thực NTLM qua WinRM ở cổng {port} "
                                         "(chỉ bật Kerberos hoặc Basic); thông tin xác thực chưa được kiểm tra.") from None
    except requests.exceptions.Timeout:
        raise ScanError(errors.TIMEOUT, f"Hết thời gian chờ khi kết nối WinRM (cổng {port}).") from None
    except requests.exceptions.SSLError:
        raise ScanError(errors.PROTOCOL, f"Không bắt tay TLS được với WinRM ở cổng {port}.") from None
    except requests.exceptions.ConnectionError:
        raise ScanError(errors.UNREACHABLE, f"Không kết nối được tới cổng WinRM ({port}).") from None
    except WinRMTransportError:
        raise ScanError(errors.PROTOCOL, f"Cổng {port} mở nhưng không trả lời đúng giao thức WinRM "
                                         "(dịch vụ WinRM chưa bật, hoặc cổng do dịch vụ khác dùng).") from None
    except (WinRMError, requests.exceptions.RequestException, OSError, ValueError):
        raise ScanError(errors.PROTOCOL, f"Không mở được phiên WinRM ở cổng {port}.") from None
    return WinrmConnection(protocol, shell_id, host, port)


def connect(host: str, credential: Credential, *, ports: Iterable[int] = DEFAULT_PORTS,
            timeout: float = CONNECT_TIMEOUT, tls_ports: Iterable[int] = (HTTPS_PORT,)) -> WinrmConnection:
    """Mở shell WinRM, thử lần lượt các cổng trong `ports` (mặc định 5985 rồi 5986). Cổng nằm trong
    `tls_ports` thì đi qua HTTPS.

    Máy đích đã từ chối thông tin xác thực ở một cổng thì KHÔNG thử cổng còn lại: đó vẫn là cùng một
    tài khoản, thử nữa chỉ tăng số lần sai. Chỉ lỗi kết nối hay giao thức mới chuyển sang cổng sau.
    """
    last: ScanError | None = None
    tls = set(tls_ports)
    for port in ports:
        try:
            return _open(host, port, credential, timeout, port in tls)
        except ScanError as exc:
            if exc.kind in (errors.AUTH, errors.REFUSED):  # máy đích đã trả lời về chính bộ này
                raise
            last = exc
    if last is None:
        raise ScanError(errors.UNREACHABLE, "Không có cổng WinRM nào để thử.")
    raise last
