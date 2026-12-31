"""Các bảng dữ liệu."""
from datetime import datetime, time

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    Time, UniqueConstraint, func, text,
)
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from .database import Base
from .permissions import ROLE_ENDUSER, permissions_of

# Trạng thái vòng đời tài sản
READY = "ready"              # Sẵn sàng cấp phát
DEPLOYED = "deployed"        # Đang sử dụng
MAINTENANCE = "maintenance"  # Đang sửa chữa
BROKEN = "broken"            # Hỏng / Chờ thanh lý
ARCHIVED = "archived"        # Đã thanh lý
STATUSES = [READY, DEPLOYED, MAINTENANCE, BROKEN, ARCHIVED]

# Vai trò và quyền của tài khoản nằm ở app/permissions.py

# Trạng thái tài khoản
USER_ACTIVE = "active"      # Đăng nhập được
USER_PENDING = "pending"    # Mới đăng ký, chờ admin duyệt
USER_DISABLED = "disabled"  # Bị admin khóa


class Category(Base):
    __tablename__ = "category"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)


class Location(Base):
    __tablename__ = "location"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)


class Employee(Base):
    __tablename__ = "employee"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str | None] = mapped_column(String(150))
    department: Mapped[str | None] = mapped_column(String(100))


class User(Base):
    """Tài khoản đăng nhập. Tách khỏi Employee: nhân viên giữ tài sản chưa chắc có tài khoản."""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)  # luôn lưu chữ thường
    full_name: Mapped[str] = mapped_column(String(150))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default=ROLE_ENDUSER)
    status: Mapped[str] = mapped_column(String(20), default=USER_ACTIVE)
    # Hồ sơ nhân viên của người dùng tài khoản này (do admin nối). Vai trò Nhân viên
    # dựa vào đây để biết "tài sản của tôi" là tài sản nào. Mỗi nhân viên nối tối đa một tài khoản.
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employee.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))

    employee: Mapped[Employee | None] = relationship(lazy="joined")

    @property
    def permissions(self) -> list[str]:
        """Các quyền của tài khoản theo vai trò; giao diện dùng để ẩn/hiện nút."""
        return permissions_of(self.role)


class UserSession(Base):
    """Phiên đăng nhập. Chỉ lưu mã băm của token; token thật nằm trong cookie của trình duyệt."""

    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)

    user: Mapped[User] = relationship(lazy="joined")


class Manufacturer(Base):
    """Hãng sản xuất."""

    __tablename__ = "manufacturer"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)


class AssetModel(Base):
    """Dòng máy (model) của một hãng, xác định bằng cặp (hãng, tên model): hai hãng có thể
    đặt trùng tên model.

    Danh mục nằm ở đây chứ không nằm ở asset: biết model là biết danh mục (Latitude 5420
    luôn là Laptop), nên nếu ghi danh mục trên từng tài sản thì model_id sẽ quyết định một
    cột không khóa và bảng asset không còn đạt chuẩn BCNF."""

    __tablename__ = "asset_model"
    __table_args__ = (UniqueConstraint("manufacturer_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    manufacturer_id: Mapped[int] = mapped_column(ForeignKey("manufacturer.id"))
    name: Mapped[str] = mapped_column(String(100))
    category_id: Mapped[int | None] = mapped_column(ForeignKey("category.id"))

    manufacturer: Mapped[Manufacturer] = relationship(lazy="joined")
    category: Mapped[Category | None] = relationship(lazy="joined")


class Asset(Base):
    __tablename__ = "asset"

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_tag: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default=READY, index=True)
    serial_number: Mapped[str | None] = mapped_column(String(100), unique=True)
    # Hãng, model và danh mục không lưu ở đây, chỉ trỏ tới asset_model (xem AssetModel).
    # Người giữ cũng không lưu ở đây mà ở bảng asset_assignment (xem AssetAssignment).
    model_id: Mapped[int | None] = mapped_column(ForeignKey("asset_model.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=text("CURRENT_TIMESTAMP"), onupdate=func.now()
    )

    # --- Module 1 (Discovery & Inventory): do báo cáo của agent ghi vào (services/inventory.py),
    # không sửa qua form tài sản. hardware giữ CPU, RAM, ổ đĩa, card mạng, BIOS và serial/hãng/model
    # mà máy tự báo (có thể khác serial_number và model_id do người nhập ở trên).
    hostname: Mapped[str | None] = mapped_column(String(255))
    bios_uuid: Mapped[str | None] = mapped_column(String(100))
    mac_address: Mapped[str | None] = mapped_column(String(50))
    ip_address: Mapped[str | None] = mapped_column(String(50))
    os_name: Mapped[str | None] = mapped_column(String(150))
    os_version: Mapped[str | None] = mapped_column(String(100))
    hardware: Mapped[dict | None] = mapped_column(JSON)
    first_seen: Mapped[datetime | None] = mapped_column(DateTime)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime)

    asset_model: Mapped[AssetModel | None] = relationship(lazy="selectin")
    # Dòng "đang sử dụng" của tài sản, None khi chưa cấp phát. Gán None thì dòng bị xóa
    # (delete-orphan): thu hồi chỉ cần asset.assignment = None.
    assignment: Mapped["AssetAssignment | None"] = relationship(
        lazy="selectin", cascade="all, delete-orphan",
    )

    # API vẫn trả người giữ như trước; các giá trị này đọc qua asset_assignment
    @property
    def assigned_employee(self) -> Employee | None:
        return self.assignment.employee if self.assignment else None

    @property
    def assigned_location(self) -> Location | None:
        return self.assignment.location if self.assignment else None

    @property
    def assigned_at(self) -> datetime | None:
        return self.assignment.assigned_at if self.assignment else None

    # API vẫn trả hãng, model và danh mục như trước; các giá trị này đọc qua asset_model
    @property
    def manufacturer(self) -> str | None:
        return self.asset_model.manufacturer.name if self.asset_model else None

    @property
    def model(self) -> str | None:
        return self.asset_model.name if self.asset_model else None

    @property
    def category_id(self) -> int | None:
        return self.asset_model.category_id if self.asset_model else None

    @property
    def category(self) -> Category | None:
        return self.asset_model.category if self.asset_model else None


class AssetAssignment(Base):
    """Bảng "đang sử dụng": mỗi tài sản đang được cấp phát có đúng một dòng, cho biết tài sản
    đang giao cho nhân viên hay vị trí nào, từ lúc nào. Thu hồi thì xóa dòng; ai từng giữ máy
    thì xem ở custody_log.

    Giữ cùng lúc với asset.status: có dòng ở đây khi và chỉ khi status là "deployed". Chỉ
    services/custody.py ghi vào bảng này, và nó đổi hai thứ trong cùng một transaction."""

    __tablename__ = "asset_assignment"
    __table_args__ = (
        # Giao cho đúng một nơi: một nhân viên hoặc một vị trí
        CheckConstraint("(employee_id IS NULL) <> (location_id IS NULL)",
                        name="ck_asset_assignment_one_holder"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # unique: một tài sản chỉ có một người giữ tại một thời điểm
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"), unique=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employee.id"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    assigned_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))

    employee: Mapped[Employee | None] = relationship(lazy="joined")
    location: Mapped[Location | None] = relationship(lazy="joined")


class CustodyLog(Base):
    """Chuỗi lưu ký: mỗi thao tác trên tài sản ghi 1 dòng."""

    __tablename__ = "custody_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"), index=True)
    # create / update / checkout / checkin / status / agent_link / agent_unlink / scan_link / scan_unlink
    action: Mapped[str] = mapped_column(String(20))
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employee.id"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    note: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))  # tài khoản đã thao tác
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))

    employee: Mapped[Employee | None] = relationship(lazy="selectin")
    location: Mapped[Location | None] = relationship(lazy="selectin")
    actor: Mapped[User | None] = relationship(lazy="selectin")


# ---------- Module 1: quét qua agent ----------

# Trạng thái của agent
AGENT_ACTIVE = "active"    # được phép báo cáo
AGENT_REVOKED = "revoked"  # đã thu hồi, báo cáo bị từ chối


class EnrollmentCode(Base):
    """Mã kết nạp: agent mới dùng mã này một lần để đăng ký với server và nhận token riêng.

    Mã giữ nguyên văn để người quản lý agent sao chép lại khi cài thêm máy. Mã chỉ cho phép một
    máy đăng ký và gửi báo cáo (máy lạ vào danh sách chờ xác nhận), và thu hồi được bất cứ lúc
    nào. Token của agent thì khác: chỉ lưu mã băm."""

    __tablename__ = "enrollment_code"
    __table_args__ = {"sqlite_autoincrement": True}  # audit_log.object_id trỏ về đây

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150))  # tên gợi nhớ, ví dụ "Đợt cài phòng Kế toán"
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)  # dùng để tra mã lúc kết nạp
    # Mã đầy đủ. Trống ở các mã tạo trước khi có cột này (khi đó server chỉ lưu mã băm).
    code: Mapped[str | None] = mapped_column(String(64))
    hint: Mapped[str] = mapped_column(String(12))   # vài ký tự đầu của mã, để nhận ra mã nào
    created_by_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)  # có giá trị = đã thu hồi

    created_by: Mapped[User] = relationship(lazy="joined")


class Agent(Base):
    """Một bản agent đã kết nạp trên một máy, kèm báo cáo gần nhất của nó.

    Dòng này là dữ liệu của NGUỒN (máy tự báo gì); dòng asset là bản đã hợp nhất. Agent chưa
    gắn với tài sản nào (asset_id trống) là máy đang chờ người xác nhận."""

    __tablename__ = "agent"
    __table_args__ = {"sqlite_autoincrement": True}  # audit_log.object_id trỏ về đây

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)  # SHA-256 của token agent
    status: Mapped[str] = mapped_column(String(20), default=AGENT_ACTIVE, index=True)
    enrollment_code_id: Mapped[int] = mapped_column(ForeignKey("enrollment_code.id"), index=True)
    # unique: mỗi tài sản gắn với nhiều nhất một agent. Thu hồi agent thì bỏ gắn.
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("asset.id"), unique=True)
    hostname: Mapped[str | None] = mapped_column(String(255))
    platform: Mapped[str | None] = mapped_column(String(50))       # windows / linux / macos
    agent_version: Mapped[str | None] = mapped_column(String(20))
    remote_ip: Mapped[str | None] = mapped_column(String(50))      # địa chỉ server nhìn thấy
    enrolled_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime)   # lần báo cáo gần nhất
    matched_by: Mapped[str | None] = mapped_column(String(20))     # serial / bios_uuid / mac / hostname / manual / created
    pending_reason: Mapped[str | None] = mapped_column(String(500))  # vì sao chưa tự gắn được
    # Báo cáo gần nhất, đã qua kiểm tra của AgentReportIn. Danh sách phần mềm tách riêng và
    # deferred vì có thể tới vài nghìn dòng: màn danh sách agent không bao giờ tải nó.
    report: Mapped[dict | None] = mapped_column(JSON)
    software: Mapped[list | None] = deferred(mapped_column(JSON))

    asset: Mapped[Asset | None] = relationship(lazy="joined")
    enrollment_code: Mapped[EnrollmentCode] = relationship(lazy="joined")

    def _reported(self, key: str):
        return (self.report or {}).get(key)

    # Vài giá trị trong báo cáo, để người xử lý máy chờ xác nhận biết đó là máy nào
    @property
    def serial_number(self) -> str | None:
        return self._reported("serial_number")

    @property
    def manufacturer(self) -> str | None:
        return self._reported("manufacturer")

    @property
    def model(self) -> str | None:
        return self._reported("model")

    @property
    def os_name(self) -> str | None:
        return self._reported("os_name")

    @property
    def ip_address(self) -> str | None:
        return self._reported("ip_address")

    @property
    def mac_address(self) -> str | None:
        return self._reported("mac_address")

    @property
    def software_count(self) -> int | None:
        return self._reported("software_count")


class AssetSoftware(Base):
    """Phần mềm đang cài trên một tài sản, theo báo cáo gần nhất. Ngoài id, cả ba cột hợp
    thành khóa: không có cột nào (như nhà phát hành) phụ thuộc riêng vào tên phần mềm.

    Không đặt ràng buộc unique trong database: MySQL so chuỗi không phân biệt hoa thường và
    dấu, nên hai tên chỉ khác nhau ở dấu sẽ bị coi là trùng và làm hỏng cả báo cáo. Việc
    không lặp dòng do _sync_software trong services/inventory.py bảo đảm."""

    __tablename__ = "asset_software"

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    version: Mapped[str] = mapped_column(String(100), default="")  # "" = không rõ phiên bản


# Một dòng lịch sử phần mềm là máy vừa có thêm hay vừa mất một phần mềm (asset_software_change.action)
SOFTWARE_INSTALL = "install"
SOFTWARE_REMOVE = "remove"


class AssetSoftwareChange(Base):
    """Lịch sử phần mềm của một tài sản: mỗi dòng là một lần máy chủ thấy một phần mềm (tên,
    phiên bản) vừa xuất hiện hoặc vừa biến mất so với lần kiểm kê trước. Chỉ ghi qua
    services/software_watch.py, và chỉ thêm dòng (không sửa).

    Khóa ứng viên: id. Ngoài id không cột nào quyết định cột khác: cùng một phần mềm có thể
    được cài, gỡ rồi cài lại trên cùng một máy, nên cả năm cột còn lại mới xác định một dòng.
    Không đặt unique trên năm cột đó vì cùng lý do với asset_software (MySQL coi hai tên chỉ
    khác dấu là trùng). Đổi phiên bản là một dòng `remove` của bản cũ và một dòng `install` của
    bản mới, cùng thời điểm."""

    __tablename__ = "asset_software_change"
    __table_args__ = (Index("ix_asset_software_change_asset", "asset_id", "detected_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"))
    name: Mapped[str] = mapped_column(String(255))
    version: Mapped[str] = mapped_column(String(100), default="")  # "" = không rõ phiên bản
    action: Mapped[str] = mapped_column(String(10))  # install / remove
    # Lúc máy chủ nhận báo cáo (hoặc kết quả quét) cho thấy thay đổi, không phải lúc cài trên máy
    detected_at: Mapped[datetime] = mapped_column(DateTime, index=True)

    asset: Mapped[Asset] = relationship()


# Phân loại của một tên phần mềm (software_policy.policy). "Chưa phân loại" là không có dòng.
POLICY_ALLOWED = "allowed"
POLICY_BANNED = "banned"


class SoftwarePolicy(Base):
    """Một tên phần mềm đã được phân loại là được phép hoặc bị cấm (NV-3.1.5). Tên là tên máy
    báo về, so không phân biệt hoa thường và áp cho mọi phiên bản; chưa có danh mục phần mềm
    chuẩn hóa (NV-3.1.1) nên chưa gộp được các tên khác nhau của cùng một phần mềm.

    Khóa ứng viên: id; name. Không có dòng nghĩa là "chưa phân loại", nên trạng thái đó không
    lưu. Ai đổi và lúc nào nằm ở audit_log (object_type = "software_policy")."""

    __tablename__ = "software_policy"
    __table_args__ = {"sqlite_autoincrement": True}  # audit_log.object_id trỏ về đây

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    policy: Mapped[str] = mapped_column(String(10))  # allowed / banned


# Loại thông báo (notification.kind). Ai nhận loại nào nằm ở services/notifications.py.
NOTIFY_BANNED_FOUND = "software_banned_found"    # một máy vừa có phần mềm bị cấm
NOTIFY_BANNED_MARKED = "software_banned_marked"  # một phần mềm đang cài vừa bị đánh dấu cấm


class Notification(Base):
    """Một thông báo trong ứng dụng (NT-6): một sự kiện đã xảy ra, kèm câu mô tả chụp tại lúc
    đó. Thông báo không gắn sẵn với người nhận: ai có quyền ứng với `kind` thì thấy nó
    (services/notifications.py), còn ai đã đọc nằm ở notification_read.

    Khóa ứng viên: id."""

    __tablename__ = "notification"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    message: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)  # giờ máy chủ, do Python đặt

    about_asset: Mapped["NotificationAsset | None"] = relationship(
        back_populates="notification", uselist=False, cascade="all, delete-orphan", lazy="joined")


class NotificationAsset(Base):
    """Tài sản mà một thông báo nói tới, 1:1 với notification: có dòng nghĩa là thông báo đó về
    một tài sản cụ thể (bấm vào thì mở tài sản đó).

    Khóa ứng viên: notification_id."""

    __tablename__ = "notification_asset"

    notification_id: Mapped[int] = mapped_column(ForeignKey("notification.id"), primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"), index=True)

    notification: Mapped[Notification] = relationship(back_populates="about_asset")
    asset: Mapped[Asset] = relationship(lazy="joined")


class NotificationRead(Base):
    """Một tài khoản đã đọc một thông báo. Bảng trung gian của quan hệ n-n giữa notification và
    user: có dòng nghĩa là đã đọc. Xóa tài khoản thì xóa luôn các dòng của nó (routes/auth.py).

    Khóa ứng viên: id; (notification_id, user_id)."""

    __tablename__ = "notification_read"
    __table_args__ = (UniqueConstraint("notification_id", "user_id", name="uq_notification_read"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    notification_id: Mapped[int] = mapped_column(ForeignKey("notification.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    read_at: Mapped[datetime] = mapped_column(DateTime)


# ---------- Module 1: quét không cần agent (FR-1.1) ----------
# 31 bảng theo TaiLieuThietKeBangQuet.md (29 bảng ban đầu và hai bảng khóa máy chủ SSH). Mọi bảng đều hẹp và đạt BCNF: không cột danh sách, không
# JSON, không lưu giá trị suy ra được. Cột chỉ đúng cho một loại dòng nằm ở bảng con 1:1 (khóa chính
# trùng khóa ngoại): có dòng nghĩa là có thông tin đó. Dòng 1:1 thì sửa tại chỗ, không thay bằng đối
# tượng mới (SQLAlchemy INSERT trước DELETE và vướng khóa chính).
# scan_device_link và scan_device_pending do services/scan_merge.py và routes/scan_devices.py ghi:
# mỗi thiết bị quét có đúng một trong hai dòng.

# Loại của một bộ thông tin xác thực (scan_credential.kind)
CRED_WINRM = "winrm"        # tài khoản Windows, đăng nhập qua WinRM
CRED_SSH = "ssh"            # tài khoản SSH: mật khẩu hoặc khóa riêng
CRED_SNMP_V2C = "snmp_v2c"  # chuỗi community
CRED_SNMP_V3 = "snmp_v3"    # security name + mật khẩu xác thực (+ mật khẩu mã hóa)
CRED_KINDS = [CRED_WINRM, CRED_SSH, CRED_SNMP_V2C, CRED_SNMP_V3]
# Loại có tài khoản (dòng scan_credential_account); snmp_v2c thì không
CRED_KINDS_WITH_ACCOUNT = [CRED_WINRM, CRED_SSH, CRED_SNMP_V3]

# Đối tượng và hành động của nhật ký kiểm toán (audit_log.object_type / action)
AUDIT_SCAN_CREDENTIAL = "scan_credential"
AUDIT_SCAN_TARGET = "scan_target"
AUDIT_SCAN_EXCLUSION = "scan_exclusion"
AUDIT_SCAN_DEVICE = "scan_device"  # duyệt khóa máy chủ SSH của một thiết bị quét
AUDIT_SOFTWARE_POLICY = "software_policy"  # phân loại một tên phần mềm: được phép / bị cấm
AUDIT_AGENT = "agent"                      # thu hồi một agent
AUDIT_ENROLLMENT_CODE = "enrollment_code"  # thu hồi một mã kết nạp
AUDIT_CREATE = "create"
AUDIT_VIEW = "view"
AUDIT_UPDATE = "update"
AUDIT_DELETE = "delete"
AUDIT_TEST = "test"  # thử kết nối, kèm một dòng scan_credential_test
AUDIT_USE = "use"    # một phiên quét dùng bộ thông tin xác thực
AUDIT_REVOKE = "revoke"  # thu hồi agent hoặc mã kết nạp (NV-1.2.1)

# Kết quả của một phiên quét đã kết thúc (scan_run_end.result)
RUN_DONE = "done"
RUN_STOPPED = "stopped"  # có người bấm Dừng
RUN_FAILED = "failed"    # không chạy được tới cuối; lý do ở scan_run_end.message
# Mức quét được của một máy trong một phiên (scan_result.outcome)
RESULT_DEEP = "deep"
RESULT_SHALLOW = "shallow"
RESULT_ERROR = "error"


# ----- 1. Thông tin xác thực (NV-1.1.1) -----

class ScanCredential(Base):
    """Một bộ thông tin xác thực dùng để đăng nhập khi quét. Dòng này chỉ giữ tên và loại; giá trị
    bí mật, tài khoản và tham số SNMP v3 nằm ở ba bảng con 1:1 bên dưới.

    Không có created_at / updated_at: ai làm gì, lúc nào nằm ở audit_log. Không có cột cổng: dùng
    cổng mặc định của giao thức."""

    __tablename__ = "scan_credential"
    # audit_log.object_id trỏ về đây mà không có khóa ngoại, nên id của dòng đã xóa không được
    # cấp lại cho dòng mới (mặc định SQLite dùng lại id lớn nhất vừa xóa).
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)  # tên gợi nhớ
    kind: Mapped[str] = mapped_column(String(20))                # winrm / ssh / snmp_v2c / snmp_v3

    # Xóa bộ thì xóa luôn ba dòng con. Gán None cho account / snmp_v3 cũng xóa dòng đó
    # (khi đổi loại); muốn sửa thì sửa thuộc tính của dòng đang có.
    # secret chỉ nạp khi có code đọc tới (lazy mặc định): danh sách và chi tiết không bao giờ tải bản mã.
    secret: Mapped["ScanCredentialSecret | None"] = relationship(cascade="all, delete-orphan")
    account: Mapped["ScanCredentialAccount | None"] = relationship(
        lazy="selectin", cascade="all, delete-orphan",
    )
    snmp_v3: Mapped["ScanCredentialSnmpV3 | None"] = relationship(
        lazy="selectin", cascade="all, delete-orphan",
    )

    # Cho API: các giá trị không bí mật đọc qua bảng con
    @property
    def username(self) -> str | None:
        return self.account.username if self.account else None

    @property
    def auth_protocol(self) -> str | None:
        return self.snmp_v3.auth_protocol if self.snmp_v3 else None

    @property
    def priv_protocol(self) -> str | None:
        return self.snmp_v3.priv_protocol if self.snmp_v3 else None


class ScanCredentialSecret(Base):
    """Giá trị bí mật của một bộ, đã mã hóa (services/scan_secrets.py). Không route nào trả cột
    này ra ngoài, kể cả ở dạng bản mã."""

    __tablename__ = "scan_credential_secret"

    credential_id: Mapped[int] = mapped_column(ForeignKey("scan_credential.id"), primary_key=True)
    # "v1:" + base64(nonce 12 byte + bản mã AES-256-GCM). Bản rõ là JSON các giá trị bí mật của loại.
    ciphertext: Mapped[str] = mapped_column(Text)


class ScanCredentialAccount(Base):
    """Tài khoản đăng nhập của bộ. Có dòng khi loại là winrm, ssh hoặc snmp_v3 (security name)."""

    __tablename__ = "scan_credential_account"

    credential_id: Mapped[int] = mapped_column(ForeignKey("scan_credential.id"), primary_key=True)
    username: Mapped[str] = mapped_column(String(150))


class ScanCredentialSnmpV3(Base):
    """Thuật toán của một bộ SNMP v3. Chỉ có dòng khi loại là snmp_v3."""

    __tablename__ = "scan_credential_snmp_v3"

    credential_id: Mapped[int] = mapped_column(ForeignKey("scan_credential.id"), primary_key=True)
    auth_protocol: Mapped[str] = mapped_column(String(10))         # SHA / SHA256 / MD5
    priv_protocol: Mapped[str | None] = mapped_column(String(10))  # AES / DES; trống = không mã hóa


# ----- 2. Nhật ký kiểm toán -----

class AuditLog(Base):
    """Nhật ký kiểm toán: ai (hoặc hệ thống) làm gì với đối tượng nào, lúc nào, từ địa chỉ nào.
    Chỉ ghi qua services/audit.py và không có route sửa hay xóa.

    object_id cố ý không có khóa ngoại: dòng nhật ký phải còn lại sau khi đối tượng bị xóa. Tên
    của đối tượng không chụp lại ở đây mà nằm ở audit_log_change (field = "name")."""

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_object", "object_type", "object_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)  # giờ máy chủ, do services/audit.py đặt
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))  # trống = hệ thống
    actor_ip: Mapped[str | None] = mapped_column(String(45))
    object_type: Mapped[str] = mapped_column(String(30))  # một trong các hằng AUDIT_* chỉ loại đối tượng
    object_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(20))       # create / view / update / delete / test / use / revoke

    actor: Mapped[User | None] = relationship(lazy="selectin")
    changes: Mapped[list["AuditLogChange"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="AuditLogChange.field",
    )


class AuditLogChange(Base):
    """Một trường bị đổi trong một dòng nhật ký: giá trị trước và sau. Tạo ghi trống → X, xóa
    ghi X → trống. Trường bí mật chỉ ghi field = "secret" với hai giá trị trống: giá trị bí mật
    không bao giờ nằm ở đây."""

    __tablename__ = "audit_log_change"

    audit_log_id: Mapped[int] = mapped_column(ForeignKey("audit_log.id"), primary_key=True)
    field: Mapped[str] = mapped_column(String(50), primary_key=True)
    old_value: Mapped[str | None] = mapped_column(String(255))
    new_value: Mapped[str | None] = mapped_column(String(255))


class ScanCredentialTest(Base):
    """Kết quả một lần thử kết nối bằng một bộ thông tin xác thực: 1:1 với dòng audit_log có
    action = test."""

    __tablename__ = "scan_credential_test"

    audit_log_id: Mapped[int] = mapped_column(ForeignKey("audit_log.id"), primary_key=True)
    host: Mapped[str] = mapped_column(String(255))  # máy mẫu đã thử
    succeeded: Mapped[bool] = mapped_column(Boolean)
    message: Mapped[str | None] = mapped_column(String(500))


# ----- 3. Mục tiêu, loại trừ, lịch (NV-1.1.2) -----

class ScanTarget(Base):
    """Mục tiêu quét: một nhóm địa chỉ kèm các bộ thông tin xác thực sẽ thử và lịch chạy. Giao
    thức không lưu: suy ra từ loại của các bộ đã gắn."""

    __tablename__ = "scan_target"
    __table_args__ = {"sqlite_autoincrement": True}  # audit_log.object_id trỏ về đây

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # tắt = không chạy theo lịch

    # Các dòng con, đều thuộc về mục tiêu: xóa mục tiêu thì xóa luôn chúng. Phiên quét (scan_run)
    # cố ý không có quan hệ ở đây: mục tiêu đã có phiên thì không xóa được.
    # Hai bảng có khóa chính ghép (địa chỉ, lịch theo tuần): thêm bớt từng dòng, đừng gán một
    # danh sách đối tượng mới cho những dòng đang có, vì SQLAlchemy INSERT trước khi DELETE.
    addresses: Mapped[list["ScanTargetAddress"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan",
    )
    # Các bộ thông tin xác thực theo thứ tự thử. Bảng này có hai unique (target_id, position) và
    # (target_id, credential_id): đổi thứ tự hay thay danh sách thì xóa hết dòng cũ, flush, rồi
    # mới thêm dòng mới (services/scan_targets.set_credentials).
    credential_links: Mapped[list["ScanTargetCredential"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="ScanTargetCredential.position",
    )
    # Nhiều nhất một trong ba kiểu lịch có dòng (services/scan_targets.set_schedule bảo đảm).
    # Hai dòng 1:1 thì sửa tại chỗ; gán None là xóa dòng.
    schedule_once: Mapped["ScanScheduleOnce | None"] = relationship(
        lazy="selectin", cascade="all, delete-orphan",
    )
    schedule_interval: Mapped["ScanScheduleInterval | None"] = relationship(
        lazy="selectin", cascade="all, delete-orphan",
    )
    schedule_weekly: Mapped[list["ScanScheduleWeekly"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan",
        order_by="(ScanScheduleWeekly.weekday, ScanScheduleWeekly.at_time)",
    )


class ScanTargetAddress(Base):
    """Một địa chỉ của mục tiêu: một CIDR, một dải a-b, một IP hoặc một tên máy. Kiểu địa chỉ
    nhận ra từ chính chuỗi, không lưu."""

    __tablename__ = "scan_target_address"

    target_id: Mapped[int] = mapped_column(ForeignKey("scan_target.id"), primary_key=True)
    address: Mapped[str] = mapped_column(String(255), primary_key=True)


class ScanTargetCredential(Base):
    """Bảng trung gian n-n giữa mục tiêu và bộ thông tin xác thực; position là thứ tự thử.
    Còn dòng ở đây trỏ tới một bộ thì bộ đó không xóa được."""

    __tablename__ = "scan_target_credential"
    __table_args__ = (
        UniqueConstraint("target_id", "credential_id"),
        UniqueConstraint("target_id", "position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("scan_target.id"))
    credential_id: Mapped[int] = mapped_column(ForeignKey("scan_credential.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)

    # Chỉ để đọc tên và loại của bộ; không cascade về phía scan_credential
    credential: Mapped["ScanCredential"] = relationship(lazy="joined")


class ScanExclusion(Base):
    """Địa chỉ không được quét, áp cho mọi mục tiêu."""

    __tablename__ = "scan_exclusion"
    __table_args__ = {"sqlite_autoincrement": True}  # audit_log.object_id trỏ về đây

    id: Mapped[int] = mapped_column(primary_key=True)
    address: Mapped[str] = mapped_column(String(100), unique=True)
    note: Mapped[str | None] = mapped_column(String(255))


# Một mục tiêu có nhiều nhất một kiểu lịch (API bảo đảm). Không có dòng ở bảng lịch nào thì chỉ
# chạy khi có người bấm "Quét ngay". Lần chạy kế tiếp tính từ bảng lịch, không lưu.

class ScanScheduleOnce(Base):
    """Lịch chạy một lần."""

    __tablename__ = "scan_schedule_once"

    target_id: Mapped[int] = mapped_column(ForeignKey("scan_target.id"), primary_key=True)
    run_at: Mapped[datetime] = mapped_column(DateTime)


class ScanScheduleInterval(Base):
    """Lịch lặp theo chu kỳ, tính từ starts_at."""

    __tablename__ = "scan_schedule_interval"

    target_id: Mapped[int] = mapped_column(ForeignKey("scan_target.id"), primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    every_minutes: Mapped[int] = mapped_column(Integer)


class ScanScheduleWeekly(Base):
    """Lịch theo tuần: mỗi dòng là một giờ chạy trong một ngày của tuần."""

    __tablename__ = "scan_schedule_weekly"

    target_id: Mapped[int] = mapped_column(ForeignKey("scan_target.id"), primary_key=True)
    weekday: Mapped[int] = mapped_column(Integer, primary_key=True)  # 0 = thứ Hai … 6 = Chủ nhật
    at_time: Mapped[time] = mapped_column(Time, primary_key=True)


# ----- 4. Phiên quét (NV-1.1.3) -----

class ScanRun(Base):
    """Một phiên quét của một mục tiêu. Phiên đang chạy là phiên chưa có dòng scan_run_end. Số
    máy thấy được, quét sâu được, lỗi thì đếm từ scan_result, không lưu."""

    __tablename__ = "scan_run"
    __table_args__ = (
        # Chống chạy trùng một lần chạy theo lịch
        UniqueConstraint("target_id", "scheduled_for"),
        # Phiên do lịch chạy hoặc do một người bấm "Quét ngay": đúng một trong hai
        CheckConstraint("(scheduled_for IS NULL) <> (requested_by_id IS NULL)",
                        name="ck_scan_run_one_trigger"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("scan_target.id"))
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime)
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime)
    # Số địa chỉ sẽ dò sau khi trừ danh sách loại trừ; lưu vì danh sách loại trừ có thể đổi sau đó
    address_count: Mapped[int] = mapped_column(Integer)
    # Luồng quét cập nhật định kỳ; phiên đang chạy mà giá trị này cũ quá vài phút là phiên đã chết
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime)

    # Chỉ để đọc. Dòng scan_run_stop / scan_run_end được thêm thẳng bằng db.add, không gán qua đây.
    target: Mapped["ScanTarget"] = relationship()
    requested_by: Mapped[User | None] = relationship()
    stop: Mapped["ScanRunStop | None"] = relationship(viewonly=True)
    end: Mapped["ScanRunEnd | None"] = relationship(viewonly=True)


class ScanRunStop(Base):
    """Có dòng nghĩa là đã có người bấm Dừng phiên này."""

    __tablename__ = "scan_run_stop"

    run_id: Mapped[int] = mapped_column(ForeignKey("scan_run.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    requested_at: Mapped[datetime] = mapped_column(DateTime)

    user: Mapped[User] = relationship()


class ScanRunEnd(Base):
    """Có dòng nghĩa là phiên đã kết thúc."""

    __tablename__ = "scan_run_end"

    run_id: Mapped[int] = mapped_column(ForeignKey("scan_run.id"), primary_key=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime)
    result: Mapped[str] = mapped_column(String(10))  # done / stopped / failed
    message: Mapped[str | None] = mapped_column(String(500))


# ----- 5. Thiết bị phát hiện và kết quả -----

class ScanDevice(Base):
    """Một thiết bị do quét mạng phát hiện. Là dòng của NGUỒN, giống agent: tồn tại qua các
    phiên. mac_address dùng để nhận ra cùng một thiết bị ở phiên sau. IP gần nhất, lần thấy đầu
    và gần nhất suy ra từ scan_result, không lưu."""

    __tablename__ = "scan_device"

    id: Mapped[int] = mapped_column(primary_key=True)
    mac_address: Mapped[str | None] = mapped_column(String(50), unique=True)  # nhiều dòng trống được
    hostname: Mapped[str | None] = mapped_column(String(255))
    # windows / linux / macos / network / printer / ups / unknown
    device_type: Mapped[str] = mapped_column(String(20))

    # Không route nào xóa scan_device: audit_log.object_id trỏ về đây mà không có khóa ngoại, và
    # SQLite có thể cấp lại id của dòng đã xóa. Ai thêm route xóa thì phải xử lý việc đó trước.
    #
    # Các dòng 1:1: sửa thuộc tính của dòng đang có, đừng thay bằng đối tượng mới (SQLAlchemy
    # INSERT trước khi DELETE và vướng khóa chính). Gán None là xóa dòng.
    pending: Mapped["ScanDevicePending | None"] = relationship(cascade="all, delete-orphan")
    link: Mapped["ScanDeviceLink | None"] = relationship(cascade="all, delete-orphan")
    ssh_key: Mapped["ScanDeviceSshKey | None"] = relationship(cascade="all, delete-orphan")
    ssh_key_seen: Mapped["ScanDeviceSshKeySeen | None"] = relationship(cascade="all, delete-orphan")
    identity: Mapped["ScanDeviceIdentity | None"] = relationship(cascade="all, delete-orphan")
    os: Mapped["ScanDeviceOs | None"] = relationship(cascade="all, delete-orphan")
    compute: Mapped["ScanDeviceCompute | None"] = relationship(cascade="all, delete-orphan")
    # Đĩa và card mạng: thêm bớt từng dòng theo phần thay đổi (services/scan_results.py).
    # Phần mềm cố ý không có quan hệ: một máy có hàng nghìn dòng, chỉ đọc khi cần so.
    disks: Mapped[list["ScanDeviceDisk"]] = relationship(cascade="all, delete-orphan")
    nics: Mapped[list["ScanDeviceNic"]] = relationship(cascade="all, delete-orphan")


# Mỗi thiết bị có đúng một trong hai dòng scan_device_link / scan_device_pending (code bảo đảm).

class ScanDeviceLink(Base):
    """Thiết bị đã gắn với một tài sản. Mỗi tài sản gắn nhiều nhất một thiết bị quét."""

    __tablename__ = "scan_device_link"

    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"), unique=True)
    matched_by: Mapped[str] = mapped_column(String(20))


class ScanDevicePending(Base):
    """Thiết bị đang chờ người xác nhận, kèm lý do chưa tự gắn được."""

    __tablename__ = "scan_device_pending"

    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), primary_key=True)
    reason: Mapped[str] = mapped_column(String(500))


class ScanDeviceHold(Base):
    """Thiết bị mà một người đã bấm "Bỏ gắn": phiên quét không được tự gắn lại (bổ sung đã duyệt
    30/12/2026). Có dòng nghĩa là đang giữ; ai bỏ gắn và lúc nào đã có ở custody_log (scan_unlink)
    nên không lặp lại ở đây. Dòng chỉ tồn tại khi thiết bị đang chờ xác nhận: route bỏ gắn thêm,
    gắn bằng tay và tạo tài sản xóa, phiên quét chỉ đọc."""

    __tablename__ = "scan_device_hold"

    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), primary_key=True)


# Khóa máy chủ SSH (bổ sung đã duyệt 24/12/2026). Phiên quét chỉ gửi bí mật SSH cho máy đưa ra
# đúng khóa đã duyệt; máy chưa có khóa đã duyệt thì không nhận bí mật nào.

class ScanDeviceSshKey(Base):
    """Dấu vân tay khóa máy chủ SSH đã được một người có quyền duyệt. Mỗi thiết bị nhiều nhất một."""

    __tablename__ = "scan_device_ssh_key"

    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(120))  # dạng "ssh-ed25519 SHA256:…"


class ScanDeviceSshKeySeen(Base):
    """Dấu vân tay vừa thấy ở lần quét gần nhất và đang chờ duyệt: máy mới, hoặc khác khóa đã
    duyệt. Thấy lại đúng khóa đã duyệt thì dòng này bị xóa."""

    __tablename__ = "scan_device_ssh_key_seen"

    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(120))


class ScanResult(Base):
    """Bảng trung gian n-n giữa phiên quét và thiết bị: phiên này thấy thiết bị này ở địa chỉ
    nào, kết quả ra sao. Không trỏ tới scan_credential: tên bộ đã thử nằm trong message."""

    __tablename__ = "scan_result"
    __table_args__ = (
        UniqueConstraint("run_id", "device_id"),
        UniqueConstraint("run_id", "ip_address"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("scan_run.id"))
    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), index=True)
    ip_address: Mapped[str] = mapped_column(String(45))
    outcome: Mapped[str] = mapped_column(String(10))            # deep / shallow / error
    protocol: Mapped[str | None] = mapped_column(String(10))    # giao thức đã quét sâu được
    scanned_at: Mapped[datetime] = mapped_column(DateTime)

    device: Mapped["ScanDevice"] = relationship()
    # Dòng 1:1: sửa note.message tại chỗ; gán None là xóa dòng
    note: Mapped["ScanResultMessage | None"] = relationship(cascade="all, delete-orphan")


class ScanResultMessage(Base):
    """Vì sao một máy chưa quét sâu được hoặc bị lỗi. Chỉ có dòng trong hai trường hợp đó."""

    __tablename__ = "scan_result_message"

    result_id: Mapped[int] = mapped_column(ForeignKey("scan_result.id"), primary_key=True)
    message: Mapped[str] = mapped_column(String(500))


# ----- 6. Dữ liệu quét sâu -----
# Cùng nội dung và độ dài với báo cáo của agent (AgentReportIn / DiskIn / NicIn / SoftwareIn trong
# schemas.py), nhưng tách thành bảng thay vì JSON. Máy không báo được giá trị nào thì cột đó trống.

class ScanDeviceIdentity(Base):
    """Định danh máy tự báo. manufacturer / model là chuỗi máy báo, không trỏ sang bảng
    manufacturer / asset_model."""

    __tablename__ = "scan_device_identity"

    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), primary_key=True)
    serial_number: Mapped[str | None] = mapped_column(String(100))
    bios_uuid: Mapped[str | None] = mapped_column(String(100))
    manufacturer: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(100))
    bios_version: Mapped[str | None] = mapped_column(String(100))


class ScanDeviceOs(Base):
    __tablename__ = "scan_device_os"

    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), primary_key=True)
    os_name: Mapped[str | None] = mapped_column(String(150))
    os_version: Mapped[str | None] = mapped_column(String(100))
    kernel: Mapped[str | None] = mapped_column(String(100))


class ScanDeviceCompute(Base):
    __tablename__ = "scan_device_compute"

    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), primary_key=True)
    cpu_model: Mapped[str | None] = mapped_column(String(200))
    cpu_cores: Mapped[int | None] = mapped_column(Integer)
    cpu_threads: Mapped[int | None] = mapped_column(Integer)
    memory_mb: Mapped[int | None] = mapped_column(Integer)


class ScanDeviceDisk(Base):
    __tablename__ = "scan_device_disk"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), index=True)
    name: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(200))
    serial: Mapped[str | None] = mapped_column(String(100))
    size_gb: Mapped[float | None] = mapped_column(Float)
    kind: Mapped[str | None] = mapped_column(String(20))  # ssd / hdd / ...


class ScanDeviceNic(Base):
    __tablename__ = "scan_device_nic"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), index=True)
    name: Mapped[str | None] = mapped_column(String(100))
    mac: Mapped[str | None] = mapped_column(String(50))

    # Khóa chính ghép (nic_id, ipv4): thêm bớt từng dòng, đừng gán một danh sách mới
    addresses: Mapped[list["ScanDeviceNicAddress"]] = relationship(cascade="all, delete-orphan")


class ScanDeviceNicAddress(Base):
    """Một địa chỉ IPv4 của một card mạng."""

    __tablename__ = "scan_device_nic_address"

    nic_id: Mapped[int] = mapped_column(ForeignKey("scan_device_nic.id"), primary_key=True)
    ipv4: Mapped[str] = mapped_column(String(50), primary_key=True)


class ScanDeviceSoftware(Base):
    """Phần mềm trên một thiết bị theo lần quét sâu gần nhất. Không đặt unique, cùng lý do với
    asset_software."""

    __tablename__ = "scan_device_software"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("scan_device.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    version: Mapped[str] = mapped_column(String(100), default="")  # "" = không rõ phiên bản
