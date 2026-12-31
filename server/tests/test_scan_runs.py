"""Kiểm tra phiên quét ở lớp dịch vụ (NV-1.1.3, đợt 1): services/scan_runs.py và scan_results.py.

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_scan_runs -v

`Runner` chạy ngay trong tiến trình test, trên một engine riêng của bộ kiểm tra (SQLite tạm, hoặc
MySQL qua ITAM_TEST_DATABASE_URL); engine toàn cục của app.database không bao giờ được dùng. Bộ dò
và bộ kết nối đều là đồ giả, và mọi hàm chạm mạng của lõi quét bị chặn: không test nào ở đây gửi
một gói tin. Phần API và máy chủ SSH thử ở 127.0.0.1 nằm ở tests/test_scan_run_api.py.
"""
import base64
import os
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from unittest import mock

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app import config
from app.database import Base
from app.models import (
    AuditLog, AuditLogChange, ScanCredential, ScanCredentialAccount, ScanCredentialSecret, ScanDevice,
    ScanDeviceDisk, ScanDeviceNic, ScanDeviceNicAddress, ScanDevicePending, ScanDeviceSoftware,
    ScanDeviceSshKey, ScanDeviceSshKeySeen, ScanExclusion, ScanResult, ScanRun, ScanRunEnd, ScanRunStop,
    ScanScheduleInterval, ScanTarget, ScanTargetAddress, User,
)
from app.scanner import ProbeResult, guess_device_type
from app.scanner.errors import AUTH, HOST_KEY, ScanError
from app.scanner.report import DeepData, tidy_report
from app.services import audit, scan_merge, scan_results, scan_runs, scan_secrets, scan_targets
from app.services.custody import BusinessError

SECRET_KEY = base64.b64encode(os.urandom(32)).decode()
# Mọi giá trị bí mật dùng trong bộ kiểm tra đều chứa dấu này, để dò xem nó có lọt ra đâu không
MARK = "BiMat-" + base64.b16encode(os.urandom(6)).decode()

KEY_A = "ssh-ed25519 SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
KEY_B = "ssh-ed25519 SHA256:BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"


def rand(n: int = 4) -> str:
    return base64.b16encode(os.urandom(n)).decode().lower()


def rand_mac() -> str:
    return "02:" + ":".join(f"{b:02x}" for b in os.urandom(5))


# ============================== Mạng giả ==============================

@dataclass
class FakeHost:
    """Một máy giả: `accept` là tên các bộ đăng nhập được; `host_key` là khóa máy chủ SSH của nó."""
    ip: str
    ports: tuple = (22,)
    mac: str | None = None
    accept: tuple = ()
    host_key: str | None = None
    report: dict = field(default_factory=dict)
    software: list | None = field(default_factory=list)
    device_type: str = "linux"
    collect_error: Exception | None = None


class FakeConnection:
    def __init__(self, host: FakeHost):
        self.host = host
        self.host_key = host.host_key

    def describe(self):
        return "máy giả"

    def collect(self):
        if self.host.collect_error is not None:
            raise self.host.collect_error
        return DeepData(tidy_report(self.host.report), self.host.software, self.host.device_type)

    def close(self):
        pass


class FakeNet:
    """Thay cho bộ dò và `machine.default_connect`. Phần khóa máy chủ SSH làm đúng như
    via_ssh.connect: khóa không nằm trong các khóa đã biết thì ném HOST_KEY TRƯỚC khi đăng nhập."""

    def __init__(self):
        self.hosts: dict[str, FakeHost] = {}
        self.logins: list[tuple[str, str]] = []   # (ip, tên bộ): những lần bí mật thật sự được gửi đi
        self.known_seen: dict[str, list] = {}     # ip → các khóa đã biết mà lõi quét truyền xuống
        self.delay = 0.0
        self.lock = threading.Lock()

    def add(self, host: FakeHost) -> FakeHost:
        self.hosts[host.ip] = host
        return host

    def prober(self, ip: str) -> ProbeResult:
        host = self.hosts.get(ip)
        if host is None:
            return ProbeResult(ip=ip)
        if self.delay:
            time.sleep(self.delay)
        return ProbeResult(ip=ip, alive=True, open_ports=list(host.ports), seen_by=["tcp"], mac_address=host.mac,
                           device_type=guess_device_type(host.ports))

    def connect(self, protocol, ip, cred, probe, options, known_keys):
        host = self.hosts[ip]
        with self.lock:
            self.known_seen[ip] = list(known_keys)
        if protocol == "ssh" and host.host_key:
            if known_keys and host.host_key not in known_keys:
                raise ScanError(HOST_KEY, f"Khóa máy chủ SSH của máy này đã đổi so với lần trước (lần này là "
                                          f"{host.host_key}). Chưa gửi thông tin xác thực.", host_key=host.host_key)
            if not known_keys and options.require_known_host_key:
                raise ScanError(HOST_KEY, f"Chưa biết khóa máy chủ SSH của máy này ({host.host_key}). "
                                          "Chưa gửi thông tin xác thực.", host_key=host.host_key)
        with self.lock:
            self.logins.append((ip, cred.name))
        if cred.name not in host.accept:
            raise ScanError(AUTH, "Sai tên đăng nhập hoặc mật khẩu.")
        return FakeConnection(host)


# ============================== Khung chung ==============================

class ServiceTestCase(unittest.TestCase):
    """Một database riêng cho cả lớp, một `Runner` và một mạng giả mới cho từng test."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="itam-test-")
        url = os.environ.get("ITAM_TEST_DATABASE_URL") or f"sqlite:///{cls.tmp.name}/service.db"
        mysql = url.startswith("mysql")
        cls.engine = create_engine(
            url, connect_args={} if mysql else {"check_same_thread": False},
            **({"isolation_level": "READ COMMITTED"} if mysql else {}))
        Base.metadata.create_all(cls.engine)
        cls.Session = sessionmaker(bind=cls.engine, autoflush=False, expire_on_commit=False)
        cls.key = mock.patch.object(config, "SCAN_SECRET_KEY", SECRET_KEY)
        cls.key.start()

    @classmethod
    def tearDownClass(cls):
        cls.key.stop()
        cls.engine.dispose()
        cls.tmp.cleanup()

    def setUp(self):
        # Không test nào ở đây được chạm mạng
        boom = AssertionError("test của lớp dịch vụ không được chạm mạng")
        for name in ("app.scanner.machine.probe_host", "app.scanner.session.probe_host",
                     "app.scanner.machine._snmp_closed", "app.scanner.addresses.system_resolver",
                     "app.scanner.machine.default_connect"):
            patcher = mock.patch(name, side_effect=boom)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.net = FakeNet()
        self.runner = self.make_runner()
        a, b = os.urandom(2)
        self.prefix = f"10.{a}.{b}."  # mỗi test một dải riêng: "thiết bị gần nhất ở IP này" không lẫn sang test khác
        self.db = self.Session()
        self.addCleanup(self.db.close)
        self.user = self.make_user()

    def make_runner(self, **kwargs) -> scan_runs.Runner:
        runner = scan_runs.Runner(self.Session, **kwargs)
        runner.prober = self.net.prober
        runner.connect = self.net.connect
        runner.resolver = lambda name: []
        runner.heartbeat_seconds = 0.05
        self.addCleanup(runner.close, 2.0)
        return runner

    def ip(self, last: int) -> str:
        return f"{self.prefix}{last}"

    # ---------- dựng dữ liệu ----------

    def make_user(self) -> User:
        user = User(username=f"nguoi-{rand()}", full_name="Người Thử", password_hash="x",
                    role="infra", status="active")
        self.db.add(user)
        self.db.commit()
        return user

    def make_cred(self, name: str | None = None, kind: str = "ssh", secrets: dict | None = None) -> ScanCredential:
        cred = ScanCredential(name=name or f"Bộ {rand()}", kind=kind)
        if kind != "snmp_v2c":
            cred.account = ScanCredentialAccount(username="itamscan")
        self.db.add(cred)
        self.db.flush()
        secrets = secrets or ({"community": MARK} if kind == "snmp_v2c" else {"password": MARK})
        cred.secret = ScanCredentialSecret(ciphertext=scan_secrets.encrypt(cred.id, secrets))
        self.db.commit()
        return cred

    def make_target(self, addresses, creds=(), *, enabled=True, interval=None, created_at=None) -> ScanTarget:
        target = ScanTarget(name=f"Mục tiêu {rand()}", enabled=enabled)
        for address in addresses:
            target.addresses.append(ScanTargetAddress(address=address))
        if interval is not None:
            target.schedule_interval = ScanScheduleInterval(starts_at=interval[0], every_minutes=interval[1])
        self.db.add(target)
        self.db.flush()
        scan_targets.set_credentials(self.db, target, list(creds))
        log = audit.add_log(self.db, actor=self.user, ip=None, object_type="scan_target", object_id=target.id,
                            action="create", changes=[("name", None, target.name)])
        if created_at is not None:
            log.created_at = created_at
        self.db.commit()
        return target

    def run_now(self, target: ScanTarget, runner: scan_runs.Runner | None = None) -> int:
        """Nhận một phiên bấm tay rồi chạy nó tới cùng trên chính luồng của test."""
        runner = runner or self.runner
        run = runner.claim_manual(self.db, target.id, self.user)
        runner.execute(run.id, actor_ip="198.51.100.7")
        return run.id

    # ---------- đọc lại ----------

    def fresh(self):
        self.db.rollback()
        self.db.expire_all()
        return self.db

    def end_of(self, run_id: int) -> ScanRunEnd | None:
        return self.fresh().get(ScanRunEnd, run_id)

    def results(self, run_id: int) -> dict[str, ScanResult]:
        rows = self.fresh().scalars(select(ScanResult).where(ScanResult.run_id == run_id)).all()
        return {row.ip_address: row for row in rows}

    def message(self, result: ScanResult) -> str | None:
        return result.note.message if result.note is not None else None

    def software(self, device_id: int) -> list[tuple]:
        rows = self.fresh().execute(
            select(ScanDeviceSoftware.id, ScanDeviceSoftware.name, ScanDeviceSoftware.version)
            .where(ScanDeviceSoftware.device_id == device_id).order_by(ScanDeviceSoftware.name)).all()
        return [tuple(row) for row in rows]

    def uses(self, cred: ScanCredential) -> list[AuditLog]:
        return self.fresh().scalars(select(AuditLog).where(
            AuditLog.object_type == "scan_credential", AuditLog.object_id == cred.id,
            AuditLog.action == "use").order_by(AuditLog.id)).all()


REPORT = {
    "hostname": "may-ke-toan-07", "serial_number": "SN-7781", "bios_uuid": "4C4C4544-0042", "manufacturer": "Dell Inc.",
    "model": "OptiPlex 7090", "bios_version": "1.18.0", "os_name": "Ubuntu 24.04.1 LTS", "os_version": "24.04",
    "kernel": "6.8.0-45", "cpu_model": "Intel Core i5-10505", "cpu_cores": 6, "cpu_threads": 12, "memory_mb": 16000,
    "disks": [{"name": "nvme0n1", "model": "PM991a", "serial": "S1", "size_gb": 476.9, "kind": "ssd"},
              {"name": "sda", "model": "ST1000", "serial": "S2", "size_gb": 931.5, "kind": "hdd"}],
}
SOFTWARE = [{"name": "bash", "version": "5.2.21"}, {"name": "openssl", "version": "3.0.13"},
            {"name": "curl", "version": None}]


def report_for(ip: str, mac: str, **changes) -> dict:
    report = dict(REPORT, nics=[{"name": "eno1", "mac": mac, "ipv4": [ip]},
                                {"name": "wlp2s0", "mac": rand_mac(), "ipv4": []}])
    report.update(changes)
    return report


# ============================== Lưu kết quả ==============================

class StoreResultTests(ServiceTestCase):
    def test_probe_only_run_stores_shallow_results_and_pending_devices(self):
        mac = rand_mac()
        self.net.add(FakeHost(self.ip(1), ports=(22, 80), mac=mac))
        self.net.add(FakeHost(self.ip(2), ports=(9100,)))
        target = self.make_target([self.prefix + "0/29"])
        run_id = self.run_now(target)

        end = self.end_of(run_id)
        self.assertEqual((end.result, end.message), ("done", None))
        run = self.db.get(ScanRun, run_id)
        self.assertEqual(run.address_count, 6)  # /29: sáu địa chỉ dùng được
        self.assertEqual(run.requested_by_id, self.user.id)
        results = self.results(run_id)
        self.assertEqual(sorted(results), [self.ip(1), self.ip(2)])  # máy không trả lời không có dòng
        for row in results.values():
            self.assertEqual((row.outcome, row.protocol), ("shallow", None))
            self.assertIn("Không có bộ thông tin xác thực nào được gắn", self.message(row))
            # Bất biến: đúng một trong hai dòng link / pending; không tài sản nào khớp thì là pending
            self.assertIsNone(row.device.link)
        # Máy chỉ dò được: có MAC thì đã so theo MAC, không có MAC thì không có gì để so
        self.assertEqual(results[self.ip(1)].device.pending.reason, scan_merge.SHALLOW_NO_MATCH)
        self.assertEqual(results[self.ip(2)].device.pending.reason, scan_merge.NO_MAC)
        self.assertEqual(results[self.ip(1)].device.mac_address, mac)
        self.assertIsNone(results[self.ip(2)].device.mac_address)
        self.assertEqual(results[self.ip(2)].device.device_type, "printer")
        self.assertEqual(scan_runs.counts(self.db, [run_id])[run_id],
                         {"found": 2, "deep": 0, "shallow": 2, "error": 0})

    def test_deep_scan_fills_the_seven_device_tables(self):
        mac, ip = rand_mac(), self.ip(5)
        cred = self.make_cred()
        self.net.add(FakeHost(ip, mac=mac, accept=(cred.name,), report=report_for(ip, mac), software=SOFTWARE))
        run_id = self.run_now(self.make_target([ip], [cred]))

        row = self.results(run_id)[ip]
        self.assertEqual((row.outcome, row.protocol, row.note), ("deep", "ssh", None))
        device = row.device
        self.assertEqual((device.mac_address, device.hostname, device.device_type), (mac, "may-ke-toan-07", "linux"))
        self.assertEqual((device.identity.serial_number, device.identity.bios_uuid, device.identity.manufacturer,
                          device.identity.model, device.identity.bios_version),
                         ("SN-7781", "4c4c4544-0042", "Dell Inc.", "OptiPlex 7090", "1.18.0"))
        self.assertEqual((device.os.os_name, device.os.os_version, device.os.kernel),
                         ("Ubuntu 24.04.1 LTS", "24.04", "6.8.0-45"))
        self.assertEqual((device.compute.cpu_model, device.compute.cpu_cores, device.compute.cpu_threads,
                          device.compute.memory_mb), ("Intel Core i5-10505", 6, 12, 16000))
        self.assertEqual(sorted((d.name, d.model, d.serial, d.size_gb, d.kind) for d in device.disks),
                         [("nvme0n1", "PM991a", "S1", 476.9, "ssd"), ("sda", "ST1000", "S2", 931.5, "hdd")])
        nics = {n.name: n for n in device.nics}
        self.assertEqual(sorted(nics), ["eno1", "wlp2s0"])
        self.assertEqual((nics["eno1"].mac, [a.ipv4 for a in nics["eno1"].addresses]), (mac, [ip]))
        self.assertEqual(nics["wlp2s0"].addresses, [])
        self.assertEqual([(n, v) for _, n, v in self.software(device.id)],
                         [("bash", "5.2.21"), ("curl", ""), ("openssl", "3.0.13")])
        # Hàm dựng lại báo cáo dạng agent cho đợt 2
        rebuilt = scan_results.deep_report(self.db, device)
        self.assertEqual({k: rebuilt[k] for k in ("hostname", "serial_number", "os_name", "cpu_cores", "mac_address")},
                         {"hostname": "may-ke-toan-07", "serial_number": "SN-7781", "os_name": "Ubuntu 24.04.1 LTS",
                          "cpu_cores": 6, "mac_address": mac})
        self.assertEqual(len(rebuilt["disks"]), 2)
        self.assertEqual(rebuilt["software"][1], {"name": "curl", "version": None})

    def test_next_deep_scan_writes_only_what_changed(self):
        mac, ip = rand_mac(), self.ip(6)
        cred = self.make_cred()
        host = self.net.add(FakeHost(ip, mac=mac, accept=(cred.name,), report=report_for(ip, mac),
                                     software=SOFTWARE))
        target = self.make_target([ip], [cred])
        device_id = self.results(self.run_now(target))[ip].device_id

        def ids():
            db = self.fresh()
            return {
                "disks": {d.name: d.id for d in db.scalars(select(ScanDeviceDisk).where(ScanDeviceDisk.device_id == device_id))},
                "nics": {n.name: n.id for n in db.scalars(select(ScanDeviceNic).where(ScanDeviceNic.device_id == device_id))},
                "software": {n: i for i, n, _ in self.software(device_id)},
            }
        before = ids()

        # Lần hai: đổi một đĩa, thêm một địa chỉ cho card, thay một phần mềm, đổi RAM
        report = dict(host.report)
        report["memory_mb"] = 32000
        report["disks"] = [REPORT["disks"][0], {"name": "sdb", "model": "MX500", "serial": "S9", "size_gb": 465.8, "kind": "ssd"}]
        report["nics"] = [dict(host.report["nics"][0], ipv4=[ip, "192.0.2.9"]), host.report["nics"][1]]
        host.report = report
        host.software = [SOFTWARE[0], {"name": "openssl", "version": "3.0.15"}, SOFTWARE[2]]
        second = self.run_now(target)
        self.assertEqual(self.results(second)[ip].device_id, device_id)
        after = ids()

        self.assertEqual(after["disks"]["nvme0n1"], before["disks"]["nvme0n1"])  # dòng không đổi giữ nguyên id
        self.assertEqual(sorted(after["disks"]), ["nvme0n1", "sdb"])
        self.assertEqual(after["nics"], before["nics"])
        self.assertEqual(after["software"]["bash"], before["software"]["bash"])
        self.assertEqual(after["software"]["curl"], before["software"]["curl"])
        self.assertNotEqual(after["software"]["openssl"], before["software"]["openssl"])
        device = self.fresh().get(ScanDevice, device_id)
        self.assertEqual(device.compute.memory_mb, 32000)
        self.assertEqual(sorted(a.ipv4 for a in next(n for n in device.nics if n.name == "eno1").addresses),
                         sorted([ip, "192.0.2.9"]))
        self.assertEqual([v for _, n, v in self.software(device_id) if n == "openssl"], ["3.0.15"])
        # Mỗi bảng 1:1 vẫn đúng một dòng
        for model in (ScanDevicePending,):
            self.assertEqual(self.db.scalar(select(func.count()).select_from(model)
                                            .where(model.device_id == device_id)), 1)

    def test_software_none_keeps_the_stored_list_and_empty_list_clears_it(self):
        mac, ip = rand_mac(), self.ip(7)
        cred = self.make_cred()
        host = self.net.add(FakeHost(ip, mac=mac, accept=(cred.name,), report=report_for(ip, mac),
                                     software=SOFTWARE))
        target = self.make_target([ip], [cred])
        device_id = self.results(self.run_now(target))[ip].device_id
        stored = self.software(device_id)
        self.assertEqual(len(stored), 3)

        host.software = None  # lần này không thu được danh sách phần mềm
        self.assertEqual(self.results(self.run_now(target))[ip].outcome, "deep")
        self.assertEqual(self.software(device_id), stored)

        host.software = []    # máy thật sự không còn phần mềm nào
        self.run_now(target)
        self.assertEqual(self.software(device_id), [])

    def test_shallow_or_error_result_does_not_erase_deep_data(self):
        mac, ip = rand_mac(), self.ip(8)
        cred = self.make_cred()
        host = self.net.add(FakeHost(ip, mac=mac, accept=(cred.name,), report=report_for(ip, mac),
                                     software=SOFTWARE))
        target = self.make_target([ip], [cred])
        device_id = self.results(self.run_now(target))[ip].device_id

        host.accept = ()  # đổi mật khẩu trên máy: lần này sai thông tin xác thực
        shallow = self.results(self.run_now(target))[ip]
        self.assertEqual((shallow.device_id, shallow.outcome), (device_id, "shallow"))
        self.assertIn("Sai tên đăng nhập hoặc mật khẩu", self.message(shallow))
        self.assertIn(f"«{cred.name}»", self.message(shallow))  # câu lý do nêu tên bộ đã thử

        host.accept = (cred.name,)
        host.collect_error = ScanError("collect", "Lệnh thu thập trả về dữ liệu không đọc được.")
        error = self.results(self.run_now(target))[ip]
        self.assertEqual((error.device_id, error.outcome, error.protocol), (device_id, "error", "ssh"))
        self.assertIn("không đọc được", self.message(error))

        device = self.fresh().get(ScanDevice, device_id)
        self.assertEqual((device.hostname, device.device_type), ("may-ke-toan-07", "linux"))
        self.assertEqual(device.identity.serial_number, "SN-7781")
        self.assertEqual(len(device.disks), 2)
        self.assertEqual(len(self.software(device_id)), 3)

    def test_one_host_failing_to_store_does_not_break_the_run(self):
        cred = self.make_cred()
        for last in (1, 2, 3):
            self.net.add(FakeHost(self.ip(last), mac=rand_mac(), accept=(cred.name,),
                                  report=report_for(self.ip(last), rand_mac())))
        target = self.make_target([self.prefix + "0/29"], [cred])
        real = scan_results.store

        def flaky(db, run_id, result, **kwargs):
            if result.ip == self.ip(2):
                raise RuntimeError("hỏng " + MARK)
            return real(db, run_id, result, **kwargs)

        with mock.patch.object(scan_results, "store", side_effect=flaky), \
                self.assertLogs("uvicorn.error", level="ERROR") as logs:
            run_id = self.run_now(target)
        end = self.end_of(run_id)
        self.assertEqual(end.result, "done")
        self.assertIn("Không lưu được kết quả của 1 máy", end.message)
        self.assertEqual(sorted(self.results(run_id)), [self.ip(1), self.ip(3)])
        self.assertEqual(len(self.uses(cred)), 1)  # dòng "use" không mất theo máy lỗi
        self.assertNotIn(MARK, "\n".join(logs.output) + end.message)


# ============================== Nhận ra thiết bị ==============================

class RecognizeDeviceTests(ServiceTestCase):
    def scan(self, *hosts: FakeHost, addresses=None) -> dict[str, ScanResult]:
        self.net.hosts = {h.ip: h for h in hosts}
        target = self.make_target(addresses or [h.ip for h in hosts])
        return self.results(self.run_now(target))

    def test_same_mac_is_the_same_device_even_at_another_ip(self):
        mac = rand_mac()
        first = self.scan(FakeHost(self.ip(10), mac=mac))[self.ip(10)]
        moved = self.scan(FakeHost(self.ip(11), mac=mac))[self.ip(11)]
        self.assertEqual(moved.device_id, first.device_id)

    def test_without_mac_the_latest_device_at_that_ip_is_used(self):
        first = self.scan(FakeHost(self.ip(12)))[self.ip(12)]
        again = self.scan(FakeHost(self.ip(12)))[self.ip(12)]
        other = self.scan(FakeHost(self.ip(13)))[self.ip(13)]
        self.assertEqual(again.device_id, first.device_id)
        self.assertNotEqual(other.device_id, first.device_id)

    def test_device_without_mac_gets_its_mac_when_first_seen(self):
        mac = rand_mac()
        first = self.scan(FakeHost(self.ip(14)))[self.ip(14)]
        again = self.scan(FakeHost(self.ip(14), mac=mac))[self.ip(14)]
        self.assertEqual(again.device_id, first.device_id)
        self.assertEqual(again.device.mac_address, mac)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ScanDevice)
                                        .where(ScanDevice.mac_address == mac)), 1)

    def test_new_mac_at_an_ip_whose_device_has_another_mac_is_a_new_device(self):
        first = self.scan(FakeHost(self.ip(15), mac=rand_mac()))[self.ip(15)]
        replaced = self.scan(FakeHost(self.ip(15), mac=rand_mac()))[self.ip(15)]
        self.assertNotEqual(replaced.device_id, first.device_id)
        # Từ giờ "thiết bị gần nhất ở IP này" là máy mới
        self.assertEqual(scan_results.latest_device_at(self.fresh(), self.ip(15)).id, replaced.device_id)

    def test_mac_that_already_belongs_to_another_device_wins_over_the_ip(self):
        mac = rand_mac()
        known = self.scan(FakeHost(self.ip(16), mac=mac))[self.ip(16)]       # A: có MAC, ở .16
        nameless = self.scan(FakeHost(self.ip(17)))[self.ip(17)]             # B: chưa có MAC, ở .17
        self.db.add(ScanDeviceSshKey(device_id=nameless.device_id, fingerprint=KEY_A))
        self.db.commit()
        now_here = self.scan(FakeHost(self.ip(17), mac=mac))[self.ip(17)]    # MAC của A xuất hiện ở .17
        self.assertEqual(now_here.device_id, known.device_id)
        untouched = self.fresh().get(ScanDevice, nameless.device_id)
        self.assertIsNone(untouched.mac_address)
        # Khóa đã duyệt của B không bị chuyển sang A, và IP .17 không còn được truyền khóa của B
        self.assertEqual(untouched.ssh_key.fingerprint, KEY_A)
        self.assertIsNone(self.db.get(ScanDeviceSshKey, known.device_id))
        self.assertNotIn(self.ip(17), scan_results.known_host_keys(self.db))

    def test_two_addresses_of_one_device_in_one_run_keep_one_result(self):
        mac = rand_mac()
        results = self.scan(FakeHost(self.ip(18), mac=mac), FakeHost(self.ip(19), mac=mac),
                            addresses=[self.ip(18), self.ip(19)])
        self.assertEqual(len(results), 1)  # unique (run_id, device_id)
        row = next(iter(results.values()))
        other = self.ip(19) if row.ip_address == self.ip(18) else self.ip(18)
        self.assertIn(f"còn trả lời ở địa chỉ {other}", self.message(row))
        run = self.db.get(ScanRun, row.run_id)
        self.assertEqual(self.end_of(run.id).result, "done")

    def test_second_address_with_a_better_outcome_takes_over_the_row(self):
        mac = rand_mac()
        cred = self.make_cred()
        self.net.add(FakeHost(self.ip(20), ports=(80,), mac=mac))  # không mở SSH: chỉ dò
        self.net.add(FakeHost(self.ip(21), mac=mac, accept=(cred.name,), report=report_for(self.ip(21), mac)))
        self.net.delay = 0.0
        real = self.net.prober
        self.runner.prober = lambda ip: (time.sleep(0.3) if ip == self.ip(21) else None) or real(ip)
        results = self.results(self.run_now(self.make_target([self.ip(20), self.ip(21)], [cred])))
        self.assertEqual(list(results), [self.ip(21)])
        self.assertEqual((results[self.ip(21)].outcome, results[self.ip(21)].note), ("deep", None))

    def test_two_macless_addresses_are_never_merged_on_the_ip_alone(self):
        # Thiết bị D từng ở .22 rồi ở .23 (đều không có MAC). Phiên sau thấy cả hai địa chỉ:
        # chỉ một trong hai còn là D, địa chỉ kia là máy khác.
        self.scan(FakeHost(self.ip(22)))
        d = self.results(self.run_now(self.make_target([self.ip(22)])))[self.ip(22)].device_id
        with self.Session() as db:  # dựng tay: D có thêm kết quả gần nhất ở .23
            run = ScanRun(target_id=self.make_target([self.ip(23)]).id, requested_by_id=self.user.id,
                          started_at=scan_runs.now(), address_count=1, heartbeat_at=scan_runs.now())
            db.add(run)
            db.flush()
            db.add(ScanRunEnd(run_id=run.id, finished_at=scan_runs.now(), result="done"))
            db.add(ScanResult(run_id=run.id, device_id=d, ip_address=self.ip(23), outcome="shallow",
                              scanned_at=scan_runs.now()))
            db.commit()
        results = self.scan(FakeHost(self.ip(22)), FakeHost(self.ip(23)), addresses=[self.ip(22), self.ip(23)])
        self.assertEqual(len(results), 2)
        self.assertEqual(len({r.device_id for r in results.values()}), 2)
        self.assertIn(d, {r.device_id for r in results.values()})


# ============================== Khóa máy chủ SSH ==============================

class SshHostKeyTests(ServiceTestCase):
    def setUp(self):
        super().setUp()
        self.cred = self.make_cred()
        self.mac = rand_mac()
        self.host = self.net.add(FakeHost(self.ip(30), mac=self.mac, accept=(self.cred.name,), host_key=KEY_A,
                                          report=report_for(self.ip(30), self.mac)))
        self.target = self.make_target([self.ip(30)], [self.cred])

    def approve(self, device_id: int, fingerprint: str) -> None:
        scan_results.approve_host_key(self.fresh(), device_id, fingerprint, actor=self.user, ip="198.51.100.7")
        self.db.commit()

    def test_unapproved_host_gets_no_secret_until_its_key_is_approved(self):
        first = self.results(self.run_now(self.target))[self.ip(30)]
        self.assertEqual(self.net.logins, [])            # không lần đăng nhập nào được gửi đi
        self.assertEqual(self.net.known_seen[self.ip(30)], [])
        self.assertEqual(first.outcome, "shallow")
        self.assertIn("Chưa duyệt khóa máy chủ SSH nên chưa đăng nhập", self.message(first))
        self.assertIn(KEY_A, self.message(first))
        self.assertIn(f"«{self.cred.name}»", self.message(first))
        self.assertNotIn("đã đổi", self.message(first))
        device = first.device
        self.assertIsNone(device.ssh_key)
        self.assertEqual(device.ssh_key_seen.fingerprint, KEY_A)
        self.assertNotIn(self.ip(30), scan_results.known_host_keys(self.db))

        self.approve(device.id, KEY_A)
        device = self.fresh().get(ScanDevice, device.id)
        self.assertEqual((device.ssh_key.fingerprint, device.ssh_key_seen), (KEY_A, None))
        log = self.db.scalars(select(AuditLog).where(AuditLog.object_type == "scan_device",
                                                     AuditLog.object_id == device.id)).one()
        self.assertEqual((log.action, log.actor_id, log.actor_ip), ("update", self.user.id, "198.51.100.7"))
        self.assertEqual([(c.field, c.old_value, c.new_value) for c in log.changes], [("ssh_host_key", None, KEY_A)])
        self.assertEqual(scan_results.known_host_keys(self.db)[self.ip(30)], [KEY_A])

        second = self.results(self.run_now(self.target))[self.ip(30)]
        self.assertEqual((second.device_id, second.outcome, second.protocol), (device.id, "deep", "ssh"))
        self.assertEqual(self.net.logins, [(self.ip(30), self.cred.name)])
        self.assertEqual(self.net.known_seen[self.ip(30)], [KEY_A])
        self.assertIsNone(self.fresh().get(ScanDeviceSshKeySeen, device.id))

    def test_changed_key_is_blocked_and_waits_for_a_new_approval(self):
        device_id = self.results(self.run_now(self.target))[self.ip(30)].device_id
        self.approve(device_id, KEY_A)
        self.run_now(self.target)
        self.net.logins.clear()

        self.host.host_key = KEY_B  # máy đổi khóa (cài lại, hoặc máy khác giả địa chỉ)
        blocked = self.results(self.run_now(self.target))[self.ip(30)]
        self.assertEqual(self.net.logins, [])
        self.assertEqual((blocked.device_id, blocked.outcome), (device_id, "shallow"))
        self.assertIn("Khóa máy chủ SSH đã đổi so với khóa đã duyệt", self.message(blocked))
        self.assertIn(KEY_B, self.message(blocked))
        self.assertNotIn("Chưa duyệt khóa", self.message(blocked))
        device = self.fresh().get(ScanDevice, device_id)
        self.assertEqual((device.ssh_key.fingerprint, device.ssh_key_seen.fingerprint), (KEY_A, KEY_B))
        self.assertEqual(device.identity.serial_number, "SN-7781")  # dữ liệu quét sâu cũ còn nguyên

        # Người duyệt đang nhìn khóa B thì máy lại đổi sang khóa khác: duyệt bị từ chối
        with self.assertRaises(BusinessError) as caught:
            scan_results.approve_host_key(self.fresh(), device_id, KEY_A, actor=self.user, ip=None)
        self.assertEqual(caught.exception.status_code, 409)
        self.db.rollback()
        self.approve(device_id, KEY_B)
        log = self.db.scalars(select(AuditLog).where(AuditLog.object_type == "scan_device",
                                                     AuditLog.object_id == device_id).order_by(AuditLog.id)).all()[-1]
        self.assertEqual([(c.old_value, c.new_value) for c in log.changes], [(KEY_A, KEY_B)])
        self.assertEqual(self.results(self.run_now(self.target))[self.ip(30)].outcome, "deep")
        # Mỗi thiết bị nhiều nhất một khóa đã duyệt: dòng cũ được sửa tại chỗ
        self.assertEqual(self.fresh().scalar(select(func.count()).select_from(ScanDeviceSshKey)
                                             .where(ScanDeviceSshKey.device_id == device_id)), 1)

    def test_approval_needs_a_pending_key(self):
        device_id = self.results(self.run_now(self.target))[self.ip(30)].device_id
        self.approve(device_id, KEY_A)
        for fingerprint in (KEY_A, KEY_B):  # không còn khóa nào chờ duyệt
            with self.assertRaises(BusinessError):
                scan_results.approve_host_key(self.fresh(), device_id, fingerprint, actor=self.user, ip=None)
            self.db.rollback()
        with self.assertRaises(BusinessError) as caught:
            scan_results.approve_host_key(self.fresh(), 10 ** 9, KEY_A, actor=self.user, ip=None)
        self.assertEqual(caught.exception.status_code, 404)

    def test_key_is_only_passed_for_the_latest_device_at_that_ip(self):
        device_id = self.results(self.run_now(self.target))[self.ip(30)].device_id
        self.approve(device_id, KEY_A)
        self.run_now(self.target)
        self.net.logins.clear()

        # Một máy khác (MAC khác) nhận IP này và đưa ra khóa khác: bị chặn, không nhận bí mật
        other_mac = rand_mac()
        self.net.add(FakeHost(self.ip(30), mac=other_mac, accept=(self.cred.name,), host_key=KEY_B,
                              report=report_for(self.ip(30), other_mac)))
        blocked = self.results(self.run_now(self.target))[self.ip(30)]
        self.assertEqual(self.net.logins, [])
        self.assertNotEqual(blocked.device_id, device_id)
        self.assertIn("đã đổi so với khóa đã duyệt", self.message(blocked))
        self.assertEqual(blocked.device.ssh_key_seen.fingerprint, KEY_B)
        self.assertIsNone(blocked.device.ssh_key)
        # Thiết bị cũ giữ khóa đã duyệt, nhưng IP này giờ thuộc thiết bị mới (chưa duyệt): không truyền khóa nào
        self.assertEqual(self.fresh().get(ScanDeviceSshKey, device_id).fingerprint, KEY_A)
        self.assertNotIn(self.ip(30), scan_results.known_host_keys(self.db))
        again = self.results(self.run_now(self.target))[self.ip(30)]
        self.assertEqual(self.net.logins, [])
        self.assertIn("Chưa duyệt khóa máy chủ SSH", self.message(again))

    def test_approved_device_that_moved_is_not_logged_into_until_the_next_run(self):
        device_id = self.results(self.run_now(self.target))[self.ip(30)].device_id
        self.approve(device_id, KEY_A)
        self.net.hosts = {self.ip(31): FakeHost(self.ip(31), mac=self.mac, accept=(self.cred.name,), host_key=KEY_A,
                                                report=report_for(self.ip(31), self.mac))}
        target = self.make_target([self.ip(31)], [self.cred])
        moved = self.results(self.run_now(target))[self.ip(31)]
        self.assertEqual(self.net.logins, [])  # địa chỉ mới chưa có khóa nào được truyền: không gửi bí mật
        self.assertEqual((moved.device_id, moved.outcome), (device_id, "shallow"))
        self.assertIn("vừa đổi địa chỉ", self.message(moved))
        self.assertIsNone(self.fresh().get(ScanDeviceSshKeySeen, device_id))  # đúng khóa đã duyệt: không chờ duyệt
        self.assertEqual(self.results(self.run_now(target))[self.ip(31)].outcome, "deep")
        self.assertEqual(self.net.logins, [(self.ip(31), self.cred.name)])

    def test_snmp_still_works_while_the_ssh_key_waits(self):
        snmp = self.make_cred(kind="snmp_v2c")
        self.host.accept = (self.cred.name, snmp.name)
        self.host.device_type = "network"
        target = self.make_target([self.ip(30)], [self.cred, snmp])
        row = self.results(self.run_now(target))[self.ip(30)]
        self.assertEqual((row.outcome, row.protocol), ("deep", "snmp"))
        self.assertEqual(self.net.logins, [(self.ip(30), snmp.name)])  # bí mật SSH không được gửi
        self.assertEqual(row.device.ssh_key_seen.fingerprint, KEY_A)   # khóa vẫn chờ duyệt ở dòng quét sâu


# ============================== Nhận phiên, kết thúc, dừng ==============================

class RunLifecycleTests(ServiceTestCase):
    def test_one_unfinished_run_per_target(self):
        target = self.make_target([self.ip(40)])
        first = self.runner.claim_manual(self.db, target.id, self.user)
        with self.assertRaises(BusinessError) as caught:
            self.runner.claim_manual(self.db, target.id, self.user)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("đang có một phiên quét chạy", caught.exception.message)
        other = self.make_target([self.ip(41)])
        self.runner.execute(self.runner.claim_manual(self.db, other.id, self.user).id)  # mục tiêu khác không bị chặn
        self.runner.execute(first.id)
        again = self.runner.claim_manual(self.db, target.id, self.user)  # phiên trước xong thì quét lại được
        self.runner.execute(again.id)
        with self.assertRaises(BusinessError) as caught:
            self.runner.claim_manual(self.db, 10 ** 9, self.user)
        self.assertEqual(caught.exception.status_code, 404)

    def test_concurrent_claims_start_exactly_one_run(self):
        target = self.make_target([self.ip(42)])
        outcomes: list = []

        def click():
            with self.Session() as db:
                try:
                    outcomes.append(self.runner.claim_manual(db, target.id, db.get(User, self.user.id)).id)
                except BusinessError as exc:
                    outcomes.append(exc.status_code)
                except Exception as exc:  # noqa: BLE001
                    outcomes.append(type(exc).__name__)

        threads = [threading.Thread(target=click) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(str(o) for o in outcomes).count("409"), 7, outcomes)
        self.assertEqual(self.fresh().scalar(select(func.count()).select_from(ScanRun)
                                             .where(ScanRun.target_id == target.id)), 1)

    def test_disabled_target_can_still_be_scanned_by_hand(self):
        self.net.add(FakeHost(self.ip(43)))
        target = self.make_target([self.ip(43)], enabled=False)
        self.assertEqual(self.end_of(self.run_now(target)).result, "done")

    def test_bad_input_still_ends_the_run_with_a_reason(self):
        self.net.add(FakeHost(self.ip(44)))
        target = self.make_target([self.ip(44)])
        row = ScanExclusion(address=f"khong-co-{rand()}.invalid")  # dòng cũ: tên máy không phân giải được
        self.db.add(row)
        self.db.commit()
        try:
            end = self.end_of(self.run_now(target))
        finally:
            self.db.delete(self.fresh().get(ScanExclusion, row.id))
            self.db.commit()
        self.assertEqual(end.result, "failed")
        self.assertIn("Không phân giải được tên máy", end.message)
        self.assertIn("danh sách loại trừ", end.message)
        self.assertEqual(self.results(end.run_id), {})

    def test_missing_or_wrong_secret_key_ends_the_run_as_failed(self):
        cred = self.make_cred()
        self.net.add(FakeHost(self.ip(45), accept=(cred.name,)))
        target = self.make_target([self.ip(45)], [cred])
        with mock.patch.object(config, "SCAN_SECRET_KEY", ""):
            end = self.end_of(self.run_now(target))
        self.assertEqual(end.result, "failed")
        self.assertIn("chưa có khóa mã hóa", end.message)

        with mock.patch.object(config, "SCAN_SECRET_KEY", base64.b64encode(os.urandom(32)).decode()):
            end = self.end_of(self.run_now(target))
        self.assertEqual(end.result, "failed")
        self.assertIn(f"Bộ «{cred.name}»", end.message)
        self.assertIn("Không giải mã được", end.message)
        self.assertEqual(self.net.logins, [])
        self.assertEqual(self.uses(cred), [])

        # Không có bộ nào thì không cần khóa
        plain = self.make_target([self.ip(45)])
        with mock.patch.object(config, "SCAN_SECRET_KEY", ""):
            self.assertEqual(self.end_of(self.run_now(plain)).result, "done")

    def test_credential_without_usable_secret_ends_the_run_as_failed(self):
        cred = self.make_cred()
        target = self.make_target([self.ip(46)], [cred])
        # Bản rõ giải mã được nhưng sai dạng (thiếu mật khẩu)
        self.db.get(ScanCredentialSecret, cred.id).ciphertext = scan_secrets.encrypt(cred.id, {"la": MARK})
        self.db.commit()
        end = self.end_of(self.run_now(target))
        self.assertEqual(end.result, "failed")
        self.assertIn(f"«{cred.name}» không dùng được", end.message)
        self.assertNotIn(MARK, end.message)

        self.db.delete(self.fresh().get(ScanCredentialSecret, cred.id))
        self.db.commit()
        end = self.end_of(self.run_now(target))
        self.assertEqual(end.result, "failed")
        self.assertIn("chưa có bí mật", end.message)

    def test_unexpected_error_ends_the_run_without_leaking_the_exception(self):
        target = self.make_target([self.ip(47)])
        with mock.patch.object(scan_runs, "run_scan", side_effect=RuntimeError("nổ " + MARK)), \
                self.assertLogs("uvicorn.error", level="ERROR") as logs:
            end = self.end_of(self.run_now(target))
        self.assertEqual((end.result, end.message), ("failed", scan_runs.UNEXPECTED))
        self.assertIn("RuntimeError", "\n".join(logs.output))
        self.assertNotIn(MARK, "\n".join(logs.output))

    def test_end_row_is_written_once_even_if_the_run_was_closed_meanwhile(self):
        self.net.add(FakeHost(self.ip(48)))
        target = self.make_target([self.ip(48)])
        run = self.runner.claim_manual(self.db, target.id, self.user)
        self.db.add(ScanRunEnd(run_id=run.id, finished_at=scan_runs.now(), result="failed", message=scan_runs.RESTARTED))
        self.db.commit()
        self.runner.execute(run.id)  # không lỗi, không ghi đè
        end = self.end_of(run.id)
        self.assertEqual((end.result, end.message), ("failed", scan_runs.RESTARTED))
        self.assertEqual(self.results(run.id), {})

    def test_stop_ends_the_run_as_stopped_and_leaves_other_devices_alone(self):
        cred = self.make_cred()
        macs = {last: rand_mac() for last in range(1, 41)}
        for last, mac in macs.items():
            self.net.add(FakeHost(self.ip(last), mac=mac, accept=(cred.name,), report=report_for(self.ip(last), mac),
                                  software=SOFTWARE))
        target = self.make_target([self.prefix + "0/26"], [cred])
        first = self.run_now(target)
        self.assertEqual(len(self.results(first)), 40)
        before = {r.device_id: self.software(r.device_id) for r in self.results(first).values()}

        for host in self.net.hosts.values():  # lần hai mọi máy đổi phần mềm, và mạng chậm
            host.software = [{"name": "moi", "version": "2"}]
        self.net.delay = 0.4
        runner = self.make_runner()
        runner.heartbeat_seconds = 0.05
        run = runner.claim_manual(self.db, target.id, self.user)
        with mock.patch.object(scan_runs, "run_scan", side_effect=lambda *a, **k: real_run_scan(*a, probe_workers=4, **k)):
            thread = runner.start(run.id)
            deadline = time.time() + 10
            while time.time() < deadline and not self.results(run.id):
                time.sleep(0.05)
            self.assertTrue(scan_runs.request_stop(self.fresh(), self.db.get(ScanRun, run.id), self.user))
            self.assertTrue(scan_runs.request_stop(self.fresh(), self.db.get(ScanRun, run.id), self.user))  # bấm hai lần
            thread.join(20)
        self.assertFalse(thread.is_alive())

        end = self.end_of(run.id)
        self.assertEqual(end.result, "stopped")
        self.assertIn("Phiên dừng theo yêu cầu", end.message)
        stop = self.db.get(ScanRunStop, run.id)
        self.assertEqual(stop.user_id, self.user.id)
        seen = self.results(run.id)
        self.assertTrue(0 < len(seen) < 40, len(seen))
        # Máy đang quét dở lúc bấm Dừng có thể ra kết quả "chưa quét sâu" (dừng trước khi thử bộ):
        # chỉ máy đã quét sâu lại mới được ghi dữ liệu mới.
        deep = {r.device_id for r in seen.values() if r.outcome == "deep"}
        self.assertTrue(deep)
        for row in seen.values():
            if row.outcome != "deep":
                self.assertIn("Phiên quét dừng trước khi thử hết", self.message(row))
        for device_id, software in before.items():
            if device_id in deep:
                self.assertEqual([n for _, n, _ in self.software(device_id)], ["moi"])
            else:  # máy chưa quét lại, hoặc quét dở: dữ liệu của phiên trước còn nguyên
                self.assertEqual(self.software(device_id), software)
        self.assertFalse(scan_runs.request_stop(self.fresh(), self.db.get(ScanRun, run.id), self.user))  # đã kết thúc

    def test_heartbeat_moves_while_the_run_is_alive(self):
        self.net.add(FakeHost(self.ip(49)))
        self.net.delay = 0.6
        target = self.make_target([self.ip(49)])
        run = self.runner.claim_manual(self.db, target.id, self.user)
        with self.Session() as db:  # như thể phiên đã nhận từ một phút trước
            db.get(ScanRun, run.id).heartbeat_at = scan_runs.now() - timedelta(minutes=1)
            db.commit()
        old = self.fresh().get(ScanRun, run.id).heartbeat_at
        self.runner.execute(run.id)
        self.assertGreater(self.fresh().get(ScanRun, run.id).heartbeat_at, old)


real_run_scan = scan_runs.run_scan


# ============================== Phiên mồ côi và xếp hàng ==============================

class OrphanAndQueueTests(ServiceTestCase):
    def stale_run(self, target: ScanTarget, age: timedelta) -> int:
        run = self.runner.claim_manual(self.db, target.id, self.user)
        with self.Session() as db:
            db.get(ScanRun, run.id).heartbeat_at = scan_runs.now() - age
            db.commit()
        return run.id

    def test_sweep_closes_only_stale_unfinished_runs(self):
        dead = self.stale_run(self.make_target([self.ip(50)]), timedelta(minutes=10))
        alive = self.stale_run(self.make_target([self.ip(51)]), timedelta(seconds=30))
        self.net.add(FakeHost(self.ip(52)))
        finished = self.run_now(self.make_target([self.ip(52)]))
        with self.Session() as db:
            db.get(ScanRun, finished).heartbeat_at = scan_runs.now() - timedelta(hours=1)
            db.commit()

        with self.Session() as db, self.assertLogs("uvicorn.error", level="WARNING"):
            self.assertGreaterEqual(self.runner.sweep(db), 1)
        end = self.end_of(dead)
        self.assertEqual((end.result, end.message), ("failed", "Máy chủ khởi động lại khi phiên đang chạy."))
        self.assertIsNone(self.end_of(alive))                 # heartbeat còn mới: tiến trình khác có thể đang chạy nó
        self.assertEqual(self.end_of(finished).result, "done")  # phiên đã xong không bị đụng tới
        with self.Session() as db:
            self.runner.sweep(db)                                # chạy lại không sinh lỗi hay dòng thứ hai
        self.runner.execute(alive)

    def test_dead_run_does_not_block_its_target_forever(self):
        self.net.add(FakeHost(self.ip(53)))
        target = self.make_target([self.ip(53)])
        dead = self.stale_run(target, timedelta(minutes=10))
        run_id = self.run_now(target)  # nhận phiên mới tự đóng phiên chết của chính mục tiêu đó
        self.assertEqual(self.end_of(dead).message, scan_runs.RESTARTED)
        self.assertEqual(self.end_of(run_id).result, "done")

    def test_extra_runs_wait_for_a_slot_and_stay_alive_meanwhile(self):
        runner = self.make_runner(max_active=1)
        self.net.add(FakeHost(self.ip(54)))
        self.net.add(FakeHost(self.ip(55)))
        self.net.delay = 1.0
        first = runner.claim_manual(self.db, self.make_target([self.ip(54)]).id, self.user)
        second = runner.claim_manual(self.db, self.make_target([self.ip(55)]).id, self.user)
        with self.Session() as db:
            db.get(ScanRun, second.id).heartbeat_at = scan_runs.now() - timedelta(minutes=2)
            db.commit()
        threads = [runner.start(first.id)]
        time.sleep(0.2)
        threads.append(runner.start(second.id))
        time.sleep(0.5)
        waiting = self.fresh().get(ScanRun, second.id)
        self.assertIsNone(self.end_of(second.id))
        self.assertGreater(waiting.heartbeat_at, scan_runs.now() - timedelta(seconds=30))  # đang chờ vẫn báo còn sống
        self.assertEqual(self.results(second.id), {})                                      # chưa tới lượt nên chưa quét
        for thread in threads:
            thread.join(20)
        self.assertEqual((self.end_of(first.id).result, self.end_of(second.id).result), ("done", "done"))
        self.assertEqual(list(self.results(second.id)), [self.ip(55)])

    def test_run_stopped_while_waiting_never_scans(self):
        runner = self.make_runner(max_active=1)
        self.net.add(FakeHost(self.ip(56)))
        self.net.add(FakeHost(self.ip(57)))
        self.net.delay = 1.0
        first = runner.claim_manual(self.db, self.make_target([self.ip(56)]).id, self.user)
        second = runner.claim_manual(self.db, self.make_target([self.ip(57)]).id, self.user)
        threads = [runner.start(first.id)]
        time.sleep(0.2)
        threads.append(runner.start(second.id))
        scan_runs.request_stop(self.fresh(), self.db.get(ScanRun, second.id), self.user)
        for thread in threads:
            thread.join(20)
        end = self.end_of(second.id)
        self.assertEqual((end.result, end.message), ("stopped", scan_runs.STOPPED_IN_QUEUE))
        self.assertEqual(self.results(second.id), {})

    def test_closing_the_runner_ends_running_runs_with_the_restart_message(self):
        for last in range(1, 30):
            self.net.add(FakeHost(self.ip(last)))
        self.net.delay = 0.5
        runner = self.make_runner()
        run = runner.claim_manual(self.db, self.make_target([self.prefix + "0/27"]).id, self.user)
        with mock.patch.object(scan_runs, "run_scan", side_effect=lambda *a, **k: real_run_scan(*a, probe_workers=2, **k)):
            runner.start(run.id)
            time.sleep(0.3)
            runner.close(10)
        end = self.end_of(run.id)
        self.assertEqual((end.result, end.message), ("failed", "Máy chủ khởi động lại khi phiên đang chạy."))


# ============================== Nhật ký dùng bộ và quy tắc chống khóa tài khoản ==============================

class CredentialUseTests(ServiceTestCase):
    def test_each_used_credential_gets_one_use_row_per_run(self):
        good, unused = self.make_cred(), self.make_cred(kind="winrm")
        for last in (1, 2, 3):
            self.net.add(FakeHost(self.ip(last), mac=rand_mac(), accept=(good.name,),
                                  report=report_for(self.ip(last), rand_mac())))
        target = self.make_target([self.prefix + "0/29"], [good, unused])
        run_id = self.run_now(target)

        rows = self.uses(good)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].actor_id, rows[0].actor_ip), (self.user.id, "198.51.100.7"))
        self.assertEqual([(c.field, c.old_value, c.new_value) for c in rows[0].changes],
                         [("scan_run", None, f"#{run_id} – {target.name}")])
        self.assertEqual(self.uses(unused), [])  # không máy nào mở cổng WinRM: bộ này chưa được dùng
        self.assertEqual(audit.last_times(self.db, "scan_credential", "use")[good.id], rows[0].created_at)
        self.run_now(target)
        self.assertEqual(len(self.uses(good)), 2)

    def test_rule_one_and_rule_two_show_up_in_the_results(self):
        wrong = [self.make_cred(name=f"Sai {i} {rand()}") for i in range(4)]
        community = self.make_cred(kind="snmp_v2c")
        # Quy tắc 1: một máy, bốn bộ có tài khoản đều sai: bộ thứ tư không được thử, SNMP v2c vẫn thử
        self.net.add(FakeHost(self.ip(1), mac=rand_mac(), accept=()))
        run_id = self.run_now(self.make_target([self.ip(1)], wrong + [community]))
        message = self.message(self.results(run_id)[self.ip(1)])
        self.assertIn("sau 3 lần sai thông tin xác thực liên tiếp", message)
        self.assertEqual([name for _, name in self.net.logins],
                         [c.name for c in wrong[:3]] + [community.name])
        self.assertEqual([len(self.uses(c)) for c in wrong], [1, 1, 1, 0])

        # Quy tắc 2: một bộ sai trên 5 máy liên tiếp thì bị ngừng dùng trong phiên, và phiên nói rõ điều đó
        self.net.logins.clear()
        self.net.hosts.clear()
        for last in range(10, 22):
            self.net.add(FakeHost(self.ip(last), mac=rand_mac(), accept=()))
        bad = self.make_cred(name=f"Hỏng {rand()}")
        run_id = self.run_now(self.make_target([self.prefix + "0/27"], [bad]))
        end = self.end_of(run_id)
        self.assertEqual(end.result, "done")
        self.assertIn(f"Bộ «{bad.name}» sai trên 5 máy liên tiếp", end.message)
        self.assertEqual(len(self.net.logins), 5)
        results = self.results(run_id)
        self.assertEqual(len(results), 12)
        skipped = [r for r in results.values() if "đã ngừng dùng trong phiên này" in self.message(r)]
        self.assertEqual(len(skipped), 7)
        self.assertEqual(len(self.uses(bad)), 1)

    def test_scheduled_run_logs_use_as_the_system(self):
        cred = self.make_cred()
        self.net.add(FakeHost(self.ip(3), mac=rand_mac(), accept=(cred.name,), report=report_for(self.ip(3), rand_mac())))
        point = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=1)
        target = self.make_target([self.ip(3)], [cred], interval=(point - timedelta(hours=3), 60),
                                  created_at=scan_runs.now() - timedelta(hours=1))
        run = self.runner.claim_scheduled(self.db, target.id)
        self.assertEqual((run.scheduled_for, run.requested_by_id), (point, None))
        self.runner.execute(run.id)
        row = self.uses(cred)[0]
        self.assertEqual((row.actor_id, row.actor_ip), (None, None))


# ============================== Bộ lập lịch ==============================

class SchedulerTests(ServiceTestCase):
    def setUp(self):
        super().setUp()
        self.point = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=2)
        self.grid = (self.point - timedelta(hours=5), 60)  # lưới mỗi giờ, có một điểm cách đây 2 phút
        self.long_ago = scan_runs.now() - timedelta(hours=2)
        self.net.add(FakeHost(self.ip(60)))

    def runs_of(self, target: ScanTarget) -> list[ScanRun]:
        return self.fresh().scalars(select(ScanRun).where(ScanRun.target_id == target.id).order_by(ScanRun.id)).all()

    def wait_all(self, runner: scan_runs.Runner) -> None:
        for thread in list(runner._threads):
            thread.join(20)

    def test_tick_starts_one_run_per_schedule_point(self):
        target = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago)
        started = [run_id for run_id in self.runner.tick() if self.db.get(ScanRun, run_id).target_id == target.id]
        self.assertEqual(len(started), 1)
        self.wait_all(self.runner)
        runs = self.runs_of(target)
        self.assertEqual([(r.scheduled_for, r.requested_by_id) for r in runs], [(self.point, None)])
        self.assertEqual(self.end_of(runs[0].id).result, "done")
        for _ in range(3):  # các nhịp sau không chạy lại điểm đó
            self.runner.tick()
        self.wait_all(self.runner)
        self.assertEqual(len(self.runs_of(target)), 1)

    def test_two_servers_on_one_database_run_each_point_once(self):
        target = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago)
        runners = [self.make_runner() for _ in range(4)]  # mỗi Runner như một tiến trình máy chủ riêng
        barrier = threading.Barrier(len(runners))
        errors = []

        def tick(runner):
            barrier.wait()
            try:
                runner.tick()
            except Exception as exc:  # noqa: BLE001
                errors.append(type(exc).__name__)

        threads = [threading.Thread(target=tick, args=(r,)) for r in runners]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for runner in runners:
            self.wait_all(runner)
        self.assertEqual(errors, [])
        self.assertEqual([r.scheduled_for for r in self.runs_of(target)], [self.point])

    def test_point_before_create_enable_or_schedule_change_starts_nothing(self):
        # 1. Mục tiêu vừa tạo: điểm cách đây 2 phút nằm trước lúc tạo
        created = self.make_target([self.ip(60)], interval=self.grid)
        # 2. Mục tiêu vừa bật lại
        enabled = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago)
        audit.add_log(self.db, actor=self.user, ip=None, object_type="scan_target", object_id=enabled.id,
                      action="update", changes=[("enabled", "tắt", "bật")])
        # 3. Mục tiêu vừa đổi lịch
        changed = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago)
        audit.add_log(self.db, actor=self.user, ip=None, object_type="scan_target", object_id=changed.id,
                      action="update", changes=[("schedule", "Mỗi 2 giờ", "Mỗi 1 giờ")])
        # Đối chứng: chỉ đổi tên thì điểm lịch vẫn chạy
        renamed = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago)
        audit.add_log(self.db, actor=self.user, ip=None, object_type="scan_target", object_id=renamed.id,
                      action="update", changes=[("name", "cũ", "mới")])
        self.db.commit()

        self.runner.tick()
        self.wait_all(self.runner)
        self.assertEqual([len(self.runs_of(t)) for t in (created, enabled, changed, renamed)], [0, 0, 0, 1])
        for target in (created, enabled, changed):
            self.assertIsNone(self.runner.claim_scheduled(self.db, target.id))

    def test_disabled_or_unscheduled_or_busy_target_is_not_started(self):
        off = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago, enabled=False)
        plain = self.make_target([self.ip(60)], created_at=self.long_ago)
        busy = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago)
        manual = self.runner.claim_manual(self.db, busy.id, self.user)
        self.runner.tick()
        self.wait_all(self.runner)
        self.assertEqual([len(self.runs_of(t)) for t in (off, plain, busy)], [0, 0, 1])
        # Phiên bấm tay xong trong 5 phút cho phép trễ: điểm lịch đó vẫn được chạy ở nhịp sau
        self.runner.execute(manual.id)
        self.runner.tick()
        self.wait_all(self.runner)
        self.assertEqual([r.scheduled_for for r in self.runs_of(busy)], [None, self.point])

    def test_schedule_switch_off_only_sweeps(self):
        target = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago)
        dead = self.runner.claim_manual(self.db, self.make_target([self.ip(61)]).id, self.user)
        with self.Session() as db:
            db.get(ScanRun, dead.id).heartbeat_at = scan_runs.now() - timedelta(minutes=10)
            db.commit()
        with self.assertLogs("uvicorn.error", level="WARNING"):
            self.assertEqual(self.runner.tick(schedule=False), [])
        self.assertEqual(self.runs_of(target), [])
        self.assertEqual(self.end_of(dead.id).result, "failed")

    def test_background_thread_ticks_and_stops_cleanly(self):
        target = self.make_target([self.ip(60)], interval=self.grid, created_at=self.long_ago)
        runner = self.make_runner()
        runner.tick_seconds = 0.1
        runner.start_background(schedule=True)
        deadline = time.time() + 10
        while time.time() < deadline and not self.runs_of(target):
            time.sleep(0.05)
        background = runner._background
        runner.close(10)
        self.assertFalse(background.is_alive())
        self.assertEqual([r.scheduled_for for r in self.runs_of(target)], [self.point])


class NoLeakTests(ServiceTestCase):
    def test_no_secret_in_messages_audit_rows_or_logs(self):
        cred = self.make_cred()
        self.net.add(FakeHost(self.ip(70), mac=rand_mac(), accept=()))
        self.net.add(FakeHost(self.ip(71), mac=rand_mac(), accept=(cred.name,), host_key=KEY_A))
        target = self.make_target([self.ip(70), self.ip(71)], [cred])
        with self.assertLogs("uvicorn.error", level="DEBUG") as logs:
            import logging
            logging.getLogger("uvicorn.error").debug("bắt đầu")
            run_id = self.run_now(target)
        db = self.fresh()
        texts = list(logs.output)
        texts += [m for m in db.scalars(select(ScanRunEnd.message)) if m]
        texts += [self.message(r) or "" for r in self.results(run_id).values()]
        texts += [f"{c.old_value} {c.new_value}" for c in db.scalars(select(AuditLogChange))]
        ciphertext = db.get(ScanCredentialSecret, cred.id).ciphertext
        for text in texts:
            self.assertNotIn(MARK, text)
            self.assertNotIn(ciphertext, text)


if __name__ == "__main__":
    unittest.main()
