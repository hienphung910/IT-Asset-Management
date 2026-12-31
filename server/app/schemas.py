"""Kiểm tra dữ liệu gửi lên (In) và định dạng dữ liệu trả về (Out)."""
import re
import unicodedata
from datetime import datetime, time
from typing import Annotated, Literal

from pydantic import (
    BaseModel, ConfigDict, Field, NaiveDatetime, StrictBool, ValidationInfo, field_validator,
    model_validator,
)

from .scanner import DEFAULT_LIMIT, check_address, count_addresses
from .services import scan_schedule


class InModel(BaseModel):
    """Bỏ khoảng trắng thừa; chuỗi rỗng coi như không nhập (None)."""

    @field_validator("*", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v


class OutModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Danh mục, vị trí, nhân viên ----------

class CategoryIn(InModel):
    name: str = Field(max_length=100)


class CategoryOut(OutModel):
    id: int
    name: str


class LocationIn(InModel):
    name: str = Field(max_length=150)


class LocationOut(OutModel):
    id: int
    name: str


EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}")


def clean_full_name(v: str) -> str:
    """Gộp khoảng trắng thừa; chỉ cho chữ cái (có dấu), khoảng trắng và ' - ."""
    v = re.sub(r"\s+", " ", unicodedata.normalize("NFC", v)).strip()
    if not all(ch.isalpha() or ch in " '-." for ch in v):
        raise ValueError("Họ tên không được chứa số hoặc ký tự đặc biệt.")
    return v


class EmployeeIn(InModel):
    code: str = Field(max_length=50)
    full_name: str = Field(max_length=150)
    email: str | None = Field(default=None, max_length=150)
    department: str | None = Field(default=None, max_length=100)

    @field_validator("full_name")
    @classmethod
    def _check_full_name(cls, v: str) -> str:
        return clean_full_name(v)

    @field_validator("email")
    @classmethod
    def _check_email(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.lower()
        if not EMAIL_RE.fullmatch(v):
            raise ValueError("Email không hợp lệ. Nhập theo dạng ten@congty.vn.")
        return v


class EmployeeOut(OutModel):
    id: int
    code: str
    full_name: str
    email: str | None
    department: str | None


# ---------- Tài khoản đăng nhập ----------

USERNAME_RE = re.compile(r"[a-z0-9._-]{3,50}")
MIN_PASSWORD_LENGTH = 8


class RegisterIn(InModel):
    username: str = Field(max_length=50)
    full_name: str = Field(max_length=150)
    password: str = Field(max_length=128)
    # Không có "admin": admin chỉ do admin khác cấp. Trạng thái luôn là chờ duyệt, do server đặt.
    # Danh sách này phải khớp SELF_REGISTER_ROLES trong permissions.py.
    role: Literal["enduser", "auditor", "manager", "infra", "helpdesk"] = "enduser"

    @field_validator("username")
    @classmethod
    def _check_username(cls, v: str) -> str:
        v = v.lower()
        if not USERNAME_RE.fullmatch(v):
            raise ValueError("Tên đăng nhập dài 3-50 ký tự, chỉ gồm chữ không dấu, số và các dấu . _ -")
        return v

    @field_validator("full_name")
    @classmethod
    def _check_full_name(cls, v: str) -> str:
        return clean_full_name(v)

    @field_validator("password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if len(v) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Mật khẩu cần ít nhất {MIN_PASSWORD_LENGTH} ký tự.")
        return v


class LoginIn(InModel):
    username: str = Field(max_length=50)
    password: str = Field(max_length=128)

    @field_validator("username")
    @classmethod
    def _lower_username(cls, v: str) -> str:
        return v.lower()


class ProfileIn(InModel):
    """Người dùng tự sửa thông tin của mình. Tên đăng nhập và vai trò không đổi qua đây."""
    full_name: str = Field(max_length=150)

    @field_validator("full_name")
    @classmethod
    def _check_full_name(cls, v: str) -> str:
        return clean_full_name(v)


class PasswordChangeIn(InModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)

    @field_validator("new_password")
    @classmethod
    def _check_new_password(cls, v: str) -> str:
        if len(v) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Mật khẩu cần ít nhất {MIN_PASSWORD_LENGTH} ký tự.")
        return v


class UserUpdateIn(InModel):
    """Admin sửa tài khoản: chỉ gửi trường muốn đổi. Duyệt tài khoản = đặt status thành active.
    employee_id: gửi số để nối với một nhân viên, gửi null để bỏ nối, không gửi thì giữ nguyên."""
    role: Literal["admin", "infra", "manager", "helpdesk", "auditor", "enduser"] | None = None
    status: Literal["active", "disabled"] | None = None
    employee_id: int | None = None


class UserOut(OutModel):
    id: int
    username: str
    full_name: str
    role: str
    status: str
    permissions: list[str]         # quyền theo vai trò, xem permissions.py
    employee_id: int | None
    employee: EmployeeOut | None   # hồ sơ nhân viên đã nối, nếu có
    created_at: datetime | None


class ActorOut(OutModel):
    id: int
    username: str
    full_name: str


# ---------- Tài sản ----------

class AssetIn(InModel):
    asset_tag: str | None = Field(default=None, max_length=50)  # để trống → tự sinh
    name: str = Field(max_length=200)
    category_id: int | None = None  # danh mục của model; áp dụng cho mọi tài sản cùng model
    serial_number: str | None = Field(default=None, max_length=100)
    manufacturer: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=100)
    notes: str | None = None


class ManufacturerOut(OutModel):
    id: int
    name: str


class AssetModelOut(OutModel):
    id: int
    name: str
    manufacturer: ManufacturerOut
    category_id: int | None
    category: CategoryOut | None


class AssetOut(OutModel):
    id: int
    asset_tag: str
    name: str
    status: str
    category_id: int | None
    category: CategoryOut | None
    serial_number: str | None
    manufacturer: str | None
    model: str | None
    notes: str | None
    # Người giữ đọc từ bảng đang sử dụng (asset_assignment); cả ba trống khi chưa cấp phát
    assigned_employee: EmployeeOut | None
    assigned_location: LocationOut | None
    assigned_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


class AssetPage(BaseModel):
    items: list[AssetOut]
    total: int
    page: int
    size: int


class CheckoutIn(InModel):
    employee_id: int | None = None
    location_id: int | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _exactly_one_target(self):
        if (self.employee_id is None) == (self.location_id is None):
            raise ValueError("Chọn đúng một nơi nhận: một nhân viên hoặc một vị trí.")
        return self


class CheckinIn(InModel):
    status: Literal["ready", "maintenance", "broken"] = "ready"
    note: str | None = None


class StatusIn(InModel):
    status: Literal["ready", "maintenance", "broken", "archived"]
    note: str | None = None


class LogOut(OutModel):
    id: int
    action: str
    from_status: str | None
    to_status: str | None
    employee: EmployeeOut | None
    location: LocationOut | None
    actor: ActorOut | None
    note: str | None
    created_at: datetime | None


# ---------- Module 1: quét qua agent ----------
# Báo cáo của agent là dữ liệu từ bên ngoài gửi vào: mọi chuỗi và danh sách đều có giới hạn.
# Agent tự cắt cho vừa các giới hạn này trước khi gửi (xem server/agent/itam_agent.py), nên một
# tên phần mềm quá dài không làm hỏng cả báo cáo.

MAC_RE = re.compile(r"[0-9a-f]{12}")
MAX_SOFTWARE = 10000

Short = Annotated[str, Field(max_length=50)]


def clean_mac(v: str | None) -> str | None:
    """Đưa MAC về dạng aa:bb:cc:dd:ee:ff; giá trị không phải MAC thì bỏ."""
    if not v:
        return None
    digits = re.sub(r"[^0-9a-f]", "", v.lower())
    if not MAC_RE.fullmatch(digits) or digits == "0" * 12:
        return None
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


class EnrollmentCodeIn(InModel):
    name: str = Field(max_length=150)


class AgentEnrollIn(InModel):
    code: str = Field(max_length=200)
    hostname: str | None = Field(default=None, max_length=255)
    platform: str | None = Field(default=None, max_length=50)
    agent_version: str | None = Field(default=None, max_length=20)


class DiskIn(InModel):
    name: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=200)
    serial: str | None = Field(default=None, max_length=100)
    size_gb: float | None = Field(default=None, ge=0, le=10_000_000)
    kind: str | None = Field(default=None, max_length=20)  # ssd / hdd / ...


class NicIn(InModel):
    name: str | None = Field(default=None, max_length=100)
    mac: str | None = Field(default=None, max_length=50)
    ipv4: list[Short] = Field(default_factory=list, max_length=16)

    @field_validator("mac")
    @classmethod
    def _clean_mac(cls, v: str | None) -> str | None:
        return clean_mac(v)


class SoftwareIn(InModel):
    name: str = Field(max_length=255)
    version: str | None = Field(default=None, max_length=100)


class AgentReportIn(InModel):
    """Một lần báo cáo cấu hình máy. Trường nào agent không đọc được thì để trống."""
    agent_version: str | None = Field(default=None, max_length=20)
    platform: str | None = Field(default=None, max_length=50)
    hostname: str | None = Field(default=None, max_length=255)
    # Định danh máy tự báo (đọc từ BIOS/firmware)
    serial_number: str | None = Field(default=None, max_length=100)
    bios_uuid: str | None = Field(default=None, max_length=100)
    manufacturer: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=100)
    bios_version: str | None = Field(default=None, max_length=100)
    # Hệ điều hành
    os_name: str | None = Field(default=None, max_length=150)
    os_version: str | None = Field(default=None, max_length=100)
    kernel: str | None = Field(default=None, max_length=100)
    # Phần cứng
    cpu_model: str | None = Field(default=None, max_length=200)
    cpu_cores: int | None = Field(default=None, ge=0, le=4096)
    cpu_threads: int | None = Field(default=None, ge=0, le=4096)
    memory_mb: int | None = Field(default=None, ge=0, le=100_000_000)
    disks: list[DiskIn] = Field(default_factory=list, max_length=64)
    # Mạng: mac_address và ip_address là của card đang dùng để ra mạng
    mac_address: str | None = Field(default=None, max_length=50)
    ip_address: str | None = Field(default=None, max_length=50)
    nics: list[NicIn] = Field(default_factory=list, max_length=64)
    software: list[SoftwareIn] = Field(default_factory=list, max_length=MAX_SOFTWARE)

    @field_validator("mac_address")
    @classmethod
    def _clean_mac(cls, v: str | None) -> str | None:
        return clean_mac(v)

    @field_validator("bios_uuid")
    @classmethod
    def _lower_uuid(cls, v: str | None) -> str | None:
        return v.lower() if v else v


class AgentLinkIn(InModel):
    asset_tag: str = Field(max_length=50)


class EnrollmentCodeOut(OutModel):
    id: int
    name: str
    code: str | None  # mã đầy đủ; trống với mã tạo trước khi server giữ mã nguyên văn
    hint: str
    created_by: ActorOut
    created_at: datetime | None
    revoked_at: datetime | None
    agent_count: int = 0


class AssetRef(OutModel):
    id: int
    asset_tag: str
    name: str


class AgentOut(OutModel):
    id: int
    status: str
    hostname: str | None
    platform: str | None
    agent_version: str | None
    remote_ip: str | None
    enrolled_at: datetime | None
    last_seen: datetime | None
    matched_by: str | None
    pending_reason: str | None
    asset: AssetRef | None
    # Lấy từ báo cáo gần nhất
    serial_number: str | None
    manufacturer: str | None
    model: str | None
    os_name: str | None
    ip_address: str | None
    mac_address: str | None
    software_count: int | None  # trống với báo cáo gửi trước khi có trường này


class ScanDeviceSource(BaseModel):
    """Thiết bị quét đang gắn với một tài sản, đủ để trang tài sản nói dữ liệu đến từ đâu."""
    id: int
    hostname: str | None
    ip_address: str | None        # địa chỉ của kết quả gần nhất
    matched_by: str               # serial / bios_uuid / mac / hostname / manual / created
    outcome: str | None           # mức quét gần nhất: deep / shallow / error
    last_seen: datetime | None    # thời điểm của kết quả gần nhất


class AgentBrief(OutModel):
    id: int
    hostname: str | None
    agent_version: str | None
    last_seen: datetime | None
    matched_by: str | None


class SoftwareOut(OutModel):
    name: str
    version: str


class AgentDetailOut(AgentOut):
    """Một agent kèm báo cáo gần nhất của nó, cho trang Agent. hardware cùng dạng với
    asset.hardware; trống khi agent chưa gửi báo cáo nào."""
    bios_uuid: str | None
    os_version: str | None
    hardware: dict | None
    software: list[SoftwareOut]


class InventoryOut(OutModel):
    """Hồ sơ kỹ thuật của một tài sản (do agent báo cáo)."""
    hostname: str | None
    ip_address: str | None
    mac_address: str | None
    bios_uuid: str | None
    os_name: str | None
    os_version: str | None
    hardware: dict | None
    first_seen: datetime | None
    last_seen: datetime | None
    agent: AgentBrief | None  # agent đang báo cáo cho tài sản này, nếu còn
    # Thiết bị do quét mạng phát hiện đang gắn với tài sản này, nếu có. Có cả agent thì dữ liệu
    # kỹ thuật là của agent (agent thắng quét mạng), quét mạng chỉ đẩy thời điểm thấy gần nhất.
    scan_device: "ScanDeviceSource | None" = None
    # Serial máy tự báo khác serial người nhập: có thể đã gắn nhầm máy hoặc nhập sai serial
    serial_differs: bool
    software: list[SoftwareOut]
    # Tên các phần mềm trong `software` đang bị cấm (NV-3.1.5). Trường riêng chứ không gắn vào
    # từng dòng của `software`, để hình dạng dòng phần mềm không đổi.
    banned_software: list[str] = []


# ---------- Module 1: thông tin xác thực dùng để quét (NV-1.1.1) ----------

# Khớp CRED_KINDS trong models.py và CRED_KINDS trong static/app.js
CredentialKind = Literal["winrm", "ssh", "snmp_v2c", "snmp_v3"]
# Các ô bí mật của ScanCredentialIn. Giá trị của chúng được giữ đúng nguyên văn (không bỏ khoảng
# trắng) và không bao giờ xuất hiện trong response, thông báo lỗi hay nhật ký.
CREDENTIAL_SECRET_FIELDS = (
    "password", "private_key", "passphrase", "community", "auth_password", "priv_password",
)
SNMP_V3_MIN_PASSWORD = 8  # RFC 3414: mật khẩu SNMP v3 ngắn hơn 8 ký tự thì thiết bị không nhận


class ScanCredentialIn(InModel):
    """Form thêm và sửa một bộ thông tin xác thực. Ô nào thuộc loại nào:
        winrm     username, password
        ssh       username, password  HOẶC  private_key (+ passphrase nếu khóa có)
        snmp_v2c  community
        snmp_v3   username (security name), auth_protocol, auth_password, priv_protocol, priv_password
    Ô không thuộc loại đang chọn thì bị bỏ qua.

    Schema chỉ kiểm tra hình dạng của dữ liệu gửi lên. Khi sửa, để trống hết các ô bí mật nghĩa là
    giữ bí mật đang lưu; lúc nào bắt buộc phải nhập bí mật thì route quyết định, vì phải so với
    dòng đang lưu (routes/scan_credentials.py). Đã nhập bí mật thì phải nhập đủ cả bộ của loại đó:
    bí mật luôn được thay nguyên bộ, không sửa từng phần.

    Thứ tự khai báo các trường có ý nghĩa: validator của trường sau đọc trường trước qua info.data.
    Không thông báo lỗi nào được ghép giá trị người dùng nhập vào."""
    name: str = Field(max_length=150)
    kind: CredentialKind
    username: str | None = Field(default=None, max_length=150, validate_default=True)
    auth_protocol: Literal["SHA", "SHA256", "MD5"] | None = Field(default=None, validate_default=True)
    priv_protocol: Literal["AES", "DES"] | None = None  # trống = không mã hóa
    # Các ô bí mật; repr=False để giá trị không lọt vào repr() của model
    password: str | None = Field(default=None, max_length=256, repr=False)
    private_key: str | None = Field(default=None, max_length=20000, repr=False)
    passphrase: str | None = Field(default=None, max_length=256, repr=False)
    community: str | None = Field(default=None, max_length=255, repr=False)
    auth_password: str | None = Field(default=None, max_length=256, repr=False)
    priv_password: str | None = Field(default=None, max_length=256, repr=False, validate_default=True)

    # Cùng tên với validator của InModel nên thay thế nó: InModel bỏ khoảng trắng hai đầu của mọi
    # chuỗi, mà mật khẩu bắt đầu hay kết thúc bằng dấu cách phải được lưu đúng như đã nhập.
    @field_validator("*", mode="before")
    @classmethod
    def _blank_to_none(cls, v, info: ValidationInfo):
        if info.field_name in CREDENTIAL_SECRET_FIELDS:
            return None if v == "" else v
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v

    @field_validator("username")
    @classmethod
    def _check_username(cls, v: str | None, info: ValidationInfo) -> str | None:
        kind = info.data.get("kind")
        if kind == "snmp_v2c":
            return None
        if kind and v is None:
            raise ValueError("Chưa nhập tên bảo mật (security name)." if kind == "snmp_v3"
                             else "Chưa nhập tài khoản.")
        return v

    @field_validator("auth_protocol")
    @classmethod
    def _check_auth_protocol(cls, v: str | None, info: ValidationInfo) -> str | None:
        kind = info.data.get("kind")
        if kind == "snmp_v3" and v is None:
            raise ValueError("Chưa chọn thuật toán xác thực.")
        return v if kind in (None, "snmp_v3") else None

    @field_validator("priv_protocol")
    @classmethod
    def _check_priv_protocol(cls, v: str | None, info: ValidationInfo) -> str | None:
        return v if info.data.get("kind") in (None, "snmp_v3") else None

    @field_validator("password")
    @classmethod
    def _check_password(cls, v: str | None, info: ValidationInfo) -> str | None:
        return v if info.data.get("kind") in ("winrm", "ssh") else None

    @field_validator("private_key")
    @classmethod
    def _check_private_key(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is None or info.data.get("kind") != "ssh":
            return None
        if info.data.get("password") is not None:
            raise ValueError("Chỉ nhập mật khẩu hoặc khóa riêng, không nhập cả hai.")
        if "-----BEGIN" not in v or "PRIVATE KEY-----" not in v:
            raise ValueError(
                "Khóa riêng không đúng định dạng. Dán toàn bộ nội dung tệp khóa (OpenSSH hoặc PEM), "
                "từ dòng -----BEGIN … PRIVATE KEY----- tới dòng -----END … PRIVATE KEY-----."
            )
        return v

    @field_validator("passphrase")
    @classmethod
    def _check_passphrase(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is None or info.data.get("kind") != "ssh":
            return None
        if "private_key" in info.data and info.data["private_key"] is None:
            raise ValueError("Passphrase chỉ dùng cùng khóa riêng: dán cả khóa riêng vào ô Khóa riêng.")
        return v

    @field_validator("community")
    @classmethod
    def _check_community(cls, v: str | None, info: ValidationInfo) -> str | None:
        return v if info.data.get("kind") == "snmp_v2c" else None

    @field_validator("auth_password")
    @classmethod
    def _check_auth_password(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is None or info.data.get("kind") != "snmp_v3":
            return None
        if len(v) < SNMP_V3_MIN_PASSWORD:
            raise ValueError(f"Mật khẩu xác thực SNMP v3 cần ít nhất {SNMP_V3_MIN_PASSWORD} ký tự.")
        return v

    @field_validator("priv_password")
    @classmethod
    def _check_priv_password(cls, v: str | None, info: ValidationInfo) -> str | None:
        if info.data.get("kind") != "snmp_v3" or info.data.get("priv_protocol") is None:
            return None
        auth_checked = "auth_password" in info.data  # False = ô đó đã có lỗi riêng
        auth = info.data.get("auth_password")
        if v is None:
            if auth is not None:
                raise ValueError("Chưa nhập mật khẩu mã hóa.")
            return None
        if len(v) < SNMP_V3_MIN_PASSWORD:
            raise ValueError(f"Mật khẩu mã hóa SNMP v3 cần ít nhất {SNMP_V3_MIN_PASSWORD} ký tự.")
        if auth_checked and auth is None:
            raise ValueError("Đổi mật khẩu mã hóa thì phải nhập lại cả mật khẩu xác thực.")
        return v

    def secret_values(self) -> dict | None:
        """Các giá trị bí mật sẽ đem mã hóa, đúng bộ khóa của loại (xem services/scan_secrets.py);
        None khi form để trống hết các ô bí mật."""
        if self.kind == "winrm":
            return None if self.password is None else {"password": self.password}
        if self.kind == "ssh":
            if self.private_key is not None:
                return {"private_key": self.private_key, "passphrase": self.passphrase}
            return None if self.password is None else {"password": self.password}
        if self.kind == "snmp_v2c":
            return None if self.community is None else {"community": self.community}
        if self.auth_password is None:
            return None
        return {"auth_password": self.auth_password, "priv_password": self.priv_password}


class ScanCredentialOut(OutModel):
    """Một bộ thông tin xác thực, không kèm bí mật. Không có trường nào cho bí mật hay bản mã."""
    id: int
    name: str
    kind: str
    username: str | None       # tài khoản; với snmp_v3 là security name; snmp_v2c thì trống
    auth_protocol: str | None  # chỉ snmp_v3
    priv_protocol: str | None  # chỉ snmp_v3; trống = không mã hóa
    targets: list[str] = []    # tên các mục tiêu quét đang dùng bộ này
    last_used_at: datetime | None = None  # lần gần nhất một phiên quét dùng bộ này


class ScanCredentialDetailOut(ScanCredentialOut):
    # Bộ SSH đang lưu mật khẩu ("password") hay khóa riêng ("key"); trống khi không phải SSH hoặc
    # máy chủ không giải mã được. Form dùng để chọn sẵn cách đăng nhập.
    ssh_auth: Literal["password", "key"] | None = None


class AuditChangeOut(OutModel):
    field: str
    old_value: str | None
    new_value: str | None


class ScanCredentialTestRowOut(OutModel):
    """Kết quả một lần thử kết nối, đi kèm dòng nhật ký có action = test."""
    host: str
    succeeded: bool
    message: str | None


class AuditLogOut(OutModel):
    id: int
    created_at: datetime
    actor: ActorOut | None     # trống = hệ thống
    actor_ip: str | None
    action: str
    object_id: int
    object_name: str | None    # tên hiện tại, hoặc tên cuối cùng nếu đối tượng đã bị xóa
    object_deleted: bool
    changes: list[AuditChangeOut]
    test: ScanCredentialTestRowOut | None = None  # chỉ có ở dòng "test"


class AuditLogPage(BaseModel):
    items: list[AuditLogOut]
    total: int


class TypedAuditLogOut(OutModel):
    """Một dòng nhật ký ở bảng gồm nhiều loại đối tượng: trang Agent (NV-1.2.1: thu hồi agent hoặc
    thu hồi mã kết nạp) và màn Mục tiêu và lịch quét (NV-1.1.2: mục tiêu hoặc dòng loại trừ)."""
    id: int
    created_at: datetime
    actor: ActorOut | None     # trống = hệ thống
    actor_ip: str | None
    action: str
    object_type: str           # agent / enrollment_code, hoặc scan_target / scan_exclusion
    object_id: int
    object_name: str | None    # tên để gọi đối tượng; đối tượng đã xóa thì tên cuối cùng nhật ký ghi
    object_deleted: bool
    changes: list[AuditChangeOut]


class TypedAuditLogPage(BaseModel):
    items: list[TypedAuditLogOut]
    total: int


# ---------- Mục tiêu quét, danh sách loại trừ, lịch quét (NV-1.1.2) ----------

ScheduleKind = Literal["none", "once", "interval", "weekly"]
SCHEDULE_KIND_LABELS = {"none": "không có lịch", "once": "chạy một lần", "interval": "lặp theo chu kỳ",
                        "weekly": "theo tuần"}
SCAN_TARGET_MAX_LINES = 256        # số dòng địa chỉ của một mục tiêu
SCAN_TARGET_MAX_CREDENTIALS = 20   # số bộ thông tin xác thực gắn vào một mục tiêu
SCAN_INTERVAL_MIN_MINUTES = 5
SCAN_INTERVAL_MAX_MINUTES = 365 * 24 * 60
SCAN_WEEKLY_MAX_SLOTS = 70         # số cặp (ngày, giờ) của lịch theo tuần
_HH_MM_RE = re.compile(r"([01]\d|2[0-3]):([0-5]\d)(:00)?")


class WeeklySlot(BaseModel):
    """Một giờ chạy trong một ngày của tuần."""
    weekday: int   # 0 = thứ Hai … 6 = Chủ nhật
    at_time: time


def _only_one_schedule(kind: str, what: str) -> ValueError:
    return ValueError(f"Mỗi mục tiêu chỉ có một kiểu lịch. Kiểu đang chọn là «{SCHEDULE_KIND_LABELS[kind]}» "
                      f"nên không gửi kèm {what}.")


class ScanTargetIn(InModel):
    """Form thêm và sửa một mục tiêu quét. Lịch gồm `schedule_kind` và các ô của đúng kiểu đó:
        none      không có ô nào
        once      run_at
        interval  starts_at, every_minutes
        weekly    weekly (các cặp ngày và giờ)
    Gửi kèm ô của một kiểu lịch khác thì bị từ chối tại ô đó, không bỏ qua: database không có
    ràng buộc "nhiều nhất một kiểu lịch", nên dữ liệu gửi lên phải rõ ràng.

    Địa chỉ được kiểm tra bằng lõi quét (`check_address`, chỉ xem cú pháp, KHÔNG hỏi DNS) và trả
    về ở dạng đã chuẩn hóa. Mọi thời điểm là giờ máy chủ, không kèm múi giờ, tính tới phút.

    Thứ tự khai báo các trường có ý nghĩa: validator của các ô lịch đọc schedule_kind qua info.data.
    Bật / tắt mục tiêu không nằm ở form này (PUT /api/scan-targets/{id}/enabled)."""
    name: str = Field(max_length=150)
    addresses: list[str]
    credential_ids: list[int] = []   # theo thứ tự thử
    schedule_kind: ScheduleKind = "none"
    run_at: NaiveDatetime | None = Field(default=None, validate_default=True)
    starts_at: NaiveDatetime | None = Field(default=None, validate_default=True)
    every_minutes: int | None = Field(default=None, validate_default=True)
    weekly: list[WeeklySlot] | None = Field(default=None, validate_default=True)

    @field_validator("addresses")
    @classmethod
    def _check_addresses(cls, v: list[str]) -> list[str]:
        lines = [line for line in (item.strip() for item in v) if line]
        if not lines:
            raise ValueError("Chưa nhập địa chỉ nào.")
        if len(lines) > SCAN_TARGET_MAX_LINES:
            raise ValueError(f"Mục tiêu có quá nhiều dòng địa chỉ: tối đa {SCAN_TARGET_MAX_LINES} dòng.")
        result: list[str] = []
        problems: list[str] = []
        for line in lines:
            try:
                text = check_address(line).text
            except ValueError as exc:  # câu lỗi của lõi quét có nêu dòng sai; địa chỉ không phải bí mật
                problems.append(str(exc))
                continue
            if text not in result:  # hai dòng chuẩn hóa ra cùng một địa chỉ thì giữ một
                result.append(text)
        if problems:
            more = len(problems) - 3
            raise ValueError(" ".join(problems[:3]) + (f" Còn {more} dòng khác cũng sai dạng." if more > 0 else ""))
        count_addresses(result, DEFAULT_LIMIT)  # vượt giới hạn thì ném ValueError kèm câu tiếng Việt
        return result

    @field_validator("credential_ids")
    @classmethod
    def _check_credential_ids(cls, v: list[int]) -> list[int]:
        if len(v) > SCAN_TARGET_MAX_CREDENTIALS:
            raise ValueError(f"Mỗi mục tiêu gắn tối đa {SCAN_TARGET_MAX_CREDENTIALS} bộ thông tin xác thực.")
        if len(set(v)) != len(v):
            raise ValueError("Mỗi bộ thông tin xác thực chỉ gắn một lần vào một mục tiêu.")
        return v

    @field_validator("run_at")
    @classmethod
    def _check_run_at(cls, v: datetime | None, info: ValidationInfo) -> datetime | None:
        kind = info.data.get("schedule_kind")
        if kind is None:  # schedule_kind đã có lỗi riêng
            return v
        if kind != "once":
            if v is not None:
                raise _only_one_schedule(kind, "thời điểm chạy một lần")
            return None
        if v is None:
            raise ValueError("Chưa nhập ngày và giờ chạy.")
        return v.replace(second=0, microsecond=0)

    @field_validator("starts_at")
    @classmethod
    def _check_starts_at(cls, v: datetime | None, info: ValidationInfo) -> datetime | None:
        kind = info.data.get("schedule_kind")
        if kind is None:
            return v
        if kind != "interval":
            if v is not None:
                raise _only_one_schedule(kind, "thời điểm bắt đầu của lịch lặp theo chu kỳ")
            return None
        if v is None:
            raise ValueError("Chưa nhập ngày và giờ bắt đầu.")
        return v.replace(second=0, microsecond=0)

    @field_validator("every_minutes")
    @classmethod
    def _check_every_minutes(cls, v: int | None, info: ValidationInfo) -> int | None:
        kind = info.data.get("schedule_kind")
        if kind is None:
            return v
        if kind != "interval":
            if v is not None:
                raise _only_one_schedule(kind, "chu kỳ lặp")
            return None
        if v is None:
            raise ValueError("Chưa nhập chu kỳ lặp.")
        if v < SCAN_INTERVAL_MIN_MINUTES:
            raise ValueError(f"Chu kỳ lặp ngắn nhất là {SCAN_INTERVAL_MIN_MINUTES} phút.")
        if v > SCAN_INTERVAL_MAX_MINUTES:
            raise ValueError(f"Chu kỳ lặp dài nhất là {SCAN_INTERVAL_MAX_MINUTES // 1440} ngày.")
        return v

    # Tự đọc từng cặp ở đây thay vì để Pydantic kiểm tra từng phần tử: lỗi của một phần tử sẽ mang
    # loc kết thúc bằng số thứ tự hoặc tên trường con, giao diện không biết đánh dấu ô nào.
    @field_validator("weekly", mode="before")
    @classmethod
    def _read_weekly(cls, v):
        if v is None:
            return None
        if not isinstance(v, list):
            raise ValueError("Lịch theo tuần phải là danh sách các cặp ngày và giờ.")
        slots = set()
        for item in v:
            weekday = item.get("weekday") if isinstance(item, dict) else None
            at = item.get("at_time") if isinstance(item, dict) else None
            if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
                raise ValueError("Lịch theo tuần: ngày phải là số từ 0 (thứ Hai) đến 6 (Chủ nhật).")
            match = _HH_MM_RE.fullmatch(at) if isinstance(at, str) else None
            if match is None:
                raise ValueError("Lịch theo tuần: giờ chạy phải viết dạng HH:MM, từ 00:00 đến 23:59.")
            slots.add((weekday, time(int(match.group(1)), int(match.group(2)))))
        return [{"weekday": weekday, "at_time": at} for weekday, at in sorted(slots)]

    @field_validator("weekly")
    @classmethod
    def _check_weekly(cls, v: list[WeeklySlot] | None, info: ValidationInfo) -> list[WeeklySlot] | None:
        kind = info.data.get("schedule_kind")
        if kind is None:
            return v
        if kind != "weekly":
            if v:
                raise _only_one_schedule(kind, "lịch theo tuần")
            return None
        if not v:
            raise ValueError("Lịch theo tuần cần ít nhất một ngày và một giờ chạy.")
        if len(v) > SCAN_WEEKLY_MAX_SLOTS:
            raise ValueError(f"Lịch theo tuần có tối đa {SCAN_WEEKLY_MAX_SLOTS} cặp ngày và giờ.")
        return v

    def schedule(self) -> scan_schedule.Schedule | None:
        """Lịch đã kiểm tra, ở dạng mà services/scan_schedule.py và services/scan_targets.py dùng."""
        if self.schedule_kind == "once":
            return scan_schedule.Once(self.run_at)
        if self.schedule_kind == "interval":
            return scan_schedule.Interval(self.starts_at, self.every_minutes)
        if self.schedule_kind == "weekly":
            return scan_schedule.Weekly(tuple((slot.weekday, slot.at_time) for slot in self.weekly))
        return None


class ScanTargetEnabledIn(BaseModel):
    enabled: StrictBool


class ScanCredentialBrief(OutModel):
    """Phần của một bộ thông tin xác thực mà người có scan.view hoặc scan.manage được thấy: đủ để
    biết mục tiêu dùng bộ nào. Tài khoản, thuật toán và mọi thứ khác của bộ không nằm ở đây."""
    id: int
    name: str
    kind: str


class ScanScheduleOut(BaseModel):
    kind: ScheduleKind
    run_at: datetime | None = None        # once
    starts_at: datetime | None = None     # interval
    every_minutes: int | None = None      # interval
    weekly: list[WeeklySlot] = []         # weekly


class ScanTargetOut(BaseModel):
    id: int
    name: str
    enabled: bool
    addresses: list[str]
    address_count: int                    # số địa chỉ sẽ dò, chưa trừ danh sách loại trừ
    credentials: list[ScanCredentialBrief]  # theo thứ tự thử
    schedule: ScanScheduleOut
    schedule_text: str                    # lịch viết thành câu, để hiện ở bảng
    next_run_at: datetime | None          # trống khi không có lịch, đang tắt, hoặc không còn lần nào
    last_run: "ScanRunBrief | None" = None  # phiên gần nhất của mục tiêu, do lịch hay do người bấm


class ScanExclusionIn(InModel):
    """Một dòng của danh sách loại trừ. Chỉ nhận IP, dải IP hoặc CIDR: lõi quét dừng cả phiên khi
    một tên máy trong danh sách loại trừ không phân giải được, nên không nhận tên máy từ đầu."""
    address: str = Field(max_length=255)
    note: str | None = Field(default=None, max_length=255)

    @field_validator("address")
    @classmethod
    def _check_address(cls, v: str) -> str:
        parsed = check_address(v)
        if parsed.kind == "hostname":
            raise ValueError("Danh sách loại trừ chỉ nhận địa chỉ IP, dải IP hoặc CIDR, không nhận tên máy. "
                             "Nhập địa chỉ IP của máy đó.")
        return parsed.text


class ScanExclusionOut(OutModel):
    id: int
    address: str
    note: str | None


# ---------- Phiên quét (NV-1.1.3) ----------

# running: đang chạy; stopping: đã có người bấm Dừng, phiên đang làm nốt máy dở dang;
# done / stopped / failed: giá trị của scan_run_end.result
ScanRunState = Literal["running", "stopping", "done", "stopped", "failed"]


class ScanRunBrief(BaseModel):
    id: int
    started_at: datetime
    state: ScanRunState


class ScanRunTargetOut(OutModel):
    id: int
    name: str


class ScanRunCounts(BaseModel):
    """Đếm từ scan_result, không lưu."""
    found: int = 0    # số máy trả lời
    deep: int = 0
    shallow: int = 0
    error: int = 0


class ScanRunOut(BaseModel):
    id: int
    target: ScanRunTargetOut
    scheduled_for: datetime | None      # có giá trị = phiên do lịch chạy
    requested_by: ActorOut | None       # có giá trị = phiên do người này bấm "Quét ngay"
    started_at: datetime
    finished_at: datetime | None
    state: ScanRunState
    message: str | None                 # câu của scan_run_end: lý do hỏng, bộ bị ngừng dùng, tên máy không phân giải được…
    address_count: int                  # số địa chỉ sẽ dò, đã trừ danh sách loại trừ
    counts: ScanRunCounts
    stop_requested_by: ActorOut | None
    stop_requested_at: datetime | None


class ScanRunPage(BaseModel):
    items: list[ScanRunOut]
    total: int


class ScanDeviceBrief(OutModel):
    id: int
    mac_address: str | None
    hostname: str | None
    device_type: str


class ScanResultOut(BaseModel):
    id: int
    ip_address: str
    outcome: Literal["deep", "shallow", "error"]
    protocol: str | None
    scanned_at: datetime
    message: str | None
    device: ScanDeviceBrief
    # Trạng thái HIỆN TẠI của thiết bị: đã gắn với một tài sản hay đang chờ xác nhận. `asset` chỉ
    # có khi người xem có quyền asset.view_all (mã và tên tài sản không thuộc quyền scan.view).
    link_state: Literal["linked", "pending"]
    asset: AssetRef | None = None
    # Trạng thái HIỆN TẠI của khóa máy chủ SSH của thiết bị (không phải lúc phiên chạy)
    ssh_key_approved: str | None
    ssh_key_pending: str | None


class ScanRunDetailOut(ScanRunOut):
    results: list[ScanResultOut]


class ScanSshKeyApproveIn(InModel):
    """Duyệt khóa máy chủ SSH đang chờ của một thiết bị. Gửi kèm đúng dấu vân tay đang nhìn thấy
    trên màn hình: nếu trong lúc đó một phiên quét đã thấy khóa khác thì server từ chối."""
    fingerprint: str = Field(min_length=1, max_length=120)


class ScanSshKeyOut(BaseModel):
    device_id: int
    fingerprint: str


# ---------- Thiết bị quét và tài sản (NV-1.1.3 đợt 2, NV-1.3.1) ----------

ScanDeviceState = Literal["pending", "linked"]


class ScanDeviceOut(BaseModel):
    """Một thiết bị do quét mạng phát hiện. IP, mức quét và thời điểm thấy lấy từ kết quả gần
    nhất (scan_result), không lưu ở thiết bị. Không có khóa máy chủ SSH ở đây."""
    id: int
    mac_address: str | None
    hostname: str | None
    device_type: str
    ip_address: str | None
    outcome: Literal["deep", "shallow", "error"] | None
    protocol: str | None
    last_seen: datetime | None
    last_run_id: int | None       # phiên có kết quả gần nhất (giao diện chỉ vẽ liên kết khi có scan.view)
    has_deep_data: bool           # đã từng quét sâu được: có dữ liệu để tạo tài sản đầy đủ
    state: ScanDeviceState
    pending_reason: str | None    # vì sao chưa gắn (khi state = pending)
    asset: AssetRef | None        # tài sản đã gắn (khi state = linked)
    matched_by: str | None        # serial / bios_uuid / mac / hostname / manual / created


class ScanDeviceCounts(BaseModel):
    pending: int = 0
    linked: int = 0


class ScanDevicePage(BaseModel):
    items: list[ScanDeviceOut]
    total: int                    # số thiết bị khớp bộ lọc đang dùng
    counts: ScanDeviceCounts      # số thiết bị ở từng trạng thái, không tính bộ lọc


class ScanDeviceDiskOut(OutModel):
    name: str | None
    model: str | None
    serial: str | None
    size_gb: float | None
    kind: str | None


class ScanDeviceNicOut(BaseModel):
    name: str | None
    mac: str | None
    ipv4: list[str]


class ScanDeviceSeenOut(BaseModel):
    """Một lần một phiên quét thấy thiết bị. Câu lý do của kết quả không nằm ở đây: nó nêu tên các
    bộ thông tin xác thực đã thử, thuộc quyền scan.view (xem ở trang phiên quét)."""
    run_id: int
    ip_address: str
    outcome: Literal["deep", "shallow", "error"]
    protocol: str | None
    scanned_at: datetime


class ScanDeviceDetailOut(ScanDeviceOut):
    """Thiết bị kèm dữ liệu quét sâu đã lưu (trống khi chưa quét sâu lần nào) và các lần thấy gần
    nhất. Phần mềm có thể tới hàng nghìn dòng nên lấy theo trang ở route riêng."""
    first_seen: datetime | None
    serial_number: str | None
    bios_uuid: str | None
    manufacturer: str | None
    model: str | None
    bios_version: str | None
    os_name: str | None
    os_version: str | None
    kernel: str | None
    cpu_model: str | None
    cpu_cores: int | None
    cpu_threads: int | None
    memory_mb: int | None
    disks: list[ScanDeviceDiskOut]
    nics: list[ScanDeviceNicOut]
    software_count: int
    seen: list[ScanDeviceSeenOut]
    seen_total: int


class ScanDeviceSoftwarePage(BaseModel):
    items: list[SoftwareOut]
    total: int


class ScanDeviceLinkedAsset(BaseModel):
    """Một tài sản đang gắn thiết bị quét: để hộp chọn tài sản biết tài sản nào không chọn được."""
    asset_id: int
    device_id: int
    device_name: str


class ScanCredentialTestIn(InModel):
    """Thử kết nối một bộ đã lưu tới một máy mẫu. `ssh_host_key` chỉ gửi ở lần gọi thứ hai của
    bộ SSH: dấu vân tay mà lần gọi đầu trả về và người dùng đã xác nhận."""
    host: str = Field(max_length=255)
    ssh_host_key: str | None = Field(default=None, max_length=120)

    @field_validator("host")
    @classmethod
    def _check_host(cls, v: str) -> str:
        parsed = check_address(v)
        if parsed.kind not in ("ip", "hostname"):
            raise ValueError("Thử kết nối cần một địa chỉ IP hoặc một tên máy, không nhận dải địa chỉ.")
        return parsed.text


class ScanCredentialTestOut(BaseModel):
    ok: bool
    message: str
    protocol: str
    seconds: float
    # Chỉ với bộ SSH: máy đích chưa có khóa máy chủ đã duyệt, chưa gửi bí mật. Giao diện hiện
    # `ssh_host_key` cho người dùng xác nhận rồi gọi lại kèm đúng dấu vân tay đó.
    needs_host_key_confirmation: bool = False
    ssh_host_key: str | None = None


# ---------- Module 3: phần mềm đã cài, lịch sử cài / gỡ, được phép / bị cấm (NV-3.1.5) ----------

# Khớp SOFTWARE_* trong models.py và SOFTWARE_ACTIONS trong static/app.js
SoftwareAction = Literal["install", "remove"]
# Khớp POLICY_* trong models.py và SOFTWARE_POLICIES trong static/app.js. "unclassified" không
# lưu trong database: đó là tên chưa có dòng software_policy.
SoftwarePolicyChoice = Literal["allowed", "banned", "unclassified"]


class SoftwareChangeOut(BaseModel):
    """Một dòng lịch sử: máy nào, phần mềm gì, cài hay gỡ, máy chủ phát hiện lúc nào."""
    id: int
    asset: AssetRef
    name: str
    version: str
    action: SoftwareAction
    detected_at: datetime


class SoftwareChangePage(BaseModel):
    items: list[SoftwareChangeOut]
    total: int


class SoftwareNameOut(BaseModel):
    """Một tên phần mềm đang cài trên ít nhất một tài sản."""
    name: str
    machines: int  # số tài sản đang cài
    versions: int  # số phiên bản khác nhau đang cài
    policy: SoftwarePolicyChoice


class SoftwareNamePage(BaseModel):
    items: list[SoftwareNameOut]
    total: int


class SoftwarePolicyIn(InModel):
    """Phân loại một tên phần mềm. `unclassified` là bỏ phân loại."""
    name: str = Field(max_length=255)
    policy: SoftwarePolicyChoice


class SoftwarePolicyOut(BaseModel):
    id: int | None  # trống khi tên vừa được bỏ phân loại
    name: str
    policy: SoftwarePolicyChoice
    machines: int


class SoftwarePolicyCounts(BaseModel):
    allowed: int
    banned: int


class SoftwarePolicyPage(BaseModel):
    items: list[SoftwarePolicyOut]
    total: int
    counts: SoftwarePolicyCounts


class SoftwareViolationOut(BaseModel):
    """Một phần mềm bị cấm đang cài trên một tài sản."""
    asset: AssetRef
    holder: str | None           # người hoặc nơi đang giữ máy
    name: str
    version: str
    detected_at: datetime | None  # lần gần nhất lịch sử ghi "cài"; trống = có từ lần kiểm kê đầu
    last_seen: datetime | None    # lần gần nhất thấy máy


class SoftwareViolationPage(BaseModel):
    items: list[SoftwareViolationOut]
    total: int
    machines: int  # số tài sản vi phạm (một máy có thể cài nhiều phần mềm bị cấm)


# ---------- Thông báo trong ứng dụng (NT-6) ----------

class NotificationOut(BaseModel):
    id: int
    kind: str
    message: str
    created_at: datetime
    read: bool
    asset: AssetRef | None


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    total: int
    unread: int  # số thông báo chưa đọc của tài khoản, không phụ thuộc bộ lọc
