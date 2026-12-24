"""Kiểm tra dữ liệu gửi lên (In) và định dạng dữ liệu trả về (Out)."""
import re
import unicodedata
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator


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
    # Serial máy tự báo khác serial người nhập: có thể đã gắn nhầm máy hoặc nhập sai serial
    serial_differs: bool
    software: list[SoftwareOut]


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


class AuditLogPage(BaseModel):
    items: list[AuditLogOut]
    total: int
