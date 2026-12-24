"""Quét sâu qua SSH (Linux và macOS).

Lấy cùng nguồn dữ liệu với agent (`agent/itam_agent.py`): DMI, /etc/os-release, /proc, /sys, lệnh
`ip`, trình quản lý gói trên Linux; `system_profiler`, `sysctl`, `sw_vers` trên macOS. Sửa cách
thu thập ở một bên thì sửa bên kia.

Khóa máy chủ: module này không đọc và không ghi `~/.ssh/known_hosts`. Khóa mà máy đích đưa ra
được so với danh sách `known_host_keys` do bên gọi truyền vào TRƯỚC khi gửi mật khẩu hay ký bằng
khóa riêng; khóa đã đổi thì ngắt ngay. Máy chưa có khóa nào được biết thì vẫn kết nối (tin ở lần
đầu) và trả dấu vân tay ở `SshConnection.host_key` để bên gọi lưu lại.
"""
from __future__ import annotations

import io
import json
import logging
import re
import socket
import time
from typing import Any, Iterable

import paramiko

from . import errors
from .credentials import Credential
from .errors import ScanError
from .report import DeepData, as_list, tidy_report, tidy_software, to_int

DEFAULT_PORT = 22
CONNECT_TIMEOUT = 10.0
LINUX_TIMEOUT = 180.0
MACOS_TIMEOUT = 420.0   # system_profiler SPApplicationsDataType có thể chạy vài phút
MAX_OUTPUT = 32 * 1024 * 1024

# paramiko ghi cả traceback vào logger này khi máy đích không nói SSH; không để nó tràn ra stderr
logging.getLogger("paramiko").addHandler(logging.NullHandler())

_MARK = "##ITAM:"
_RC = "##RC:"

# Script chạy bằng `sh` trên máy đích, gửi qua stdin. Mỗi phần mở đầu bằng một dòng ##ITAM:<tên>.
# Lệnh liệt kê phần mềm in thêm ##RC:<mã thoát> để phân biệt "không có phần mềm" với "không thu được".
LINUX_SCRIPT = r"""
export LC_ALL=C PATH="$PATH:/usr/sbin:/sbin:/usr/local/bin"
exec 2>/dev/null
m() { printf '\n##ITAM:%s\n' "$1"; }
t() { if command -v timeout >/dev/null; then timeout 60 "$@"; else "$@"; fi; }
m hostname; hostname || uname -n
m dmi
for f in sys_vendor product_name product_serial product_uuid bios_version bios_date; do
  printf '%s=%s\n' "$f" "$(head -n 1 /sys/class/dmi/id/$f)"
done
m os; cat /etc/os-release
m kernel; uname -r
m cpuinfo; cat /proc/cpuinfo
m nproc; getconf _NPROCESSORS_ONLN || nproc
m meminfo; grep '^MemTotal:' /proc/meminfo
m disks
for d in /sys/block/*; do
  [ -e "$d/size" ] || continue
  printf '%s\t%s\t%s\t%s\t%s\n' "${d##*/}" "$(cat "$d/size")" "$(cat "$d/queue/rotational")" \
    "$(cat "$d/device/model")" "$(cat "$d/device/serial")"
done
m nics
for d in /sys/class/net/*; do
  [ -e "$d/device" ] || continue
  printf '%s\t%s\n' "${d##*/}" "$(cat "$d/address")"
done
m addrs; ip -o -4 addr show
if command -v dpkg-query >/dev/null; then
  m dpkg; t dpkg-query -W -f '${Package}\t${Version}\t${db:Status-Abbrev}\n'; echo "##RC:$?"
fi
if command -v rpm >/dev/null; then
  m rpm; t rpm -qa --qf '%{NAME}\t%{VERSION}-%{RELEASE}\n'; echo "##RC:$?"
fi
if command -v pacman >/dev/null; then
  m pacman; t pacman -Q; echo "##RC:$?"
fi
if command -v snap >/dev/null; then
  m snap; t snap list; echo "##RC:$?"
fi
if command -v flatpak >/dev/null; then
  m flatpak; t flatpak list --app --columns=application,version; echo "##RC:$?"
fi
m end
"""

MACOS_SCRIPT = r"""
export LC_ALL=C PATH="$PATH:/usr/sbin:/sbin"
exec 2>/dev/null
m() { printf '\n##ITAM:%s\n' "$1"; }
m hostname; hostname
m kernel; uname -r
m osver; sw_vers -productVersion
m sysctl; sysctl -n hw.physicalcpu hw.logicalcpu hw.memsize
m hardware; system_profiler -json SPHardwareDataType SPStorageDataType SPNetworkDataType
m apps; system_profiler -json SPApplicationsDataType; echo "##RC:$?"
m end
"""

_SKIP_DISKS = ("loop", "ram", "zram", "dm-", "md", "sr", "fd", "nbd")


# ============================== Đọc đầu ra (hàm thuần) ==============================

def split_sections(output: str) -> dict[str, list[str]]:
    """Tách đầu ra của script thành {tên phần: các dòng}. Phần không có trong đầu ra thì không có khóa."""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in output.splitlines():
        if line.startswith(_MARK):
            current = sections.setdefault(line[len(_MARK):].strip(), [])
        elif current is not None:
            current.append(line)
    return sections


def _first(lines: list[str] | None) -> str | None:
    for line in lines or []:
        if line.strip():
            return line.strip()
    return None


def _command_rows(lines: list[str] | None) -> list[str] | None:
    """Các dòng dữ liệu của một lệnh liệt kê phần mềm, hoặc None khi lệnh không chạy hay lỗi."""
    if lines is None:
        return None
    code = None
    rows = []
    for line in lines:
        if line.startswith(_RC):
            code = line[len(_RC):].strip()
        elif line.strip():
            rows.append(line)
    return rows if code == "0" else None


def parse_linux(output: str) -> DeepData:
    """Đổi đầu ra của LINUX_SCRIPT thành báo cáo, theo đúng cách agent đọc trên Linux."""
    s = split_sections(output)
    notes: list[str] = []
    r: dict[str, Any] = {"platform": "linux", "hostname": _first(s.get("hostname"))}

    dmi = {}
    for line in s.get("dmi") or []:
        key, sep, value = line.partition("=")
        if sep:
            dmi[key.strip()] = value.strip() or None
    r["manufacturer"] = dmi.get("sys_vendor")
    r["model"] = dmi.get("product_name")
    r["serial_number"] = dmi.get("product_serial")   # chỉ root đọc được
    r["bios_uuid"] = dmi.get("product_uuid")         # chỉ root đọc được
    r["bios_version"] = " ".join(filter(None, [dmi.get("bios_version"), dmi.get("bios_date")])) or None
    if dmi.get("sys_vendor") and not dmi.get("product_serial"):
        notes.append("Không đọc được serial và BIOS UUID: tài khoản quét không có quyền root.")

    info = {}
    for line in s.get("os") or []:
        key, sep, value = line.partition("=")
        if sep:
            info[key.strip()] = value.strip().strip('"')
    r["os_name"] = info.get("NAME") or "Linux"
    r["os_version"] = info.get("VERSION") or info.get("VERSION_ID")
    r["kernel"] = _first(s.get("kernel"))

    cores, physical = set(), None
    for line in s.get("cpuinfo") or []:
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key in ("model name", "Model", "Hardware") and not r.get("cpu_model"):
            r["cpu_model"] = value
        elif key == "physical id":
            physical = value
        elif key == "core id":
            cores.add((physical, value))
    threads = to_int(_first(s.get("nproc")))
    r["cpu_threads"] = threads
    r["cpu_cores"] = len(cores) or threads
    for line in s.get("meminfo") or []:
        parts = line.split()
        if line.startswith("MemTotal:") and len(parts) >= 2 and to_int(parts[1]) is not None:
            r["memory_mb"] = to_int(parts[1]) // 1024

    disks = []
    for line in s.get("disks") or []:
        parts = line.split("\t")
        if len(parts) < 5 or parts[0].startswith(_SKIP_DISKS):
            continue
        sectors = to_int(parts[1]) or 0
        if not sectors:  # khe đọc thẻ đang trống
            continue
        disks.append({
            "name": parts[0], "model": parts[3], "serial": parts[4],
            "size_gb": round(sectors * 512 / 1e9, 1),
            "kind": "hdd" if parts[2].strip() == "1" else "ssd" if parts[2].strip() == "0" else None,
        })
    r["disks"] = sorted(disks, key=lambda d: d["name"])

    addresses: dict[str, list[str]] = {}
    for line in s.get("addrs") or []:
        parts = line.split()
        if len(parts) >= 4 and "inet" in parts:
            local = parts[parts.index("inet") + 1].split("/")[0]
            addresses.setdefault(parts[1].split("@")[0], []).append(local)
    nics = []
    for line in s.get("nics") or []:
        name, _, mac = line.partition("\t")
        if name.strip():
            nics.append({"name": name.strip(), "mac": mac.strip(), "ipv4": addresses.get(name.strip(), [])})
    r["nics"] = sorted(nics, key=lambda n: n["name"])

    software = _linux_software(s)
    if software is None:
        notes.append("Không thu được danh sách phần mềm: máy không có dpkg, rpm, pacman, snap hay flatpak, "
                     "hoặc các lệnh này báo lỗi.")
    return DeepData(tidy_report(r), tidy_software(software), "linux", notes)


def _linux_software(s: dict[str, list[str]]) -> list[dict[str, Any]] | None:
    """Như `linux_software` của agent: dpkg, không có thì rpm, không có thì pacman; cộng snap và flatpak."""
    items: list[dict[str, Any]] = []
    answered = False
    rows = _command_rows(s.get("dpkg"))
    if rows is not None:
        answered = True
        for line in rows:
            parts = line.split("\t")
            if len(parts) >= 3 and parts[2].startswith("ii"):  # chỉ gói đang cài đủ
                items.append({"name": parts[0], "version": parts[1]})
    rows = _command_rows(s.get("rpm")) if not items else None
    if rows is not None:
        answered = True
        for line in rows:
            name, _, version = line.partition("\t")
            items.append({"name": name, "version": version})
    rows = _command_rows(s.get("pacman")) if not items else None
    if rows is not None:
        answered = True
        for line in rows:
            name, _, version = line.partition(" ")
            items.append({"name": name, "version": version})
    for source in ("snap", "flatpak"):
        rows = _command_rows(s.get(source))
        if rows is None:
            continue
        answered = True
        for line in rows[1 if source == "snap" else 0:]:  # snap in một dòng tiêu đề
            parts = line.split()
            if parts:
                items.append({"name": "%s (%s)" % (parts[0], source), "version": parts[1] if len(parts) > 1 else None})
    return items if answered else None


def _json_section(lines: list[str] | None) -> Any:
    text = "\n".join(line for line in lines or [] if not line.startswith(_RC)).strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def parse_macos(output: str) -> DeepData:
    """Đổi đầu ra của MACOS_SCRIPT thành báo cáo, theo đúng cách agent đọc trên macOS."""
    s = split_sections(output)
    notes: list[str] = []
    r: dict[str, Any] = {"platform": "macos", "hostname": _first(s.get("hostname")), "manufacturer": "Apple",
                         "os_name": "macOS", "os_version": _first(s.get("osver")), "kernel": _first(s.get("kernel"))}
    numbers = [to_int(line.strip()) for line in s.get("sysctl") or [] if line.strip()]
    numbers += [None] * (3 - len(numbers))
    physical, logical, memsize = numbers[:3]

    data = _json_section(s.get("hardware"))
    if not isinstance(data, dict):
        data = {}
        notes.append("Không đọc được system_profiler: thiếu thông tin phần cứng, ổ đĩa và card mạng.")
    hw = (as_list(data.get("SPHardwareDataType")) or [{}])[0] or {}
    r["model"] = hw.get("machine_model") or hw.get("machine_name")
    r["serial_number"] = hw.get("serial_number")
    r["bios_uuid"] = hw.get("platform_UUID")
    r["bios_version"] = hw.get("boot_rom_version")
    r["cpu_model"] = hw.get("chip_type") or hw.get("cpu_type")
    r["cpu_cores"] = to_int(str(hw.get("number_processors") or "").replace("proc", "").split(":")[0].strip()) or physical
    r["cpu_threads"] = logical
    r["memory_mb"] = (memsize or 0) // (1024 * 1024) or None

    seen, disks = set(), []
    for volume in as_list(data.get("SPStorageDataType")):
        drive = (volume or {}).get("physical_drive") or {}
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
    for nic in as_list(data.get("SPNetworkDataType")):
        mac = ((nic or {}).get("Ethernet") or {}).get("MAC Address")
        if mac:
            nics.append({"name": nic.get("_name"), "mac": mac,
                         "ipv4": as_list((nic.get("IPv4") or {}).get("Addresses"))})
    r["nics"] = nics

    software = None
    if _command_rows(s.get("apps")) is not None:
        apps = _json_section(s.get("apps"))
        if isinstance(apps, dict):
            software = [{"name": app.get("_name"), "version": app.get("version")}
                        for app in as_list(apps.get("SPApplicationsDataType")) if isinstance(app, dict) and app.get("_name")]
    if software is None:
        notes.append("Không thu được danh sách ứng dụng (system_profiler SPApplicationsDataType lỗi).")
    return DeepData(tidy_report(r), tidy_software(software), "macos", notes)


# ============================== Kết nối ==============================

def host_key_text(key: paramiko.PKey) -> str:
    """Dấu vân tay của khóa máy chủ, dạng `ssh-ed25519 SHA256:…` (giống `ssh-keygen -l`)."""
    return "%s %s" % (key.get_name(), key.fingerprint)


def load_private_key(text: str, passphrase: str | None) -> paramiko.PKey:
    """Đọc khóa riêng từ chuỗi (định dạng OpenSSH hoặc PEM). Không đụng tới mạng.

    Lỗi ở đây là lỗi của chính bộ thông tin xác thực (`kind="credential"`), không phải máy đích từ
    chối, nên không tính vào quy tắc chống khóa tài khoản.
    """
    needs_passphrase = False
    for loader in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return loader.from_private_key(io.StringIO(text.strip() + "\n"), password=passphrase or None)
        except paramiko.PasswordRequiredException:
            needs_passphrase = True
        except Exception:  # noqa: BLE001 - paramiko ném nhiều kiểu khác nhau khi sai định dạng
            continue
    if needs_passphrase and not passphrase:
        raise ScanError(errors.CREDENTIAL, "Khóa riêng SSH có đặt passphrase nhưng bộ thông tin xác thực "
                                           "không có passphrase.")
    raise ScanError(errors.CREDENTIAL, "Không đọc được khóa riêng SSH: sai passphrase, hoặc khóa không phải "
                                       "định dạng OpenSSH / PEM loại Ed25519, ECDSA hay RSA.")


def _key_type_of(algorithm: str) -> str:
    """Loại khóa ứng với một thuật toán ký khóa máy chủ (rsa-sha2-512 vẫn là khóa ssh-rsa)."""
    algorithm = algorithm.replace("-cert-v01@openssh.com", "")
    return "ssh-rsa" if algorithm.startswith("rsa-sha2-") else algorithm


def _prefer_known_key_types(transport: paramiko.Transport, known: list[str]) -> None:
    """Máy đích có nhiều khóa (RSA, ECDSA, Ed25519) và chỉ đưa ra một khóa theo thứ tự ưu tiên của
    bên kết nối. Ưu tiên loại khóa đã biết, để lần sau vẫn nhận lại đúng khóa đã lưu."""
    types = {entry.split()[0] for entry in known if entry.split()}
    options = transport.get_security_options()
    current = list(options.key_types)
    first = [a for a in current if _key_type_of(a) in types]
    if first:
        options.key_types = tuple(first + [a for a in current if a not in first])


class SshConnection:
    """Một phiên SSH đã đăng nhập. Không giữ bí mật nào sau khi đăng nhập xong."""

    protocol = "ssh"

    def __init__(self, transport: paramiko.Transport, host: str, host_key: str):
        self._transport = transport
        self.host = host
        self.host_key = host_key
        self._system: str | None = None
        self._name: str | None = None

    def __repr__(self) -> str:
        return f"SshConnection(host={self.host!r})"

    def close(self) -> None:
        try:
            self._transport.close()
        except Exception:  # noqa: BLE001
            pass

    def run(self, command: str, stdin: str | None = None, timeout: float = 60.0) -> tuple[int, str]:
        """Chạy một lệnh, trả (mã thoát, stdout). stderr của lệnh bị bỏ."""
        deadline = time.monotonic() + timeout
        try:
            channel = self._transport.open_session(timeout=min(timeout, 30.0))
        except (paramiko.SSHException, OSError, EOFError):
            raise ScanError(errors.PROTOCOL, "Máy đích không cho mở kênh chạy lệnh qua SSH.") from None
        try:
            channel.settimeout(5.0)
            channel.exec_command(command)
            if stdin is not None:
                channel.sendall(stdin.encode("utf-8"))
                channel.shutdown_write()
            chunks: list[bytes] = []
            size = 0
            while True:
                if time.monotonic() > deadline:
                    raise ScanError(errors.TIMEOUT, "Hết thời gian chờ khi chạy lệnh thu thập qua SSH.")
                while channel.recv_stderr_ready():
                    channel.recv_stderr(65536)
                try:
                    data = channel.recv(65536)
                except socket.timeout:
                    continue
                if not data:
                    break
                size += len(data)
                if size > MAX_OUTPUT:
                    raise ScanError(errors.COLLECT, "Máy đích trả về quá nhiều dữ liệu, đã ngừng đọc.")
                chunks.append(data)
            while not channel.exit_status_ready():
                if time.monotonic() > deadline:
                    return -1, b"".join(chunks).decode("utf-8", errors="replace")
                time.sleep(0.05)
            return channel.recv_exit_status(), b"".join(chunks).decode("utf-8", errors="replace")
        except (paramiko.SSHException, OSError, EOFError):
            raise ScanError(errors.PROTOCOL, "Kết nối SSH bị ngắt khi đang chạy lệnh thu thập.") from None
        finally:
            channel.close()

    def _detect(self) -> None:
        if self._system is not None:
            return
        try:
            _, out = self.run("uname -s; uname -n", timeout=30.0)
        except ScanError as exc:
            if exc.kind == errors.TIMEOUT:
                raise
            out = ""
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        self._system = lines[0][:40] if lines else ""
        self._name = lines[1][:255] if len(lines) > 1 else None

    def describe(self) -> str:
        """Một câu ngắn về máy vừa đăng nhập, dùng cho "Thử kết nối"."""
        self._detect()
        system = {"Linux": "Linux", "Darwin": "macOS"}.get(self._system or "")
        if not system:
            return "máy không phải Linux hay macOS nên sẽ không quét sâu được qua SSH"
        return f"{system}, tên máy «{self._name}»" if self._name else system

    def collect(self) -> DeepData:
        """Thu thập cấu hình. Ném `ScanError(kind="unsupported")` nếu máy không phải Linux hay macOS."""
        self._detect()
        if self._system == "Linux":
            script, parse, timeout = LINUX_SCRIPT, parse_linux, LINUX_TIMEOUT
        elif self._system == "Darwin":
            script, parse, timeout = MACOS_SCRIPT, parse_macos, MACOS_TIMEOUT
        else:
            raise ScanError(errors.UNSUPPORTED, "Đăng nhập SSH được nhưng máy không phải Linux hay macOS "
                                                "(thường là thiết bị mạng), nên không thu thập được qua SSH.")
        _, out = self.run("sh", stdin=script, timeout=timeout)
        if _MARK + "end" not in out:
            raise ScanError(errors.COLLECT, "Script thu thập qua SSH không chạy hết trên máy đích.")
        return parse(out)


def connect(host: str, credential: Credential, *, port: int = DEFAULT_PORT, timeout: float = CONNECT_TIMEOUT,
            known_host_keys: Iterable[str] = (), require_known_host_key: bool = False) -> SshConnection:
    """Kết nối và đăng nhập SSH. Mọi lỗi được đổi thành `ScanError`.

    `known_host_keys` là các dấu vân tay đã biết của CHÍNH máy này (dạng `ssh-ed25519 SHA256:…`).
    Có danh sách mà khóa máy đưa ra không nằm trong đó thì ngắt trước khi gửi bí mật
    (`kind="host_key"`). Danh sách trống thì vẫn kết nối, trừ khi `require_known_host_key=True`.
    """
    pkey = None
    if credential.secret("private_key"):
        pkey = load_private_key(credential.secret("private_key") or "", credential.secret("passphrase"))
    known = [" ".join(entry.split()) for entry in known_host_keys or () if entry and entry.strip()]

    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except socket.timeout:
        raise ScanError(errors.TIMEOUT, f"Hết thời gian chờ khi kết nối SSH (cổng {port}).") from None
    except OSError:
        raise ScanError(errors.UNREACHABLE, f"Không kết nối được tới cổng SSH ({port}).") from None

    transport = None
    try:
        transport = paramiko.Transport(sock)
        transport.banner_timeout = timeout
        transport.auth_timeout = timeout
        if known:
            _prefer_known_key_types(transport, known)
        try:
            transport.start_client(timeout=timeout)
        except (paramiko.SSHException, OSError, EOFError):
            raise ScanError(errors.PROTOCOL, f"Cổng {port} mở nhưng máy đích không bắt tay SSH được "
                                             "(không phải dịch vụ SSH, hoặc thuật toán quá cũ).") from None
        try:
            # start_client hết thời gian chờ thì chỉ trả về chứ không ném lỗi; khi đó chưa có khóa máy chủ
            host_key = host_key_text(transport.get_remote_server_key())
        except paramiko.SSHException:
            raise ScanError(errors.TIMEOUT, f"Hết thời gian chờ khi bắt tay SSH ở cổng {port} "
                                            "(cổng mở nhưng máy đích không trả lời).") from None
        if known and host_key not in known:
            raise ScanError(errors.HOST_KEY, "Khóa máy chủ SSH của máy này đã đổi so với lần trước "
                                             f"(lần này là {host_key}). Chưa gửi thông tin xác thực. Nếu máy vừa "
                                             "được cài lại thì xác nhận khóa mới; nếu không, có thể có máy khác đang giả mạo.",
                            host_key=host_key)
        if not known and require_known_host_key:
            raise ScanError(errors.HOST_KEY, f"Chưa biết khóa máy chủ SSH của máy này ({host_key}). "
                                             "Chưa gửi thông tin xác thực.", host_key=host_key)
        try:
            if pkey is not None:
                transport.auth_publickey(credential.username, pkey)
            else:
                transport.auth_password(credential.username, credential.secret("password"))
        except paramiko.BadAuthenticationType:
            how = "khóa riêng" if pkey is not None else "mật khẩu"
            raise ScanError(errors.REFUSED, f"Máy đích không nhận đăng nhập SSH bằng {how}; "
                                            "thông tin xác thực chưa được kiểm tra.", host_key=host_key) from None
        except paramiko.AuthenticationException:
            raise ScanError(errors.AUTH, "Sai thông tin xác thực SSH.", host_key=host_key) from None
        except (paramiko.SSHException, OSError, EOFError):
            raise ScanError(errors.PROTOCOL, "Kết nối SSH bị ngắt khi đang đăng nhập.", host_key=host_key) from None
        if not transport.is_authenticated():
            raise ScanError(errors.REFUSED, "Máy đích đòi thêm một bước xác thực nữa (xác thực nhiều lớp) "
                                            "mà lõi quét không làm được.", host_key=host_key)
        return SshConnection(transport, host, host_key)
    except BaseException:
        if transport is not None:
            transport.close()
        else:
            sock.close()
        raise
