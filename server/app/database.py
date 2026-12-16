"""Kết nối database, tự tạo database + bảng khi khởi động."""
import re

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from . import config


class Base(DeclarativeBase):
    pass


def _mysql_url(database: str | None) -> URL:
    # URL.create tự xử lý ký tự đặc biệt trong mật khẩu (@, #, /...)
    return URL.create(
        "mysql+pymysql",
        username=config.DB_USER,
        password=config.DB_PASSWORD or None,
        host=config.DB_HOST,
        port=config.DB_PORT,
        database=database,
        query={"charset": "utf8mb4"},
    )


if config.DATABASE_URL:
    _url = config.DATABASE_URL
    _connect_args = {"check_same_thread": False} if _url.startswith("sqlite") else {}
else:
    _url = _mysql_url(config.DB_NAME)
    _connect_args = {}

# MySQL mặc định REPEATABLE READ: mọi lần đọc thường trong một transaction thấy bản chụp của lần đọc
# đầu tiên (bước kiểm tra phiên đăng nhập). Cấp phát và thu hồi khóa dòng asset rồi mới đọc dòng
# asset_assignment; cần READ COMMITTED để lần đọc đó thấy thay đổi người khác vừa commit, nếu không
# thu hồi có thể bỏ sót người giữ. Khóa luôn dòng asset_assignment thì không được: khóa một dòng chưa
# có sinh gap lock, hai người cấp phát hai tài sản khác nhau cùng lúc có thể deadlock.
_isolation = {"isolation_level": "READ COMMITTED"} if make_url(_url).get_backend_name() == "mysql" else {}
engine = create_engine(_url, pool_pre_ping=True, connect_args=_connect_args, **_isolation)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_mysql_database() -> None:
    if not re.fullmatch(r"[A-Za-z0-9_]+", config.DB_NAME):
        raise ValueError("DB_NAME chỉ được chứa chữ, số và dấu gạch dưới")
    server_engine = create_engine(_mysql_url(None))
    try:
        with server_engine.connect() as conn:
            conn.execute(text(
                f"CREATE DATABASE IF NOT EXISTS `{config.DB_NAME}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            ))
    finally:
        server_engine.dispose()


DEFAULT_CATEGORIES = ["Laptop", "PC", "Màn hình", "Điện thoại", "Thiết bị mạng"]

# Hai cột người giữ của bảng asset trước khi tách ra bảng asset_assignment
LEGACY_HOLDER_COLUMNS = ("assigned_employee_id", "assigned_location_id")


def legacy_holder_columns() -> list[str]:
    """Các cột người giữ cũ còn trong bảng asset. Khác rỗng nghĩa là database tạo từ bản cũ và
    chưa chạy migrate_asset_assignment.py."""
    insp = inspect(engine)
    if not insp.has_table("asset"):
        return []
    names = {c["name"] for c in insp.get_columns("asset")}
    return [c for c in LEGACY_HOLDER_COLUMNS if c in names]


def _add_enrollment_code_column() -> None:
    """Thêm cột enrollment_code.code vào database tạo trước khi mã kết nạp được giữ nguyên văn.
    create_all không thêm cột vào bảng đã có, mà Agent nạp kèm EnrollmentCode ở mọi truy vấn:
    thiếu cột thì cả trang Agent lẫn báo cáo của agent đều lỗi. Cột cho phép trống, nên các mã
    cũ vẫn kết nạp được (tra bằng mã băm), chỉ là không xem lại được."""
    insp = inspect(engine)
    if not insp.has_table("enrollment_code"):
        return
    if "code" in {c["name"] for c in insp.get_columns("enrollment_code")}:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE enrollment_code ADD COLUMN code VARCHAR(64) NULL"))


def init_db() -> None:
    from . import models  # noqa: F401  (đăng ký các bảng vào Base.metadata)

    if not config.DATABASE_URL:
        _ensure_mysql_database()
    # create_all không sửa bảng đã có: database cũ vẫn giữ người giữ trong bảng asset, server
    # chạy tiếp thì mọi tài sản đang cấp phát sẽ như chưa giao cho ai. Dừng hẳn cho an toàn.
    if legacy_holder_columns():
        raise RuntimeError(
            "Database được tạo từ bản cũ: người giữ tài sản còn nằm trong bảng asset. Trong thư mục "
            "server/, chạy một lần lệnh `python migrate_asset_assignment.py` (bằng python của .venv) "
            "để chuyển sang bảng asset_assignment, rồi chạy lại server."
        )
    _add_enrollment_code_column()
    Base.metadata.create_all(engine)

    with SessionLocal() as db:
        if db.scalar(select(models.Category.id).limit(1)) is None:
            db.add_all(models.Category(name=n) for n in DEFAULT_CATEGORIES)
            db.commit()
        _ensure_admin(db)


def _ensure_admin(db) -> None:
    """Tạo tài khoản admin đầu tiên từ .env. Không có admin thì không ai duyệt được tài khoản."""
    from . import models
    from .permissions import ROLE_ADMIN
    from .schemas import USERNAME_RE
    from .services.auth import MIN_PASSWORD_LENGTH, hash_password

    if db.scalar(select(models.User.id).where(models.User.role == ROLE_ADMIN).limit(1)):
        return
    if len(config.ADMIN_PASSWORD) < MIN_PASSWORD_LENGTH:
        raise RuntimeError(
            "Hệ thống chưa có tài khoản admin. Thêm ADMIN_PASSWORD "
            f"(ít nhất {MIN_PASSWORD_LENGTH} ký tự) vào server/.env rồi chạy lại server."
        )
    if not USERNAME_RE.fullmatch(config.ADMIN_USERNAME):
        raise RuntimeError("ADMIN_USERNAME trong server/.env không hợp lệ (3-50 ký tự: chữ thường, số, . _ -).")
    if db.scalar(select(models.User.id).where(models.User.username == config.ADMIN_USERNAME)):
        raise RuntimeError(
            f'Tên đăng nhập "{config.ADMIN_USERNAME}" đã thuộc về một tài khoản không phải admin. '
            "Đổi ADMIN_USERNAME trong server/.env rồi chạy lại server."
        )
    db.add(models.User(
        username=config.ADMIN_USERNAME, full_name="Quản trị viên",
        password_hash=hash_password(config.ADMIN_PASSWORD),
        role=ROLE_ADMIN, status=models.USER_ACTIVE,
    ))
    db.commit()
