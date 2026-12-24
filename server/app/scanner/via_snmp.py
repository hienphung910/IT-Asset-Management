"""Quét sâu qua SNMP v2c và v3 (thiết bị mạng, máy in, UPS).

Chỉ đọc (GET / GETBULK), không bao giờ ghi. Không thu phần mềm. Mọi OID viết dạng số và tắt tra
MIB, vì pysnmp chỉ kèm các MIB nền (không có IF-MIB, ENTITY-MIB, Printer-MIB).

Sai chuỗi community của v2c không phân biệt được với "thiết bị không bật SNMP": cả hai đều im lặng
(`kind="no_response"`). SNMP v3 thì thiết bị trả Report khi sai người dùng hay sai mật khẩu, nên
báo được `kind="auth"`.

pysnmp 7 chỉ có API asyncio. Mỗi lần hỏi chạy trong một `asyncio.run` riêng trên luồng worker, với
một `SnmpEngine` tạo và đóng ngay trong đó.
"""
from __future__ import annotations

import asyncio
import socket
import threading
from typing import Any

from pysnmp.hlapi.v3arch.asyncio import (
    USM_AUTH_HMAC96_MD5, USM_AUTH_HMAC96_SHA, USM_AUTH_HMAC192_SHA256, USM_PRIV_CBC56_DES, USM_PRIV_CFB128_AES,
    CommunityData, ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, UsmUserData,
    bulk_walk_cmd, get_cmd,
)
from pysnmp.proto import errind

from . import errors
from .credentials import SNMP_V2C, Credential
from .discovery import LINUX, MACOS, NETWORK, PRINTER, UNKNOWN, UPS, WINDOWS
from .errors import ScanError
from .report import DeepData, tidy_report

DEFAULT_PORT = 161
DEFAULT_TIMEOUT = 2.0   # cho một gói; ngắn vì phần lớn máy trong dải không bật SNMP
DEFAULT_RETRIES = 1
COLLECT_TIMEOUT = 60.0  # tổng thời gian cho cả lần thu thập
MAX_ROWS = 512          # số dòng tối đa đọc từ một cột của bảng (switch xếp chồng có hàng nghìn cổng)

# ---- OID (đối chiếu RFC) ----
SYS_DESCR = "1.3.6.1.2.1.1.1.0"       # SNMPv2-MIB (RFC 3418)
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_SERVICES = "1.3.6.1.2.1.1.7.0"
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"      # IF-MIB (RFC 2863) ifTable
IF_TYPE = "1.3.6.1.2.1.2.2.1.3"
IF_PHYS_ADDRESS = "1.3.6.1.2.1.2.2.1.6"
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"    # IF-MIB ifXTable
IP_AD_ENT_IF_INDEX = "1.3.6.1.2.1.4.20.1.2"  # IP-MIB (RFC 4293) ipAddrTable, chỉ số là địa chỉ IPv4
HR_MEMORY_SIZE = "1.3.6.1.2.1.25.2.2.0"      # HOST-RESOURCES-MIB (RFC 2790), đơn vị KB
HR_DEVICE_TYPE = "1.3.6.1.2.1.25.3.2.1.2"
HR_DEVICE_DESCR = "1.3.6.1.2.1.25.3.2.1.3"
HR_DEVICE_PRINTER = "1.3.6.1.2.1.25.3.1.5"
ENT_PHYSICAL = "1.3.6.1.2.1.47.1.1.1.1"      # ENTITY-MIB (RFC 6933) entPhysicalTable
ENT_CLASS, ENT_FIRMWARE, ENT_SOFTWARE, ENT_SERIAL, ENT_MFG, ENT_MODEL = 5, 9, 10, 11, 12, 13
ENT_CLASS_CHASSIS, ENT_CLASS_STACK = 3, 11
PRT_GENERAL_SERIAL = "1.3.6.1.2.1.43.5.1.1.17"  # Printer-MIB (RFC 3805) prtGeneralSerialNumber
UPS_IDENT_MANUFACTURER = "1.3.6.1.2.1.33.1.1.1.0"  # UPS-MIB (RFC 1628)
UPS_IDENT_MODEL = "1.3.6.1.2.1.33.1.1.2.0"
UPS_IDENT_SOFTWARE = "1.3.6.1.2.1.33.1.1.3.0"
APC_UPS_MODEL = "1.3.6.1.4.1.318.1.1.1.1.1.1.0"    # PowerNet-MIB upsBasicIdentModel
APC_UPS_SERIAL = "1.3.6.1.4.1.318.1.1.1.1.2.3.0"   # PowerNet-MIB upsAdvIdentSerialNumber

IF_TYPE_LOOPBACK = 24

# Mã doanh nghiệp (IANA) trong sysObjectID 1.3.6.1.4.1.<mã>...
ENTERPRISES = {
    9: "Cisco", 11: "HP", 43: "3Com", 171: "D-Link", 236: "Samsung", 253: "Xerox", 297: "Fuji Xerox",
    318: "APC", 367: "Ricoh", 476: "Vertiv", 534: "Eaton", 641: "Lexmark", 674: "Dell", 890: "Zyxel",
    1248: "Epson", 1347: "Kyocera", 1602: "Canon", 1916: "Extreme Networks", 1991: "Brocade",
    2011: "Huawei", 2435: "Brother", 2636: "Juniper", 3808: "CyberPower", 4526: "Netgear",
    6486: "Alcatel-Lucent", 11863: "TP-Link", 12356: "Fortinet", 14988: "MikroTik", 18334: "Konica Minolta",
    25506: "H3C", 30065: "Arista", 41112: "Ubiquiti", 47196: "HPE Aruba",
}
NETWORK_ENTERPRISES = {9, 43, 171, 890, 1916, 1991, 2011, 2636, 4526, 6486, 11863, 12356, 14988, 25506,
                       30065, 41112, 47196}
PRINTER_ENTERPRISES = {236, 253, 297, 367, 641, 1248, 1347, 1602, 2435, 18334}
UPS_ENTERPRISES = {318, 476, 534, 3808}
PRINTER_WORDS = ("printer", "laserjet", "officejet", "deskjet", "inkjet", "mfp", "imagerunner", "workcentre",
                 "ecosys", "bizhub", "máy in")

_AUTH = {"SHA": USM_AUTH_HMAC96_SHA, "SHA256": USM_AUTH_HMAC192_SHA256, "MD5": USM_AUTH_HMAC96_MD5}
_PRIV = {"AES": USM_PRIV_CFB128_AES, "DES": USM_PRIV_CBC56_DES}

_AUTH_ERRORS = (errind.UnknownUserName, errind.WrongDigest, errind.DecryptionError, errind.UnsupportedSecurityLevel,
                errind.AuthenticationFailure, errind.AuthenticationError, errind.UnknownSecurityName,
                errind.UnsupportedAuthProtocol, errind.UnsupportedPrivProtocol, errind.EncryptionError)


# ============================== Hàm thuần: đổi dữ liệu SNMP thành báo cáo ==============================

def text_of(value: Any) -> str | None:
    """Chuỗi từ một giá trị SNMP (bytes): bỏ ký tự điều khiển và byte 0 mà thiết bị hay chèn."""
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    cleaned = "".join(ch if ch.isprintable() else " " for ch in str(value)).strip()
    return cleaned or None


def mac_of(value: Any) -> str | None:
    """MAC từ ifPhysAddress: đúng 6 byte và không phải toàn 0."""
    if isinstance(value, bytes) and len(value) == 6 and any(value):
        return ":".join("%02x" % b for b in value)
    return None


def enterprise_of(sys_object_id: str | None) -> int | None:
    parts = (sys_object_id or "").strip(".").split(".")
    if parts[:6] == ["1", "3", "6", "1", "4", "1"] and len(parts) > 6 and parts[6].isdigit():
        return int(parts[6])
    return None


def classify(sys_descr: str | None, sys_object_id: str | None, sys_services: int | None = None,
             has_printer_mib: bool = False, has_ups_mib: bool = False) -> str:
    """Đoán loại thiết bị từ dữ liệu SNMP."""
    descr = (sys_descr or "").lower()
    enterprise = enterprise_of(sys_object_id)
    if has_printer_mib or enterprise in PRINTER_ENTERPRISES or any(word in descr for word in PRINTER_WORDS):
        return PRINTER
    if has_ups_mib or enterprise in UPS_ENTERPRISES or " ups" in " " + descr.replace("-", " "):
        return UPS
    if "windows" in descr:
        return WINDOWS
    if "darwin" in descr:
        return MACOS
    if enterprise in NETWORK_ENTERPRISES:
        return NETWORK
    if "linux" in descr:
        return LINUX
    if sys_services is not None and sys_services & 0x06:  # tầng 2 (switch) hoặc tầng 3 (router)
        return NETWORK
    if any(word in descr for word in ("switch", "router", "firewall", "access point", "routeros", "ios software")):
        return NETWORK
    return UNKNOWN


def build_report(data: dict[str, Any]) -> DeepData:
    """Dựng báo cáo từ dữ liệu đã đọc.

    `data` gồm: `system` {OID: giá trị}, `if_descr` / `if_name` / `if_type` / `if_mac` {ifIndex: giá trị},
    `ip_if` {địa chỉ IPv4: ifIndex}, `entity` {cột: {chỉ số: giá trị}}, `printer_serial` [..],
    `hr_types` / `hr_descr` {chỉ số: giá trị}. Giá trị chuỗi là bytes như thiết bị trả về.
    """
    system = data.get("system") or {}
    descr = text_of(system.get(SYS_DESCR))
    object_id = text_of(system.get(SYS_OBJECT_ID))
    enterprise = enterprise_of(object_id)
    entity = data.get("entity") or {}
    printer_serials = [text_of(v) for v in data.get("printer_serial") or [] if text_of(v)]
    ups_model = text_of(system.get(UPS_IDENT_MODEL)) or text_of(system.get(APC_UPS_MODEL))
    hr_types = data.get("hr_types") or {}
    hr_descr = data.get("hr_descr") or {}
    printer_rows = [index for index, kind in hr_types.items() if str(kind).strip(".") == HR_DEVICE_PRINTER]
    device_type = classify(descr, object_id, system.get(SYS_SERVICES),
                           has_printer_mib=bool(printer_serials or printer_rows), has_ups_mib=bool(ups_model))

    # Thực thể vật lý đại diện cho cả thiết bị: khung máy (chassis) hoặc cụm xếp chồng có serial,
    # không có thì dòng đầu tiên có serial.
    classes = entity.get(ENT_CLASS) or {}
    serials = {i: text_of(v) for i, v in (entity.get(ENT_SERIAL) or {}).items() if text_of(v)}
    main = next((i for i in sorted(serials) if classes.get(i) in (ENT_CLASS_CHASSIS, ENT_CLASS_STACK)),
                min(serials) if serials else None)

    def entity_value(column: int) -> str | None:
        return text_of((entity.get(column) or {}).get(main)) if main is not None else None

    r: dict[str, Any] = {
        "platform": device_type if device_type != UNKNOWN else "snmp",
        "hostname": text_of(system.get(SYS_NAME)),
        "os_name": descr,
        "serial_number": entity_value(ENT_SERIAL),
        "manufacturer": entity_value(ENT_MFG) or ENTERPRISES.get(enterprise or -1),
        "model": entity_value(ENT_MODEL),
        "os_version": entity_value(ENT_SOFTWARE),
        "bios_version": entity_value(ENT_FIRMWARE),
    }
    if device_type == PRINTER:
        r["serial_number"] = r["serial_number"] or (printer_serials[0] if printer_serials else None)
        r["model"] = r["model"] or next((text_of(hr_descr.get(i)) for i in sorted(printer_rows) if text_of(hr_descr.get(i))), None)
    if device_type == UPS:
        r["serial_number"] = r["serial_number"] or text_of(system.get(APC_UPS_SERIAL))
        r["manufacturer"] = text_of(system.get(UPS_IDENT_MANUFACTURER)) or r["manufacturer"]
        r["model"] = r["model"] or ups_model
        r["os_version"] = r["os_version"] or text_of(system.get(UPS_IDENT_SOFTWARE))
    memory_kb = system.get(HR_MEMORY_SIZE)
    if isinstance(memory_kb, int) and memory_kb > 0:
        r["memory_mb"] = memory_kb // 1024

    addresses: dict[Any, list[str]] = {}
    for ip, index in (data.get("ip_if") or {}).items():
        if not ip.startswith("127."):
            addresses.setdefault(index, []).append(ip)
    names, descrs, types = data.get("if_name") or {}, data.get("if_descr") or {}, data.get("if_type") or {}
    nics = []
    for index in sorted(data.get("if_mac") or {}):
        mac = mac_of(data["if_mac"][index])
        if not mac or types.get(index) == IF_TYPE_LOOPBACK:
            continue
        nics.append({"name": text_of(names.get(index)) or text_of(descrs.get(index)) or "if%s" % index,
                     "mac": mac, "ipv4": sorted(addresses.get(index, []))})
    nics.sort(key=lambda n: not n["ipv4"])  # cổng có địa chỉ IP (cổng quản trị) lên trước khi cắt còn 64 dòng
    r["nics"] = nics
    return DeepData(tidy_report(r), None, device_type, [])


# ============================== Nói chuyện với thiết bị ==============================

def udp_port_closed(host: str, port: int = DEFAULT_PORT, wait: float = 0.4) -> bool:
    """True khi máy đích chủ động báo cổng UDP đóng (ICMP port unreachable).

    Gửi một gói BER rỗng không chứa thông tin xác thực nào. Im lặng thì chưa kết luận được gì
    (trả False): agent SNMP bỏ qua gói này, và tường lửa cũng thường lặng lẽ bỏ gói.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(wait)
        sock.connect((host, port))
        sock.send(b"\x30\x00")
        try:
            sock.recv(16)
        except socket.timeout:
            return False
        return False
    except ConnectionRefusedError:
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _auth_data(credential: Credential) -> Any:
    if credential.kind == SNMP_V2C:
        return CommunityData(credential.secret("community"), mpModel=1)
    priv = _PRIV.get(credential.priv_protocol or "")
    return UsmUserData(credential.username, authKey=credential.secret("auth_password"),
                       privKey=credential.secret("priv_password") if priv else None,
                       authProtocol=_AUTH[credential.auth_protocol or "SHA"], privProtocol=priv)


def _error_of(indication: Any, credential: Credential) -> ScanError:
    label = credential.label
    if isinstance(indication, errind.RequestTimedOut):
        if credential.kind == SNMP_V2C:
            return ScanError(errors.NO_RESPONSE, "Không có phản hồi SNMP v2c: sai chuỗi community, thiết bị không bật "
                                                 "SNMP, hoặc cổng 161/UDP bị chặn.")
        return ScanError(errors.NO_RESPONSE, "Không có phản hồi SNMP v3: thiết bị không bật SNMP v3 hoặc cổng "
                                             "161/UDP bị chặn.")
    if isinstance(indication, _AUTH_ERRORS):
        return ScanError(errors.AUTH, f"Thiết bị từ chối thông tin xác thực {label} (sai tên người dùng, mật khẩu "
                                      "hoặc giao thức xác thực / mã hóa).")
    return ScanError(errors.PROTOCOL, f"Thiết bị trả lời {label} không hợp lệ.")


def _plain(value: Any) -> Any:
    """Đổi giá trị pysnmp thành kiểu Python thuần: bytes, int, chuỗi OID; không có giá trị thì None."""
    name = type(value).__name__
    if name in ("NoSuchObject", "NoSuchInstance", "EndOfMibView", "Null"):
        return None
    if name == "ObjectIdentifier":
        return ".".join(str(part) for part in tuple(value))
    if name == "IpAddress":
        return ".".join(str(b) for b in bytes(value))
    if name in ("OctetString", "Opaque", "Bits"):
        return bytes(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# Dựng `SnmpEngine` là việc nặng CPU (pysnmp biên dịch lại các tệp MIB mỗi lần). Nhiều luồng dựng cùng
# lúc thì giành nhau GIL và chậm hơn cả dựng lần lượt (đo: 12 luồng mất 6,8 giây, lần lượt 3,6 giây),
# nên chỉ cho một luồng dựng tại một thời điểm. Khóa không giữ trong lúc chờ mạng.
_ENGINE_LOCK = threading.Lock()


class _Session:
    """Một `SnmpEngine` dùng trong đúng một `asyncio.run`."""

    def __init__(self, host: str, port: int, credential: Credential, timeout: float, retries: int):
        self.host, self.port, self.credential = host, port, credential
        self.timeout, self.retries = timeout, retries
        self.engine: Any = None
        self.target: Any = None
        self.auth: Any = None

    async def __aenter__(self) -> "_Session":
        with _ENGINE_LOCK:
            self.engine = SnmpEngine()
        self.auth = _auth_data(self.credential)
        try:
            self.target = await UdpTransportTarget.create((self.host, self.port), timeout=self.timeout,
                                                          retries=self.retries)
        except Exception:  # noqa: BLE001
            self.engine.close_dispatcher()
            raise ScanError(errors.UNREACHABLE, "Không gửi được gói SNMP tới máy đích.") from None
        return self

    async def __aexit__(self, *exc: Any) -> None:
        try:
            self.engine.close_dispatcher()
        except Exception:  # noqa: BLE001
            pass

    async def get(self, *oids: str) -> dict[str, Any]:
        try:
            indication, status, _, var_binds = await get_cmd(
                self.engine, self.auth, self.target, ContextData(),
                *[ObjectType(ObjectIdentity(oid)) for oid in oids], lookupMib=False)
        except ScanError:
            raise
        except Exception:  # noqa: BLE001 - pysnmp ném lỗi riêng khi khóa hay giao thức không hợp lệ
            raise ScanError(errors.PROTOCOL, f"Không hỏi được thiết bị qua {self.credential.label}.") from None
        if indication:
            raise _error_of(indication, self.credential)
        if status and int(status) != 0:
            return {}
        return {".".join(str(p) for p in tuple(name)): _plain(value) for name, value in var_binds
                if _plain(value) is not None}

    async def column(self, oid: str) -> dict[tuple, Any]:
        """Đọc một cột của bảng: {phần chỉ số sau OID của cột: giá trị}. Lỗi giữa chừng thì trả phần đã đọc."""
        base = tuple(int(p) for p in oid.split("."))
        rows: dict[tuple, Any] = {}
        try:
            async for indication, status, _, var_binds in bulk_walk_cmd(
                    self.engine, self.auth, self.target, ContextData(), 0, 25, ObjectType(ObjectIdentity(oid)),
                    lookupMib=False, lexicographicMode=False, maxRows=MAX_ROWS):
                if indication or (status and int(status) != 0):
                    break
                for name, value in var_binds:
                    name = tuple(name)
                    if name[:len(base)] != base:
                        return rows
                    plain = _plain(value)
                    if plain is not None:
                        rows[name[len(base):]] = plain
                if len(rows) >= MAX_ROWS:
                    break
        except ScanError:
            raise
        except Exception:  # noqa: BLE001
            pass
        return rows


def _single(rows: dict[tuple, Any]) -> dict[Any, Any]:
    """Bảng có chỉ số một số nguyên: {(3,): x} thành {3: x}."""
    return {key[0]: value for key, value in rows.items() if len(key) == 1}


async def _hello(session_args: tuple) -> dict[str, Any]:
    async with _Session(*session_args) as session:
        system = await session.get(SYS_DESCR, SYS_OBJECT_ID, SYS_NAME)
        if not system:
            # Thiết bị trả lời (nên thông tin xác thực đúng) nhưng không cho đọc nhóm system
            raise ScanError(errors.COLLECT, "Thiết bị trả lời SNMP nhưng không cho đọc thông tin hệ thống "
                                            "(kiểm tra quyền xem của community / người dùng).")
        return system


async def _collect(session_args: tuple) -> dict[str, Any]:
    async with _Session(*session_args) as session:
        data: dict[str, Any] = {}
        data["system"] = await session.get(SYS_DESCR, SYS_OBJECT_ID, SYS_NAME, SYS_SERVICES, HR_MEMORY_SIZE,
                                           UPS_IDENT_MANUFACTURER, UPS_IDENT_MODEL, UPS_IDENT_SOFTWARE,
                                           APC_UPS_MODEL, APC_UPS_SERIAL)
        data["if_mac"] = _single(await session.column(IF_PHYS_ADDRESS))
        data["if_descr"] = _single(await session.column(IF_DESCR))
        data["if_type"] = _single(await session.column(IF_TYPE))
        data["if_name"] = _single(await session.column(IF_NAME))
        data["ip_if"] = {".".join(str(p) for p in key): value
                         for key, value in (await session.column(IP_AD_ENT_IF_INDEX)).items() if len(key) == 4}
        data["entity"] = {column: _single(await session.column("%s.%d" % (ENT_PHYSICAL, column)))
                          for column in (ENT_CLASS, ENT_SERIAL, ENT_MFG, ENT_MODEL, ENT_SOFTWARE, ENT_FIRMWARE)}
        data["printer_serial"] = list((await session.column(PRT_GENERAL_SERIAL)).values())
        data["hr_types"] = _single(await session.column(HR_DEVICE_TYPE))
        data["hr_descr"] = _single(await session.column(HR_DEVICE_DESCR)) if data["hr_types"] else {}
        return data


def _run(coroutine: Any, total: float) -> Any:
    try:
        return asyncio.run(asyncio.wait_for(coroutine, total))
    except asyncio.TimeoutError:
        raise ScanError(errors.TIMEOUT, "Hết thời gian chờ khi đọc dữ liệu SNMP.") from None


class SnmpConnection:
    """Một thiết bị đã trả lời SNMP với bộ thông tin xác thực này. SNMP không giữ kết nối, nên đối
    tượng giữ lại bộ thông tin xác thực để hỏi tiếp; `repr` không in bí mật."""

    protocol = "snmp"
    host_key = None

    def __init__(self, session_args: tuple, system: dict[str, Any]):
        self._args = session_args
        self._system = system

    def __repr__(self) -> str:
        return f"SnmpConnection(host={self._args[0]!r})"

    def describe(self) -> str:
        name = text_of(self._system.get(SYS_NAME))
        descr = (text_of(self._system.get(SYS_DESCR)) or "")[:80]
        device = classify(descr, text_of(self._system.get(SYS_OBJECT_ID)))
        label = {NETWORK: "thiết bị mạng", PRINTER: "máy in", UPS: "UPS", WINDOWS: "Windows", LINUX: "Linux",
                 MACOS: "macOS"}.get(device, "thiết bị")
        parts = [label] + ([f"tên «{name}»"] if name else []) + ([f"mô tả «{descr}»"] if descr else [])
        return ", ".join(parts)

    def collect(self) -> DeepData:
        return build_report(_run(_collect(self._args), COLLECT_TIMEOUT))

    def close(self) -> None:
        pass


def connect(host: str, credential: Credential, *, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT,
            retries: int = DEFAULT_RETRIES) -> SnmpConnection:
    """Hỏi nhóm system của thiết bị để biết bộ thông tin xác thực có dùng được không."""
    args = (host, port, credential, timeout, retries)
    system = _run(_hello(args), (timeout * (retries + 1)) * 3 + 5)
    return SnmpConnection(args, system)
