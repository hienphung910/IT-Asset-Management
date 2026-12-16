"""Chuyển người giữ tài sản từ hai cột cũ của bảng asset sang bảng asset_assignment.

Dùng cho database tạo trước khi có bảng asset_assignment (server báo lỗi lúc khởi động và
chỉ tới tệp này). Chạy một lần trong thư mục server/, khi server đang tắt:

    .venv/bin/python migrate_asset_assignment.py        (Windows: .venv\\Scripts\\python ...)

Các bước: tạo bảng asset_assignment, chép người giữ của mọi tài sản đang cấp phát sang đó,
rồi xóa hai cột assigned_employee_id, assigned_location_id khỏi bảng asset. Chạy lại cũng
được: chừng nào hai cột cũ còn đó thì asset_assignment được chép lại từ đầu. Nên sao lưu database
trước.
"""
import sys

from sqlalchemy import delete, func, inspect, insert, select, text
from sqlalchemy.schema import CreateIndex, CreateTable

from app import models
from app.database import LEGACY_HOLDER_COLUMNS, Base, engine, legacy_holder_columns
from app.models import DEPLOYED, AssetAssignment, CustodyLog


def copy_holders(legacy: list[str]) -> tuple[int, list[str]]:
    """Chép người giữ sang asset_assignment. Trả về số dòng đã chép và các cảnh báo."""
    emp = "assigned_employee_id" if "assigned_employee_id" in legacy else "NULL"
    loc = "assigned_location_id" if "assigned_location_id" in legacy else "NULL"
    moved, warnings = 0, []
    with engine.begin() as conn:
        rows = conn.execute(text(
            f"SELECT id, asset_tag, status, {emp} AS employee_id, {loc} AS location_id "
            f"FROM asset WHERE {emp} IS NOT NULL OR {loc} IS NOT NULL ORDER BY id"
        )).all()
        if set(legacy) == set(LEGACY_HOLDER_COLUMNS):
            # Còn đủ hai cột cũ thì chúng là nguồn duy nhất đúng (server mới chưa chạy được nên
            # không ai ghi vào asset_assignment): xóa phần của lần chạy hỏng trước rồi chép lại,
            # để tài sản thu hồi bằng bản cũ sau lần đó không còn người giữ cũ.
            conn.execute(delete(AssetAssignment.__table__))
        done = set(conn.scalars(select(AssetAssignment.asset_id)))
        for row in rows:
            if row.id in done:
                continue
            if row.status != DEPLOYED:
                # Bản cũ xóa người giữ khi thu hồi, nên trường hợp này chỉ có khi dữ liệu bị sửa tay
                warnings.append(f"{row.asset_tag}: có người giữ nhưng trạng thái là {row.status}, không chép.")
                continue
            employee_id, location_id = row.employee_id, row.location_id
            if employee_id is not None and location_id is not None:
                warnings.append(f"{row.asset_tag}: giao cho cả nhân viên lẫn vị trí, chỉ giữ nhân viên.")
                location_id = None
            # Thời điểm bắt đầu dùng = lần cấp phát gần nhất trong nhật ký
            since = conn.scalar(
                select(func.max(CustodyLog.created_at))
                .where(CustodyLog.asset_id == row.id, CustodyLog.action == "checkout")
            )
            values = {"asset_id": row.id, "employee_id": employee_id, "location_id": location_id}
            if since is not None:
                values["assigned_at"] = since
            conn.execute(insert(AssetAssignment.__table__).values(**values))
            moved += 1
        no_holder = conn.execute(text(
            f"SELECT asset_tag FROM asset WHERE status = :s AND {emp} IS NULL AND {loc} IS NULL"
        ), {"s": DEPLOYED}).scalars().all()
        for tag in no_holder:
            warnings.append(f"{tag}: đang ở trạng thái Đang sử dụng nhưng không có người giữ.")
    return moved, warnings


def drop_mysql(legacy: list[str]) -> None:
    # Tên khóa ngoại do MySQL tự đặt (asset_ibfk_N) tùy lịch sử bảng, nên phải tra trước khi xóa.
    # Mỗi lệnh ALTER TABLE của MySQL tự commit; lỗi giữa chừng thì chạy lại script là được.
    with engine.begin() as conn:
        for fk in inspect(conn).get_foreign_keys("asset"):
            if fk.get("name") and set(fk["constrained_columns"]) & set(legacy):
                conn.execute(text(f"ALTER TABLE asset DROP FOREIGN KEY `{fk['name']}`"))
        conn.execute(text("ALTER TABLE asset " + ", ".join(f"DROP COLUMN `{c}`" for c in legacy)))


def drop_sqlite() -> None:
    # SQLite không xóa được cột đang là khóa ngoại, nên dựng lại bảng asset theo model mới
    # (cách SQLite hướng dẫn cho thay đổi bảng). Tắt kiểm tra khóa ngoại trong lúc đổi.
    table = models.Asset.__table__
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        old_cols = {c["name"] for c in inspect(conn).get_columns("asset")}
        cols = ", ".join(c.name for c in table.columns if c.name in old_cols)
        ddl = str(CreateTable(table).compile(dialect=engine.dialect)).strip()
        assert ddl.startswith("CREATE TABLE asset ")
        conn.exec_driver_sql("DROP TABLE IF EXISTS asset__new")  # phần thừa của lần chạy hỏng trước
        conn.exec_driver_sql(ddl.replace("CREATE TABLE asset ", "CREATE TABLE asset__new ", 1))
        conn.exec_driver_sql(f"INSERT INTO asset__new ({cols}) SELECT {cols} FROM asset")
        conn.exec_driver_sql("DROP TABLE asset")
        conn.exec_driver_sql("ALTER TABLE asset__new RENAME TO asset")
        for index in table.indexes:
            conn.execute(CreateIndex(index))
        conn.commit()
        broken = conn.exec_driver_sql("PRAGMA foreign_key_check").all()
        if broken:
            print(f"Cảnh báo: {len(broken)} dòng trỏ tới khóa ngoại không tồn tại (PRAGMA foreign_key_check).")


def main() -> int:
    legacy = legacy_holder_columns()
    if not legacy:
        print("Bảng asset không còn cột người giữ cũ, không có gì để chuyển.")
        return 0
    dialect = engine.dialect.name
    if dialect not in ("mysql", "sqlite"):
        print(f"Script chưa hỗ trợ database {dialect}.")
        return 1

    Base.metadata.create_all(engine)  # chỉ tạo bảng còn thiếu, tức asset_assignment
    moved, warnings = copy_holders(legacy)
    print(f"Đã chép người giữ của {moved} tài sản sang asset_assignment.")
    for w in warnings:
        print("Cảnh báo:", w)

    if dialect == "mysql":
        drop_mysql(legacy)
    else:
        drop_sqlite()
    print("Đã xóa cột " + ", ".join(legacy) + " khỏi bảng asset.")

    with engine.connect() as conn:
        deployed = conn.scalar(text("SELECT COUNT(*) FROM asset WHERE status = :s"), {"s": DEPLOYED})
        assigned = conn.scalar(text("SELECT COUNT(*) FROM asset_assignment"))
    print(f"Tài sản Đang sử dụng: {deployed}. Dòng trong asset_assignment: {assigned}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
