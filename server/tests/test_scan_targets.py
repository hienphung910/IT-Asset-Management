"""Kiểm tra mục tiêu quét, danh sách loại trừ và lịch quét (NV-1.1.2).

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_scan_targets -v

Hai nhóm:
- `NextRunTests`, `ScheduleTextTests`: test thuần cho services/scan_schedule.py, không cần server.
- `ScanTargetApiTests`: cùng cách với test_scan_credentials.py, tự chạy uvicorn ở một cổng trống
  với database SQLite tạm rồi đọc thẳng database. Đặt ITAM_TEST_DATABASE_URL để chạy trên MySQL.
"""
import base64
import os
import tempfile
import unittest
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine, text

from app.services import scan_schedule
from app.services.scan_schedule import Interval, Once, Weekly, next_run
from tests.api_harness import ADMIN_PASSWORD, Client, Server, register_users

SECRET_KEY = base64.b64encode(os.urandom(32)).decode()
# Mọi giá trị bí mật dùng trong bộ kiểm tra đều chứa dấu này, để cuối cùng dò xem nó có lọt ra đâu không
MARK = "BiMat-" + base64.b16encode(os.urandom(6)).decode()

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)


def at(text: str) -> datetime:
    """'2026-12-21 02:00' hoặc có giây '2026-12-21 02:00:07'."""
    return datetime.fromisoformat(text)


class NextRunTests(unittest.TestCase):
    def test_calendar_assumption(self):
        # Các test bên dưới dựa vào việc 21/12/2026 là thứ Hai
        self.assertEqual(at("2026-12-21 00:00").weekday(), MON)

    def test_no_schedule_has_no_next_run(self):
        self.assertIsNone(next_run(None, at("2026-12-21 08:00")))

    # ----- chạy một lần -----

    def test_once_in_the_future(self):
        schedule = Once(at("2026-12-25 08:00"))
        self.assertEqual(next_run(schedule, at("2026-12-21 08:00")), at("2026-12-25 08:00"))

    def test_once_exactly_now_is_due(self):
        schedule = Once(at("2026-12-25 08:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 08:00")), at("2026-12-25 08:00"))

    def test_once_just_passed_is_still_due(self):
        schedule = Once(at("2026-12-25 08:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 08:00:40")), at("2026-12-25 08:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 08:05")), at("2026-12-25 08:00"))

    def test_once_missed_for_too_long_never_runs(self):
        schedule = Once(at("2026-12-25 08:00"))
        self.assertIsNone(next_run(schedule, at("2026-12-25 08:05:01")))
        self.assertIsNone(next_run(schedule, at("2027-01-10 09:00")))

    def test_once_that_already_ran_has_no_next_run(self):
        schedule = Once(at("2026-12-25 08:00"))
        ran = at("2026-12-25 08:00")
        self.assertIsNone(next_run(schedule, at("2026-12-25 08:00:30"), ran))  # còn trong khoảng cho phép
        self.assertIsNone(next_run(schedule, at("2026-12-26 08:00"), ran))
        self.assertIsNone(next_run(schedule, at("2026-12-24 08:00"), ran))    # đồng hồ máy chủ bị lùi

    def test_once_is_compared_with_run_at_not_with_any_run(self):
        # Phiên theo lịch gần nhất sinh từ một lịch cũ của mục tiêu, trước giờ hẹn mới
        schedule = Once(at("2026-12-25 08:00"))
        older = at("2026-12-24 01:00")
        self.assertEqual(next_run(schedule, at("2026-12-24 12:00"), older), at("2026-12-25 08:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 08:01"), older), at("2026-12-25 08:00"))

    def test_once_moved_to_a_later_time_runs_again(self):
        ran = at("2026-12-25 08:00")
        moved = Once(at("2026-12-28 08:00"))
        self.assertEqual(next_run(moved, at("2026-12-26 10:00"), ran), at("2026-12-28 08:00"))

    # ----- lặp theo chu kỳ -----

    def test_interval_before_the_start(self):
        schedule = Interval(at("2026-12-25 00:00"), 360)
        self.assertEqual(next_run(schedule, at("2026-12-21 08:00")), at("2026-12-25 00:00"))

    def test_interval_exactly_on_a_point_is_due(self):
        schedule = Interval(at("2026-12-25 00:00"), 360)
        self.assertEqual(next_run(schedule, at("2026-12-25 00:00")), at("2026-12-25 00:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 06:00")), at("2026-12-25 06:00"))

    def test_interval_point_runs_once(self):
        schedule = Interval(at("2026-12-25 00:00"), 360)
        tick = at("2026-12-25 06:00:20")
        self.assertEqual(next_run(schedule, tick), at("2026-12-25 06:00"))
        self.assertEqual(next_run(schedule, tick, at("2026-12-25 06:00")), at("2026-12-25 12:00"))

    def test_interval_missed_point_is_skipped(self):
        schedule = Interval(at("2026-12-25 00:00"), 360)
        self.assertEqual(next_run(schedule, at("2026-12-25 06:05:01")), at("2026-12-25 12:00"))
        # Lỡ nhiều điểm (máy chủ tắt hai ngày): không chạy bù điểm nào
        self.assertEqual(next_run(schedule, at("2026-12-27 07:00"), at("2026-12-25 00:00")),
                         at("2026-12-27 12:00"))

    def test_interval_crosses_midnight(self):
        schedule = Interval(at("2026-12-31 22:00"), 90)
        self.assertEqual(next_run(schedule, at("2026-12-31 23:31"), at("2026-12-31 23:30")),
                         at("2027-01-01 01:00"))
        self.assertEqual(next_run(schedule, at("2027-01-01 01:00:10"), at("2026-12-31 23:30")),
                         at("2027-01-01 01:00"))

    def test_interval_ignores_a_last_run_from_another_grid(self):
        # Phiên gần nhất chạy theo lịch cũ lúc 05:17, không nằm trên các điểm của lịch hiện tại
        schedule = Interval(at("2026-12-25 00:00"), 360)
        self.assertEqual(next_run(schedule, at("2026-12-25 06:01"), at("2026-12-25 05:17")),
                         at("2026-12-25 06:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 05:30"), at("2026-12-25 05:17")),
                         at("2026-12-25 06:00"))

    def test_interval_result_is_always_after_the_last_run(self):
        # Đồng hồ máy chủ bị lùi: phiên gần nhất nằm ở "tương lai"
        schedule = Interval(at("2026-12-25 00:00"), 60)
        self.assertEqual(next_run(schedule, at("2026-12-25 03:00"), at("2026-12-25 09:00")),
                         at("2026-12-25 10:00"))

    def test_interval_shorter_than_the_grace(self):
        schedule = Interval(at("2026-12-25 00:00"), 5)
        self.assertEqual(next_run(schedule, at("2026-12-25 00:04:59")), at("2026-12-25 00:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 00:05")), at("2026-12-25 00:05"))

    # ----- theo tuần -----

    def test_weekly_picks_the_nearest_slot(self):
        schedule = Weekly(((MON, time(2, 0)), (FRI, time(23, 30))))
        self.assertEqual(next_run(schedule, at("2026-12-23 10:00")), at("2026-12-25 23:30"))  # thứ Tư
        self.assertEqual(next_run(schedule, at("2026-12-21 01:00")), at("2026-12-21 02:00"))  # thứ Hai

    def test_weekly_exactly_on_a_slot_is_due(self):
        schedule = Weekly(((MON, time(2, 0)),))
        self.assertEqual(next_run(schedule, at("2026-12-21 02:00")), at("2026-12-21 02:00"))
        self.assertEqual(next_run(schedule, at("2026-12-21 02:00"), at("2026-12-21 02:00")),
                         at("2026-12-28 02:00"))

    def test_weekly_wraps_to_next_week_and_next_year(self):
        schedule = Weekly(((MON, time(2, 0)), (FRI, time(23, 30))))
        # Sáng thứ Bảy: điểm kế tiếp là thứ Hai tuần sau
        self.assertEqual(next_run(schedule, at("2026-12-26 09:00"), at("2026-12-25 23:30")),
                         at("2026-12-28 02:00"))
        # Thứ Sáu 01/01/2027 đã chạy xong: sang thứ Hai 04/01/2027
        self.assertEqual(next_run(schedule, at("2027-01-02 00:10"), at("2027-01-01 23:30")),
                         at("2027-01-04 02:00"))

    def test_weekly_slot_just_before_midnight_is_due_after_midnight(self):
        schedule = Weekly(((SUN, time(23, 58)),))
        self.assertEqual(next_run(schedule, at("2026-12-21 00:01")), at("2026-12-20 23:58"))
        self.assertEqual(next_run(schedule, at("2026-12-21 00:01"), at("2026-12-20 23:58")),
                         at("2026-12-27 23:58"))

    def test_weekly_same_weekday_later_time(self):
        schedule = Weekly(((MON, time(2, 0)), (MON, time(14, 0))))
        self.assertEqual(next_run(schedule, at("2026-12-21 02:10")), at("2026-12-21 14:00"))
        self.assertEqual(next_run(schedule, at("2026-12-21 14:10")), at("2026-12-28 02:00"))

    def test_weekly_just_created_does_not_run_for_a_past_slot(self):
        # Lịch thứ Hai 02:00 đặt vào thứ Tư: không chạy cho thứ Hai vừa qua
        schedule = Weekly(((MON, time(2, 0)),))
        self.assertEqual(next_run(schedule, at("2026-12-23 10:00")), at("2026-12-28 02:00"))

    def test_weekly_without_slots(self):
        self.assertIsNone(next_run(Weekly(()), at("2026-12-23 10:00")))

    # ----- not_before: mục tiêu vừa tạo, vừa bật lại, vừa đổi lịch -----

    def test_point_before_the_target_was_created_never_runs(self):
        # Lịch mỗi giờ tính từ 00:00; mục tiêu tạo lúc 10:02:10. Không có not_before thì điểm 10:00
        # còn trong 5 phút nên bị coi là tới giờ.
        schedule = Interval(at("2026-12-25 00:00"), 60)
        created = at("2026-12-25 10:02:10")
        self.assertEqual(next_run(schedule, at("2026-12-25 10:02:30")), at("2026-12-25 10:00"))
        for now in ("2026-12-25 10:02:10", "2026-12-25 10:02:30", "2026-12-25 10:05:00", "2026-12-25 10:30"):
            self.assertEqual(next_run(schedule, at(now), not_before=created), at("2026-12-25 11:00"), now)
        # Điểm sau lúc tạo thì chạy bình thường, kể cả khi bộ lập lịch thấy nó trễ vài giây
        self.assertEqual(next_run(schedule, at("2026-12-25 11:00:20"), not_before=created), at("2026-12-25 11:00"))
        once = Once(at("2026-12-25 10:00"))
        self.assertIsNone(next_run(once, at("2026-12-25 10:02:30"), not_before=created))
        weekly = Weekly(((FRI, time(10, 0)),))
        self.assertEqual(next_run(weekly, at("2026-12-25 10:02:30"), not_before=created), at("2027-01-01 10:00"))

    def test_point_before_the_target_was_enabled_again_never_runs(self):
        # Đã chạy điểm 08:00, tắt lúc 08:30, bật lại lúc 10:03: điểm 10:00 không chạy
        schedule = Interval(at("2026-12-25 00:00"), 60)
        enabled_again = at("2026-12-25 10:03:00")
        last = at("2026-12-25 08:00")
        self.assertEqual(next_run(schedule, at("2026-12-25 10:03:20"), last), at("2026-12-25 10:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 10:03:20"), last, not_before=enabled_again),
                         at("2026-12-25 11:00"))
        self.assertEqual(next_run(schedule, at("2026-12-25 11:00:05"), last, not_before=enabled_again),
                         at("2026-12-25 11:00"))

    def test_point_before_the_schedule_was_changed_never_runs(self):
        # Lịch cũ chạy lúc 09:30; 10:01:40 đổi sang lịch theo tuần có điểm 10:00 hôm nay
        changed = at("2026-12-25 10:01:40")
        last = at("2026-12-25 09:30")
        weekly = Weekly(((FRI, time(10, 0)), (FRI, time(14, 0))))
        self.assertEqual(next_run(weekly, at("2026-12-25 10:02"), last), at("2026-12-25 10:00"))
        self.assertEqual(next_run(weekly, at("2026-12-25 10:02"), last, not_before=changed), at("2026-12-25 14:00"))
        self.assertEqual(next_run(weekly, at("2026-12-25 14:00:30"), last, not_before=changed), at("2026-12-25 14:00"))

    def test_not_before_is_compared_on_whole_seconds(self):
        # Mốc lấy từ nhật ký đã mất phần lẻ của giây: tạo lúc 10:00:00.7 thì mốc là 10:00:00, và
        # điểm 10:00:00 (trước lúc tạo 0,7 giây) không được chạy.
        schedule = Interval(at("2026-12-25 00:00"), 60)
        self.assertEqual(next_run(schedule, at("2026-12-25 10:00:01"), not_before=at("2026-12-25 10:00:00")),
                         at("2026-12-25 11:00"))
        # Tạo lúc 09:59:59.x: điểm 10:00:00 nằm sau, được chạy
        self.assertEqual(next_run(schedule, at("2026-12-25 10:00:01"), not_before=at("2026-12-25 09:59:59")),
                         at("2026-12-25 10:00"))
        # Điểm lịch có phần lẻ của giây (chỉ đặt được qua API) cũng so trên giây chẵn
        odd = Once(datetime(2026, 12, 25, 10, 0, 0, 500000))
        self.assertIsNone(next_run(odd, at("2026-12-25 10:00:02"), not_before=at("2026-12-25 10:00:00")))

    def test_simulated_scheduler_with_not_before(self):
        schedule = Interval(at("2026-12-25 00:00"), 30)
        started = self._simulate(schedule, at("2026-12-25 01:02:00"), at("2026-12-25 03:01"), 37,
                                 not_before=at("2026-12-25 01:02:00"))
        self.assertEqual(started, [at("2026-12-25 01:30"), at("2026-12-25 02:00"), at("2026-12-25 02:30"),
                                   at("2026-12-25 03:00")])

    # ----- bộ lập lịch giả: xem theo nhịp, trả kết quả lại làm phiên gần nhất -----

    def _simulate(self, schedule, start, stop, tick_seconds, skip=(), not_before=None):
        """Chạy một bộ lập lịch giả từ start tới stop, mỗi nhịp tick_seconds giây. `skip` là các
        khoảng (từ, đến) mà máy chủ tắt. Trả về danh sách scheduled_for đã tạo phiên."""
        started, last, now = [], None, start
        while now <= stop:
            if not any(a <= now < b for a, b in skip):
                due = next_run(schedule, now, last, not_before=not_before)
                if due is not None and due <= now:
                    started.append(due)
                    last = due
            now += timedelta(seconds=tick_seconds)
        return started

    def test_every_point_runs_exactly_once(self):
        schedule = Interval(at("2026-12-25 00:00"), 30)
        started = self._simulate(schedule, at("2026-12-24 23:41:13"), at("2026-12-25 06:10"), 37)
        expected = [at("2026-12-25 00:00") + timedelta(minutes=30 * k) for k in range(13)]
        self.assertEqual(started, expected)

    def test_weekly_points_run_exactly_once_across_weeks(self):
        schedule = Weekly(((MON, time(2, 0)), (FRI, time(23, 30)), (SUN, time(23, 59))))
        # Bắt đầu lúc 00:10 thứ Hai: điểm 23:59 Chủ nhật trước đó đã qua hơn 5 phút nên không chạy
        started = self._simulate(schedule, at("2026-12-21 00:10:11"), at("2027-01-04 03:00"), 53)
        self.assertEqual(started, [
            at("2026-12-21 02:00"), at("2026-12-25 23:30"), at("2026-12-27 23:59"),
            at("2026-12-28 02:00"), at("2027-01-01 23:30"), at("2027-01-03 23:59"),
            at("2027-01-04 02:00"),
        ])

    def test_no_burst_after_the_server_was_down(self):
        schedule = Interval(at("2026-12-25 00:00"), 10)
        down = (at("2026-12-25 00:35"), at("2026-12-25 04:07"))
        started = self._simulate(schedule, at("2026-12-25 00:00:05"), at("2026-12-25 04:31"), 37, skip=[down])
        # Trước khi tắt: 00:00 … 00:30. Lúc bật lại 04:07: điểm 04:00 đã lỡ quá 5 phút nên bỏ,
        # không chạy bù điểm nào trong 21 điểm đã lỡ; chạy tiếp từ 04:10.
        self.assertEqual(started, [
            at("2026-12-25 00:00"), at("2026-12-25 00:10"), at("2026-12-25 00:20"), at("2026-12-25 00:30"),
            at("2026-12-25 04:10"), at("2026-12-25 04:20"), at("2026-12-25 04:30"),
        ])

    def test_one_point_is_caught_up_when_back_within_the_grace(self):
        schedule = Interval(at("2026-12-25 00:00"), 60)
        down = (at("2026-12-25 00:30"), at("2026-12-25 03:03"))
        started = self._simulate(schedule, at("2026-12-25 00:00:05"), at("2026-12-25 04:01"), 29, skip=[down])
        self.assertEqual(started, [at("2026-12-25 00:00"), at("2026-12-25 03:00"), at("2026-12-25 04:00")])

    def test_once_runs_exactly_once(self):
        schedule = Once(at("2026-12-25 08:00"))
        started = self._simulate(schedule, at("2026-12-25 07:50:03"), at("2026-12-25 09:00"), 41)
        self.assertEqual(started, [at("2026-12-25 08:00")])


class ScheduleTextTests(unittest.TestCase):
    def test_describe(self):
        describe = scan_schedule.describe
        self.assertEqual(describe(None), "Không có lịch")
        self.assertEqual(describe(Once(at("2026-12-25 08:00"))), "Một lần lúc 08:00 ngày 25/12/2026")
        self.assertEqual(describe(Interval(at("2026-12-25 00:00"), 360)),
                         "Mỗi 6 giờ, tính từ 00:00 ngày 25/12/2026")
        self.assertEqual(describe(Interval(at("2026-12-25 00:00"), 2880)),
                         "Mỗi 2 ngày, tính từ 00:00 ngày 25/12/2026")
        self.assertEqual(describe(Interval(at("2026-12-25 00:00"), 90)),
                         "Mỗi 90 phút, tính từ 00:00 ngày 25/12/2026")
        weekly = Weekly(((SAT, time(14, 0)), (WED, time(2, 0)), (MON, time(2, 0))))
        self.assertEqual(describe(weekly), "Hằng tuần: T2, T4 lúc 02:00; T7 lúc 14:00")
        self.assertEqual(describe(Weekly(tuple((d, time(1, 30)) for d in range(7)))),
                         "Hằng tuần: mọi ngày lúc 01:30")

    def test_kind_of(self):
        self.assertEqual(scan_schedule.kind_of(None), "none")
        self.assertEqual(scan_schedule.kind_of(Once(at("2026-12-25 08:00"))), "once")
        self.assertEqual(scan_schedule.kind_of(Interval(at("2026-12-25 08:00"), 5)), "interval")
        self.assertEqual(scan_schedule.kind_of(Weekly(())), "weekly")

    def test_of_target_reads_the_three_schedule_relations(self):
        def target(once=None, interval=None, weekly=()):
            return SimpleNamespace(schedule_once=once, schedule_interval=interval, schedule_weekly=list(weekly))

        self.assertIsNone(scan_schedule.of_target(target()))
        self.assertEqual(scan_schedule.of_target(target(once=SimpleNamespace(run_at=at("2026-12-25 08:00")))),
                         Once(at("2026-12-25 08:00")))
        row = SimpleNamespace(starts_at=at("2026-12-25 00:00"), every_minutes=45)
        self.assertEqual(scan_schedule.of_target(target(interval=row)), Interval(at("2026-12-25 00:00"), 45))
        rows = [SimpleNamespace(weekday=FRI, at_time=time(23, 30)), SimpleNamespace(weekday=MON, at_time=time(2, 0))]
        self.assertEqual(scan_schedule.of_target(target(weekly=rows)),
                         Weekly(((MON, time(2, 0)), (FRI, time(23, 30)))))

    def test_module_does_not_touch_the_database(self):
        import ast
        from pathlib import Path
        tree = ast.parse(Path(scan_schedule.__file__).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0] if node.level == 0 else "(relative)")
        self.assertEqual(imported, {"dataclasses", "datetime"})


class FormDoesNotResolveNamesTests(unittest.TestCase):
    def test_validating_a_target_never_asks_dns(self):
        from app.schemas import ScanExclusionIn, ScanTargetIn
        boom = AssertionError("form đã hỏi DNS")
        with mock.patch("socket.getaddrinfo", side_effect=boom), \
                mock.patch("socket.gethostbyname", side_effect=boom), \
                mock.patch("socket.gethostbyname_ex", side_effect=boom), \
                mock.patch("socket.gethostbyaddr", side_effect=boom), \
                mock.patch("socket.create_connection", side_effect=boom):
            data = ScanTargetIn(name="A", addresses=["May-Chu.Khong-Co-That.invalid", "10.0.0.0/24", "10.0.1.5-9"])
            ScanExclusionIn(address="10.0.0.7")
        self.assertEqual(data.addresses, ["may-chu.khong-co-that.invalid", "10.0.0.0/24", "10.0.1.5-10.0.1.9"])


def iso(moment: datetime) -> str:
    """Dạng form gửi lên: giờ máy chủ tới phút, không kèm múi giờ."""
    return moment.strftime("%Y-%m-%dT%H:%M")


def minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


class ScanTargetApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="itam-test-")
        cls.db_url = os.environ.get("ITAM_TEST_DATABASE_URL") or f"sqlite:///{cls.tmp.name}/test.db"
        cls.server = Server(cls.db_url, SECRET_KEY)
        cls.engine = create_engine(cls.db_url)
        cls.admin = Client(cls.server).login("admin", ADMIN_PASSWORD)
        cls.users = register_users(cls.server, cls.admin, ("infra", "manager", "helpdesk", "auditor", "enduser"))
        cls.infra = cls.users["infra"][1]
        cls.infra_id = cls.users["infra"][0]
        cls.auditor = cls.users["auditor"][1]
        # Ba bộ thông tin xác thực tạo qua API thật; tên có đuôi ngẫu nhiên để chạy lại trên cùng database vẫn được
        suffix = base64.b16encode(os.urandom(3)).decode()
        cls.creds = {}
        for key, kind, extra in (
            ("winrm", "winrm", {"username": "CONGTY\\svc-quet", "password": MARK + "-winrm"}),
            ("ssh", "ssh", {"username": "itam-scan", "password": MARK + "-ssh"}),
            ("snmp", "snmp_v2c", {"community": MARK + "-community"}),
        ):
            status, data = cls.infra.call("POST", "/api/scan-credentials",
                                          {"name": f"Bộ {key} {suffix}", "kind": kind, **extra})
            assert status == 201, (status, data)
            cls.creds[key] = data

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()
        cls.server.cleanup()
        cls.tmp.cleanup()

    # ---------- tiện ích ----------

    def rows(self, sql: str, **params) -> list:
        with self.engine.connect() as conn:
            return conn.execute(text(sql), params).all()

    def execute(self, sql: str, **params) -> None:
        # Thời điểm truyền dạng chuỗi, đúng dạng SQLAlchemy ghi vào SQLite; MySQL cũng nhận dạng này
        params = {k: v.strftime("%Y-%m-%d %H:%M:%S.000000") if isinstance(v, datetime) else v
                  for k, v in params.items()}
        with self.engine.begin() as conn:
            conn.execute(text(sql), params)

    def unique(self, label: str) -> str:
        return f"{label} {base64.b16encode(os.urandom(4)).decode()}"

    def unique_ip(self) -> str:
        a, b, c = os.urandom(3)
        return f"10.{a}.{b}.{c % 250 + 1}"

    def cred_ids(self, *keys: str) -> list[int]:
        return [self.creds[k]["id"] for k in keys]

    def body(self, **fields) -> dict:
        fields.setdefault("name", self.unique("Mục tiêu"))
        fields.setdefault("addresses", ["192.168.50.0/24"])
        return fields

    def create(self, **fields) -> dict:
        status, data = self.infra.call("POST", "/api/scan-targets", self.body(**fields))
        self.assertEqual(status, 201, data)
        return data

    def update(self, target: dict, **fields) -> dict:
        """Gửi lại form của một mục tiêu với vài ô đổi; các ô khác giữ như đang lưu."""
        schedule = target["schedule"]
        body = {"name": target["name"], "addresses": target["addresses"],
                "credential_ids": [c["id"] for c in target["credentials"]],
                "schedule_kind": schedule["kind"]}
        if schedule["kind"] == "once":
            body["run_at"] = schedule["run_at"]
        elif schedule["kind"] == "interval":
            body.update(starts_at=schedule["starts_at"], every_minutes=schedule["every_minutes"])
        elif schedule["kind"] == "weekly":
            body["weekly"] = [{"weekday": s["weekday"], "at_time": s["at_time"][:5]} for s in schedule["weekly"]]
        if "schedule_kind" in fields:  # đổi kiểu lịch: bỏ các ô của kiểu cũ
            for key in ("run_at", "starts_at", "every_minutes", "weekly"):
                body.pop(key, None)
        body.update(fields)
        status, data = self.infra.call("PUT", f"/api/scan-targets/{target['id']}", body)
        self.assertEqual(status, 200, data)
        return data

    def get(self, target_id: int, client: Client | None = None) -> dict:
        status, data = (client or self.infra).call("GET", f"/api/scan-targets/{target_id}")
        self.assertEqual(status, 200, data)
        return data

    def assert_field_error(self, response, field: str, *words: str, status: int = 422) -> str:
        """Lỗi gắn đúng ô `field`, câu tiếng Việt có các chữ `words`. Nhận cả hai dạng detail."""
        code, data = response
        self.assertEqual(code, status, data)
        detail = data["detail"]
        if isinstance(detail, dict):
            self.assertEqual(detail.get("field"), field, detail)
            message = detail["message"]
        else:
            mine = [e for e in detail if e["loc"][-1] == field]
            self.assertEqual(len(mine), 1, detail)
            self.assertEqual(len(detail), 1, detail)  # không lỗi nào khác đi kèm
            self.assertNotIn("input", mine[0])
            message = mine[0]["msg"].removeprefix("Value error, ")
        for word in words:
            self.assertIn(word, message)
        return message

    def schedule_rows(self, target_id: int) -> dict:
        return {
            "once": self.rows("SELECT run_at FROM scan_schedule_once WHERE target_id = :id", id=target_id),
            "interval": self.rows("SELECT starts_at, every_minutes FROM scan_schedule_interval WHERE target_id = :id",
                                  id=target_id),
            "weekly": self.rows("SELECT weekday FROM scan_schedule_weekly WHERE target_id = :id ORDER BY weekday, at_time",
                                id=target_id),
        }

    def positions(self, target_id: int) -> list[tuple]:
        return [tuple(r) for r in self.rows(
            "SELECT position, credential_id FROM scan_target_credential WHERE target_id = :id ORDER BY position",
            id=target_id)]

    def audit(self, object_type: str, object_id: int) -> list[dict]:
        """Các dòng nhật ký của một đối tượng, cũ trước, đọc thẳng từ database."""
        logs = self.rows("SELECT id, action, actor_id, actor_ip, created_at FROM audit_log "
                         "WHERE object_type = :t AND object_id = :id ORDER BY id", t=object_type, id=object_id)
        result = []
        for log_id, action, actor_id, actor_ip, created_at in logs:
            changes = self.rows("SELECT field, old_value, new_value FROM audit_log_change "
                                "WHERE audit_log_id = :id", id=log_id)
            result.append({"action": action, "actor_id": actor_id, "actor_ip": actor_ip, "created_at": created_at,
                           "changes": {field: (old, new) for field, old, new in changes}})
        return result

    def audit_count(self) -> int:
        return self.rows("SELECT COUNT(*) FROM audit_log")[0][0]

    # ---------- địa chỉ ----------

    def test_addresses_are_normalized_and_read_back(self):
        target = self.create(addresses=[" 192.168.7.10/24 ", "10.20.0.5-9", "10.20.0.1", "May-In.CongTy.local",
                                        "192.168.7.0/24", "", "10.20.0.1"])
        expected = ["10.20.0.1", "10.20.0.5-10.20.0.9", "192.168.7.0/24", "may-in.congty.local"]
        self.assertEqual(target["addresses"], expected)
        self.assertEqual(target["address_count"], 1 + 5 + 254 + 1)
        self.assertEqual(self.get(target["id"])["addresses"], expected)
        status, listed = self.infra.call("GET", "/api/scan-targets")
        self.assertEqual(status, 200)
        self.assertEqual([t for t in listed if t["id"] == target["id"]][0]["addresses"], expected)
        stored = {r[0] for r in self.rows("SELECT address FROM scan_target_address WHERE target_id = :id",
                                          id=target["id"])}
        self.assertEqual(stored, set(expected))

        # Bớt một dòng, thêm một dòng, giữ hai dòng
        changed = self.update(target, addresses=["192.168.7.0/24", "10.20.0.1", "172.16.5.9"])
        self.assertEqual(changed["addresses"], ["10.20.0.1", "172.16.5.9", "192.168.7.0/24"])
        stored = {r[0] for r in self.rows("SELECT address FROM scan_target_address WHERE target_id = :id",
                                          id=target["id"])}
        self.assertEqual(stored, {"10.20.0.1", "172.16.5.9", "192.168.7.0/24"})

    def test_unresolvable_hostname_is_accepted_without_dns(self):
        target = self.create(addresses=["khong-co-may-nay.invalid"])
        self.assertEqual(target["addresses"], ["khong-co-may-nay.invalid"])
        self.assertEqual(target["address_count"], 1)

    def test_bad_addresses_are_rejected_at_the_address_field(self):
        post = lambda addresses: self.infra.call("POST", "/api/scan-targets", self.body(addresses=addresses))
        self.assert_field_error(post(["192.168.1.0/33"]), "addresses", "«192.168.1.0/33»", "CIDR")
        self.assert_field_error(post(["10.0.0.9-10.0.0.1"]), "addresses", "đầu dải phải nhỏ hơn")
        self.assert_field_error(post(["1.2.3"]), "addresses", "«1.2.3»", "IPv4")
        self.assert_field_error(post(["fe80::1"]), "addresses", "IPv6")
        self.assert_field_error(post(["10.0.0.1 10.0.0.2"]), "addresses", "khoảng trắng")
        self.assert_field_error(post(["224.0.0.5"]), "addresses", "multicast")
        self.assert_field_error(post(["ten_may!sai"]), "addresses", "không đúng dạng")
        # Một dòng đúng không cứu được dòng sai; mọi dòng sai đều được nêu
        message = self.assert_field_error(post(["10.0.0.1", "300.1.1.1", "a b"]), "addresses")
        self.assertIn("«300.1.1.1»", message)
        self.assertIn("«a b»", message)
        self.assert_field_error(post([]), "addresses", "Chưa nhập địa chỉ nào")
        self.assert_field_error(post(["", "   "]), "addresses", "Chưa nhập địa chỉ nào")
        status, data = self.infra.call("POST", "/api/scan-targets", {"name": self.unique("Thiếu")})
        self.assertEqual((status, data["detail"][0]["type"], data["detail"][0]["loc"][-1]), (422, "missing", "addresses"))

    def test_address_limit(self):
        post = lambda addresses: self.infra.call("POST", "/api/scan-targets", self.body(addresses=addresses))
        self.assert_field_error(post(["10.0.0.0/8"]), "addresses", "quá nhiều địa chỉ", "4096")
        # /20 là 4094 địa chỉ; thêm 2 là vừa đủ 4096, thêm 3 là vượt
        status, data = post(["10.64.0.0/20", "10.200.0.1", "10.200.0.2"])
        self.assertEqual(status, 201, data)
        self.assertEqual(data["address_count"], 4096)
        self.assert_field_error(post(["10.64.0.0/20", "10.200.0.1-3"]), "addresses", "quá nhiều địa chỉ")
        # Địa chỉ lặp giữa các dòng chỉ đếm một lần
        status, data = post(["10.64.0.0/20", "10.64.0.0/21", "10.64.1.1-200", "10.200.0.1", "10.200.0.2"])
        self.assertEqual((status, data.get("address_count")), (201, 4096), data)

    # ---------- tên ----------

    def test_duplicate_name_is_rejected_at_the_name_field(self):
        first = self.create(name=self.unique("Văn phòng"))
        dup = self.infra.call("POST", "/api/scan-targets", self.body(name=first["name"].upper()))
        self.assert_field_error(dup, "name", "Đã có mục tiêu quét tên", status=409)
        other = self.create()
        status, data = self.infra.call("PUT", f"/api/scan-targets/{other['id']}",
                                       self.body(name=first["name"].lower()))
        self.assert_field_error((status, data), "name", "Đã có mục tiêu quét tên", status=409)
        self.assertEqual(self.get(other["id"])["name"], other["name"])
        # Lưu lại chính nó với tên cũ thì được
        self.assertEqual(self.update(first)["name"], first["name"])

    def test_name_is_required(self):
        status, data = self.infra.call("POST", "/api/scan-targets", {"name": "  ", "addresses": ["10.0.0.1"]})
        self.assertEqual(status, 422)
        self.assertEqual(data["detail"][0]["loc"][-1], "name")

    # ---------- bộ thông tin xác thực và thứ tự ----------

    def test_credential_order_is_kept_and_can_change(self):
        w, s, n = self.cred_ids("winrm", "ssh", "snmp")
        target = self.create(credential_ids=[w, s, n])
        self.assertEqual([c["id"] for c in target["credentials"]], [w, s, n])
        self.assertEqual(self.positions(target["id"]), [(1, w), (2, s), (3, n)])
        # Chỉ có id, tên, loại
        self.assertEqual(target["credentials"][0],
                         {"id": w, "name": self.creds["winrm"]["name"], "kind": "winrm"})

        steps = [
            [n, w, s],   # xoay vòng
            [w, n, s],   # đổi chỗ hai bộ đầu
            [s, n, w],   # đảo ngược
            [s, w],      # bỏ một bộ ở giữa
            [w, s],      # đổi chỗ hai bộ còn lại
            [n, w, s],   # thêm lại vào đầu
            [n],         # chỉ còn một
            [],          # không gắn bộ nào
            [s, n],      # gắn lại
        ]
        for ids in steps:
            with self.subTest(ids=ids):
                target = self.update(target, credential_ids=ids)
                self.assertEqual([c["id"] for c in target["credentials"]], ids)
                self.assertEqual([c["id"] for c in self.get(target["id"])["credentials"]], ids)
                self.assertEqual(self.positions(target["id"]), list(enumerate(ids, start=1)))

    def test_same_credential_twice_or_missing_is_rejected(self):
        w = self.creds["winrm"]["id"]
        twice = self.infra.call("POST", "/api/scan-targets", self.body(credential_ids=[w, w]))
        self.assert_field_error(twice, "credential_ids", "chỉ gắn một lần")
        missing = self.infra.call("POST", "/api/scan-targets", self.body(credential_ids=[w, 99999999]))
        self.assert_field_error(missing, "credential_ids", "không còn tồn tại")

    def test_credential_in_use_cannot_be_deleted_until_detached(self):
        status, cred = self.infra.call("POST", "/api/scan-credentials", {
            "name": self.unique("Bộ sẽ xóa"), "kind": "snmp_v2c", "community": MARK + "-xoa"})
        self.assertEqual(status, 201, cred)
        first = self.create(name=self.unique("A dùng bộ"), credential_ids=[self.creds["ssh"]["id"], cred["id"]])
        second = self.create(name=self.unique("B dùng bộ"), credential_ids=[cred["id"]])

        status, listed = self.infra.call("GET", "/api/scan-credentials")
        mine = [c for c in listed if c["id"] == cred["id"]][0]
        self.assertEqual(mine["targets"], sorted([first["name"], second["name"]]))

        status, data = self.infra.call("DELETE", f"/api/scan-credentials/{cred['id']}")
        self.assertEqual(status, 409, data)
        self.assertIn(first["name"], data["detail"])
        self.assertIn(second["name"], data["detail"])

        self.update(first, credential_ids=[self.creds["ssh"]["id"]])
        status, data = self.infra.call("DELETE", f"/api/scan-credentials/{cred['id']}")
        self.assertEqual(status, 409, data)
        self.assertNotIn(first["name"], data["detail"])
        self.assertIn(second["name"], data["detail"])

        self.update(second, credential_ids=[])
        status, data = self.infra.call("DELETE", f"/api/scan-credentials/{cred['id']}")
        self.assertEqual(status, 204, data)

    def test_credential_options_show_only_id_name_kind_and_write_no_view_row(self):
        before = self.audit_count()
        status, options = self.infra.call("GET", "/api/scan-targets/credential-options")
        self.assertEqual(status, 200)
        self.assertEqual(self.audit_count(), before)
        ids = {o["id"] for o in options}
        self.assertTrue(set(self.cred_ids("winrm", "ssh", "snmp")) <= ids)
        for option in options:
            self.assertEqual(set(option), {"id", "name", "kind"})

    # ---------- lịch ----------

    def test_each_schedule_kind_round_trips(self):
        soon = minute(datetime.now() + timedelta(days=3))
        day = (datetime.now() + timedelta(days=3)).weekday()

        none = self.create()
        self.assertEqual(none["schedule"], {"kind": "none", "run_at": None, "starts_at": None,
                                            "every_minutes": None, "weekly": []})
        self.assertEqual((none["schedule_text"], none["next_run_at"]), ("Không có lịch", None))
        self.assertEqual(self.schedule_rows(none["id"]), {"once": [], "interval": [], "weekly": []})

        once = self.create(schedule_kind="once", run_at=iso(soon))
        self.assertEqual(once["schedule"]["kind"], "once")
        self.assertEqual(datetime.fromisoformat(once["schedule"]["run_at"]), soon)
        self.assertEqual(datetime.fromisoformat(once["next_run_at"]), soon)
        self.assertIn(soon.strftime("%H:%M ngày %d/%m/%Y"), once["schedule_text"])

        interval = self.create(schedule_kind="interval", starts_at=iso(soon), every_minutes=360)
        self.assertEqual(interval["schedule"]["every_minutes"], 360)
        self.assertEqual(datetime.fromisoformat(interval["schedule"]["starts_at"]), soon)
        self.assertEqual(datetime.fromisoformat(interval["next_run_at"]), soon)
        self.assertTrue(interval["schedule_text"].startswith("Mỗi 6 giờ"))

        weekly = self.create(schedule_kind="weekly", weekly=[
            {"weekday": day, "at_time": "03:17"}, {"weekday": (day + 1) % 7, "at_time": "23:30"},
            {"weekday": day, "at_time": "03:17"}])  # cặp lặp chỉ lưu một lần
        self.assertEqual(weekly["schedule"]["weekly"], sorted(
            [{"weekday": day, "at_time": "03:17:00"}, {"weekday": (day + 1) % 7, "at_time": "23:30:00"}],
            key=lambda slot: slot["weekday"]))
        self.assertEqual(datetime.fromisoformat(weekly["next_run_at"]),
                         minute(datetime.now() + timedelta(days=3)).replace(hour=3, minute=17))
        self.assertTrue(weekly["schedule_text"].startswith("Hằng tuần: "))

        # Đọc lại qua chi tiết và danh sách ra đúng như lúc tạo
        status, listed = self.infra.call("GET", "/api/scan-targets")
        by_id = {t["id"]: t for t in listed}
        for target in (none, once, interval, weekly):
            self.assertEqual(self.get(target["id"])["schedule"], target["schedule"])
            self.assertEqual(by_id[target["id"]]["schedule"], target["schedule"])

        # Mỗi mục tiêu chỉ có dòng ở đúng bảng của kiểu lịch của nó
        self.assertEqual([len(v) for v in self.schedule_rows(once["id"]).values()], [1, 0, 0])
        self.assertEqual([len(v) for v in self.schedule_rows(interval["id"]).values()], [0, 1, 0])
        self.assertEqual([len(v) for v in self.schedule_rows(weekly["id"]).values()], [0, 0, 2])

    def test_changing_schedule_kind_removes_the_old_rows(self):
        soon = minute(datetime.now() + timedelta(days=2))
        target = self.create(schedule_kind="weekly", weekly=[{"weekday": d, "at_time": "02:00"} for d in range(5)])
        counts = lambda: [len(v) for v in self.schedule_rows(target["id"]).values()]
        self.assertEqual(counts(), [0, 0, 5])

        target = self.update(target, schedule_kind="interval", starts_at=iso(soon), every_minutes=90)
        self.assertEqual((target["schedule"]["kind"], counts()), ("interval", [0, 1, 0]))
        target = self.update(target, every_minutes=1440)  # sửa tại chỗ
        self.assertEqual((target["schedule"]["every_minutes"], counts()), (1440, [0, 1, 0]))

        target = self.update(target, schedule_kind="once", run_at=iso(soon))
        self.assertEqual((target["schedule"]["kind"], counts()), ("once", [1, 0, 0]))
        later = soon + timedelta(hours=5)
        target = self.update(target, run_at=iso(later))  # sửa tại chỗ
        self.assertEqual(datetime.fromisoformat(target["schedule"]["run_at"]), later)
        self.assertEqual(counts(), [1, 0, 0])

        target = self.update(target, schedule_kind="weekly",
                             weekly=[{"weekday": 0, "at_time": "02:00"}, {"weekday": 6, "at_time": "22:45"}])
        self.assertEqual((target["schedule"]["kind"], counts()), ("weekly", [0, 0, 2]))
        # Giữ một cặp, bỏ một cặp, thêm hai cặp (một cặp cùng ngày khác giờ)
        target = self.update(target, weekly=[{"weekday": 0, "at_time": "02:00"}, {"weekday": 0, "at_time": "14:00"},
                                             {"weekday": 3, "at_time": "02:00"}])
        self.assertEqual(target["schedule"]["weekly"], [
            {"weekday": 0, "at_time": "02:00:00"}, {"weekday": 0, "at_time": "14:00:00"},
            {"weekday": 3, "at_time": "02:00:00"}])
        self.assertEqual(counts(), [0, 0, 3])

        target = self.update(target, schedule_kind="none")
        self.assertEqual((target["schedule"]["kind"], target["next_run_at"], counts()), ("none", None, [0, 0, 0]))

    def test_schedule_must_be_exactly_one_kind(self):
        soon = iso(datetime.now() + timedelta(days=2))
        post = lambda **fields: self.infra.call("POST", "/api/scan-targets", self.body(**fields))
        slot = [{"weekday": 0, "at_time": "02:00"}]

        # Hai kiểu lịch cùng lúc: từ chối tại ô của kiểu thừa
        self.assert_field_error(post(schedule_kind="once", run_at=soon, every_minutes=60),
                                "every_minutes", "chỉ có một kiểu lịch", "chạy một lần")
        self.assert_field_error(post(schedule_kind="once", run_at=soon, weekly=slot),
                                "weekly", "chỉ có một kiểu lịch")
        self.assert_field_error(post(schedule_kind="interval", starts_at=soon, every_minutes=60, run_at=soon),
                                "run_at", "chỉ có một kiểu lịch", "lặp theo chu kỳ")
        self.assert_field_error(post(schedule_kind="weekly", weekly=slot, starts_at=soon),
                                "starts_at", "chỉ có một kiểu lịch", "theo tuần")
        self.assert_field_error(post(schedule_kind="none", run_at=soon), "run_at", "không có lịch")
        self.assert_field_error(post(run_at=soon), "run_at", "chỉ có một kiểu lịch")  # không nêu kiểu = không lịch

        # Thiếu ô của kiểu đã chọn
        self.assert_field_error(post(schedule_kind="once"), "run_at", "Chưa nhập ngày và giờ chạy")
        self.assert_field_error(post(schedule_kind="interval", every_minutes=60), "starts_at", "Chưa nhập")
        self.assert_field_error(post(schedule_kind="interval", starts_at=soon), "every_minutes", "Chưa nhập chu kỳ")
        self.assert_field_error(post(schedule_kind="weekly"), "weekly", "ít nhất một ngày")
        self.assert_field_error(post(schedule_kind="weekly", weekly=[]), "weekly", "ít nhất một ngày")

        # Giá trị sai
        self.assert_field_error(post(schedule_kind="interval", starts_at=soon, every_minutes=4),
                                "every_minutes", "ngắn nhất là 5 phút")
        self.assert_field_error(post(schedule_kind="interval", starts_at=soon, every_minutes=600000),
                                "every_minutes", "dài nhất là 365 ngày")
        self.assert_field_error(post(schedule_kind="weekly", weekly=[{"weekday": 7, "at_time": "02:00"}]),
                                "weekly", "từ 0 (thứ Hai) đến 6 (Chủ nhật)")
        self.assert_field_error(post(schedule_kind="weekly", weekly=[{"weekday": 1, "at_time": "25:00"}]),
                                "weekly", "HH:MM")
        self.assert_field_error(post(schedule_kind="weekly", weekly=[{"weekday": 1}]), "weekly", "HH:MM")
        status, data = post(schedule_kind="once", run_at=soon + ":00+07:00")  # không nhận giờ kèm múi giờ
        self.assertEqual((status, data["detail"][0]["loc"][-1]), (422, "run_at"), data)
        status, data = post(schedule_kind="hằng tháng")
        self.assertEqual((status, data["detail"][0]["loc"][-1]), (422, "schedule_kind"), data)

    def test_once_in_the_past_is_rejected_only_when_newly_set(self):
        past = iso(datetime.now() - timedelta(hours=2))
        self.assert_field_error(
            self.infra.call("POST", "/api/scan-targets", self.body(schedule_kind="once", run_at=past)),
            "run_at", "đã qua")
        target = self.create(schedule_kind="once", run_at=iso(datetime.now() + timedelta(days=1)))
        status, data = self.infra.call("PUT", f"/api/scan-targets/{target['id']}",
                                       self.body(name=target["name"], schedule_kind="once", run_at=past))
        self.assert_field_error((status, data), "run_at", "đã qua")

        # Giờ hẹn đã qua từ lâu (đặt bằng script): vẫn sửa được tên và địa chỉ khi giữ nguyên giờ đó
        old = minute(datetime.now() - timedelta(days=30))
        self.execute("UPDATE scan_schedule_once SET run_at = :at WHERE target_id = :id", at=old, id=target["id"])
        stale = self.get(target["id"])
        self.assertIsNone(stale["next_run_at"])
        renamed = self.update(stale, name=self.unique("Đổi tên"), addresses=["10.9.9.9"])
        self.assertEqual(datetime.fromisoformat(renamed["schedule"]["run_at"]), old)
        self.assertEqual(renamed["addresses"], ["10.9.9.9"])

    def test_point_just_before_create_enable_or_schedule_change_is_not_due(self):
        """Mốc "lịch bắt đầu tính từ lúc nào" đọc từ audit_log: điểm lịch vừa qua trước khi mục
        tiêu được tạo, được bật lại hoặc được đổi lịch thì không phải lần chạy kế tiếp."""
        def is_due(target):
            return datetime.fromisoformat(target["next_run_at"]) <= datetime.now()

        def age_audit_rows(target_id):
            # Đẩy mọi dòng nhật ký của mục tiêu về 1 giờ trước: như thể các thao tác xảy ra từ lâu
            self.execute("UPDATE audit_log SET created_at = :at WHERE object_type = 'scan_target' AND object_id = :id",
                         at=datetime.now() - timedelta(hours=1), id=target_id)

        # Lưới mỗi giờ, có một điểm cách đây 2 phút (còn trong 5 phút cho phép trễ)
        point = minute(datetime.now() - timedelta(minutes=2))
        grid = dict(schedule_kind="interval", starts_at=iso(point - timedelta(hours=5)), every_minutes=60)

        # 1. Vừa tạo
        target = self.create(**grid)
        self.assertEqual(datetime.fromisoformat(target["next_run_at"]), point + timedelta(hours=1))
        age_audit_rows(target["id"])  # tạo từ 1 giờ trước thì điểm đó là tới giờ: mốc đúng là đọc từ nhật ký
        aged = self.get(target["id"])
        self.assertEqual(datetime.fromisoformat(aged["next_run_at"]), point)
        self.assertTrue(is_due(aged))

        # 2. Vừa bật lại
        for enabled in (False, True):
            status, data = self.infra.call("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": enabled})
            self.assertEqual(status, 200, data)
        self.assertEqual(datetime.fromisoformat(data["next_run_at"]), point + timedelta(hours=1))
        self.assertFalse(is_due(data))
        age_audit_rows(target["id"])
        self.assertTrue(is_due(self.get(target["id"])))

        # 3. Vừa đổi lịch (sang một lưới khác cũng có điểm cách đây 2 phút)
        changed = self.update(self.get(target["id"]), starts_at=iso(point - timedelta(hours=2)), every_minutes=120)
        self.assertEqual(datetime.fromisoformat(changed["next_run_at"]), point + timedelta(hours=2))
        age_audit_rows(target["id"])
        self.assertTrue(is_due(self.get(target["id"])))

        # Sửa tên hay địa chỉ không phải là đổi lịch: điểm đang tới giờ vẫn tới giờ
        renamed = self.update(self.get(target["id"]), name=self.unique("Đổi tên"))
        self.assertTrue(is_due(renamed))
        # Danh sách và chi tiết tính cùng một kết quả
        status, listed = self.infra.call("GET", "/api/scan-targets")
        self.assertEqual(next(t for t in listed if t["id"] == target["id"])["next_run_at"], renamed["next_run_at"])

        # Lịch một lần đặt vào thời điểm vừa qua 2 phút: trước đây được nhận rồi chạy ngay, nay bị từ chối
        self.assert_field_error(
            self.infra.call("POST", "/api/scan-targets", self.body(schedule_kind="once", run_at=iso(point))),
            "run_at", "đã qua")

    # ---------- bật / tắt, xóa, phiên quét ----------

    def test_disable_and_enable(self):
        target = self.create(schedule_kind="interval", starts_at=iso(datetime.now() + timedelta(days=1)),
                             every_minutes=60)
        self.assertTrue(target["enabled"])
        self.assertIsNotNone(target["next_run_at"])
        status, off = self.infra.call("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": False})
        self.assertEqual((status, off["enabled"], off["next_run_at"]), (200, False, None))
        self.assertEqual(off["schedule"], target["schedule"])  # tắt không xóa lịch
        # Sửa form khi đang tắt không tự bật lại
        self.assertFalse(self.update(off, name=self.unique("Vẫn tắt"))["enabled"])
        status, on = self.infra.call("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": True})
        self.assertEqual((status, on["enabled"], on["next_run_at"]), (200, True, target["next_run_at"]))
        status, data = self.infra.call("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": "có"})
        self.assertEqual(status, 422, data)

        actions = [(row["action"], row["changes"]) for row in self.audit("scan_target", target["id"])]
        self.assertEqual(actions[1], ("update", {"enabled": ("bật", "tắt")}))
        self.assertEqual(actions[-1], ("update", {"enabled": ("tắt", "bật")}))

    def test_target_with_runs_cannot_be_deleted_only_disabled(self):
        target = self.create(credential_ids=self.cred_ids("ssh"), schedule_kind="interval",
                             starts_at="2020-01-01T00:00", every_minutes=60)
        due = datetime.fromisoformat(target["next_run_at"])
        now = minute(datetime.now())
        # Một phiên theo lịch, chèn thẳng vào database (NV-1.1.3 chưa có)
        self.execute("INSERT INTO scan_run (target_id, scheduled_for, requested_by_id, started_at, address_count, "
                     "heartbeat_at) VALUES (:t, :due, NULL, :now, 254, :now)", t=target["id"], due=due, now=now)

        # Lần chạy kế tiếp tính từ phiên theo lịch gần nhất: điểm vừa chạy không được chạy lại
        self.assertEqual(datetime.fromisoformat(self.get(target["id"])["next_run_at"]), due + timedelta(hours=1))

        status, data = self.infra.call("DELETE", f"/api/scan-targets/{target['id']}")
        self.assertEqual(status, 409, data)
        self.assertIn("đã có phiên quét", data["detail"])
        self.assertIn(target["name"], data["detail"])
        self.assertEqual(self.get(target["id"])["name"], target["name"])
        self.assertEqual(self.audit("scan_target", target["id"])[-1]["action"], "create")  # không có dòng delete

        status, off = self.infra.call("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": False})
        self.assertEqual((status, off["enabled"], off["next_run_at"]), (200, False, None))

    def test_delete_removes_child_rows_and_keeps_the_name_in_the_log(self):
        target = self.create(addresses=["10.30.0.0/28", "may-a.congty.local"], credential_ids=self.cred_ids("winrm", "snmp"),
                             schedule_kind="weekly", weekly=[{"weekday": 2, "at_time": "01:00"}])
        status, data = self.infra.call("DELETE", f"/api/scan-targets/{target['id']}")
        self.assertEqual(status, 204, data)
        self.assertEqual(self.infra.call("GET", f"/api/scan-targets/{target['id']}")[0], 404)
        for table in ("scan_target_address", "scan_target_credential", "scan_schedule_once",
                      "scan_schedule_interval", "scan_schedule_weekly"):
            self.assertEqual(self.rows(f"SELECT COUNT(*) FROM {table} WHERE target_id = :id", id=target["id"])[0][0], 0)
        # Bộ thông tin xác thực không bị xóa theo
        self.assertEqual(self.infra.call("GET", f"/api/scan-credentials/{self.creds['winrm']['id']}")[0], 200)
        last = self.audit("scan_target", target["id"])[-1]
        self.assertEqual((last["action"], last["changes"]), ("delete", {"name": (target["name"], None)}))
        # id của mục tiêu đã xóa không được cấp lại
        self.assertGreater(self.create()["id"], target["id"])

    def test_missing_target_is_404(self):
        for method, path, body in (
            ("GET", "/api/scan-targets/99999999", None),
            ("PUT", "/api/scan-targets/99999999", self.body()),
            ("PUT", "/api/scan-targets/99999999/enabled", {"enabled": False}),
            ("DELETE", "/api/scan-targets/99999999", None),
            ("DELETE", "/api/scan-exclusions/99999999", None),
        ):
            status, data = self.infra.call(method, path, body)
            self.assertEqual(status, 404, (method, path, data))
            self.assertIn("Không tìm thấy", data["detail"])

    # ---------- danh sách loại trừ ----------

    def test_exclusions_accept_ip_cidr_and_range_but_not_hostnames(self):
        a, b, _ = os.urandom(3)
        post = lambda **body: self.infra.call("POST", "/api/scan-exclusions", body)
        status, single = post(address=f" 10.{a}.{b}.201 ", note=" Máy chủ kế toán ")
        self.assertEqual((status, single["address"], single["note"]), (201, f"10.{a}.{b}.201", "Máy chủ kế toán"))
        status, cidr = post(address=f"10.{a}.{b}.77/26")
        self.assertEqual((status, cidr["address"], cidr["note"]), (201, f"10.{a}.{b}.64/26", None))
        status, span = post(address=f"10.{a}.{b}.10-20")
        self.assertEqual((status, span["address"]), (201, f"10.{a}.{b}.10-10.{a}.{b}.20"))

        self.assert_field_error(post(address="may-in.congty.local"), "address", "không nhận tên máy")
        self.assert_field_error(post(address="mayin"), "address", "không nhận tên máy")
        self.assert_field_error(post(address="10.0.0.300"), "address", "IPv4")
        self.assert_field_error(post(address=f"10.{a}.{b}.64/26"), "address", "đã có trong danh sách loại trừ", status=409)
        self.assert_field_error(post(address=f"10.{a}.{b}.100/26"), "address", "đã có trong danh sách loại trừ", status=409)
        status, data = post(address="")
        self.assertEqual((status, data["detail"][0]["loc"][-1]), (422, "address"))

        status, listed = self.infra.call("GET", "/api/scan-exclusions")
        mine = [x["address"] for x in listed if x["id"] in (single["id"], cidr["id"], span["id"])]
        self.assertEqual(mine, [span["address"], cidr["address"], single["address"]])  # theo địa chỉ đầu

        created = self.audit("scan_exclusion", single["id"])
        self.assertEqual(len(created), 1)
        self.assertEqual((created[0]["action"], created[0]["actor_id"], created[0]["actor_ip"]),
                         ("create", self.infra_id, "127.0.0.1"))
        self.assertEqual(created[0]["changes"], {"name": (None, single["address"]), "note": (None, "Máy chủ kế toán")})
        self.assertEqual(self.audit("scan_exclusion", cidr["id"])[0]["changes"], {"name": (None, cidr["address"])})

        status, _ = self.infra.call("DELETE", f"/api/scan-exclusions/{single['id']}")
        self.assertEqual(status, 204)
        status, listed = self.infra.call("GET", "/api/scan-exclusions")
        self.assertNotIn(single["id"], [x["id"] for x in listed])
        last = self.audit("scan_exclusion", single["id"])[-1]
        self.assertEqual((last["action"], last["changes"]), ("delete", {"name": (single["address"], None)}))

    # ---------- nhật ký kiểm toán ----------

    def test_every_write_adds_the_right_audit_rows(self):
        w, s, n = self.creds["winrm"], self.creds["ssh"], self.creds["snmp"]
        soon = minute(datetime.now() + timedelta(days=2))
        started = datetime.now().replace(microsecond=0)
        target = self.create(addresses=["10.40.0.0/24", "10.40.1.5"], credential_ids=[w["id"], s["id"]])
        log = self.audit("scan_target", target["id"])
        self.assertEqual(len(log), 1)
        self.assertEqual((log[0]["action"], log[0]["actor_id"], log[0]["actor_ip"]), ("create", self.infra_id, "127.0.0.1"))
        created_at = log[0]["created_at"]
        created_at = datetime.fromisoformat(created_at) if isinstance(created_at, str) else created_at
        self.assertLess(abs(created_at - started), timedelta(seconds=30))  # giờ máy chủ, không phải UTC
        self.assertEqual(log[0]["changes"], {
            "name": (None, target["name"]), "enabled": (None, "bật"),
            "addresses": (None, "2 dòng: 10.40.0.0/24, 10.40.1.5"),
            "credentials": (None, f"1. {w['name']}, 2. {s['name']}"),
        })  # không có lịch thì không có dòng schedule

        # Lưu lại không đổi gì: không thêm dòng nhật ký
        target = self.update(target)
        self.assertEqual(len(self.audit("scan_target", target["id"])), 1)

        # Mỗi thứ đổi một dòng thay đổi
        new_name = self.unique("Tên mới")
        target = self.update(target, name=new_name)
        self.assertEqual(self.audit("scan_target", target["id"])[-1]["changes"], {"name": (log[0]["changes"]["name"][1], new_name)})

        target = self.update(target, addresses=["10.40.0.0/24"])
        self.assertEqual(self.audit("scan_target", target["id"])[-1]["changes"],
                         {"addresses": ("2 dòng: 10.40.0.0/24, 10.40.1.5", "1 dòng: 10.40.0.0/24")})

        target = self.update(target, credential_ids=[s["id"], w["id"], n["id"]])  # đổi thứ tự và thêm một bộ
        self.assertEqual(self.audit("scan_target", target["id"])[-1]["changes"], {"credentials": (
            f"1. {w['name']}, 2. {s['name']}", f"1. {s['name']}, 2. {w['name']}, 3. {n['name']}")})

        target = self.update(target, schedule_kind="interval", starts_at=iso(soon), every_minutes=120)
        text_interval = f"Mỗi 2 giờ, tính từ {soon.strftime('%H:%M ngày %d/%m/%Y')}"
        self.assertEqual(self.audit("scan_target", target["id"])[-1]["changes"], {"schedule": (None, text_interval)})

        target = self.update(target, schedule_kind="weekly", weekly=[{"weekday": 5, "at_time": "14:00"}],
                             credential_ids=[])
        last = self.audit("scan_target", target["id"])[-1]
        self.assertEqual(last["action"], "update")
        self.assertEqual(last["changes"], {
            "schedule": (text_interval, "Hằng tuần: T7 lúc 14:00"),
            "credentials": (f"1. {s['name']}, 2. {w['name']}, 3. {n['name']}", None),
        })

        target = self.update(target, schedule_kind="none")
        self.assertEqual(self.audit("scan_target", target["id"])[-1]["changes"],
                         {"schedule": ("Hằng tuần: T7 lúc 14:00", None)})
        self.assertEqual([row["action"] for row in self.audit("scan_target", target["id"])],
                         ["create"] + ["update"] * 6)

    def test_long_lists_are_cut_to_the_column_but_still_compared_in_full(self):
        addresses = [f"10.50.{i}.0/28" for i in range(40)]  # viết ra dài hơn 255 ký tự
        target = self.create(addresses=addresses)
        (old, new), = [row["changes"]["addresses"] for row in self.audit("scan_target", target["id"])]
        self.assertEqual((old, len(new), new[-1]), (None, 255, "…"))
        self.assertTrue(new.startswith("40 dòng: 10.50.0.0/28, 10.50.1.0/28"))

        # Chỉ đổi dòng cuối: hai chuỗi giống hệt nhau trong 255 ký tự đầu, vẫn phải có dòng nhật ký
        target = self.update(target, addresses=addresses[:-1] + ["10.50.39.16/28"])
        log = self.audit("scan_target", target["id"])
        self.assertEqual([row["action"] for row in log], ["create", "update"])
        old, new = log[1]["changes"]["addresses"]
        self.assertEqual((len(old), len(new), old[-1], new[-1]), (255, 255, "…", "…"))

    # ---------- phân quyền ----------

    def test_auditor_reads_but_cannot_write_or_see_credentials(self):
        target = self.create(credential_ids=self.cred_ids("winrm", "ssh"), schedule_kind="weekly",
                             weekly=[{"weekday": 1, "at_time": "02:00"}])
        status, exclusion = self.infra.call("POST", "/api/scan-exclusions", {"address": self.unique_ip()})
        self.assertEqual(status, 201, exclusion)
        before = self.audit_count()

        status, listed = self.auditor.call("GET", "/api/scan-targets")
        self.assertEqual(status, 200)
        seen = self.get(target["id"], self.auditor)
        self.assertEqual(seen, [t for t in listed if t["id"] == target["id"]][0])
        self.assertEqual(seen["addresses"], target["addresses"])
        self.assertEqual(seen["schedule"], target["schedule"])
        for cred in seen["credentials"]:  # chỉ id, tên, loại; không tài khoản, không bí mật
            self.assertEqual(set(cred), {"id", "name", "kind"})
        status, exclusions = self.auditor.call("GET", "/api/scan-exclusions")
        self.assertEqual(status, 200)
        self.assertIn(exclusion["id"], [x["id"] for x in exclusions])
        status, log = self.auditor.call("GET", "/api/scan-targets/audit-log")  # nhật ký thay đổi: đọc được
        self.assertEqual(status, 200, log)
        self.assertEqual(log["items"][0]["object_type"], "scan_exclusion")
        self.assertEqual(log["items"][0]["object_id"], exclusion["id"])

        cred_id = self.creds["winrm"]["id"]
        refused = (
            ("POST", "/api/scan-targets", self.body()),
            ("PUT", f"/api/scan-targets/{target['id']}", self.body(name=target["name"])),
            ("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": False}),
            ("DELETE", f"/api/scan-targets/{target['id']}", None),
            ("POST", "/api/scan-exclusions", {"address": self.unique_ip()}),
            ("DELETE", f"/api/scan-exclusions/{exclusion['id']}", None),
            ("GET", "/api/scan-targets/credential-options", None),
            ("GET", "/api/scan-credentials", None),
            ("GET", f"/api/scan-credentials/{cred_id}", None),
            ("GET", "/api/scan-credentials/audit-log", None),
            ("PUT", f"/api/scan-credentials/{cred_id}", {"name": "x", "kind": "winrm", "username": "u"}),
            ("DELETE", f"/api/scan-credentials/{cred_id}", None),
        )
        for method, path, body in refused:
            status, data = self.auditor.call(method, path, body)
            self.assertEqual(status, 403, (method, path, data))
            self.assertEqual(data["detail"], "Tài khoản của bạn không có quyền làm thao tác này.")
        self.assertEqual(self.audit_count(), before)  # lần bị từ chối không ghi gì, kể cả dòng "view"
        self.assertEqual(self.get(target["id"]), target)  # không gì bị đổi

    def test_other_roles_are_refused_for_reads_and_writes(self):
        target = self.create()
        status, exclusion = self.infra.call("POST", "/api/scan-exclusions", {"address": self.unique_ip()})
        self.assertEqual(status, 201, exclusion)
        before = self.audit_count()
        calls = (
            ("GET", "/api/scan-targets", None),
            ("GET", f"/api/scan-targets/{target['id']}", None),
            ("GET", "/api/scan-targets/credential-options", None),
            ("GET", "/api/scan-targets/audit-log", None),
            ("GET", "/api/scan-exclusions", None),
            ("POST", "/api/scan-targets", self.body()),
            ("PUT", f"/api/scan-targets/{target['id']}", self.body(name=target["name"])),
            ("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": False}),
            ("DELETE", f"/api/scan-targets/{target['id']}", None),
            ("POST", "/api/scan-exclusions", {"address": self.unique_ip()}),
            ("DELETE", f"/api/scan-exclusions/{exclusion['id']}", None),
        )
        for role in ("manager", "helpdesk", "enduser"):
            client = self.users[role][1]
            for method, path, body in calls:
                status, data = client.call(method, path, body)
                self.assertEqual(status, 403, (role, method, path, data))
        anonymous = Client(self.server)
        for method, path, body in calls:
            status, data = anonymous.call(method, path, body)
            self.assertEqual(status, 401, (method, path, data))
        self.assertEqual(self.audit_count(), before)
        self.assertEqual(self.get(target["id"]), target)

    def test_admin_and_infra_can_do_everything(self):
        for client in (self.admin, self.infra):
            status, target = client.call("POST", "/api/scan-targets", self.body())
            self.assertEqual(status, 201, target)
            self.assertEqual(client.call("GET", "/api/scan-targets/credential-options")[0], 200)
            self.assertEqual(client.call("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": False})[0], 200)
            self.assertEqual(client.call("DELETE", f"/api/scan-targets/{target['id']}")[0], 204)

    # ---------- bí mật không lọt ra ----------

    def test_zz_no_secret_in_any_response_or_log(self):
        self.assertGreater(len(Client.seen), 100)
        for content in Client.seen:
            self.assertNotIn(MARK, content)
        self.assertNotIn(MARK, self.server.log_text())
        for (old, new) in self.rows("SELECT old_value, new_value FROM audit_log_change"):
            self.assertNotIn(MARK, (old or "") + (new or ""))


if __name__ == "__main__":
    unittest.main()
