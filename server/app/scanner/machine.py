"""Quét một máy và thử một bộ thông tin xác thực.

`scan_host` dò máy rồi thử lần lượt các giao thức có cổng mở và có bộ thông tin xác thực tương ứng,
theo thứ tự WinRM, SSH, SNMP; trong mỗi giao thức thì theo thứ tự các bộ được truyền vào. Hàm không
ném lỗi vì máy đích: mọi tình huống đều thành một `HostResult`.
"""
from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Mapping

from . import errors
from .addresses import HOSTNAME, IP, check_address
from .credentials import ACCOUNT_KINDS, SNMP_V2C, SNMP_V3, SSH, WINRM, Credential, check_credentials
from .discovery import DEFAULT_PORTS, DEFAULT_TIMEOUT, ProbeResult, probe_host
from .errors import MAX_MESSAGE, ScanError
from .lockout import DISABLED, GRANTED, CredentialGuard
from .report import DeepData, clean_mac, pick_primary_nic

DEEP = "deep"
SHALLOW = "shallow"
ERROR = "error"

# Giá trị của HostResult.reason ngoài các ScanError.kind
NOT_ALIVE = "not_alive"
NO_CREDENTIALS = "no_credentials"
NO_MATCHING_PORT = "no_matching_port"
STOPPED = "stopped"
LOCKED_OUT = "locked_out"   # không thử được vì quy tắc chống khóa tài khoản đã chặn

PROTOCOL_LABELS = {"winrm": "WinRM", "ssh": "SSH", "snmp": "SNMP"}

# Khi một máy có nhiều lý do, lý do đứng trước trong danh sách này được chọn làm HostResult.reason
_REASON_ORDER = (errors.AUTH, errors.HOST_KEY, errors.COLLECT, errors.INTERNAL, errors.REFUSED, errors.CREDENTIAL,
                 errors.UNSUPPORTED, errors.TIMEOUT, errors.UNREACHABLE, errors.PROTOCOL, errors.NO_RESPONSE,
                 LOCKED_OUT, STOPPED)


@dataclass
class ScanOptions:
    """Các thông số của một lần quét; giá trị mặc định là giá trị dùng thật."""

    ports: tuple[int, ...] = DEFAULT_PORTS     # cổng TCP thử khi dò
    probe_timeout: float = DEFAULT_TIMEOUT
    use_ping: bool = True
    resolve_names: bool = True                 # tra tên máy qua DNS ngược
    ssh_port: int = 22
    winrm_ports: tuple[int, ...] = (5985, 5986)
    winrm_tls_ports: tuple[int, ...] = (5986,)
    snmp_port: int = 161
    connect_timeout: float = 10.0              # SSH, WinRM
    snmp_timeout: float = 2.0                  # cho một gói SNMP
    snmp_retries: int = 1
    require_known_host_key: bool = False       # True: không gửi bí mật cho máy SSH chưa có khóa đã biết
    max_auth_failures_per_host: int = 3        # quy tắc 1
    max_failed_hosts_per_credential: int = 5   # quy tắc 2

    def probe_ports(self) -> tuple[int, ...]:
        return tuple(dict.fromkeys(tuple(self.ports) + (self.ssh_port,) + tuple(self.winrm_ports)))


@dataclass
class Attempt:
    """Một lần thử một bộ thông tin xác thực với máy. `kind=None` là đăng nhập được."""

    credential: str
    protocol: str
    kind: str | None = None
    message: str | None = None


@dataclass
class HostResult:
    """Kết quả quét một máy.

    - `outcome`: `deep` (đã quét sâu), `shallow` (thấy máy nhưng chưa quét sâu được), `error` (đăng
      nhập được nhưng thu thập lỗi, hoặc lỗi không mong đợi); `None` khi máy không trả lời (`alive=False`).
    - `reason`: mã lý do khi chưa quét sâu được: `auth` (sai thông tin xác thực), `unreachable` /
      `timeout` (không kết nối được), `no_credentials`, `no_matching_port`, `host_key`, `stopped`...
      `message` là câu tiếng Việt tương ứng để hiện cho người xem.
    - `protocol`, `credential`: giao thức và TÊN bộ đã đăng nhập được (chỉ khi `deep` hoặc `error` sau đăng nhập).
    - `report`: dict cùng tên trường và giới hạn với `AgentReportIn`, trừ `software`; chỉ có khi `deep`.
    - `software`: `[{"name", "version"}]`; `None` nghĩa là KHÔNG THU ĐƯỢC (đừng xóa dữ liệu đã lưu),
      danh sách rỗng nghĩa là máy không có phần mềm nào.
    - `ssh_host_key`: dấu vân tay khóa máy chủ SSH đã thấy ở lần này (kể cả khi đăng nhập không thành).
    """

    ip: str
    source: str | None = None
    alive: bool = False
    outcome: str | None = None
    reason: str | None = None
    message: str | None = None
    protocol: str | None = None
    credential: str | None = None
    mac_address: str | None = None
    hostname: str | None = None
    open_ports: list[int] = field(default_factory=list)
    seen_by: list[str] = field(default_factory=list)
    device_type: str = "unknown"
    report: dict[str, Any] | None = None
    software: list[dict[str, Any]] | None = None
    ssh_host_key: str | None = None
    notes: list[str] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CredentialTest:
    """Kết quả "Thử kết nối" một bộ với một máy. `kind` là `ScanError.kind` khi không thành."""

    ok: bool
    message: str
    seconds: float
    protocol: str
    kind: str | None = None
    ssh_host_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


Connector = Callable[[str, str, Credential, ProbeResult, ScanOptions, list], Any]


def default_connect(protocol: str, ip: str, credential: Credential, probe: ProbeResult, options: ScanOptions,
                    known_keys: list) -> Any:
    """Mở kết nối thật. Thư viện của từng giao thức chỉ được nạp khi cần tới."""
    try:
        if protocol == "ssh":
            from . import via_ssh
            return via_ssh.connect(ip, credential, port=options.ssh_port, timeout=options.connect_timeout,
                                   known_host_keys=known_keys,
                                   require_known_host_key=options.require_known_host_key)
        if protocol == "winrm":
            from . import via_winrm
            ports = [p for p in options.winrm_ports if p in probe.open_ports] or list(options.winrm_ports)
            return via_winrm.connect(ip, credential, ports=ports, timeout=options.connect_timeout,
                                     tls_ports=options.winrm_tls_ports)
        from . import via_snmp
        return via_snmp.connect(ip, credential, port=options.snmp_port, timeout=options.snmp_timeout,
                                retries=options.snmp_retries)
    except ImportError:
        raise ScanError(errors.INTERNAL, f"Máy chủ ITAM chưa cài thư viện để quét qua {PROTOCOL_LABELS[protocol]} "
                                         "(xem server/requirements.txt).") from None


def _snmp_closed(ip: str, options: ScanOptions) -> bool:
    from .via_snmp import udp_port_closed
    return udp_port_closed(ip, options.snmp_port)


def _plan(probe: ProbeResult, credentials: list[Credential], options: ScanOptions) -> list[tuple[str, Credential]]:
    """Các lần thử theo thứ tự: chỉ giao thức có cổng mở và có bộ tương ứng. SNMP đi qua UDP nên
    không biết trước cổng có mở không; mọi máy sống đều được thử nếu có bộ SNMP."""
    plan: list[tuple[str, Credential]] = []
    if any(port in probe.open_ports for port in options.winrm_ports):
        plan += [("winrm", c) for c in credentials if c.kind == WINRM]
    if options.ssh_port in probe.open_ports:
        plan += [("ssh", c) for c in credentials if c.kind == SSH]
    plan += [("snmp", c) for c in credentials if c.kind in (SNMP_V2C, SNMP_V3)]
    return plan


def _summarize(attempts: list[Attempt], extra: list[str]) -> str:
    """Gộp các lần thử thành một câu lý do: cùng một thông báo thì chỉ nêu một lần kèm tên các bộ."""
    groups: dict[str, list[str]] = {}
    for attempt in attempts:
        if attempt.kind is not None and attempt.message:
            groups.setdefault(attempt.message, []).append(attempt.credential)
    parts = ["%s (bộ %s)" % (message, ", ".join("«%s»" % n for n in names)) for message, names in groups.items()]
    return " ".join(extra + parts)[:MAX_MESSAGE]


def scan_host(ip: str, credentials: Iterable[Credential | Mapping[str, Any]] = (), *,
              options: ScanOptions | None = None,
              known_host_keys: Mapping[str, Iterable[str]] | None = None,
              probe: ProbeResult | None = None, source: str | None = None,
              guard: CredentialGuard | None = None, stop_event: threading.Event | None = None,
              connect: Connector | None = None) -> HostResult:
    """Dò và quét sâu một máy.

    - `credentials`: các bộ theo thứ tự ưu tiên (`Credential` hoặc dict cùng các khóa).
    - `known_host_keys`: {IP: các dấu vân tay khóa máy chủ SSH đã biết}; xem `via_ssh.connect`.
    - `probe`: kết quả dò có sẵn (phiên quét truyền vào); bỏ trống thì hàm tự dò.
    - `guard`: bộ chặn dùng chung của phiên (quy tắc 2); bỏ trống thì chỉ áp quy tắc 1.
    - `connect`: hàm mở kết nối, chỉ thay khi viết test.

    Ném `ValueError` chỉ khi đầu vào sai (bộ thông tin xác thực không hợp lệ).
    """
    started = time.monotonic()
    options = options or ScanOptions()
    creds = check_credentials(credentials)
    connect = connect or default_connect
    if probe is None:
        probe = probe_host(ip, ports=options.probe_ports(), timeout=options.probe_timeout,
                           use_ping=options.use_ping, resolve_names=options.resolve_names)
    result = HostResult(ip=ip, source=source, alive=probe.alive, mac_address=probe.mac_address,
                        hostname=probe.hostname, open_ports=list(probe.open_ports), seen_by=list(probe.seen_by),
                        device_type=probe.device_type)
    try:
        _scan(result, probe, creds, options, known_host_keys or {}, guard, stop_event, connect)
    except Exception as exc:  # noqa: BLE001 - một máy lỗi không được làm hỏng cả phiên
        result.outcome, result.reason = ERROR, errors.INTERNAL
        result.message = f"Lỗi không mong đợi khi quét máy này ({type(exc).__name__})."
    result.seconds = round(time.monotonic() - started, 2)
    return result


def _scan(result: HostResult, probe: ProbeResult, creds: list[Credential], options: ScanOptions,
          known_host_keys: Mapping[str, Iterable[str]], guard: CredentialGuard | None,
          stop_event: threading.Event | None, connect: Connector) -> None:
    ip = result.ip
    if not probe.alive:
        result.reason = NOT_ALIVE
        result.message = "Máy không trả lời: không mở cổng nào trong danh sách dò và không trả lời ping."
        return
    result.outcome = SHALLOW
    if not creds:
        result.reason = NO_CREDENTIALS
        result.message = "Không có bộ thông tin xác thực nào được gắn, nên chỉ dò."
        return
    plan = _plan(probe, creds, options)
    if not plan:
        result.reason = NO_MATCHING_PORT
        result.message = ("Máy không mở cổng quản trị nào khớp với các bộ thông tin xác thực đã gắn "
                          "(SSH cần cổng %d, WinRM cần cổng %s)."
                          % (options.ssh_port, " hoặc ".join(str(p) for p in options.winrm_ports)))
        return

    known_keys = [k for k in (known_host_keys.get(ip) or ())]
    failures = 0                       # số lần sai thông tin xác thực liên tiếp trên máy này (quy tắc 1)
    locked = False
    skip_protocols: set[str] = set()   # giao thức đã rõ là không dùng được với máy này
    extra: list[str] = []              # các câu lý do không gắn với một bộ cụ thể
    extra_kinds: set[str] = set()      # mã lý do của các câu đó
    snmp_checked = False
    after_login: Attempt | None = None  # đăng nhập được nhưng không thu thập được

    for protocol, cred in plan:
        if protocol in skip_protocols:
            continue
        if stop_event is not None and stop_event.is_set():
            extra.append("Phiên quét dừng trước khi thử hết các bộ thông tin xác thực với máy này.")
            extra_kinds.add(STOPPED)
            break
        if failures >= options.max_auth_failures_per_host and cred.kind in ACCOUNT_KINDS:
            if not locked:
                locked = True
                extra.append("Đã ngừng thử các bộ có tài khoản với máy này sau %d lần sai thông tin xác thực "
                             "liên tiếp, để tránh khóa tài khoản." % options.max_auth_failures_per_host)
            continue
        if protocol == "snmp" and not snmp_checked:
            snmp_checked = True
            # Chỉ hỏi cổng UDP khi kết nối thật; với hàm kết nối giả của test thì không gửi gói nào
            if connect is default_connect and _snmp_closed(ip, options):
                skip_protocols.add("snmp")
                extra.append("Cổng SNMP (%d/UDP) đóng." % options.snmp_port)
                extra_kinds.add(errors.UNREACHABLE)
                continue
        if guard is not None:
            status = guard.acquire(cred)
            if status != GRANTED:
                text = guard.reason(cred.name) if status == DISABLED else \
                    "Phiên quét dừng trước khi thử hết các bộ thông tin xác thực với máy này."
                if text and text not in extra:
                    extra.append(text)
                extra_kinds.add(LOCKED_OUT if status == DISABLED else STOPPED)
                continue

        kind: str | None = errors.INTERNAL
        connection = None
        try:
            try:
                connection = connect(protocol, ip, cred, probe, options, known_keys)
                kind = None
            except ScanError as exc:
                kind = exc.kind
                result.attempts.append(Attempt(cred.name, protocol, exc.kind, exc.message))
                if exc.host_key:
                    result.ssh_host_key = exc.host_key
            except Exception as exc:  # noqa: BLE001 - lỗi của thư viện chưa được đổi thành ScanError
                result.attempts.append(Attempt(cred.name, protocol, errors.INTERNAL,
                                               "Lỗi không mong đợi khi kết nối qua %s (%s)."
                                               % (PROTOCOL_LABELS[protocol], type(exc).__name__)))
        finally:
            if guard is not None:
                guard.release(cred, kind)  # luôn trả chỗ, kể cả khi lỗi không mong đợi

        if kind is not None:
            if kind == errors.AUTH:
                failures += 1
            elif kind in (errors.UNREACHABLE, errors.TIMEOUT, errors.PROTOCOL, errors.HOST_KEY) and protocol != "snmp":
                skip_protocols.add(protocol)  # lỗi của cả cổng: bộ nào cũng sẽ gặp lại
            continue

        # Đăng nhập được
        failures = 0
        attempt = Attempt(cred.name, protocol)
        result.attempts.append(attempt)
        try:
            if getattr(connection, "host_key", None):
                result.ssh_host_key = connection.host_key
            data: DeepData = connection.collect()
        except ScanError as exc:
            attempt.kind, attempt.message = exc.kind, exc.message
            after_login = after_login or attempt
            skip_protocols.add(protocol)  # đã vào được máy: bộ khác cùng giao thức cũng không thu thêm được gì
            continue
        except Exception as exc:  # noqa: BLE001
            attempt.kind = errors.INTERNAL
            attempt.message = "Lỗi không mong đợi khi thu thập qua %s (%s)." % (PROTOCOL_LABELS[protocol], type(exc).__name__)
            after_login = after_login or attempt
            skip_protocols.add(protocol)
            continue
        finally:
            try:
                connection.close()
            except Exception:  # noqa: BLE001
                pass

        pick_primary_nic(data.report, ip, probe.mac_address)
        result.outcome, result.reason, result.message = DEEP, None, None
        result.protocol, result.credential = protocol, cred.name
        result.report, result.software = data.report, data.software
        result.notes = list(data.notes)
        result.device_type = data.device_type or result.device_type
        result.hostname = data.report.get("hostname") or result.hostname
        result.mac_address = clean_mac(data.report.get("mac_address")) or result.mac_address
        return

    failed = [a for a in result.attempts if a.kind is not None]
    kinds = {a.kind for a in failed} | extra_kinds
    result.reason = next((k for k in _REASON_ORDER if k in kinds), None)
    result.message = _summarize(failed, extra) or "Chưa quét sâu được máy này."
    if after_login is not None and after_login.kind != errors.UNSUPPORTED:
        # Vào được máy mà không lấy được dữ liệu là lỗi cần người xem, khác với "chưa đăng nhập được"
        result.outcome = ERROR
        result.protocol, result.credential = after_login.protocol, after_login.credential
    elif errors.INTERNAL in kinds:
        result.outcome = ERROR


def test_credential(host: str, credential: Credential | Mapping[str, Any], *,
                    options: ScanOptions | None = None, known_host_keys: Iterable[str] = (),
                    connect: Connector | None = None) -> CredentialTest:
    """Thử một bộ thông tin xác thực với một máy (IP hoặc tên máy): đăng nhập rồi ngắt, không thu thập.

    Trả `CredentialTest(ok, message, seconds, ...)`. Ném `ValueError` khi `host` hay bộ không hợp lệ.
    Mỗi lần gọi là đúng một lần đăng nhập với máy đích (WinRM bị từ chối ở cổng 5985 thì không thử 5986).
    """
    options = options or ScanOptions()
    cred = credential if isinstance(credential, Credential) else Credential.from_dict(credential)
    address = check_address(host)
    if address.kind not in (IP, HOSTNAME):
        raise ValueError("Thử kết nối cần một địa chỉ IP hoặc một tên máy, không nhận dải địa chỉ.")
    protocol = cred.protocol
    label = cred.label
    started = time.monotonic()
    # Không dò trước: coi mọi cổng WinRM là mở để connect tự thử lần lượt
    probe = ProbeResult(ip=address.text, alive=True, open_ports=list(options.winrm_ports) + [options.ssh_port])
    connection = None
    host_key = None
    try:
        if protocol == "snmp" and connect is None and _snmp_closed(address.text, options):
            raise ScanError(errors.UNREACHABLE, "Cổng SNMP (%d/UDP) của máy đích đóng." % options.snmp_port)
        connection = (connect or default_connect)(protocol, address.text, cred, probe, options, list(known_host_keys or ()))
        host_key = getattr(connection, "host_key", None)
        try:
            described = connection.describe()
        except Exception:  # noqa: BLE001 - đăng nhập đã thành; mô tả chỉ là phần thêm
            described = None
        message = f"Đăng nhập được qua {label}" + (f": {described}." if described else ".")
        return CredentialTest(True, message[:MAX_MESSAGE], round(time.monotonic() - started, 2), protocol,
                              ssh_host_key=host_key)
    except ScanError as exc:
        return CredentialTest(False, exc.message, round(time.monotonic() - started, 2), protocol, exc.kind,
                              ssh_host_key=exc.host_key)
    except Exception as exc:  # noqa: BLE001
        return CredentialTest(False, f"Lỗi không mong đợi khi thử kết nối qua {label} ({type(exc).__name__}).",
                              round(time.monotonic() - started, 2), protocol, errors.INTERNAL)
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:  # noqa: BLE001
                pass
