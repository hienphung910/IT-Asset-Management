"""Tranh chấp khóa dòng `asset` giữa phiên quét, báo cáo của agent và thao tác cấp phát / thu hồi
(NV-1.1.3, đợt 2). Chỉ chạy trên MySQL: SQLite không có khóa dòng, cả tệp tự bỏ qua.

Chạy trong thư mục server/, với một database MySQL trống:
    ITAM_TEST_DATABASE_URL=mysql+pymysql://... .venv/bin/python -m unittest tests.test_scan_contention -v

Như tests/test_scan_device_api.py: máy chủ thật nhận báo cáo của agent và lời gọi cấp phát / thu
hồi, còn phiên quét chạy ngay trong tiến trình test với bộ dò và bộ kết nối giả, trên cùng một
database. Không test nào gửi gói tin ra ngoài 127.0.0.1.

Điều cần giữ: hai bên chờ nhau chứ không bên nào hỏng, không dòng kết quả quét nào mất, và sau
khi cả hai xong thì tài sản đúng theo quy tắc "agent thắng quét mạng".
"""
import os
import threading
import unittest
from unittest import mock

from sqlalchemy import event, func, select

from app.models import Asset, AssetAssignment, ScanResult
from app.services import scan_merge
from tests.api_harness import AgentMachine
from tests.test_scan_device_api import ApiTestCase
from tests.test_scan_merge import serial
from tests.test_scan_runs import rand, rand_mac

MYSQL = os.environ.get("ITAM_TEST_DATABASE_URL", "").startswith("mysql")
WAIT = 30  # giây: mọi chỗ chờ đều có hạn, để một lần kẹt khóa thành test đỏ chứ không treo


@unittest.skipUnless(MYSQL, "cần MySQL (ITAM_TEST_DATABASE_URL): SQLite không có khóa dòng")
class ContentionTestCase(ApiTestCase):

    def in_thread(self, work) -> tuple[threading.Thread, dict]:
        """Chạy `work` ở luồng khác; kết quả (hoặc ngoại lệ) nằm trong hộp trả về."""
        box: dict = {}

        def body():
            try:
                box["value"] = work()
            except BaseException as exc:  # noqa: BLE001 - đưa về luồng chính để test báo
                box["error"] = exc

        thread = threading.Thread(target=body, daemon=True)
        thread.start()
        return thread, box

    def finish(self, thread: threading.Thread, box: dict):
        thread.join(WAIT)
        self.assertFalse(thread.is_alive(), "luồng vẫn kẹt sau khi khóa đã nhả")
        if "error" in box:
            raise box["error"]
        return box["value"]

    def assert_waiting(self, thread: threading.Thread, what: str):
        thread.join(1.0)
        self.assertTrue(thread.is_alive(), f"{what} lẽ ra phải chờ khóa dòng asset")

    def paused_scan(self, *lasts: int):
        """Chạy một phiên quét ở luồng khác và giữ nó lại ngay sau bước so khớp của máy đầu tiên:
        dòng asset đang bị phiên khóa, dữ liệu đã ghi nhưng chưa commit. Trả (luồng, hộp, hàm nhả)."""
        entered, release = threading.Event(), threading.Event()
        real = scan_merge.merge

        def merge(db, device, result, **kwargs):
            real(db, device, result, **kwargs)
            db.flush()
            if not entered.is_set():
                entered.set()
                release.wait(WAIT)

        patcher = mock.patch.object(scan_merge, "merge", merge)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(release.set)
        thread, box = self.in_thread(lambda: self.scan(*lasts))
        self.assertTrue(entered.wait(WAIT), box.get("error"))
        return thread, box, release.set

    def hold_asset(self, asset: Asset):
        """Một kết nối khác giữ khóa dòng asset, như một thao tác của người dùng đang dở. Trả hàm nhả."""
        holder = self.Session()
        self.addCleanup(holder.close)
        holder.execute(select(Asset.id).where(Asset.id == asset.id).with_for_update())
        return holder.rollback

    def result_count(self, run_id: int) -> int:
        return self.fresh().scalar(select(func.count()).select_from(ScanResult).where(ScanResult.run_id == run_id))

    def employee(self) -> int:
        data = self.ok(self.admin.call("POST", "/api/employees",
                                       {"code": "NV-" + rand(6), "full_name": "Người Nhận Máy"}), 201)
        return data["id"]

    def assignments(self, asset: Asset) -> int:
        return self.fresh().scalar(select(func.count()).select_from(AssetAssignment)
                                   .where(AssetAssignment.asset_id == asset.id))

    def assert_server_clean(self):
        log = self.server.log_text()
        for bad in ("Traceback", "Deadlock", "Lock wait timeout", "Internal Server Error"):
            self.assertNotIn(bad, log)


class AgentAgainstScanTests(ContentionTestCase):

    def test_first_agent_report_arriving_while_a_scan_writes_the_asset(self):
        """Phiên quét vừa gắn và ghi đầy đủ vào một tài sản chưa có agent, chưa commit, thì báo cáo
        đầu tiên của agent trên chính máy đó tới. Báo cáo phải chờ, rồi agent thắng trọn vẹn:
        không cột nào, không dòng phần mềm nào của quét mạng còn sót lại."""
        sn, mac = serial(), rand_mac()
        asset = self.api_asset(serial_number=sn)
        self.deep_host(1, mac=mac, serial_number=sn, hostname="quet-" + rand(), os_name="Ubuntu",
                       os_version="22.04", software=[{"name": "chi-quet-thay", "version": "9"},
                                                     {"name": "bash", "version": "5.2"}])
        machine = AgentMachine(self.server, self.code, hostname="agent-" + rand())
        agent_host = "agent-" + rand()

        scan, scan_box, release = self.paused_scan(1)
        # os_version để trống: agent không biết thì cột phải trống, dù quét mạng vừa ghi "22.04"
        report, report_box = self.in_thread(lambda: machine.report(
            hostname=agent_host, serial_number=sn, mac_address=mac, os_name="Ubuntu",
            nics=[{"name": "eth0", "mac": mac, "ipv4": [self.ip(1)]}],
            software=[{"name": "bash", "version": "5.2"}, {"name": "chi-agent-thay", "version": "1"}]))
        self.assert_waiting(report, "báo cáo của agent")
        release()

        run_id = self.finish(scan, scan_box)
        self.ok(self.finish(report, report_box))
        self.assert_run_done(run_id)
        self.assertEqual(self.result_count(run_id), 1)
        self.assert_linked(1, asset, "serial")
        agent = self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))
        self.assertEqual((agent["asset"]["id"], agent["matched_by"]), (asset.id, "serial"))

        row = self.fresh().get(Asset, asset.id)
        self.assertEqual((row.hostname, row.os_name, row.os_version), (agent_host, "Ubuntu", None))
        self.assertEqual([(name, version) for _, name, version in self.asset_software(asset)],
                         [("bash", "5.2"), ("chi-agent-thay", "1")])
        self.assert_server_clean()

    def test_reports_and_scans_and_custody_keep_running_together(self):
        """Chạy dồn: agent báo cáo liên tục, phiên quét nối nhau, người dùng cấp phát rồi thu hồi,
        tất cả trên cùng hai tài sản (một có agent, một chỉ có quét mạng). Không lời gọi nào hỏng,
        không phiên nào mất dòng kết quả, và trạng thái cuối đúng với từng nguồn."""
        rounds = 12
        sn_p, sn_q, mac_p, mac_q = serial(), serial(), rand_mac(), rand_mac()
        with_agent = self.api_asset(serial_number=sn_p)
        scan_only = self.api_asset(serial_number=sn_q)
        host_p = self.deep_host(1, mac=mac_p, serial_number=sn_p, hostname="quet-p-" + rand(), software=[])
        host_q = self.deep_host(2, mac=mac_q, serial_number=sn_q, hostname="quet-q-" + rand(), software=[])
        self.assert_run_done(self.scan(1, 2))
        machine = AgentMachine(self.server, self.code, hostname="agent-" + rand())
        agent_host = "agent-" + rand()

        def agent_report(n: int):
            return machine.report(
                hostname=agent_host, serial_number=sn_p, mac_address=mac_p, os_version=f"agent-{n}",
                software=[{"name": "bash", "version": "5.2"}, {"name": f"goi-agent-{n % 3}", "version": str(n)}])

        self.ok(agent_report(0))
        employee = self.employee()
        # Chỉ số nguyên đi sang luồng khác: đối tượng ORM của self.db không dùng chung giữa các luồng
        asset_ids = (with_agent.id, scan_only.id)
        statuses: list[tuple[str, int]] = []
        note = threading.Lock()

        def record(what: str, result):
            with note:
                statuses.append((what, result[0]))

        def reports():
            for n in range(1, rounds * 3 + 1):
                record("report", agent_report(n))

        def custody():
            for _ in range(rounds):
                for asset_id in asset_ids:
                    record("checkout", self.admin.call("POST", f"/api/assets/{asset_id}/checkout",
                                                       {"employee_id": employee}))
                for asset_id in asset_ids:
                    record("checkin", self.admin.call("POST", f"/api/assets/{asset_id}/checkin", {}))

        def scans() -> list[int]:
            runs = []
            for n in range(1, rounds + 1):
                for host in (host_p, host_q):
                    host.report["os_version"] = f"quet-{n}"
                    host.software = [{"name": "bash", "version": "5.2"},
                                     {"name": f"goi-quet-{n % 3}", "version": str(n)}]
                runs.append(self.scan(1, 2))
            return runs

        threads = [self.in_thread(work) for work in (reports, custody, scans)]
        results = [self.finish(thread, box) for thread, box in threads]

        self.assertEqual([item for item in statuses if item[1] != 200], [])
        self.assertEqual(len(statuses), rounds * 3 + rounds * 4)
        for run_id in results[2]:
            self.assert_run_done(run_id)
            self.assertEqual(self.result_count(run_id), 2)
        self.assert_linked(1, with_agent, "serial")
        self.assert_linked(2, scan_only, "serial")

        last = rounds * 3
        row = self.fresh().get(Asset, with_agent.id)
        self.assertEqual((row.hostname, row.os_version, row.status), (agent_host, f"agent-{last}", "ready"))
        self.assertEqual([(name, version) for _, name, version in self.asset_software(with_agent)],
                         [("bash", "5.2"), (f"goi-agent-{last % 3}", str(last))])
        row = self.fresh().get(Asset, scan_only.id)
        self.assertEqual((row.hostname, row.os_version, row.status),
                         (host_q.report["hostname"], f"quet-{rounds}", "ready"))
        self.assertEqual([(name, version) for _, name, version in self.asset_software(scan_only)],
                         [("bash", "5.2"), (f"goi-quet-{rounds % 3}", str(rounds))])
        for asset in (with_agent, scan_only):
            self.assertEqual(self.assignments(asset), 0)
            self.assertEqual([action for action, _, _ in self.custody(asset.id)],
                             ["create"] + ["checkout", "checkin"] * rounds)
        self.assert_server_clean()


class CustodyAgainstScanTests(ContentionTestCase):

    def test_checkout_and_checkin_wait_for_a_scan_writing_the_asset(self):
        sn = serial()
        asset = self.api_asset(serial_number=sn)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, hostname="quet-" + rand(), os_version="1")
        employee = self.employee()

        asset_id = asset.id
        scan, scan_box, release = self.paused_scan(1)
        call, call_box = self.in_thread(lambda: self.admin.call(
            "POST", f"/api/assets/{asset_id}/checkout", {"employee_id": employee}))
        self.assert_waiting(call, "cấp phát")
        release()
        first = self.finish(scan, scan_box)
        out = self.ok(self.finish(call, call_box))
        self.assertEqual((out["status"], out["assigned_employee"]["id"]), ("deployed", employee))
        self.assertEqual(self.assignments(asset), 1)

        host.report["os_version"] = "2"
        scan, scan_box, release = self.paused_scan(1)
        call, call_box = self.in_thread(lambda: self.admin.call("POST", f"/api/assets/{asset_id}/checkin", {}))
        self.assert_waiting(call, "thu hồi")
        release()
        second = self.finish(scan, scan_box)
        out = self.ok(self.finish(call, call_box))
        self.assertEqual((out["status"], out["assigned_employee"]), ("ready", None))
        self.assertEqual(self.assignments(asset), 0)

        for run_id in (first, second):
            self.assert_run_done(run_id)
            self.assertEqual(self.result_count(run_id), 1)
        self.assert_linked(1, asset, "serial")
        row = self.fresh().get(Asset, asset.id)
        self.assertEqual((row.hostname, row.os_version, row.status), (host.report["hostname"], "2", "ready"))
        self.assertEqual([action for action, _, _ in self.custody(asset.id)], ["create", "checkout", "checkin"])
        self.assert_server_clean()

    def test_scan_waits_for_a_user_holding_the_asset_row(self):
        sn = serial()
        asset = self.api_asset(serial_number=sn)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, hostname="quet-" + rand())
        release = self.hold_asset(asset)

        scan, box = self.in_thread(lambda: self.scan(1))
        self.assert_waiting(scan, "phiên quét")
        release()
        run_id = self.finish(scan, box)

        self.assert_run_done(run_id)
        self.assertEqual(self.result_count(run_id), 1)
        self.assert_linked(1, asset, "serial")
        self.assertEqual(self.fresh().get(Asset, asset.id).hostname, host.report["hostname"])

    def test_lock_held_past_the_timeout_keeps_the_result_and_the_next_run_links(self):
        """Khóa bị giữ lâu hơn hạn chờ của InnoDB: bước so khớp hỏng hai lần thì phiên vẫn lưu dòng
        kết quả, câu kết thúc nói rõ còn một máy chưa so khớp, và phiên sau gắn được."""
        def short_wait(connection, record, proxy):
            cursor = connection.cursor()
            cursor.execute("SET SESSION innodb_lock_wait_timeout = 1")
            cursor.close()

        event.listen(self.engine, "checkout", short_wait)
        self.addCleanup(self.engine.dispose)  # bỏ các kết nối đã bị đổi hạn chờ
        self.addCleanup(event.remove, self.engine, "checkout", short_wait)

        sn = serial()
        asset = self.api_asset(serial_number=sn)
        before = self.snapshot(asset)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, hostname="quet-" + rand())
        release = self.hold_asset(asset)

        scan, box = self.in_thread(lambda: self.scan(1))
        run_id = self.finish(scan, box)
        release()

        end = self.end_of(run_id)
        self.assertEqual(end.result, "done")
        self.assertIn("Chưa so khớp được 1 máy với tài sản", end.message)
        self.assertEqual(self.result_count(run_id), 1)
        self.assertIsNone(self.link(self.device_at(1)))
        self.assertEqual(self.snapshot(asset), before)

        self.assert_run_done(self.scan(1))
        self.assert_linked(1, asset, "serial")
        self.assertEqual(self.fresh().get(Asset, asset.id).hostname, host.report["hostname"])
