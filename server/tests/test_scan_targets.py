"""Kiểm tra mục tiêu quét, danh sách loại trừ và lịch quét (NV-1.1.2).

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_scan_targets -v

Hai nhóm:
- `NextRunTests`, `ScheduleTextTests`: test thuần cho services/scan_schedule.py, không cần server.
- `ScanTargetApiTests`: cùng cách với test_scan_credentials.py, tự chạy uvicorn ở một cổng trống
  với database SQLite tạm rồi đọc thẳng database. Đặt ITAM_TEST_DATABASE_URL để chạy trên MySQL.
"""
import unittest
from datetime import datetime, time, timedelta
from types import SimpleNamespace

from app.services import scan_schedule
from app.services.scan_schedule import Interval, Once, Weekly, next_run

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

    # ----- bộ lập lịch giả: xem theo nhịp, trả kết quả lại làm phiên gần nhất -----

    def _simulate(self, schedule, start, stop, tick_seconds, skip=()):
        """Chạy một bộ lập lịch giả từ start tới stop, mỗi nhịp tick_seconds giây. `skip` là các
        khoảng (từ, đến) mà máy chủ tắt. Trả về danh sách scheduled_for đã tạo phiên."""
        started, last, now = [], None, start
        while now <= stop:
            if not any(a <= now < b for a, b in skip):
                due = next_run(schedule, now, last)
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


if __name__ == "__main__":
    unittest.main()
