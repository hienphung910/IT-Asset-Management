"""Kiểm tra việc gắn thiết bị quét với tài sản ở lớp dịch vụ (NV-1.1.3, đợt 2): services/scan_merge.py.

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_scan_merge -v

Dùng lại khung của tests/test_scan_runs.py: `Runner` chạy ngay trong tiến trình test với bộ dò và
bộ kết nối giả, không test nào gửi một gói tin. Tài sản và agent ở đây được tạo thẳng bằng ORM;
việc "MAC do báo cáo agent THẬT ghi vào khớp với MAC của kết quả quét" được kiểm ở
tests/test_scan_device_api.py, nơi báo cáo đi qua API.

Serial, MAC, tên máy đều ngẫu nhiên, nên chạy lại trên cùng một database (MySQL qua
ITAM_TEST_DATABASE_URL) vẫn được.
"""
import threading
import unittest
from datetime import datetime, timedelta
from unittest import mock

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models import (
    Agent, Asset, AssetSoftware, CustodyLog, EnrollmentCode, ScanDevice, ScanDeviceHold, ScanDeviceIdentity,
    ScanDeviceLink, ScanDevicePending, ScanResult,
)
from app.scanner import ProbeResult, guess_device_type
from app.services import inventory, scan_merge
from tests import test_scan_runs as base
from tests.test_scan_runs import FakeHost, rand, rand_mac

# Các trường do người quản lý: không lần quét nào được đổi
MANAGED = ("asset_tag", "name", "serial_number", "model_id", "status", "notes")
TECHNICAL = ("hostname", "bios_uuid", "mac_address", "ip_address", "os_name", "os_version", "hardware",
             "first_seen", "last_seen")


def serial() -> str:
    return "SN-" + rand(5).upper()


class MergeTestCase(base.ServiceTestCase):

    def setUp(self):
        super().setUp()
        self.cred = self.make_cred("Bộ SSH " + rand())
        self.names: dict[str, str] = {}  # ip → tên máy mà bộ dò "tra DNS ngược" ra
        real = self.net.prober

        def prober(ip: str) -> ProbeResult:
            probe = real(ip)
            probe.hostname = self.names.get(ip)
            return probe

        self.runner.prober = prober

    # ---------- dựng dữ liệu ----------

    def make_asset(self, **fields) -> Asset:
        fields.setdefault("name", "Máy thử " + rand())
        fields.setdefault("asset_tag", "TS-T" + rand(5).upper())
        fields.setdefault("notes", "Ghi chú của người quản lý")
        asset = Asset(**fields)
        self.db.add(asset)
        self.db.commit()
        return asset

    def give_agent(self, asset: Asset, *, last_seen: datetime | None = None) -> Agent:
        code = EnrollmentCode(name="Mã " + rand(), code_hash=rand(16), hint="ITAM-xxxx", created_by_id=self.user.id)
        self.db.add(code)
        self.db.flush()
        agent = Agent(token_hash=rand(16), enrollment_code_id=code.id, asset_id=asset.id, hostname="agent-" + rand(),
                      enrolled_at=datetime.now(), last_seen=last_seen, matched_by="serial")
        self.db.add(agent)
        self.db.commit()
        return agent

    def deep_host(self, last: int, *, mac: str | None = None, software=(), **report) -> FakeHost:
        """Một máy quét sâu được. `report` là báo cáo máy tự gửi; không có khóa nào mặc định."""
        ip = self.ip(last)
        nics = report.pop("nics", [{"name": "eth0", "mac": mac, "ipv4": [ip]}] if mac else [])
        return self.net.add(FakeHost(ip, mac=mac, accept=(self.cred.name,),
                                     report=dict(report, mac_address=mac, nics=nics),
                                     software=None if software is None else list(software)))

    def shallow_host(self, last: int, *, mac: str | None = None, hostname: str | None = None) -> FakeHost:
        ip = self.ip(last)
        if hostname:
            self.names[ip] = hostname
        return self.net.add(FakeHost(ip, mac=mac, ports=(80,)))

    def scan(self, *lasts: int) -> int:
        target = self.make_target([self.ip(last) for last in lasts], [self.cred])
        return self.run_now(target)

    # ---------- đọc lại ----------

    def device_at(self, last: int) -> ScanDevice:
        row = self.fresh().scalar(select(ScanResult).where(ScanResult.ip_address == self.ip(last))
                                  .order_by(ScanResult.id.desc()).limit(1))
        self.assertIsNotNone(row, f"không có kết quả nào ở {self.ip(last)}")
        return row.device

    def link(self, device: ScanDevice) -> ScanDeviceLink | None:
        return self.fresh().get(ScanDeviceLink, device.id)

    def reason(self, device: ScanDevice) -> str | None:
        row = self.fresh().get(ScanDevicePending, device.id)
        return row.reason if row is not None else None

    def held(self, device: ScanDevice) -> bool:
        """Có dòng scan_device_hold (một người đã bỏ gắn thiết bị này)."""
        return self.fresh().get(ScanDeviceHold, device.id) is not None

    def assert_linked(self, last: int, asset: Asset, matched_by: str) -> ScanDevice:
        device = self.device_at(last)
        link = self.link(device)
        self.assertIsNotNone(link, self.reason(device))
        self.assertEqual((link.asset_id, link.matched_by), (asset.id, matched_by))
        self.assertIsNone(self.reason(device))  # bất biến: có link thì không có pending
        self.assertFalse(self.held(device))  # bất biến: dòng hold chỉ có ở thiết bị đang chờ
        return device

    def assert_pending(self, last: int, reason: str) -> ScanDevice:
        device = self.device_at(last)
        self.assertIsNone(self.link(device))
        self.assertEqual(self.reason(device), reason)
        return device

    def snapshot(self, asset: Asset, fields=MANAGED + TECHNICAL) -> dict:
        row = self.fresh().get(Asset, asset.id)
        return {field: getattr(row, field) for field in fields}

    def asset_software(self, asset: Asset) -> list[tuple]:
        rows = self.fresh().execute(select(AssetSoftware.id, AssetSoftware.name, AssetSoftware.version)
                                    .where(AssetSoftware.asset_id == asset.id).order_by(AssetSoftware.name)).all()
        return [tuple(row) for row in rows]

    def logs(self, asset: Asset) -> int:
        return self.fresh().scalar(select(func.count()).select_from(CustodyLog).where(CustodyLog.asset_id == asset.id))

    def assert_run_done(self, run_id: int, message: str | None = None):
        end = self.end_of(run_id)
        self.assertEqual((end.result, end.message), ("done", message))


# ============================== So khớp ==============================

class DeepMatchTests(MergeTestCase):

    def test_match_by_serial_writes_everything_to_an_asset_without_agent(self):
        sn, mac, host = serial(), rand_mac(), "may-" + rand()
        asset = self.make_asset(serial_number=sn.lower())  # khác hoa thường vẫn khớp
        before = self.snapshot(asset, MANAGED)
        self.deep_host(1, mac=mac, hostname=host, serial_number=sn, bios_uuid="uuid-" + rand(), manufacturer="Dell Inc.",
                       model="OptiPlex", bios_version="1.2", os_name="Ubuntu 24.04", os_version="24.04", kernel="6.8",
                       cpu_model="Intel i5", cpu_cores=6, cpu_threads=12, memory_mb=16000,
                       disks=[{"name": "sda", "model": "ST1000", "serial": "D1", "size_gb": 931.5, "kind": "hdd"}],
                       software=[{"name": "bash", "version": "5.2"}, {"name": "curl", "version": None}])
        started = datetime.now().replace(microsecond=0)
        self.assert_run_done(self.scan(1))

        device = self.assert_linked(1, asset, "serial")
        row = self.fresh().get(Asset, asset.id)
        self.assertEqual((row.hostname, row.mac_address, row.ip_address, row.os_name, row.os_version),
                         (host, mac, self.ip(1), "Ubuntu 24.04", "24.04"))
        self.assertEqual(row.bios_uuid, device.identity.bios_uuid)
        self.assertEqual(row.hardware, {
            "platform": "linux", "serial_number": sn, "manufacturer": "Dell Inc.", "model": "OptiPlex",
            "bios_version": "1.2", "kernel": "6.8", "cpu_model": "Intel i5", "cpu_cores": 6, "cpu_threads": 12,
            "memory_mb": 16000,
            "disks": [{"name": "sda", "model": "ST1000", "serial": "D1", "size_gb": 931.5, "kind": "hdd"}],
            "nics": [{"name": "eth0", "mac": mac, "ipv4": [self.ip(1)]}],
        })
        self.assertGreaterEqual(row.last_seen, started)
        self.assertEqual(row.first_seen, row.last_seen)
        self.assertEqual([(name, version) for _, name, version in self.asset_software(asset)],
                         [("bash", "5.2"), ("curl", "")])
        # Trường do người quản lý không đổi, và tự gắn không ghi chuỗi lưu ký
        self.assertEqual(self.snapshot(asset, MANAGED), before)
        self.assertEqual(self.logs(asset), 0)

    def test_match_by_bios_uuid(self):
        uuid = "uuid-" + rand(6)
        asset = self.make_asset(bios_uuid=uuid)
        self.deep_host(1, mac=rand_mac(), bios_uuid=uuid.upper(), serial_number="To be filled by O.E.M.")
        self.scan(1)
        self.assert_linked(1, asset, "bios_uuid")

    def test_match_by_mac_of_a_secondary_card(self):
        primary, other = rand_mac(), rand_mac()
        asset = self.make_asset(mac_address=other)
        self.deep_host(1, mac=primary, nics=[{"name": "eth0", "mac": primary, "ipv4": [self.ip(1)]},
                                             {"name": "wlan0", "mac": other, "ipv4": []}])
        self.scan(1)
        self.assert_linked(1, asset, "mac")

    def test_match_by_self_reported_hostname(self):
        host = "ws-" + rand(5)
        asset = self.make_asset(hostname=host)
        self.deep_host(1, mac=rand_mac(), hostname=host.upper())
        self.scan(1)
        self.assert_linked(1, asset, "hostname")

    def test_reverse_dns_name_is_never_used_even_for_a_deep_device(self):
        """Máy quét sâu được nhưng không tự báo tên: tên từ DNS ngược nằm ở scan_device.hostname,
        và không được dùng để gắn."""
        host = "dns-" + rand(5)
        self.make_asset(hostname=host)
        self.deep_host(1, mac=rand_mac(), os_name="RouterOS")
        self.names[self.ip(1)] = host
        self.scan(1)
        device = self.assert_pending(1, inventory.NO_MATCH)
        self.assertEqual(device.hostname, host)

    def test_no_match_then_match_at_a_later_run(self):
        sn = serial()
        self.deep_host(1, mac=rand_mac(), serial_number=sn)
        self.scan(1)
        self.assert_pending(1, inventory.NO_MATCH)
        asset = self.make_asset(serial_number=sn)  # người quản lý nhập tài sản đúng serial
        self.scan(1)
        self.assert_linked(1, asset, "serial")

    def test_several_assets_with_the_same_hostname(self):
        host = "trung-" + rand(5)
        first, second = self.make_asset(hostname=host), self.make_asset(hostname=host)
        self.deep_host(1, mac=rand_mac(), hostname=host)
        self.scan(1)
        self.assert_pending(1, f"Có nhiều tài sản cùng tên máy với máy này ({first.asset_tag}, {second.asset_tag}). "
                               "Kiểm tra rồi gắn bằng tay vào đúng tài sản.")

    def test_same_mac_but_different_serial(self):
        mac, recorded, reported = rand_mac(), serial(), serial()
        asset = self.make_asset(serial_number=recorded, mac_address=mac)
        before = self.snapshot(asset)
        self.deep_host(1, mac=mac, serial_number=reported)
        self.scan(1)
        self.assert_pending(1, f"Trùng địa chỉ MAC với tài sản {asset.asset_tag} nhưng serial khác nhau (máy báo "
                               f"{reported}, tài sản ghi {recorded}). Kiểm tra rồi gắn bằng tay nếu đúng là một máy.")
        self.assertEqual(self.snapshot(asset), before)

    def test_junk_identity_never_matches(self):
        self.make_asset(hostname="localhost", bios_uuid="03000200-0400-0500-0006-000700080009")
        self.deep_host(1, mac=rand_mac(), hostname="localhost", serial_number="0000000",
                       bios_uuid="03000200-0400-0500-0006-000700080009")
        self.scan(1)
        self.assert_pending(1, inventory.NO_MATCH)

    def test_asset_with_an_agent_is_not_a_conflict(self):
        """Cùng một máy vừa có agent vừa trả lời trên mạng: thiết bị quét vẫn gắn vào tài sản đó."""
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.give_agent(asset)
        self.deep_host(1, mac=rand_mac(), serial_number=sn)
        self.scan(1)
        self.assert_linked(1, asset, "serial")

    def test_asset_held_by_another_scan_device(self):
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), serial_number=sn, hostname="may-dau-" + rand())
        self.scan(1)
        first = self.assert_linked(1, asset, "serial")
        self.deep_host(2, mac=rand_mac(), serial_number=sn)
        self.assert_run_done(self.scan(2))
        self.assert_pending(2, f"Khớp tài sản {asset.asset_tag} theo serial, nhưng tài sản này đang gắn với thiết bị "
                               f"quét khác ({first.hostname}). Nếu đây là cùng một máy thì bỏ gắn thiết bị quét đó trước.")
        self.assert_linked(1, asset, "serial")

    def test_reason_is_not_rewritten_when_unchanged(self):
        self.deep_host(1, mac=rand_mac(), serial_number=serial())
        self.scan(1)
        self.assert_pending(1, inventory.NO_MATCH)
        with mock.patch.object(scan_merge, "set_pending", wraps=scan_merge.set_pending) as spy:
            self.scan(1)
        self.assertEqual(spy.call_count, 1)
        self.assertFalse(self.db.is_modified(self.fresh().get(ScanDevicePending, self.device_at(1).id)))
        self.assert_pending(1, inventory.NO_MATCH)


class ShallowMatchTests(MergeTestCase):

    def test_shallow_device_links_by_mac_only(self):
        mac = rand_mac()
        asset = self.make_asset(mac_address=mac, serial_number=serial(), os_name="Windows 11",
                                hardware={"cpu_model": "CPU cũ"})
        before = self.snapshot(asset)
        self.shallow_host(1, mac=mac)
        started = datetime.now().replace(microsecond=0)
        self.assert_run_done(self.scan(1))
        self.assert_linked(1, asset, "mac")
        after = self.snapshot(asset)
        # Kết quả nông chỉ đẩy thời điểm thấy; không cột kỹ thuật nào khác đổi, không xóa gì
        self.assertGreaterEqual(after.pop("last_seen"), started)
        self.assertIsNotNone(after.pop("first_seen"))
        for key in ("last_seen", "first_seen"):
            before.pop(key)
        self.assertEqual(after, before)
        self.assertEqual(self.logs(asset), 0)

    def test_hostname_alone_never_links_a_shallow_device(self):
        host = "ws-" + rand(5)
        asset = self.make_asset(hostname=host)
        before = self.snapshot(asset)
        self.shallow_host(1, hostname=host)                  # không có MAC
        self.shallow_host(2, hostname=host, mac=rand_mac())  # có MAC nhưng MAC không khớp
        self.scan(1, 2)
        self.assertEqual(self.assert_pending(1, scan_merge.NO_MAC).hostname, host)
        self.assert_pending(2, scan_merge.SHALLOW_NO_MATCH)
        self.assertEqual(self.snapshot(asset), before)

    def test_mac_matching_two_assets_is_not_linked(self):
        mac = rand_mac()
        first, second = self.make_asset(mac_address=mac), self.make_asset(mac_address=mac)
        self.shallow_host(1, mac=mac)
        self.scan(1)
        self.assert_pending(1, f"Có nhiều tài sản cùng địa chỉ MAC với máy này ({first.asset_tag}, {second.asset_tag}). "
                               "Kiểm tra rồi gắn bằng tay vào đúng tài sản.")

    def test_device_once_scanned_deep_keeps_deep_rules_on_a_shallow_result(self):
        """Sâu hay nông xét theo dữ liệu đã lưu: thiết bị từng báo serial khác với tài sản không
        được gắn lại theo MAC chỉ vì lần này không đăng nhập được."""
        mac, recorded, reported = rand_mac(), serial(), serial()
        asset = self.make_asset(serial_number=recorded, mac_address=mac)
        host = self.deep_host(1, mac=mac, serial_number=reported)
        self.scan(1)
        conflict = (f"Trùng địa chỉ MAC với tài sản {asset.asset_tag} nhưng serial khác nhau (máy báo {reported}, "
                    f"tài sản ghi {recorded}). Kiểm tra rồi gắn bằng tay nếu đúng là một máy.")
        self.assert_pending(1, conflict)
        host.accept = ()  # lần sau sai mật khẩu: chỉ còn kết quả nông
        self.scan(1)
        self.assertEqual(self.results(self.scan(1))[self.ip(1)].outcome, "shallow")
        self.assert_pending(1, conflict)


# ============================== Ghi vào tài sản ==============================

class WriteTests(MergeTestCase):

    def test_agent_wins_only_last_seen_moves(self):
        sn = serial()
        old = datetime(2026, 1, 2, 3, 4, 5)
        asset = self.make_asset(serial_number=sn, hostname="ten-do-agent-ghi", mac_address=rand_mac(), os_name="Windows 11",
                                ip_address="10.9.9.9", hardware={"cpu_model": "CPU do agent ghi"}, first_seen=old,
                                last_seen=old)
        self.db.add(AssetSoftware(asset_id=asset.id, name="Phần mềm do agent ghi", version="1"))
        self.db.commit()
        self.give_agent(asset, last_seen=old)
        before = self.snapshot(asset)
        software = self.asset_software(asset)
        self.deep_host(1, mac=rand_mac(), serial_number=sn, hostname="ten-do-quet-thay", os_name="Ubuntu",
                       cpu_model="CPU do quét thấy", software=[{"name": "bash", "version": "5"}])
        started = datetime.now().replace(microsecond=0)
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        after = self.snapshot(asset)
        self.assertGreaterEqual(after.pop("last_seen"), started)
        before.pop("last_seen")
        self.assertEqual(after, before)  # kể cả first_seen
        self.assertEqual(self.asset_software(asset), software)

    def test_agent_linking_right_after_a_scan_wrote_leaves_nothing_of_the_scan(self):
        """Request của agent đã nạp tài sản TRƯỚC khi phiên quét commit (hai transaction chạy
        chồng nhau). Khi agent ghi, nó phải đọc lại dòng asset: cột nào agent báo trống thì về
        trống, không giữ giá trị quét mạng vừa ghi. Trên MySQL bước đọc lại này còn khóa dòng
        (tests/test_scan_contention.py)."""
        sn, mac = serial(), rand_mac()
        asset = self.make_asset(serial_number=sn)
        other = self.Session()
        self.addCleanup(other.close)
        stale = other.get(Asset, asset.id)
        self.assertIsNone(stale.os_version)

        self.deep_host(1, mac=mac, serial_number=sn, hostname="quet-" + rand(), os_name="Ubuntu",
                       os_version="22.04", software=[{"name": "chi-quet-thay", "version": "9"}])
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        self.assertEqual(self.snapshot(asset)["os_version"], "22.04")

        code = EnrollmentCode(name="Mã " + rand(), code_hash=rand(16), hint="ITAM-xxxx", created_by_id=self.user.id)
        other.add(code)
        other.flush()
        agent = Agent(token_hash=rand(16), enrollment_code_id=code.id, hostname="agent-" + rand(),
                      enrolled_at=datetime.now(), last_seen=datetime.now(),
                      report={"hostname": "agent-" + rand(), "serial_number": sn, "os_name": "Ubuntu"},
                      software=[{"name": "chi-agent-thay", "version": "1"}])
        other.add(agent)
        inventory.link(other, agent, stale, "serial")
        other.commit()

        after = self.snapshot(asset)
        self.assertEqual((after["hostname"], after["os_name"], after["os_version"], after["mac_address"]),
                         (agent.report["hostname"], "Ubuntu", None, None))
        self.assertEqual([(name, version) for _, name, version in self.asset_software(asset)],
                         [("chi-agent-thay", "1")])
        self.assertEqual({k: after[k] for k in MANAGED}, {k: getattr(asset, k) for k in MANAGED})

    def test_last_seen_never_moves_backwards(self):
        sn = serial()
        future = datetime.now().replace(microsecond=0) + timedelta(days=1)
        asset = self.make_asset(serial_number=sn, first_seen=future, last_seen=future)
        self.give_agent(asset, last_seen=future)
        self.deep_host(1, mac=rand_mac(), serial_number=sn)
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        self.assertEqual(self.fresh().get(Asset, asset.id).last_seen, future)

    def test_deep_result_never_blanks_a_column(self):
        """Quét qua một giao thức chỉ thấy một phần của máy: khóa báo cáo không có thì cột của tài
        sản giữ nguyên, kể cả từng khóa trong hardware."""
        sn = serial()
        asset = self.make_asset(serial_number=sn, hostname="ten-cu", bios_uuid="uuid-cu-" + rand(), os_name="Windows 11",
                                os_version="23H2", ip_address="10.8.8.8", mac_address=rand_mac(),
                                hardware={"platform": "windows", "cpu_model": "CPU cũ", "memory_mb": 8000,
                                          "disks": [{"name": "disk0"}], "bios_version": "0.9"})
        before = self.snapshot(asset)
        self.deep_host(1, serial_number=sn, cpu_model="CPU mới")  # không MAC, không tên, không hệ điều hành
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        after = self.snapshot(asset)
        for key in ("hostname", "bios_uuid", "os_name", "os_version", "mac_address"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(after["ip_address"], self.ip(1))
        hardware = after["hardware"]
        self.assertEqual((hardware["cpu_model"], hardware["memory_mb"], hardware["disks"], hardware["bios_version"]),
                         ("CPU mới", 8000, [{"name": "disk0"}], "0.9"))
        self.assertEqual(hardware["serial_number"], sn)
        self.assertEqual(hardware["platform"], "linux")

    def test_software_none_keeps_asset_software_and_empty_list_clears_it(self):
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn,
                              software=[{"name": "bash", "version": "5"}, {"name": "curl", "version": "8"}])
        self.scan(1)
        first = self.asset_software(asset)
        self.assertEqual([name for _, name, _ in first], ["bash", "curl"])

        host.software = None  # lần này không thu được danh sách phần mềm
        self.scan(1)
        self.assertEqual(self.asset_software(asset), first)

        host.software = [{"name": "bash", "version": "5"}, {"name": "git", "version": "2"}]
        self.scan(1)
        second = self.asset_software(asset)
        self.assertEqual([name for _, name, _ in second], ["bash", "git"])
        self.assertEqual(second[0], first[0])  # dòng không đổi giữ nguyên id

        host.software = []  # máy không còn phần mềm nào
        self.scan(1)
        self.assertEqual(self.asset_software(asset), [])

    def test_error_result_only_touches_last_seen(self):
        mac, sn = rand_mac(), serial()
        asset = self.make_asset(serial_number=sn)
        host = self.deep_host(1, mac=mac, serial_number=sn, os_name="Ubuntu")
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        self.db.execute(Asset.__table__.update().where(Asset.id == asset.id).values(last_seen=datetime(2026, 1, 1)))
        self.db.commit()
        before = self.snapshot(asset)
        host.collect_error = base.ScanError("collect", "Thu thập lỗi.")
        run_id = self.scan(1)
        self.assertEqual(self.results(run_id)[self.ip(1)].outcome, "error")
        after = self.snapshot(asset)
        self.assertGreater(after.pop("last_seen"), before.pop("last_seen"))
        self.assertEqual(after, before)


# ============================== Ba chốt chống ghi nhầm máy ==============================

class GuardTests(MergeTestCase):

    def test_guard_1_auto_link_by_mac_is_dropped_when_the_serial_differs(self):
        mac, recorded, reported = rand_mac(), serial(), serial()
        asset = self.make_asset(serial_number=recorded, mac_address=mac, os_name="Windows 11")
        host = self.shallow_host(1, mac=mac)
        self.scan(1)
        self.assert_linked(1, asset, "mac")
        before = self.snapshot(asset)

        # Lần sau quét sâu được: máy mang MAC đó báo serial khác với tài sản
        host.ports, host.accept = (22,), (self.cred.name,)
        host.report = {"serial_number": reported, "mac_address": mac, "os_name": "Ubuntu", "hostname": "may-la"}
        self.assert_run_done(self.scan(1))
        conflict = (f"Trùng địa chỉ MAC với tài sản {asset.asset_tag} nhưng serial khác nhau (máy báo {reported}, "
                    f"tài sản ghi {recorded}). Kiểm tra rồi gắn bằng tay nếu đúng là một máy.")
        self.assert_pending(1, conflict)
        self.assertEqual(self.snapshot(asset), before)  # không ghi gì, kể cả last_seen
        self.assertEqual(self.asset_software(asset), [])

        # Các lần sau (sâu hay nông) không gắn lại
        self.scan(1)
        self.assert_pending(1, conflict)
        host.accept = ()
        self.scan(1)
        self.assert_pending(1, conflict)
        self.assertEqual(self.snapshot(asset), before)

    def test_guard_1_also_protects_an_asset_that_has_an_agent(self):
        mac, recorded = rand_mac(), serial()
        asset = self.make_asset(serial_number=recorded, mac_address=mac)
        self.give_agent(asset)
        host = self.shallow_host(1, mac=mac)
        self.scan(1)
        self.assert_linked(1, asset, "mac")
        before = self.snapshot(asset)
        host.ports, host.accept = (22,), (self.cred.name,)
        host.report = {"serial_number": serial(), "mac_address": mac}
        self.scan(1)
        self.assertIsNone(self.link(self.device_at(1)))
        self.assertEqual(self.snapshot(asset), before)

    def test_guard_1_serial_link_is_dropped_when_the_machine_reports_another_serial(self):
        mac, sn, new = rand_mac(), serial(), serial()
        asset = self.make_asset(serial_number=sn)
        host = self.deep_host(1, mac=mac, serial_number=sn)
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        before = self.snapshot(asset)
        host.report = dict(host.report, serial_number=new, os_name="Hệ điều hành của máy khác")
        self.scan(1)
        self.assert_pending(1, f"Thiết bị này từng tự gắn với tài sản {asset.asset_tag}, nhưng nay máy báo serial {new} "
                               f"còn tài sản ghi {sn}. Kiểm tra rồi gắn bằng tay nếu đúng là một máy.")
        self.assertEqual(self.snapshot(asset), before)

    def test_guard_1_leaves_a_manual_link_alone(self):
        """Gắn bằng tay là quyết định của người: serial khác cũng không tự gỡ, dữ liệu vẫn được ghi."""
        mac, recorded, reported = rand_mac(), serial(), serial()
        asset = self.make_asset(serial_number=recorded)
        host = self.shallow_host(1, mac=mac)
        self.scan(1)
        device = self.assert_pending(1, scan_merge.SHALLOW_NO_MATCH)
        for matched_by in ("manual", "created"):
            self.db.execute(ScanDevicePending.__table__.delete().where(ScanDevicePending.device_id == device.id))
            self.db.execute(ScanDeviceLink.__table__.delete().where(ScanDeviceLink.device_id == device.id))
            self.db.add(ScanDeviceLink(device_id=device.id, asset_id=asset.id, matched_by=matched_by))
            self.db.commit()
            host.ports, host.accept = (22,), (self.cred.name,)
            host.report = {"serial_number": reported, "mac_address": mac, "os_name": "Ubuntu " + matched_by}
            self.scan(1)
            self.assert_linked(1, asset, matched_by)
            row = self.fresh().get(Asset, asset.id)
            self.assertEqual((row.os_name, row.serial_number, row.hardware["serial_number"]),
                             ("Ubuntu " + matched_by, recorded, reported))

    def test_guard_2_another_machine_at_the_same_ip_becomes_a_new_device(self):
        """Hai máy không báo MAC lần lượt dùng một IP: serial khác thì là thiết bị khác."""
        first_sn, second_sn = serial(), serial()
        asset = self.make_asset(serial_number=first_sn)
        host = self.deep_host(1, serial_number=first_sn, os_name="Máy thứ nhất")
        self.scan(1)
        first = self.assert_linked(1, asset, "serial")
        before = self.snapshot(asset)

        host.report = {"serial_number": second_sn, "os_name": "Máy thứ hai"}
        self.assert_run_done(self.scan(1))
        second = self.assert_pending(1, inventory.NO_MATCH)
        self.assertNotEqual(second.id, first.id)
        self.assertEqual(second.identity.serial_number, second_sn)
        # Thiết bị cũ và tài sản của nó không bị ghi đè
        old = self.fresh().get(ScanDeviceIdentity, first.id)
        self.assertEqual(old.serial_number, first_sn)
        self.assertEqual(self.fresh().get(ScanDevice, first.id).os.os_name, "Máy thứ nhất")
        self.assertEqual(self.link(first).asset_id, asset.id)
        self.assertEqual(self.snapshot(asset), before)

    def test_guard_2_mac_is_not_adopted_into_a_device_with_another_identity(self):
        uuid = "uuid-" + rand(6)
        host = self.deep_host(1, bios_uuid=uuid, os_name="Máy thứ nhất")
        self.scan(1)
        first = self.device_at(1)
        self.assertIsNone(first.mac_address)

        mac = rand_mac()
        host.mac = mac
        host.report = {"bios_uuid": "uuid-" + rand(6), "mac_address": mac, "os_name": "Máy thứ hai"}
        self.scan(1)
        second = self.device_at(1)
        self.assertNotEqual(second.id, first.id)
        self.assertEqual(second.mac_address, mac)
        old = self.fresh().get(ScanDevice, first.id)
        self.assertEqual((old.mac_address, old.identity.bios_uuid, old.os.os_name), (None, uuid, "Máy thứ nhất"))

    def test_guard_2_same_identity_keeps_the_same_device(self):
        sn = serial()
        host = self.deep_host(1, serial_number=sn)
        self.scan(1)
        first = self.device_at(1)
        mac = rand_mac()
        host.mac = mac
        host.report = {"serial_number": sn.lower(), "mac_address": mac}  # cùng máy, nay mới biết MAC
        self.scan(1)
        second = self.device_at(1)
        self.assertEqual((second.id, second.mac_address), (first.id, mac))

    def test_guard_3_shallow_sighting_by_ip_only_does_not_touch_the_asset(self):
        asset = self.make_asset()
        self.shallow_host(1)  # không MAC: chỉ nhận ra nhờ IP
        self.scan(1)
        device = self.assert_pending(1, scan_merge.NO_MAC)
        self.db.execute(ScanDevicePending.__table__.delete().where(ScanDevicePending.device_id == device.id))
        self.db.add(ScanDeviceLink(device_id=device.id, asset_id=asset.id, matched_by="manual"))
        self.db.commit()
        before = self.snapshot(asset)
        run_id = self.scan(1)
        self.assertEqual(self.results(run_id)[self.ip(1)].device_id, device.id)
        self.assertEqual(self.snapshot(asset), before)
        self.assertIsNone(before["last_seen"])

    def test_guard_3_shallow_sighting_with_mac_touches_last_seen(self):
        mac = rand_mac()
        asset = self.make_asset(mac_address=mac)
        self.shallow_host(1, mac=mac)
        self.scan(1)
        self.assert_linked(1, asset, "mac")
        self.db.execute(Asset.__table__.update().where(Asset.id == asset.id).values(last_seen=datetime(2026, 1, 1)))
        self.db.commit()
        self.scan(1)
        self.assertGreater(self.fresh().get(Asset, asset.id).last_seen, datetime(2026, 1, 1))


# ============================== Tranh chấp và cô lập lỗi ==============================

class IsolationTests(MergeTestCase):

    def test_two_runs_racing_for_one_asset(self):
        """Hai phiên cùng lúc thấy hai thiết bị cùng serial: đúng một bên gắn được, bên kia về chờ
        kèm lý do; cả hai phiên kết thúc bình thường và đủ dòng kết quả."""
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), serial_number=sn, hostname="may-a-" + rand())
        self.deep_host(2, mac=rand_mac(), serial_number=sn, hostname="may-b-" + rand())
        targets = [self.make_target([self.ip(last)], [self.cred]) for last in (1, 2)]
        runs = [self.runner.claim_manual(self.db, target.id, self.user).id for target in targets]
        self.db.commit()
        self.net.delay = 0.2
        threads = [threading.Thread(target=self.runner.execute, args=(run_id,), kwargs={"actor_ip": None})
                   for run_id in runs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        for run_id in runs:
            self.assert_run_done(run_id)
            self.assertEqual(len(self.results(run_id)), 1)
        devices = [self.device_at(1), self.device_at(2)]
        linked = [device for device in devices if self.link(device) is not None]
        waiting = [device for device in devices if self.link(device) is None]
        self.assertEqual((len(linked), len(waiting)), (1, 1))
        self.assertEqual(self.link(linked[0]).asset_id, asset.id)
        self.assertEqual(self.reason(waiting[0]),
                         f"Khớp tài sản {asset.asset_tag} theo serial, nhưng tài sản này đang gắn với thiết bị quét "
                         f"khác ({linked[0].hostname}). Nếu đây là cùng một máy thì bỏ gắn thiết bị quét đó trước.")

    def test_broken_merge_never_loses_the_result(self):
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        before = self.snapshot(asset)
        self.deep_host(1, mac=rand_mac(), serial_number=sn, os_name="Ubuntu", software=[{"name": "bash", "version": "5"}])
        with mock.patch.object(scan_merge, "merge", side_effect=RuntimeError("hỏng")) as broken, \
                self.assertLogs("uvicorn.error", level="ERROR") as logs:
            run_id = self.scan(1)
        self.assertEqual(broken.call_count, 1)  # lỗi lạ: không thử so khớp lại
        self.assert_run_done(run_id, "Chưa so khớp được 1 máy với tài sản; kết quả quét của các máy đó vẫn được "
                                     "lưu, phiên sau sẽ so khớp lại.")
        row = self.results(run_id)[self.ip(1)]
        self.assertEqual(row.outcome, "deep")
        device = self.device_at(1)
        self.assertEqual((device.identity.serial_number, device.os.os_name), (sn, "Ubuntu"))
        self.assertEqual(len(self.software(device.id)), 1)
        self.assertIsNone(self.link(device))
        self.assertIsNotNone(self.reason(device))  # bất biến vẫn giữ: thiết bị mới có dòng pending
        self.assertEqual(self.snapshot(asset), before)
        self.assertNotIn("hỏng", "\n".join(logs.output))

        self.assert_run_done(self.scan(1))  # phiên sau so khớp lại được
        self.assert_linked(1, asset, "serial")

    def test_merge_is_retried_once_after_a_lock_error(self):
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), serial_number=sn)
        real, calls = scan_merge.merge, []

        def flaky(db, device, result, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                real(db, device, result, **kwargs)  # đã ghi dở vào tài sản rồi mới gặp deadlock
                db.flush()
                raise OperationalError("UPDATE asset", {}, Exception("Deadlock found when trying to get lock"))
            return real(db, device, result, **kwargs)

        with mock.patch.object(scan_merge, "merge", side_effect=flaky):
            run_id = self.scan(1)
        self.assertEqual(len(calls), 2)
        self.assert_run_done(run_id)
        self.assertEqual(len(self.results(run_id)), 1)
        self.assert_linked(1, asset, "serial")

    def test_merge_that_keeps_deadlocking_is_skipped(self):
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), serial_number=sn)
        error = OperationalError("UPDATE asset", {}, Exception("Lock wait timeout exceeded"))
        with mock.patch.object(scan_merge, "merge", side_effect=error) as broken, \
                self.assertLogs("uvicorn.error", level="ERROR"):
            run_id = self.scan(1)
        self.assertEqual(broken.call_count, 2)
        self.assertIn("Chưa so khớp được 1 máy với tài sản", self.end_of(run_id).message)
        self.assertEqual(self.results(run_id)[self.ip(1)].outcome, "deep")
        self.assertIsNone(self.link(self.device_at(1)))
        self.assertIsNone(self.fresh().get(Asset, asset.id).last_seen)

    def test_unique_violation_while_linking_is_retried(self):
        """Phiên khác chen vào gắn cùng tài sản đúng lúc thêm dòng link: lần làm lại thấy trạng
        thái mới và đưa thiết bị về chờ, không mất kết quả."""
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), serial_number=sn, hostname="den-truoc-" + rand())
        self.scan(1)
        winner = self.assert_linked(1, asset, "serial")
        self.deep_host(2, mac=rand_mac(), serial_number=sn)
        real, calls = scan_merge.other_device_reason, []

        def blind_once(db, device_id, asset, label):
            calls.append(1)
            return None if len(calls) <= 2 else real(db, device_id, asset, label)  # hai lần đầu: chưa thấy dòng link kia

        with mock.patch.object(scan_merge, "other_device_reason", side_effect=blind_once):
            run_id = self.scan(2)
        self.assert_run_done(run_id)
        self.assertEqual(len(self.results(run_id)), 1)
        self.assertIsNone(self.link(self.device_at(2)))
        self.assertIn("đang gắn với thiết bị quét khác", self.reason(self.device_at(2)))
        self.assertEqual(self.link(winner).asset_id, asset.id)

    def unlink_by_hand(self, device: ScanDevice, asset: Asset) -> str:
        """Phần của route bỏ gắn ở lớp dịch vụ: gỡ link, đặt câu lý do, giữ thiết bị."""
        reason = scan_merge.unlinked_by("Người Thử", asset.asset_tag)
        scan_merge.detach(self.db, scan_merge.link_of(self.db, device.id), reason)
        scan_merge.hold(self.db, device.id)
        self.db.commit()
        return reason

    def test_manual_unlink_holds_the_device_until_a_person_releases_it(self):
        """Sau khi một NGƯỜI bỏ gắn, phiên quét không tự gắn lại và không viết lại câu lý do, cho
        tới khi dòng scan_device_hold bị xóa (gắn bằng tay, tạo tài sản)."""
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), serial_number=sn, os_name="Ubuntu 24.04")
        self.scan(1)
        device = self.assert_linked(1, asset, "serial")
        reason = self.unlink_by_hand(device, asset)
        self.assertTrue(self.held(device))

        self.scan(1)
        self.assert_pending(1, reason)
        self.assertTrue(self.held(device))  # phiên quét chỉ đọc dòng này

        scan_merge.release(self.db, device.id)
        self.db.commit()
        self.assertFalse(self.held(device))
        self.scan(1)
        self.assert_linked(1, asset, "serial")

    def test_hold_does_not_depend_on_the_reason_text(self):
        """Trạng thái giữ nằm ở bảng scan_device_hold, không suy từ câu chữ: đổi câu lý do của một
        thiết bị đang giữ thành câu khác thì một kết quả quét khớp vẫn không gắn lại."""
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), serial_number=sn, os_name="Ubuntu 24.04")
        self.scan(1)
        device = self.assert_linked(1, asset, "serial")
        self.unlink_by_hand(device, asset)

        scan_merge.set_pending(self.db, device.id, "Một câu lý do khác.")
        self.db.commit()
        self.assertTrue(scan_merge.is_held(self.db, device.id))
        self.scan(1)
        self.assert_pending(1, "Một câu lý do khác.")
        self.assertTrue(self.held(device))

    def test_the_advice_sentence_alone_holds_nothing(self):
        """Chiều ngược lại: câu lý do có đủ câu nhắc "không tự gắn lại" mà không có dòng hold thì
        chỉ là lời văn, phiên sau so khớp lại như mọi thiết bị đang chờ."""
        sn = serial()
        asset = self.make_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), serial_number=sn, os_name="Ubuntu 24.04")
        self.scan(1)
        device = self.assert_linked(1, asset, "serial")
        reason = scan_merge.unlinked_by("Người Thử", asset.asset_tag)
        self.assertTrue(reason.endswith(scan_merge.HELD_NOTE))
        scan_merge.detach(self.db, scan_merge.link_of(self.db, device.id), reason)  # không gọi hold
        self.db.commit()
        self.assertEqual(self.reason(device), reason)
        self.assertFalse(scan_merge.is_held(self.db, device.id))

        self.scan(1)
        self.assert_linked(1, asset, "serial")

    def test_unlink_reason_keeps_the_advice_within_the_length_limit(self):
        reason = scan_merge.unlinked_by("Tên Rất Dài " * 60, "TS-" + "9" * 47)
        self.assertEqual(len(reason), 500)
        self.assertTrue(reason.endswith(scan_merge.HELD_NOTE))
        device = ScanDevice(device_type="unknown")
        self.db.add(device)
        self.db.flush()
        scan_merge.set_pending(self.db, device.id, reason)
        self.db.commit()
        self.assertEqual(self.reason(device), reason)  # set_pending không cắt mất câu nhắc

    def test_hold_and_release_can_be_repeated(self):
        device = ScanDevice(device_type="unknown")
        self.db.add(device)
        self.db.flush()
        scan_merge.set_pending(self.db, device.id, "Đang chờ.")
        scan_merge.release(self.db, device.id)  # chưa giữ: không lỗi
        scan_merge.hold(self.db, device.id)
        scan_merge.hold(self.db, device.id)  # đã giữ: không thêm dòng thứ hai
        self.db.commit()
        self.assertTrue(self.held(device))
        scan_merge.release(self.db, device.id)
        self.db.commit()
        self.assertFalse(self.held(device))

    def test_guard_1_does_not_hold_the_device(self):
        """Chốt 1 tự bỏ gắn vì serial mâu thuẫn: không có người bấm, nên không có dòng hold. Thiết
        bị không gắn lại vì serial vẫn mâu thuẫn; hết mâu thuẫn thì phiên sau tự gắn lại."""
        mac, sn, new = rand_mac(), serial(), serial()
        asset = self.make_asset(serial_number=sn)
        host = self.deep_host(1, mac=mac, serial_number=sn)
        self.scan(1)
        device = self.assert_linked(1, asset, "serial")
        host.report = dict(host.report, serial_number=new)
        self.scan(1)
        self.assertIsNone(self.link(device))
        self.assertFalse(self.held(device))

        host.report = dict(host.report, serial_number=sn)
        self.scan(1)
        self.assert_linked(1, asset, "serial")

    def test_every_device_has_exactly_one_of_link_and_pending(self):
        devices = self.fresh().scalar(select(func.count()).select_from(ScanDevice))
        links = self.db.scalar(select(func.count()).select_from(ScanDeviceLink))
        pending = self.db.scalar(select(func.count()).select_from(ScanDevicePending))
        both = self.db.scalar(select(func.count()).select_from(ScanDeviceLink)
                              .join(ScanDevicePending, ScanDevicePending.device_id == ScanDeviceLink.device_id))
        self.assertEqual((links + pending, both), (devices, 0))
        # Dòng hold chỉ tồn tại khi thiết bị đang chờ xác nhận
        held_linked = self.db.scalar(select(func.count()).select_from(ScanDeviceHold)
                                     .join(ScanDeviceLink, ScanDeviceLink.device_id == ScanDeviceHold.device_id))
        held = self.db.scalar(select(func.count()).select_from(ScanDeviceHold))
        held_pending = self.db.scalar(select(func.count()).select_from(ScanDeviceHold)
                                      .join(ScanDevicePending, ScanDevicePending.device_id == ScanDeviceHold.device_id))
        self.assertEqual((held_linked, held_pending), (0, held))


if __name__ == "__main__":
    unittest.main()
