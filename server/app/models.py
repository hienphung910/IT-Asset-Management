"""Các bảng dữ liệu."""
from datetime import datetime

from sqlalchemy import (
    JSON, CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint, func, text,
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
    # create / update / checkout / checkin / status / agent_link / agent_unlink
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
