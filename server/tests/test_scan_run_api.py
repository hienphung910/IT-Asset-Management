"""Kiểm tra API phiên quét, khóa máy chủ SSH, "Thử kết nối" và bộ lập lịch (NV-1.1.3, đợt 1).

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_scan_run_api -v

Mỗi lớp tự chạy uvicorn với tests/scan_app.py: đúng ứng dụng thật, nhưng lõi quét dùng cổng của
máy chủ SSH thử (tests/ssh_server.py) và mọi địa chỉ ngoài 127.0.0.0/8 bị chặn trước khi gửi gói
tin. Mục tiêu trong các test này chỉ là địa chỉ 127.x.y.z ngẫu nhiên; không lần đăng nhập nào đi
tới dịch vụ thật của máy (sshd cổng 22).

Đặt ITAM_TEST_DATABASE_URL để chạy trên MySQL. Khác hai tệp test API kia, tệp này cần database
MỚI cho mỗi lần chạy: mọi địa chỉ 127.x là cùng một máy thật nên quét sâu luôn ra cùng một MAC, và
thiết bị còn lại từ lần chạy trước (kèm khóa SSH đã duyệt của máy chủ thử cũ) sẽ làm lệch luồng
duyệt khóa. Vì vậy lớp SshScanApiTests tự bỏ qua khi database đã có thiết bị từng quét sâu hoặc
đã có khóa máy chủ SSH; mọi lớp đều tự bỏ qua khi database có mục tiêu ngoài 127.0.0.0/8 (đừng
trỏ tệp này vào database mà hai tệp test API kia đã dùng).
Đặt ITAM_SCANNER_SKIP_LIVE=1 để bỏ cả tệp (không mở socket nào).
"""
import base64
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta

import paramiko
from sqlalchemy import create_engine, text

from app.scanner.via_ssh import host_key_text
from tests.api_harness import (
    ADMIN_PASSWORD, SCAN_TEST_APP, Client, Server, free_port, loopback_ip, register_users, scan_settings,
)
from tests.ssh_server import SshTestServer

SECRET_KEY = base64.b64encode(os.urandom(32)).decode()
MARK = "BiMat-" + base64.b16encode(os.urandom(6)).decode()
SKIP_LIVE = os.environ.get("ITAM_SCANNER_SKIP_LIVE") == "1"
RESTARTED = "Máy chủ khởi động lại khi phiên đang chạy."
NO_MAC = ("Máy này chưa quét sâu được và chưa biết địa chỉ MAC nên chưa so khớp được với tài sản nào. "
          "Quét sâu được máy này, hoặc gắn bằng tay vào tài sản có sẵn.")


def rand(n: int = 3) -> str:
    return base64.b16encode(os.urandom(n)).decode().lower()


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


@unittest.skipIf(SKIP_LIVE, "ITAM_SCANNER_SKIP_LIVE=1")
class ApiTestCase(unittest.TestCase):
    """Một database và một (hoặc vài) máy chủ uvicorn cho cả lớp."""

    settings: dict = {}
    scheduler = False
    roles = ("infra", "auditor")
    ssh: SshTestServer | None = None
    needs_no_deep_devices = False  # lớp có quét sâu và duyệt khóa SSH đặt True

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="itam-test-")
        cls.db_url = os.environ.get("ITAM_TEST_DATABASE_URL") or f"sqlite:///{cls.tmp.name}/test.db"
        cls.engine = create_engine(cls.db_url)
        cls.servers: list[Server] = []
        try:
            cls.server = cls.start_server()
            cls.check_database_is_safe()
            cls.admin = Client(cls.server).login("admin", ADMIN_PASSWORD)
            cls.users = register_users(cls.server, cls.admin, cls.roles)
            cls.infra = cls.users["infra"][1]
            cls.infra_id = cls.users["infra"][0]
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def start_server(cls, **knobs) -> Server:
        server = Server(cls.db_url, SECRET_KEY, scheduler=cls.scheduler, app=SCAN_TEST_APP,
                        env=scan_settings(**{**cls.settings, **knobs}))
        cls.servers.append(server)
        return server

    @classmethod
    def check_database_is_safe(cls):
        """Database dùng lại (MySQL) không được có mục tiêu nào ngoài 127.0.0.0/8: lớp có bật bộ
        lập lịch sẽ chạy mọi mục tiêu tới giờ của database đó. Lớp có quét sâu còn cần database
        chưa có thiết bị nào từng quét sâu (có MAC) và chưa có khóa máy chủ SSH nào."""
        with cls.engine.connect() as conn:
            outside = conn.execute(text("SELECT COUNT(*) FROM scan_target_address WHERE address NOT LIKE '127.%'")).scalar()
            deep = conn.execute(text(
                "SELECT (SELECT COUNT(*) FROM scan_device WHERE mac_address IS NOT NULL)"
                " + (SELECT COUNT(*) FROM scan_device_ssh_key) + (SELECT COUNT(*) FROM scan_device_ssh_key_seen)")).scalar()
        if outside:
            raise unittest.SkipTest("database có mục tiêu ngoài 127.0.0.0/8 (xem đầu tệp).")
        if cls.needs_no_deep_devices and deep:
            raise unittest.SkipTest("lớp này cần database mới, chưa có thiết bị quét sâu nào (xem đầu tệp).")

    @classmethod
    def tearDownClass(cls):
        for server in cls.servers:
            server.cleanup()
        if cls.ssh is not None:
            cls.ssh.stop()
        cls.engine.dispose()
        cls.tmp.cleanup()

    # ---------- tiện ích ----------

    def rows(self, sql: str, **params) -> list:
        with self.engine.connect() as conn:
            return conn.execute(text(sql), params).all()

    def count(self, table: str, where: str = "1 = 1", **params) -> int:
        return self.rows(f"SELECT COUNT(*) FROM {table} WHERE {where}", **params)[0][0]

    def ok(self, response, status: int = 200):
        code, data = response
        self.assertEqual(code, status, data)
        return data

    def make_cred(self, kind: str = "ssh", client: Client | None = None, **fields) -> dict:
        body = {"name": f"Bộ {kind} {rand()}", "kind": kind, **fields}
        if kind != "snmp_v2c":
            body.setdefault("username", "itamscan")
        return self.ok((client or self.infra).call("POST", "/api/scan-credentials", body), 201)

    def make_target(self, addresses, creds=(), **fields) -> dict:
        body = {"name": f"Mục tiêu {rand()}", "addresses": list(addresses),
                "credential_ids": [c["id"] for c in creds], **fields}
        return self.ok(self.infra.call("POST", "/api/scan-targets", body), 201)

    def scan(self, target: dict, client: Client | None = None, timeout: float = 60) -> dict:
        """Bấm "Quét ngay" rồi chờ phiên kết thúc; trả chi tiết phiên."""
        run = self.ok((client or self.infra).call("POST", f"/api/scan-targets/{target['id']}/run"), 201)
        self.assertIn(run["state"], ("running", "done"))
        return self.wait_run(run["id"], timeout=timeout)

    def wait_run(self, run_id: int, client: Client | None = None, timeout: float = 60) -> dict:
        deadline = time.time() + timeout
        while True:
            detail = self.ok((client or self.infra).call("GET", f"/api/scan-runs/{run_id}"))
            if detail["state"] not in ("running", "stopping"):
                return detail
            if time.time() > deadline:
                self.fail(f"Phiên #{run_id} chưa kết thúc sau {timeout} giây: {detail}")
            time.sleep(0.2)

    def wait_for(self, check, timeout: float = 30, what: str = "điều kiện"):
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = check()
            if value:
                return value
            time.sleep(0.2)
        self.fail(f"Chờ {timeout} giây mà chưa thấy {what}")

    def audit_tests(self, cred_id: int) -> list[tuple]:
        """(máy, được hay không, câu kết quả) của các lần thử kết nối một bộ, cũ trước."""
        return [(host, bool(ok), message) for host, ok, message in self.rows(
            "SELECT t.host, t.succeeded, t.message FROM audit_log a "
            "JOIN scan_credential_test t ON t.audit_log_id = a.id "
            "WHERE a.object_type = 'scan_credential' AND a.object_id = :id AND a.action = 'test' ORDER BY a.id",
            id=cred_id)]

    def assert_no_secret_anywhere(self):
        """Dấu của mọi bí mật dùng trong lớp không có trong response, log máy chủ, hay các bảng chữ."""
        texts = list(Client.seen)
        texts += [server.log_text() for server in self.servers]
        for sql in ("SELECT message FROM scan_result_message", "SELECT message FROM scan_run_end",
                    "SELECT message FROM scan_credential_test", "SELECT old_value FROM audit_log_change",
                    "SELECT new_value FROM audit_log_change", "SELECT reason FROM scan_device_pending"):
            texts += [row[0] or "" for row in self.rows(sql)]
        ciphertexts = [row[0] for row in self.rows("SELECT ciphertext FROM scan_credential_secret")]
        for chunk in texts:
            self.assertNotIn(MARK, chunk)
            for ciphertext in ciphertexts:
                self.assertNotIn(ciphertext, chunk)


class SshScanApiTests(ApiTestCase):
    """Phiên bấm tay tới một máy chủ SSH thử: khóa máy chủ phải được duyệt trước khi bí mật được gửi."""

    roles = ("infra", "auditor", "manager", "helpdesk", "enduser")
    needs_no_deep_devices = True

    @classmethod
    def setUpClass(cls):
        if SKIP_LIVE:
            raise unittest.SkipTest("ITAM_SCANNER_SKIP_LIVE=1")
        cls.ip = loopback_ip()
        cls.ssh = SshTestServer(host=cls.ip)
        cls.ssh.password = MARK + "-" + cls.ssh.password  # để dò xem mật khẩu có lọt ra đâu không
        cls.closed_port = free_port()
        cls.settings = {"ssh_port": cls.ssh.port, "winrm_port": cls.closed_port, "heartbeat_seconds": 0.3,
                        "connect_timeout": 4.0}
        super().setUpClass()
        cls.auditor = cls.users["auditor"][1]

    def logins(self) -> int:
        return self.ssh.password_attempts + self.ssh.key_attempts

    def approve(self, result: dict, client: Client | None = None, fingerprint: str | None = None):
        return (client or self.infra).call("POST", f"/api/scan-devices/{result['device']['id']}/ssh-key",
                                           {"fingerprint": fingerprint or result["ssh_key_pending"]})

    def test_1_ssh_host_key_must_be_approved_before_any_login(self):
        good = self.make_cred(password=self.ssh.password)
        target = self.make_target([self.ip], [good])
        fingerprint = host_key_text(self.ssh.host_key)
        self.assertIsNone(self.ok(self.infra.call("GET", f"/api/scan-targets/{target['id']}"))["last_run"])

        # ----- Phiên 1: chưa duyệt khóa, máy chủ thử không nhận lần đăng nhập nào -----
        first = self.scan(target)
        self.assertEqual((first["state"], first["message"]), ("done", None))
        self.assertEqual(first["address_count"], 1)
        self.assertEqual(first["counts"], {"found": 1, "deep": 0, "shallow": 1, "error": 0})
        self.assertEqual((first["requested_by"]["id"], first["scheduled_for"]), (self.infra_id, None))
        self.assertEqual(self.logins(), 0)
        result = first["results"][0]
        self.assertEqual((result["ip_address"], result["outcome"], result["protocol"]), (self.ip, "shallow", None))
        self.assertIn("Chưa duyệt khóa máy chủ SSH nên chưa đăng nhập", result["message"])
        self.assertIn(good["name"], result["message"])
        self.assertEqual((result["ssh_key_pending"], result["ssh_key_approved"]), (fingerprint, None))
        device_id = result["device"]["id"]
        self.assertEqual(self.rows("SELECT reason FROM scan_device_pending WHERE device_id = :id", id=device_id),
                         [(NO_MAC,)])  # máy chỉ dò được và không có MAC: chưa có gì để so với tài sản
        self.assertEqual(self.count("scan_device_link"), 0)
        last_run = self.ok(self.infra.call("GET", f"/api/scan-targets/{target['id']}"))["last_run"]
        self.assertEqual((last_run["id"], last_run["state"]), (first["id"], "done"))

        # Thử kết nối khi khóa còn chờ duyệt: hỏi xác nhận, không gửi bí mật
        test = self.ok(self.infra.call("POST", f"/api/scan-credentials/{good['id']}/test", {"host": self.ip}))
        self.assertEqual((test["ok"], test["needs_host_key_confirmation"], test["ssh_host_key"]),
                         (False, True, fingerprint))
        self.assertEqual(self.logins(), 0)

        # ----- Duyệt: dấu vân tay gửi kèm phải đúng là khóa đang chờ -----
        self.assertEqual(self.approve(result, fingerprint="ssh-ed25519 SHA256:khac")[0], 409)
        self.assertEqual(self.approve(result, client=self.auditor)[0], 403)
        self.assertEqual(self.count("scan_device_ssh_key"), 0)
        approved = self.ok(self.approve(result))
        self.assertEqual(approved, {"device_id": device_id, "fingerprint": fingerprint})
        self.assertEqual(self.approve(result)[0], 409)  # không còn khóa nào chờ duyệt
        self.assertEqual(self.infra.call("POST", "/api/scan-devices/999999/ssh-key", {"fingerprint": fingerprint})[0], 404)
        self.assertEqual(self.rows("SELECT fingerprint FROM scan_device_ssh_key WHERE device_id = :id", id=device_id),
                         [(fingerprint,)])
        self.assertEqual(self.count("scan_device_ssh_key_seen", "device_id = :id", id=device_id), 0)
        log = self.rows("SELECT a.action, a.actor_id, c.field, c.old_value, c.new_value FROM audit_log a "
                        "JOIN audit_log_change c ON c.audit_log_id = a.id "
                        "WHERE a.object_type = 'scan_device' AND a.object_id = :id", id=device_id)
        self.assertEqual([tuple(r) for r in log], [("update", self.infra_id, "ssh_host_key", None, fingerprint)])
        # Xem lại phiên 1: khóa hiện là "đã duyệt", không còn nút duyệt
        again = self.ok(self.auditor.call("GET", f"/api/scan-runs/{first['id']}"))["results"][0]
        self.assertEqual((again["ssh_key_pending"], again["ssh_key_approved"]), (None, fingerprint))

        # Thử kết nối sau khi đã duyệt: dùng luôn khóa đã duyệt, không hỏi lại
        test = self.ok(self.infra.call("POST", f"/api/scan-credentials/{good['id']}/test", {"host": self.ip}))
        self.assertEqual((test["ok"], test["needs_host_key_confirmation"]), (True, False), test)
        self.assertEqual(self.logins(), 1)

        # ----- Phiên 2: quét sâu, bảy bảng scan_device_* có dữ liệu -----
        second = self.scan(target)
        self.assertEqual(second["counts"], {"found": 1, "deep": 1, "shallow": 0, "error": 0}, second)
        deep = second["results"][0]
        self.assertEqual((deep["outcome"], deep["protocol"], deep["message"]), ("deep", "ssh", None))
        self.assertEqual(deep["device"]["id"], device_id)  # thiết bị chưa có MAC nay có: vẫn là nó
        self.assertEqual(deep["device"]["device_type"], "linux")
        self.assertTrue(deep["device"]["hostname"])
        self.assertEqual(self.logins(), 2)
        filled = {table: self.count(table, "device_id = :id", id=device_id)
                  for table in ("scan_device_identity", "scan_device_os", "scan_device_compute", "scan_device_disk",
                                "scan_device_nic", "scan_device_software")}
        filled["scan_device_nic_address"] = self.count(
            "scan_device_nic_address", "nic_id IN (SELECT id FROM scan_device_nic WHERE device_id = :id)", id=device_id)
        self.assertEqual({t: n for t, n in filled.items() if n == 0}, {}, filled)
        self.assertEqual((filled["scan_device_identity"], filled["scan_device_os"], filled["scan_device_compute"]),
                         (1, 1, 1))
        os_name = self.rows("SELECT os_name FROM scan_device_os WHERE device_id = :id", id=device_id)[0][0]
        self.assertTrue(os_name)
        # "Dùng gần nhất" của bộ có giá trị sau phiên
        listed = next(c for c in self.ok(self.infra.call("GET", "/api/scan-credentials")) if c["id"] == good["id"])
        self.assertIsNotNone(listed["last_used_at"])
        uses = self.rows("SELECT actor_id, actor_ip FROM audit_log WHERE object_type = 'scan_credential' "
                         "AND object_id = :id AND action = 'use' ORDER BY id", id=good["id"])
        self.assertEqual([tuple(r) for r in uses], [(self.infra_id, "127.0.0.1")] * 2)  # mỗi phiên một dòng

        # Quét lại không đổi gì: số dòng giữ nguyên (chỉ ghi phần thay đổi)
        ids_before = self.rows("SELECT id FROM scan_device_software WHERE device_id = :id ORDER BY id", id=device_id)
        self.assertEqual(self.scan(target)["counts"]["deep"], 1)
        self.assertEqual(self.rows("SELECT id FROM scan_device_software WHERE device_id = :id ORDER BY id",
                                   id=device_id), ids_before)

        # ----- Bộ sai mật khẩu: chưa quét sâu, kèm lý do và tên bộ -----
        wrong = self.make_cred(password=MARK + "-sai")
        wrong_target = self.make_target([self.ip], [wrong])
        before = self.ssh.password_attempts
        shallow = self.scan(wrong_target)["results"][0]
        self.assertEqual((shallow["outcome"], shallow["device"]["id"]), ("shallow", device_id))
        self.assertIn(wrong["name"], shallow["message"])
        self.assertEqual(self.ssh.password_attempts, before + 1)
        self.assertEqual(self.count("scan_device_software", "device_id = :id", id=device_id), len(ids_before))
        test = self.ok(self.infra.call("POST", f"/api/scan-credentials/{wrong['id']}/test", {"host": self.ip}))
        self.assertEqual((test["ok"], test["needs_host_key_confirmation"]), (False, False), test)
        self.assertEqual(test["message"], shallow["message"].split(" (bộ")[0])

        # ----- Máy đổi khóa: phiên sau chặn, có khóa chờ duyệt mới, khóa đã duyệt không đổi -----
        self.ssh.host_key = paramiko.RSAKey.generate(2048)
        changed = host_key_text(self.ssh.host_key)
        before = self.logins()
        blocked = self.scan(target)["results"][0]
        self.assertEqual(self.logins(), before)
        self.assertEqual((blocked["outcome"], blocked["device"]["id"]), ("shallow", device_id))
        self.assertIn("Khóa máy chủ SSH đã đổi so với khóa đã duyệt", blocked["message"])
        self.assertNotIn("Chưa duyệt khóa", blocked["message"])
        self.assertEqual((blocked["ssh_key_pending"], blocked["ssh_key_approved"]), (changed, fingerprint))
        self.assertEqual(self.count("scan_device_identity", "device_id = :id", id=device_id), 1)
        # Thử kết nối không vòng qua được khóa đã duyệt, kể cả khi gửi kèm dấu vân tay mới
        for body in ({"host": self.ip}, {"host": self.ip, "ssh_host_key": changed}):
            test = self.ok(self.infra.call("POST", f"/api/scan-credentials/{good['id']}/test", body))
            self.assertEqual((test["ok"], test["needs_host_key_confirmation"]), (False, False), test)
            self.assertIn("đã đổi so với khóa đã duyệt", test["message"])
        self.assertEqual(self.logins(), before)

        self.ok(self.approve(blocked))
        self.assertEqual(self.scan(target)["results"][0]["outcome"], "deep")
        self.assertEqual(self.logins(), before + 1)
        self.assertEqual(self.rows("SELECT fingerprint FROM scan_device_ssh_key WHERE device_id = :id", id=device_id),
                         [(changed,)])

        # ----- Danh sách phiên -----
        page = self.ok(self.auditor.call("GET", f"/api/scan-runs?target_id={target['id']}"))
        self.assertEqual(page["total"], 5)
        self.assertEqual([r["counts"]["deep"] for r in page["items"]], [1, 0, 1, 1, 0])  # mới nhất trước
        self.assertEqual({r["target"]["name"] for r in page["items"]}, {target["name"]})
        everything = self.ok(self.auditor.call("GET", "/api/scan-runs?limit=2"))
        self.assertEqual(len(everything["items"]), 2)
        self.assertGreaterEqual(everything["total"], 6)

    def test_2_test_connection_two_steps_and_audit_rows(self):
        """Một máy chưa từng được quét (chưa có thiết bị, chưa có khóa đã duyệt)."""
        ip = loopback_ip()
        # Máy chủ uvicorn của lớp dùng cổng SSH của self.ssh, nên máy mới này nghe đúng cổng đó ở địa chỉ khác
        ssh = SshTestServer(host=ip, port=self.ssh.port)
        self.addCleanup(ssh.stop)
        ssh.password = MARK + "-" + ssh.password
        fingerprint = host_key_text(ssh.host_key)
        good = self.make_cred(password=ssh.password)
        wrong = self.make_cred(password=MARK + "-sai")
        path = f"/api/scan-credentials/{good['id']}/test"
        keys_before = self.count("scan_device_ssh_key")

        # Bước 1: không gửi bí mật, trả dấu vân tay
        first = self.ok(self.infra.call("POST", path, {"host": ip}))
        self.assertEqual((first["ok"], first["needs_host_key_confirmation"], first["ssh_host_key"], first["protocol"]),
                         (False, True, fingerprint, "ssh"))
        self.assertIn("Chưa gửi thông tin xác thực", first["message"])
        self.assertEqual(ssh.password_attempts + ssh.key_attempts, 0)
        # Xác nhận một dấu vân tay khác với khóa máy đưa ra: vẫn không gửi bí mật, hỏi lại
        mismatch = self.ok(self.infra.call("POST", path, {"host": ip, "ssh_host_key": "ssh-rsa SHA256:khong-phai"}))
        self.assertEqual((mismatch["ok"], mismatch["needs_host_key_confirmation"], mismatch["ssh_host_key"]),
                         (False, True, fingerprint))
        self.assertIn("khác với khóa bạn đã xác nhận", mismatch["message"])
        self.assertEqual(ssh.password_attempts, 0)
        # Bước 2: xác nhận đúng dấu vân tay thì mới đăng nhập
        second = self.ok(self.infra.call("POST", path, {"host": ip, "ssh_host_key": fingerprint}))
        self.assertEqual((second["ok"], second["needs_host_key_confirmation"]), (True, False), second)
        self.assertIn("Đăng nhập được qua SSH", second["message"])
        self.assertEqual(ssh.password_attempts, 1)
        # Xác nhận không được lưu thành khóa đã duyệt: lần sau vẫn hỏi, và không có thiết bị nào được tạo
        self.assertEqual(self.count("scan_device_ssh_key"), keys_before)
        self.assertEqual(self.count("scan_result", "ip_address = :ip", ip=ip), 0)
        self.assertTrue(self.ok(self.infra.call("POST", path, {"host": ip}))["needs_host_key_confirmation"])

        # Sai mật khẩu (đã xác nhận khóa): một lần đăng nhập, bị từ chối
        bad = self.ok(self.infra.call("POST", f"/api/scan-credentials/{wrong['id']}/test",
                                      {"host": ip, "ssh_host_key": fingerprint}))
        self.assertEqual((bad["ok"], bad["needs_host_key_confirmation"]), (False, False), bad)
        self.assertEqual(ssh.password_attempts, 2)

        # Máy không trả lời: bộ WinRM tới cổng WinRM đang đóng; bộ SSH tới địa chỉ không ai nghe cổng SSH
        winrm = self.make_cred(kind="winrm", password=MARK + "-winrm")
        silent = self.ok(self.infra.call("POST", f"/api/scan-credentials/{winrm['id']}/test", {"host": ip}))
        self.assertEqual((silent["ok"], silent["protocol"], silent["ssh_host_key"]), (False, "winrm", None), silent)
        nobody = loopback_ip()
        unreachable = self.ok(self.infra.call("POST", path, {"host": nobody}))
        self.assertEqual((unreachable["ok"], unreachable["needs_host_key_confirmation"]), (False, False), unreachable)

        # Mỗi lần thử một dòng audit_log "test" kèm scan_credential_test, đúng máy và đúng kết quả
        self.assertEqual([(h, ok) for h, ok, _ in self.audit_tests(good["id"])],
                         [(ip, False), (ip, False), (ip, True), (ip, False), (nobody, False)])
        self.assertEqual([m for _, _, m in self.audit_tests(good["id"])][2], second["message"])
        self.assertEqual([(h, ok) for h, ok, _ in self.audit_tests(wrong["id"])], [(ip, False)])
        self.assertEqual([(h, ok) for h, ok, _ in self.audit_tests(winrm["id"])], [(ip, False)])
        # Nhật ký của màn Thông tin xác thực trả kèm kết quả thử
        page = self.ok(self.infra.call("GET", "/api/scan-credentials/audit-log?limit=50"))
        tests = [item for item in page["items"] if item["action"] == "test" and item["object_id"] == good["id"]]
        self.assertEqual(len(tests), 5)
        self.assertEqual(tests[0]["test"], {"host": nobody, "succeeded": False, "message": unreachable["message"]})
        self.assertEqual(tests[0]["actor"]["id"], self.infra_id)

        # Địa chỉ sai dạng, dải địa chỉ, địa chỉ bị loại trừ: từ chối tại ô, không thử, không ghi nhật ký
        before = self.count("audit_log", "action = 'test'")
        for host in ("127.0.0.0/30", "127.0.0.1-127.0.0.9", "khong hop le", ""):
            status, data = self.infra.call("POST", path, {"host": host})
            self.assertEqual(status, 422, data)
            self.assertEqual(data["detail"][0]["loc"][-1], "host")
        exclusion = self.ok(self.infra.call("POST", "/api/scan-exclusions", {"address": ip}), 201)
        status, data = self.infra.call("POST", path, {"host": ip, "ssh_host_key": fingerprint})
        self.assertEqual((status, data["detail"]["field"]), (422, "host"), data)
        self.assertIn("danh sách loại trừ", data["detail"]["message"])
        self.assertEqual(ssh.password_attempts, 2)
        self.assertEqual(self.count("audit_log", "action = 'test'"), before)
        # Địa chỉ bị loại trừ cũng không được quét: phiên bỏ qua nó và nói rõ
        skipped = self.scan(self.make_target([ip], [good]))
        self.assertEqual((skipped["state"], skipped["address_count"], skipped["results"]), ("done", 0, []))
        self.assertIn("Đã bỏ qua 1 địa chỉ theo danh sách loại trừ", skipped["message"])
        self.assertEqual(self.infra.call("DELETE", f"/api/scan-exclusions/{exclusion['id']}")[0], 204)
        self.assertEqual(self.infra.call("POST", "/api/scan-credentials/999999/test", {"host": ip})[0], 404)

    def test_3_roles(self):
        cred = self.make_cred(password=MARK + "-quyen")
        target = self.make_target([loopback_ip()])
        run = self.scan(target)
        calls = [("POST", f"/api/scan-targets/{target['id']}/run", None),
                 ("POST", f"/api/scan-runs/{run['id']}/stop", None),
                 ("POST", "/api/scan-devices/1/ssh-key", {"fingerprint": "ssh-rsa SHA256:x"}),
                 ("POST", f"/api/scan-credentials/{cred['id']}/test", {"host": "127.0.0.1"})]
        reads = [("GET", "/api/scan-runs", None), ("GET", f"/api/scan-runs/{run['id']}", None)]
        runs_before, stops_before = self.count("scan_run"), self.count("scan_run_stop")

        # Kiểm toán: đọc được phiên và kết quả, mọi thao tác ghi đều 403
        for method, path, body in reads:
            self.assertEqual(self.auditor.call(method, path, body)[0], 200, path)
        for method, path, body in calls:
            self.assertEqual(self.auditor.call(method, path, body)[0], 403, path)
        # Quản lý tài sản, Helpdesk, Nhân viên: 403 hết, kể cả đọc
        for role in ("manager", "helpdesk", "enduser"):
            client = self.users[role][1]
            for method, path, body in reads + calls:
                self.assertEqual(client.call(method, path, body)[0], 403, (role, path))
        # Chưa đăng nhập: 401
        for method, path, body in reads + calls:
            self.assertEqual(Client(self.server).call(method, path, body)[0], 401, path)
        self.assertEqual(self.count("scan_run"), runs_before)
        self.assertEqual(self.count("scan_run_stop"), stops_before)
        self.assertEqual(self.audit_tests(cred["id"]), [])

        # Quản trị hệ thống làm được mọi việc; phiên đã kết thúc thì không dừng được nữa
        admin_run = self.scan(target, client=self.admin)
        self.assertEqual(admin_run["state"], "done")
        status, data = self.admin.call("POST", f"/api/scan-runs/{admin_run['id']}/stop")
        self.assertEqual(status, 409, data)
        self.assertEqual(self.infra.call("GET", "/api/scan-runs/999999")[0], 404)
        self.assertEqual(self.infra.call("POST", "/api/scan-runs/999999/stop")[0], 404)
        self.assertEqual(self.infra.call("POST", "/api/scan-targets/999999/run")[0], 404)

        # Tài khoản đã chạy phiên quét thì không xóa được, chỉ khóa
        status, data = self.admin.call("DELETE", f"/api/users/{self.infra_id}")
        self.assertEqual(status, 409, data)

    def test_4_disabled_target_and_target_with_runs(self):
        target = self.make_target([loopback_ip()])
        self.ok(self.infra.call("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": False}))
        self.assertEqual(self.scan(target)["state"], "done")  # tắt chỉ là không chạy theo lịch
        status, data = self.infra.call("DELETE", f"/api/scan-targets/{target['id']}")
        self.assertEqual(status, 409, data)

    def test_zz_no_secret_in_any_response_log_or_table(self):
        self.assert_no_secret_anywhere()
        log = self.server.log_text()
        self.assertNotIn("Traceback", log)


class SlowTestConnectionApiTests(ApiTestCase):
    """"Thử kết nối" khi việc tra địa chỉ của tên máy chậm hơn giới hạn thời gian. Máy chủ của lớp
    này chờ 4 giây khi tra tên "localhost", giới hạn một lần thử là 1,5 giây và chỉ cho một lần
    thử chạy cùng lúc."""

    settings = {"test_timeout": 1.5, "test_slots": 1, "resolve_delay": 4.0}

    def test_name_lookup_is_inside_the_time_limit_and_the_slot_is_held_until_the_thread_ends(self):
        cred = self.make_cred(password=MARK + "-" + rand())
        path = f"/api/scan-credentials/{cred['id']}/test"

        started = time.monotonic()
        late = self.ok(self.infra.call("POST", path, {"host": "localhost"}))
        waited = time.monotonic() - started
        # Trả lời theo giới hạn 1,5 giây, không chờ hết 4 giây của bước tra tên
        self.assertLess(waited, 3.5)
        self.assertGreaterEqual(waited, 1.4)
        self.assertEqual((late["ok"], late["message"], late["seconds"], late["needs_host_key_confirmation"]),
                         (False, "Quá 1.5 giây mà máy đích chưa trả lời xong nên đã ngừng chờ.", 1.5, False))
        self.assertEqual(self.audit_tests(cred["id"]), [("localhost", False, late["message"])])

        # Luồng tra tên còn chạy: chỗ của lần thử đó chưa được trả, lần thử kế tiếp bị từ chối
        status, data = self.infra.call("POST", path, {"host": "127.0.0.1"})
        self.assertLess(time.monotonic() - started, 4.0, "lời gọi thứ hai tới quá muộn, test không còn ý nghĩa")
        self.assertEqual((status, data["detail"]), (409, "Đang có nhiều lần thử kết nối khác chạy. Chờ vài giây rồi thử lại."))
        self.assertEqual(len(self.audit_tests(cred["id"])), 1)  # lần bị từ chối không ghi nhật ký

        # Luồng tra tên kết thúc (4 giây kể từ lúc bắt đầu): chỗ được trả, thử lại được
        def retry():
            status, data = self.infra.call("POST", path, {"host": "127.0.0.1"})
            return data if status == 200 else None

        again = self.wait_for(retry, timeout=10, what="chỗ thử kết nối được trả lại")
        self.assertGreaterEqual(time.monotonic() - started, 3.9)
        self.assertFalse(again["ok"])  # không có máy chủ SSH thử nào ở 127.0.0.1: không kết nối được, trả lời ngay
        self.assertNotEqual(again["message"], late["message"])
        self.assertEqual(len(self.audit_tests(cred["id"])), 2)


class SlowRunApiTests(ApiTestCase):
    """Phiên đủ dài để dừng giữa chừng và để giết tiến trình máy chủ giữa phiên."""

    settings = {"heartbeat_seconds": 0.3, "orphan_seconds": 3, "tick_seconds": 0.5, "probe_delay": 0.5}

    def big_target(self) -> dict:
        a, b = os.urandom(2)
        return self.make_target([f"127.{a % 254 + 1}.{b & 0xFC}.0/22"])  # 1022 địa chỉ, 64 luồng, 0,5 giây mỗi địa chỉ

    def start_run(self, target: dict, client: Client | None = None) -> dict:
        run = self.ok((client or self.infra).call("POST", f"/api/scan-targets/{target['id']}/run"), 201)
        self.wait_for(lambda: self.count("scan_result", "run_id = :id", id=run["id"]) > 0, what="kết quả đầu tiên")
        return run

    def test_stop_running_run(self):
        target = self.big_target()
        run = self.start_run(target)
        status, data = self.infra.call("POST", f"/api/scan-targets/{target['id']}/run")
        self.assertEqual(status, 409, data)  # mỗi mục tiêu nhiều nhất một phiên đang chạy
        self.assertIn("đang có một phiên quét chạy", data["detail"])
        listed = self.ok(self.infra.call("GET", f"/api/scan-targets/{target['id']}"))["last_run"]
        self.assertEqual((listed["id"], listed["state"]), (run["id"], "running"))

        stopping = self.ok(self.infra.call("POST", f"/api/scan-runs/{run['id']}/stop"))
        self.assertIn(stopping["state"], ("stopping", "stopped"))
        self.assertEqual(stopping["stop_requested_by"]["id"], self.infra_id)
        self.ok(self.admin.call("POST", f"/api/scan-runs/{run['id']}/stop"))  # bấm lần nữa không lỗi
        done = self.wait_run(run["id"], timeout=30)
        self.assertEqual(done["state"], "stopped")
        self.assertIn("Phiên dừng theo yêu cầu", done["message"])
        self.assertEqual(done["stop_requested_by"]["id"], self.infra_id)  # người bấm trước
        self.assertEqual(done["address_count"], 1022)
        self.assertTrue(0 < done["counts"]["found"] < 1022, done["counts"])
        self.assertEqual(self.rows("SELECT user_id FROM scan_run_stop WHERE run_id = :id", id=run["id"]),
                         [(self.infra_id,)])
        self.assertEqual(self.infra.call("POST", f"/api/scan-runs/{run['id']}/stop")[0], 409)
        # Tài khoản đã dừng một phiên thì không xóa được, chỉ khóa
        status, data = self.admin.call("DELETE", f"/api/users/{self.infra_id}")
        self.assertEqual(status, 409, data)

    def test_server_killed_mid_run_leaves_a_failed_run_after_restart(self):
        target = self.big_target()
        second = self.start_server()  # một máy chủ riêng để giết, cùng database
        client = Client(second).login("admin", ADMIN_PASSWORD)
        run = self.start_run(target, client=client)
        second.kill()  # SIGKILL: không có bước dừng gọn nào chạy
        saved = self.count("scan_result", "run_id = :id", id=run["id"])
        self.assertEqual(self.count("scan_run_end", "run_id = :id", id=run["id"]), 0)
        # Máy chủ còn lại (cùng database) thấy heartbeat đứng yên quá 3 giây thì đóng phiên
        done = self.wait_run(run["id"], timeout=30)
        self.assertEqual((done["state"], done["message"]), ("failed", RESTARTED))
        self.assertEqual(self.count("scan_result", "run_id = :id", id=run["id"]), saved)  # kết quả đã lưu còn nguyên
        # Mục tiêu không bị khóa mãi: quét lại được
        again = self.start_run(target)
        self.ok(self.infra.call("POST", f"/api/scan-runs/{again['id']}/stop"))
        self.assertEqual(self.wait_run(again["id"], timeout=30)["state"], "stopped")

    def test_server_shut_down_mid_run_closes_the_run_itself(self):
        target = self.big_target()
        second = self.start_server(orphan_seconds=600)  # ngưỡng mồ côi dài: phiên phải do chính bước tắt máy đóng
        client = Client(second).login("admin", ADMIN_PASSWORD)
        run = self.start_run(target, client=client)
        second.stop()  # SIGTERM: lifespan chạy bước dừng gọn
        self.assertEqual(self.rows("SELECT result, message FROM scan_run_end WHERE run_id = :id", id=run["id"]),
                         [("failed", RESTARTED)])

    def test_zz_no_secret_and_no_traceback(self):
        self.assert_no_secret_anywhere()


class SchedulerApiTests(ApiTestCase):
    """Hai tiến trình máy chủ cùng một database, bộ lập lịch bật ở cả hai."""

    scheduler = True
    settings = {"heartbeat_seconds": 0.3, "tick_seconds": 0.5}

    def test_two_servers_run_each_schedule_point_exactly_once(self):
        other = self.start_server()
        self.assertIn("Application startup complete", self.wait_for(
            lambda: other.log_text() if "startup complete" in other.log_text() else "", what="máy chủ thứ hai"))
        minute = datetime.now().replace(second=0, microsecond=0)
        later = iso(minute + timedelta(minutes=30))

        def schedule_from(target, starts_at):
            # Form chỉ nhận phút chẵn; đặt giây lẻ thẳng vào database để không phải chờ tới phút sau
            with self.engine.begin() as conn:
                conn.execute(text("UPDATE scan_schedule_interval SET starts_at = :at WHERE target_id = :id"),
                             {"at": starts_at.strftime("%Y-%m-%d %H:%M:%S.000000"), "id": target["id"]})

        # Lưới mỗi 5 phút, điểm đầu ở 4 giây nữa
        soon = self.make_target([loopback_ip()], schedule_kind="interval", starts_at=later, every_minutes=5)
        off = self.make_target([loopback_ip()], schedule_kind="interval", starts_at=later, every_minutes=5)
        self.ok(self.infra.call("PUT", f"/api/scan-targets/{off['id']}/enabled", {"enabled": False}))  # đang tắt
        now = datetime.now().replace(microsecond=0)
        schedule_from(soon, now + timedelta(seconds=4))
        schedule_from(off, now + timedelta(seconds=4))
        # Vừa tạo ngay sau một điểm lịch (đầu phút này): điểm đó nằm trước lúc tạo nên không bao giờ chạy
        just_missed = self.make_target([loopback_ip()], schedule_kind="interval",
                                       starts_at=iso(minute - timedelta(minutes=5)), every_minutes=5)
        self.assertGreater(datetime.fromisoformat(just_missed["next_run_at"]), datetime.now())

        def runs(target):
            return self.rows("SELECT id, scheduled_for, requested_by_id FROM scan_run WHERE target_id = :id", id=target["id"])

        self.wait_for(lambda: runs(soon), timeout=30, what="phiên theo lịch")
        time.sleep(4)  # thêm vài nhịp của cả hai máy chủ
        found = runs(soon)
        self.assertEqual(len(found), 1, found)  # đúng một phiên cho điểm lịch, dù hai tiến trình cùng thấy nó
        self.assertEqual(str(found[0][1])[:19], str(now + timedelta(seconds=4)))
        self.assertIsNone(found[0][2])
        done = self.wait_run(found[0][0])
        self.assertEqual((done["state"], done["requested_by"]), ("done", None))
        self.assertEqual(done["scheduled_for"][:19], iso(now + timedelta(seconds=4)))
        self.assertEqual(runs(just_missed), [])
        self.assertEqual(runs(off), [])

        # Vừa bật lại và vừa đổi lịch ngay sau một điểm lịch: cũng không có phiên
        self.ok(self.infra.call("PUT", f"/api/scan-targets/{off['id']}/enabled", {"enabled": True}))
        changed = self.make_target([loopback_ip()])
        body = {"name": changed["name"], "addresses": changed["addresses"], "credential_ids": [],
                "schedule_kind": "interval",
                "starts_at": iso(datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=10)),
                "every_minutes": 5}
        self.ok(self.infra.call("PUT", f"/api/scan-targets/{changed['id']}", body))
        time.sleep(4)
        self.assertEqual((runs(off), runs(changed), runs(just_missed)), ([], [], []))
        self.assertEqual(len(runs(soon)), 1)
        for server in self.servers:
            self.assertNotIn("Traceback", server.log_text())


class SchedulerOffByDefaultTests(ApiTestCase):
    """api_harness.Server tắt bộ lập lịch theo mặc định: mục tiêu tới giờ không tự chạy."""

    settings = {"tick_seconds": 0.3}

    def test_due_target_is_not_started_when_the_switch_is_off(self):
        now = datetime.now().replace(microsecond=0)
        target = self.make_target([loopback_ip()], schedule_kind="interval",
                                  starts_at=iso(now + timedelta(seconds=2)), every_minutes=5)
        time.sleep(5)
        self.assertEqual(self.count("scan_run", "target_id = :id", id=target["id"]), 0)
        self.assertIn("Bộ lập lịch quét đang tắt", self.server.log_text())
        self.assertEqual(self.scan(target)["state"], "done")  # bấm tay vẫn chạy


if __name__ == "__main__":
    unittest.main()
