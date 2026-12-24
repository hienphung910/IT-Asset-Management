"""Lịch quét của một mục tiêu: lần chạy kế tiếp là lúc nào (NV-1.1.2).

Module này không đọc và không ghi database, không import models hay FastAPI. Route dùng `next_run`
để hiện "Lần chạy kế tiếp"; bộ lập lịch (services/scan_runs.py) dùng lại đúng hàm đó để biết lúc
nào tạo phiên: giá trị trả về chính là `scan_run.scheduled_for` của phiên sẽ tạo.

Mọi thời điểm là giờ máy chủ, không kèm múi giờ (cùng kiểu với các cột DateTime khác).

Ba kiểu lịch, mỗi kiểu là một tập "điểm lịch" cố định, không phụ thuộc vào lúc phiên trước chạy xong:
    Once      đúng một điểm: run_at
    Interval  starts_at, starts_at + chu kỳ, starts_at + 2 chu kỳ, …
    Weekly    mỗi tuần một điểm cho từng cặp (thứ, giờ)
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta

# Một điểm lịch đã qua mà chưa có phiên thì vẫn được chạy nếu mới qua không lâu hơn khoảng này:
# bộ lập lịch chỉ xem theo nhịp nên luôn thấy điểm lịch trễ vài giây. Lỡ lâu hơn (máy chủ tắt)
# thì bỏ hẳn điểm đó, không chạy bù: không ai muốn một lần quét đặt lúc 2 giờ đêm lại chạy lúc
# 10 giờ sáng. Điểm lịch nằm trước lúc mục tiêu được tạo, được bật lại hay được đổi lịch thì
# không chạy dù còn trong khoảng này (tham số not_before của next_run).
MISSED_GRACE = timedelta(minutes=5)

WEEKDAY_LABELS = ("T2", "T3", "T4", "T5", "T6", "T7", "CN")  # 0 = thứ Hai … 6 = Chủ nhật


@dataclass(frozen=True)
class Once:
    """Chạy một lần."""
    run_at: datetime


@dataclass(frozen=True)
class Interval:
    """Lặp theo chu kỳ, tính từ starts_at."""
    starts_at: datetime
    every_minutes: int


@dataclass(frozen=True)
class Weekly:
    """Theo tuần: các cặp (thứ, giờ); thứ 0 là thứ Hai, 6 là Chủ nhật."""
    slots: tuple[tuple[int, time], ...]


Schedule = Once | Interval | Weekly  # None = không có lịch


def kind_of(schedule: Schedule | None) -> str:
    """Mã kiểu lịch dùng ở API: none / once / interval / weekly."""
    if schedule is None:
        return "none"
    return {Once: "once", Interval: "interval", Weekly: "weekly"}[type(schedule)]


def of_target(target) -> Schedule | None:
    """Lịch của một dòng scan_target, đọc từ ba quan hệ lịch của nó (schedule_once,
    schedule_interval, schedule_weekly). Hàm này tự nó không truy vấn gì."""
    if target.schedule_once is not None:
        return Once(target.schedule_once.run_at)
    if target.schedule_interval is not None:
        return Interval(target.schedule_interval.starts_at, target.schedule_interval.every_minutes)
    if target.schedule_weekly:
        return Weekly(tuple(sorted((row.weekday, row.at_time) for row in target.schedule_weekly)))
    return None


def _week_points(schedule: Weekly, around: datetime) -> list[datetime]:
    """Các điểm lịch trong 8 ngày trước và 8 ngày sau một thời điểm (đủ phủ một tuần mỗi phía)."""
    points = []
    for offset in range(-8, 9):
        day = around.date() + timedelta(days=offset)
        points += [datetime.combine(day, at) for weekday, at in schedule.slots if weekday == day.weekday()]
    return points


def _at_or_before(schedule: Schedule, moment: datetime) -> datetime | None:
    """Điểm lịch muộn nhất không sau `moment`."""
    if isinstance(schedule, Once):
        return schedule.run_at if schedule.run_at <= moment else None
    if isinstance(schedule, Interval):
        if moment < schedule.starts_at:
            return None
        step = timedelta(minutes=schedule.every_minutes)
        return schedule.starts_at + ((moment - schedule.starts_at) // step) * step
    return max((p for p in _week_points(schedule, moment) if p <= moment), default=None)


def _after(schedule: Schedule, moment: datetime) -> datetime | None:
    """Điểm lịch sớm nhất sau `moment`."""
    if isinstance(schedule, Once):
        return schedule.run_at if schedule.run_at > moment else None
    if isinstance(schedule, Interval):
        if moment < schedule.starts_at:
            return schedule.starts_at
        step = timedelta(minutes=schedule.every_minutes)
        return schedule.starts_at + ((moment - schedule.starts_at) // step + 1) * step
    return min((p for p in _week_points(schedule, moment) if p > moment), default=None)


def next_run(schedule: Schedule | None, now: datetime, last_scheduled_for: datetime | None = None,
             grace: timedelta = MISSED_GRACE, not_before: datetime | None = None) -> datetime | None:
    """Điểm lịch kế tiếp cần chạy, hoặc None khi không còn lần nào.

    - `last_scheduled_for`: `scheduled_for` lớn nhất trong các phiên theo lịch của mục tiêu (None
      khi chưa có). Phiên đó có thể sinh từ một lịch cũ của mục tiêu, nên không giả định nó nằm
      trên các điểm của lịch hiện tại.
    - `not_before`: thời điểm mục tiêu được tạo, được bật lại hoặc được đổi lịch lần gần nhất (None
      = không rõ, không chặn gì). Điểm lịch không nằm SAU mốc này thì không bao giờ chạy: người vừa
      tạo mục tiêu lúc 10:02 không chờ một lần quét "của 10:00". Mốc lấy từ nhật ký kiểm toán nên
      đã mất phần lẻ của giây; vì vậy so trên giây chẵn và so chặt, điểm lịch rơi vào đúng giây
      của mốc cũng bị bỏ.
    - Kết quả không sau `now` nghĩa là ĐÃ ĐẾN HẠN: bộ lập lịch tạo phiên với scheduled_for bằng
      đúng giá trị này. Kết quả luôn là một điểm lịch, không bao giờ là `now`, nên unique
      (target_id, scheduled_for) của scan_run chặn được việc chạy trùng.
    - Kết quả luôn sau `last_scheduled_for`: mỗi điểm lịch chỉ chạy một lần.
    - Điểm lịch đã qua quá `grace` mà chưa chạy thì bị bỏ, không chạy bù; nhiều điểm bị lỡ cũng
      chỉ chạy nhiều nhất một điểm (điểm gần nhất, nếu còn trong `grace`).

    Mục tiêu đang tắt không có lần chạy kế tiếp; điều đó do bên gọi xét, hàm này không biết.
    """
    if schedule is None:
        return None
    due = _at_or_before(schedule, now)
    if (due is not None and now - due <= grace
            and (last_scheduled_for is None or due > last_scheduled_for)
            and (not_before is None or due.replace(microsecond=0) > not_before)):
        return due
    floor = now if last_scheduled_for is None or last_scheduled_for < now else last_scheduled_for
    return _after(schedule, floor)


def _moment(value: datetime) -> str:
    return value.strftime("%H:%M ngày %d/%m/%Y")


def describe(schedule: Schedule | None) -> str:
    """Lịch viết thành một câu tiếng Việt: hiện ở bảng mục tiêu và ghi vào nhật ký kiểm toán."""
    if schedule is None:
        return "Không có lịch"
    if isinstance(schedule, Once):
        return f"Một lần lúc {_moment(schedule.run_at)}"
    if isinstance(schedule, Interval):
        minutes = schedule.every_minutes
        if minutes % 1440 == 0:
            every = f"{minutes // 1440} ngày"
        elif minutes % 60 == 0:
            every = f"{minutes // 60} giờ"
        else:
            every = f"{minutes} phút"
        return f"Mỗi {every}, tính từ {_moment(schedule.starts_at)}"
    # Theo tuần: gom các ngày chạy cùng một giờ
    days_by_time: dict[time, list[int]] = {}
    for weekday, at in sorted(schedule.slots):
        days_by_time.setdefault(at, []).append(weekday)
    parts = []
    for at in sorted(days_by_time):
        days = days_by_time[at]
        label = "mọi ngày" if len(days) == 7 else ", ".join(WEEKDAY_LABELS[d] for d in days)
        parts.append(f"{label} lúc {at.strftime('%H:%M')}")
    return "Hằng tuần: " + "; ".join(parts)
