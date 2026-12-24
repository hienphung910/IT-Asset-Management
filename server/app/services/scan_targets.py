"""Mục tiêu quét (NV-1.1.2): ghi các dòng con của một mục tiêu và viết chúng thành chữ cho nhật ký.

Không hàm nào ở đây tự commit: route gọi rồi ghi audit_log và commit một lần. `set_credentials`
có flush giữa chừng (xem lý do ở hàm đó), nên route phải bắt IntegrityError quanh các lệnh gọi này.
"""
from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..models import (
    AUDIT_CREATE, AUDIT_SCAN_TARGET, AUDIT_UPDATE, AuditLog, AuditLogChange, ScanCredential,
    ScanScheduleInterval, ScanScheduleOnce, ScanScheduleWeekly, ScanTarget, ScanTargetAddress,
    ScanTargetCredential,
)
from ..scanner import check_address
from . import scan_schedule


def _address_key(text: str):
    """Thứ tự hiện địa chỉ: các dòng dạng IP theo địa chỉ đầu, rồi tới tên máy theo bảng chữ cái.
    Bảng scan_target_address không có cột thứ tự, nên thứ tự lúc nhập không giữ lại được."""
    try:
        parsed = check_address(text)
    except ValueError:  # dòng lưu từ trước khi quy tắc đổi: xếp cuối, không làm hỏng danh sách
        return (2, 0, text)
    if parsed.first is None:
        return (1, 0, parsed.text)
    return (0, parsed.first, parsed.text)


def addresses_of(target: ScanTarget) -> list[str]:
    return sorted((row.address for row in target.addresses), key=_address_key)


def credentials_of(target: ScanTarget) -> list[ScanCredential]:
    """Các bộ thông tin xác thực của mục tiêu theo thứ tự thử."""
    return [link.credential for link in sorted(target.credential_links, key=lambda link: link.position)]


def set_addresses(target: ScanTarget, addresses: list[str]) -> None:
    """Đặt danh sách địa chỉ (đã chuẩn hóa, không lặp). Khóa chính của bảng là (target_id,
    address), nên chỉ thêm dòng mới và bỏ dòng thừa: thay một dòng đang có bằng đối tượng mới
    thì SQLAlchemy INSERT trước khi DELETE và vướng khóa chính."""
    wanted = set(addresses)
    for row in list(target.addresses):
        if row.address not in wanted:
            target.addresses.remove(row)
    existing = {row.address for row in target.addresses}
    for address in addresses:
        if address not in existing:
            target.addresses.append(ScanTargetAddress(address=address))


def set_credentials(db: Session, target: ScanTarget, credentials: list[ScanCredential]) -> None:
    """Đặt các bộ thông tin xác thực theo đúng thứ tự truyền vào (position = 1, 2, …).

    Bảng có hai unique: (target_id, position) và (target_id, credential_id). Đổi chỗ hai dòng tại
    chỗ thì dòng thứ nhất nhận position của dòng thứ hai khi dòng đó chưa kịp đổi; thay danh sách
    bằng đối tượng mới thì INSERT chạy trước DELETE. Cả hai đều vướng unique trên MySQL lẫn SQLite.
    Vì vậy: xóa hết dòng cũ, flush cho lệnh DELETE chạy xong, rồi mới thêm dòng mới. Danh sách
    không đổi thì không ghi gì."""
    if [c.id for c in credentials_of(target)] == [c.id for c in credentials]:
        return
    if target.credential_links:
        target.credential_links.clear()  # delete-orphan: các dòng này bị DELETE ở lần flush tới
        db.flush()
    for position, credential in enumerate(credentials, start=1):
        target.credential_links.append(ScanTargetCredential(credential=credential, position=position))


def set_schedule(target: ScanTarget, schedule: scan_schedule.Schedule | None) -> None:
    """Đặt lịch của mục tiêu. Database không có ràng buộc "nhiều nhất một kiểu lịch"; hàm này
    bảo đảm điều đó: dòng của hai kiểu còn lại bị xóa trong cùng transaction. Hai dòng 1:1 thì
    sửa tại chỗ; lịch theo tuần (khóa chính ghép) thì thêm bớt từng cặp."""
    once = schedule if isinstance(schedule, scan_schedule.Once) else None
    interval = schedule if isinstance(schedule, scan_schedule.Interval) else None
    weekly = schedule.slots if isinstance(schedule, scan_schedule.Weekly) else ()

    if once is None:
        target.schedule_once = None
    elif target.schedule_once is None:
        target.schedule_once = ScanScheduleOnce(run_at=once.run_at)
    else:
        target.schedule_once.run_at = once.run_at

    if interval is None:
        target.schedule_interval = None
    elif target.schedule_interval is None:
        target.schedule_interval = ScanScheduleInterval(starts_at=interval.starts_at,
                                                        every_minutes=interval.every_minutes)
    else:
        target.schedule_interval.starts_at = interval.starts_at
        target.schedule_interval.every_minutes = interval.every_minutes

    wanted = set(weekly)
    for row in list(target.schedule_weekly):
        if (row.weekday, row.at_time) not in wanted:
            target.schedule_weekly.remove(row)
    existing = {(row.weekday, row.at_time) for row in target.schedule_weekly}
    for weekday, at_time in sorted(wanted - existing):
        target.schedule_weekly.append(ScanScheduleWeekly(weekday=weekday, at_time=at_time))


def audit_fields(target: ScanTarget) -> dict[str, str | None]:
    """Mục tiêu viết thành chữ để ghi nhật ký kiểm toán: mỗi khóa là một dòng audit_log_change.
    Giá trị là chuỗi ĐẦY ĐỦ (None = trống); so trước / sau trên chuỗi này rồi mới để audit cắt
    cho vừa cột, nếu không hai danh sách dài chỉ khác nhau ở cuối sẽ bị coi là không đổi."""
    addresses = addresses_of(target)
    credentials = credentials_of(target)
    schedule = scan_schedule.of_target(target)
    return {
        "name": target.name,
        "enabled": "bật" if target.enabled else "tắt",
        "addresses": f"{len(addresses)} dòng: " + ", ".join(addresses) if addresses else None,
        "credentials": ", ".join(f"{i}. {c.name}" for i, c in enumerate(credentials, start=1)) or None,
        "schedule": scan_schedule.describe(schedule) if schedule is not None else None,
    }


# Hai trường của audit_fields mà đổi thì lịch coi như bắt đầu lại từ lúc đó
_SCHEDULE_FIELDS = ("schedule", "enabled")


def schedule_set_at(db: Session, target_id: int | None = None) -> dict[int, datetime]:
    """Lần gần nhất từng mục tiêu (hoặc chỉ một mục tiêu) được tạo, được bật / tắt hoặc được đổi
    lịch, đọc từ nhật ký kiểm toán: dòng create, hoặc dòng update có thay đổi trường schedule /
    enabled. Đây là tham số `not_before` của scan_schedule.next_run: điểm lịch nằm trước mốc này
    không bao giờ chạy. Bảng scan_target cố ý không có cột cho việc này.

    Mốc đã mất phần lẻ của giây (audit._now). Mục tiêu không có dòng nhật ký nào thì không có
    trong kết quả."""
    touched = (select(AuditLogChange.audit_log_id)
               .where(AuditLogChange.audit_log_id == AuditLog.id,
                      AuditLogChange.field.in_(_SCHEDULE_FIELDS))).exists()
    stmt = (select(AuditLog.object_id, func.max(AuditLog.created_at))
            .where(AuditLog.object_type == AUDIT_SCAN_TARGET,
                   or_(AuditLog.action == AUDIT_CREATE, and_(AuditLog.action == AUDIT_UPDATE, touched)))
            .group_by(AuditLog.object_id))
    if target_id is not None:
        stmt = stmt.where(AuditLog.object_id == target_id)
    return {object_id: at for object_id, at in db.execute(stmt)}
