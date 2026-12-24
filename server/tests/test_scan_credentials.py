"""Kiểm tra API thông tin xác thực dùng để quét (NV-1.1.1) trên một server thật.

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_scan_credentials -v

Bộ kiểm tra tự chạy uvicorn ở một cổng trống của 127.0.0.1 với một database SQLite tạm, gọi API
bằng urllib (chỉ dùng thư viện chuẩn và các gói đã có trong requirements.txt) rồi đọc thẳng
database để soi những gì API không trả ra. Không đụng tới database trong server/.env.

Muốn chạy trên MySQL: tạo sẵn một database TRỐNG dành riêng cho việc thử rồi đặt
ITAM_TEST_DATABASE_URL=mysql+pymysql://user:pass@127.0.0.1:<cổng>/<tên database>?charset=utf8mb4
"""
import base64
import http.cookiejar
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, text

SERVER_DIR = Path(__file__).resolve().parent.parent
ADMIN_PASSWORD = "kiem-tra-12345"
USER_PASSWORD = "mat-khau-thu-1"
SECRET_KEY = base64.b64encode(os.urandom(32)).decode()

# Mọi giá trị bí mật dùng trong bộ kiểm tra đều chứa dấu này, để cuối cùng dò xem nó có lọt ra đâu không
MARK = "BiMat-" + base64.b16encode(os.urandom(6)).decode()
SSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    f"b3BlbnNzaC1rZXktdjEAAAAA{MARK}khoaRIENG\n"
    "-----END OPENSSH PRIVATE KEY-----\n"
)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """Một server uvicorn chạy riêng cho bộ kiểm tra."""

    def __init__(self, database_url: str, secret_key: str):
        self.port = free_port()
        self.log_path = Path(tempfile.mkstemp(prefix="itam-test-", suffix=".log")[1])
        env = {**os.environ, "DATABASE_URL": database_url, "ADMIN_USERNAME": "admin",
               "ADMIN_PASSWORD": ADMIN_PASSWORD, "SCAN_SECRET_KEY": secret_key}
        self._log = open(self.log_path, "w", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(self.port)],
            cwd=SERVER_DIR, env=env, stdout=self._log, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.process.poll() is not None:
                break
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("Server không khởi động được:\n" + self.log_text())

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=10)
        self._log.close()

    def cleanup(self) -> None:
        self.stop()
        self.log_path.unlink(missing_ok=True)

    def log_text(self) -> str:
        return self.log_path.read_text(encoding="utf-8")


class Client:
    """Một phiên trình duyệt: giữ cookie đăng nhập và ghi lại mọi response đã nhận."""

    seen: list[str] = []  # nội dung mọi response của mọi client, để dò bí mật ở cuối

    def __init__(self, server: Server):
        self.base = f"http://127.0.0.1:{server.port}"
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, body=None, raw: bytes | None = None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json"} if data is not None else {})
        try:
            with self.opener.open(request) as response:
                status, content = response.status, response.read().decode()
        except urllib.error.HTTPError as err:
            with err:
                status, content = err.code, err.read().decode()
        Client.seen.append(content)
        return status, (json.loads(content) if content else None)

    def login(self, username: str, password: str) -> "Client":
        status, data = self.call("POST", "/api/auth/login", {"username": username, "password": password})
        assert status == 200, (status, data)
        return self


class ScanCredentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="itam-test-")
        cls.db_url = os.environ.get("ITAM_TEST_DATABASE_URL") or f"sqlite:///{cls.tmp.name}/test.db"
        cls.server = Server(cls.db_url, SECRET_KEY)
        cls.engine = create_engine(cls.db_url)
        cls.admin = Client(cls.server).login("admin", ADMIN_PASSWORD)
        cls.users = {}
        suffix = base64.b16encode(os.urandom(3)).decode().lower()
        for role in ("infra", "manager", "helpdesk", "auditor", "enduser"):
            username = f"{role}-{suffix}"
            status, user = Client(cls.server).call("POST", "/api/auth/register", {
                "username": username, "full_name": "Người Thử", "password": USER_PASSWORD, "role": role})
            assert status == 201, (status, user)
            status, _ = cls.admin.call("PATCH", f"/api/users/{user['id']}", {"status": "active"})
            assert status == 200
            cls.users[role] = (user["id"], Client(cls.server).login(username, USER_PASSWORD))
        cls.infra = cls.users["infra"][1]
        cls.infra_id = cls.users["infra"][0]
        # Giải mã lại bằng đúng module của server; module này không mở kết nối database nào
        os.environ["SCAN_SECRET_KEY"] = SECRET_KEY
        sys.path.insert(0, str(SERVER_DIR))
        from app import config
        from app.services import scan_secrets
        config.SCAN_SECRET_KEY = SECRET_KEY
        cls.secrets = scan_secrets

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()
        cls.server.cleanup()
        cls.tmp.cleanup()

    # ---------- tiện ích ----------

    def rows(self, sql: str, **params) -> list:
        with self.engine.connect() as conn:
            return conn.execute(text(sql), params).all()

    def unique(self, label: str) -> str:
        return f"{label} {base64.b16encode(os.urandom(4)).decode()}"

    def create(self, client: Client | None = None, **fields) -> dict:
        fields.setdefault("name", self.unique("Bộ"))
        fields.setdefault("kind", "winrm")
        if fields["kind"] == "winrm":
            fields.setdefault("username", "CONGTY\\svc-quet")
            fields.setdefault("password", MARK + "-winrm")
        status, data = (client or self.infra).call("POST", "/api/scan-credentials", fields)
        self.assertEqual(status, 201, data)
        return data

    def stored_secret(self, credential_id: int) -> dict:
        (ciphertext,), = self.rows(
            "SELECT ciphertext FROM scan_credential_secret WHERE credential_id = :id", id=credential_id)
        self.assertTrue(ciphertext.startswith("v1:"))
        self.assertNotIn(MARK, ciphertext)
        blob = base64.b64decode(ciphertext[3:])
        self.assertNotIn(MARK.encode(), blob)
        self.assertGreater(len(blob), 12 + 16)  # nonce 12 byte + thẻ xác thực 16 byte
        return self.secrets.decrypt(credential_id, ciphertext)

    def audit_rows(self, credential_id: int) -> list[dict]:
        status, page = self.infra.call("GET", "/api/scan-credentials/audit-log?limit=200")
        self.assertEqual(status, 200)
        return [r for r in page["items"] if r["object_id"] == credential_id]

    # ---------- phân quyền ----------

    def test_only_infra_and_admin_reach_the_api(self):
        cred = self.create()
        body = {"name": self.unique("Không được"), "kind": "snmp_v2c", "community": MARK + "-cam"}
        calls = [("GET", "/api/scan-credentials", None), ("GET", "/api/scan-credentials/audit-log", None),
                 ("GET", f"/api/scan-credentials/{cred['id']}", None), ("POST", "/api/scan-credentials", body),
                 ("PUT", f"/api/scan-credentials/{cred['id']}", body),
                 ("DELETE", f"/api/scan-credentials/{cred['id']}", None)]
        for role in ("manager", "helpdesk", "auditor", "enduser"):
            for method, path, payload in calls:
                status, data = self.users[role][1].call(method, path, payload)
                self.assertEqual(status, 403, (role, method, path, data))
                self.assertEqual(data["detail"], "Tài khoản của bạn không có quyền làm thao tác này.")
        for method, path, payload in calls:
            status, _ = Client(self.server).call(method, path, payload)
            self.assertEqual(status, 401, (method, path))
        for client in (self.infra, self.admin):
            self.assertEqual(client.call("GET", "/api/scan-credentials")[0], 200)
            self.assertEqual(client.call("GET", "/api/scan-credentials/audit-log")[0], 200)
        # Bị từ chối thì không ghi gì: bộ vẫn nguyên tên, không có dòng nhật ký nào của người bị cấm
        self.assertEqual(self.infra.call("GET", f"/api/scan-credentials/{cred['id']}")[1]["name"], cred["name"])
        denied = [uid for role, (uid, _) in self.users.items() if role != "infra"]
        for uid in denied:
            self.assertEqual(self.rows("SELECT COUNT(*) FROM audit_log WHERE actor_id = :u", u=uid)[0][0], 0)

    def test_permission_matrix_matches_the_design(self):
        status, matrix = self.admin.call("GET", "/api/auth/roles")
        self.assertEqual(status, 200)
        roles = {p["code"]: sorted(p["roles"]) for p in matrix["permissions"]}
        self.assertEqual(roles["scan.credential.manage"], ["admin", "infra"])
        self.assertEqual(roles["scan.manage"], ["admin", "infra"])
        self.assertEqual(roles["scan.view"], ["admin", "auditor", "infra"])
        self.assertNotIn("scan.credential.view", roles)

    # ---------- tạo, mã hóa ----------

    def test_each_kind_is_stored_encrypted_and_never_returned(self):
        cases = {
            "winrm": ({"username": "CONGTY\\svc-quet", "password": f"  {MARK} đầu cuối có dấu cách  "},
                      {"password": f"  {MARK} đầu cuối có dấu cách  "}),
            "ssh mật khẩu": ({"kind": "ssh", "username": "quet", "password": MARK + "-ssh\t"},
                             {"password": MARK + "-ssh\t"}),
            "ssh khóa": ({"kind": "ssh", "username": "quet", "private_key": SSH_KEY, "passphrase": f" {MARK} pp "},
                         {"private_key": SSH_KEY, "passphrase": f" {MARK} pp "}),
            "snmp_v2c": ({"kind": "snmp_v2c", "community": MARK + "-cong-dong "},
                         {"community": MARK + "-cong-dong "}),
            "snmp_v3": ({"kind": "snmp_v3", "username": "itam-snmp", "auth_protocol": "SHA256",
                         "priv_protocol": "AES", "auth_password": MARK + "-xac-thuc",
                         "priv_password": MARK + "-ma-hoa"},
                        {"auth_password": MARK + "-xac-thuc", "priv_password": MARK + "-ma-hoa"}),
        }
        public_keys = {"id", "name", "kind", "username", "auth_protocol", "priv_protocol", "targets", "last_used_at"}
        for label, (fields, expected_secret) in cases.items():
            with self.subTest(label):
                fields = {"kind": "winrm", **fields, "name": self.unique(label)}
                status, created = self.infra.call("POST", "/api/scan-credentials", fields)
                self.assertEqual(status, 201, created)
                self.assertEqual(set(created), public_keys)
                self.assertEqual(created["kind"], fields["kind"])
                self.assertEqual(created["username"], fields.get("username"))
                self.assertEqual(created["targets"], [])
                self.assertIsNone(created["last_used_at"])
                status, detail = self.infra.call("GET", f"/api/scan-credentials/{created['id']}")
                self.assertEqual(set(detail), public_keys | {"ssh_auth"})
                expected_auth = {"ssh mật khẩu": "password", "ssh khóa": "key"}.get(label)
                self.assertEqual(detail["ssh_auth"], expected_auth)
                # Trong database: bản mã, giải mã ra đúng nguyên văn (kể cả khoảng trắng hai đầu)
                self.assertEqual(self.stored_secret(created["id"]), expected_secret)
                account = self.rows("SELECT username FROM scan_credential_account WHERE credential_id = :i",
                                    i=created["id"])
                self.assertEqual([r[0] for r in account], [fields["username"]] if "username" in fields else [])
                snmp = self.rows("SELECT auth_protocol, priv_protocol FROM scan_credential_snmp_v3 "
                                 "WHERE credential_id = :i", i=created["id"])
                self.assertEqual([tuple(r) for r in snmp],
                                 [("SHA256", "AES")] if fields["kind"] == "snmp_v3" else [])
        status, listing = self.infra.call("GET", "/api/scan-credentials")
        self.assertEqual(status, 200)
        for item in listing:
            self.assertEqual(set(item), public_keys)
        self.assertNotIn(MARK, json.dumps(listing, ensure_ascii=False))

    def test_ciphertext_is_bound_to_its_row(self):
        a, b = self.create(), self.create()
        (ciphertext,), = self.rows("SELECT ciphertext FROM scan_credential_secret WHERE credential_id = :i", i=a["id"])
        with self.assertRaises(self.secrets.SecretError):
            self.secrets.decrypt(b["id"], ciphertext)  # chép bản mã sang dòng khác thì không giải mã được

    def test_secret_is_required_when_creating(self):
        for fields, field in (
            ({"kind": "winrm", "username": "u"}, "password"),
            ({"kind": "ssh", "username": "u"}, "password"),
            ({"kind": "snmp_v2c"}, "community"),
            ({"kind": "snmp_v3", "username": "u", "auth_protocol": "SHA"}, "auth_password"),
        ):
            status, data = self.infra.call("POST", "/api/scan-credentials", {"name": self.unique("Thiếu"), **fields})
            self.assertEqual(status, 422, data)
            self.assertEqual(data["detail"]["field"], field)
            self.assertEqual(data["detail"]["message"], "Chưa nhập giá trị bí mật của bộ thông tin xác thực.")

    def test_duplicate_name_is_rejected_at_the_name_field(self):
        cred = self.create(name=self.unique("Trùng Tên"))
        for name in (cred["name"], cred["name"].upper()):
            status, data = self.infra.call("POST", "/api/scan-credentials", {
                "name": name, "kind": "snmp_v2c", "community": MARK + "-trung"})
            self.assertEqual(status, 409, data)
            self.assertEqual(data["detail"]["field"], "name")
        other = self.create()
        status, data = self.infra.call("PUT", f"/api/scan-credentials/{other['id']}", {
            "name": cred["name"], "kind": "winrm", "username": "u"})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["detail"]["field"], "name")

    # ---------- lỗi 422 không lặp lại dữ liệu gửi lên ----------

    def test_validation_errors_never_echo_the_request(self):
        secret = MARK + "-trong-form-sai"
        bad_bodies = [
            {"name": "Thiếu tài khoản", "kind": "winrm", "password": secret},
            {"name": "x" * 151, "kind": "winrm", "username": "u", "password": secret},
            {"name": "Sai loại", "kind": "vcenter", "username": "u", "password": secret},
            {"name": "Quá dài", "kind": "winrm", "username": "u", "password": secret + "x" * 300},
            {"name": "Sai kiểu", "kind": "winrm", "username": "u", "password": [secret]},
            {"name": "Khóa hỏng", "kind": "ssh", "username": "u", "private_key": secret},
            {"name": "Cả hai", "kind": "ssh", "username": "u", "password": secret, "private_key": SSH_KEY},
            {"name": "Ngắn", "kind": "snmp_v3", "username": "u", "auth_protocol": "SHA", "auth_password": MARK[:7]},
            {"name": "Thiếu mã hóa", "kind": "snmp_v3", "username": "u", "auth_protocol": "SHA",
             "priv_protocol": "AES", "auth_password": secret},
            [{"name": "Không phải object", "password": secret}],
            {"kind": "winrm", "username": "u", "password": secret},
        ]
        for body in bad_bodies:
            with self.subTest(str(body)[:40]):
                status, data = self.infra.call("POST", "/api/scan-credentials", body)
                self.assertEqual(status, 422, data)
                dumped = json.dumps(data, ensure_ascii=False)
                self.assertNotIn(MARK[:7], dumped)
                self.assertIsInstance(data["detail"], list)
                for err in data["detail"]:
                    self.assertNotIn("input", err)
                    self.assertLessEqual(set(err), {"type", "loc", "msg", "ctx"})
        status, data = self.infra.call("POST", "/api/scan-credentials", raw=f'{{"password": "{secret}"'.encode())
        self.assertEqual(status, 422, data)
        self.assertNotIn(MARK[:7], json.dumps(data))
        # Trình xử lý áp cho mọi route: mật khẩu đăng nhập cũng không bị lặp lại
        status, data = Client(self.server).call("POST", "/api/auth/login", {"password": secret})
        self.assertEqual(status, 422, data)
        self.assertNotIn(MARK[:7], json.dumps(data))
        # Giao diện vẫn nhận đủ thứ nó cần để báo lỗi đúng ô
        status, data = self.infra.call("POST", "/api/scan-credentials", bad_bodies[0])
        self.assertEqual(data["detail"][0]["loc"], ["body", "username"])
        self.assertEqual(data["detail"][0]["msg"], "Value error, Chưa nhập tài khoản.")
        status, data = self.infra.call("POST", "/api/scan-credentials", bad_bodies[1])
        self.assertEqual(data["detail"][0]["ctx"], {"max_length": 150})

    # ---------- nhật ký kiểm toán ----------

    def test_view_and_update_write_audit_rows(self):
        before = datetime.now().replace(microsecond=0) - timedelta(seconds=2)
        cred = self.create(name=self.unique("Nhật ký"), password=MARK + "-cu")
        self.assertEqual([r["action"] for r in self.audit_rows(cred["id"])], ["create"])

        self.assertEqual(self.infra.call("GET", "/api/scan-credentials")[0], 200)  # danh sách: không ghi
        self.assertEqual(self.admin.call("GET", f"/api/scan-credentials/{cred['id']}")[0], 200)
        new_name = self.unique("Đổi tên")
        status, data = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", {
            "name": new_name, "kind": "winrm", "username": "CONGTY\\svc-moi", "password": MARK + "-moi"})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.stored_secret(cred["id"]), {"password": MARK + "-moi"})

        update, view, create = self.audit_rows(cred["id"])
        self.assertEqual((update["action"], view["action"], create["action"]), ("update", "view", "create"))
        self.assertEqual(view["actor"]["username"], "admin")
        self.assertEqual(view["changes"], [])
        self.assertEqual(update["actor"]["id"], self.infra_id)
        for row in (update, view, create):
            self.assertEqual(row["actor_ip"], "127.0.0.1")
            self.assertEqual(row["object_name"], new_name)
            self.assertFalse(row["object_deleted"])
            at = datetime.fromisoformat(row["created_at"])
            self.assertTrue(before <= at <= datetime.now() + timedelta(seconds=2), row["created_at"])
        changes = {c["field"]: (c["old_value"], c["new_value"]) for c in update["changes"]}
        self.assertEqual(changes, {
            "name": (cred["name"], new_name),
            "username": ("CONGTY\\svc-quet", "CONGTY\\svc-moi"),
            "secret": (None, None),
        })
        created = {c["field"]: (c["old_value"], c["new_value"]) for c in create["changes"]}
        self.assertEqual(created, {"name": (None, cred["name"]), "kind": (None, "winrm"),
                                   "username": (None, "CONGTY\\svc-quet"), "secret": (None, None)})
        # Đọc thẳng bảng: không dòng nào mang giá trị bí mật
        stored = self.rows("SELECT field, old_value, new_value FROM audit_log_change")
        self.assertNotIn(MARK, repr(stored))
        self.assertTrue(all(old is None and new is None for field, old, new in stored if field == "secret"))

        # Lưu lại y nguyên (không nhập bí mật): không thêm dòng nhật ký, bản mã không đổi
        (cipher_before,), = self.rows("SELECT ciphertext FROM scan_credential_secret WHERE credential_id = :i", i=cred["id"])
        status, _ = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", {
            "name": new_name, "kind": "winrm", "username": "CONGTY\\svc-moi"})
        self.assertEqual(status, 200)
        (cipher_after,), = self.rows("SELECT ciphertext FROM scan_credential_secret WHERE credential_id = :i", i=cred["id"])
        self.assertEqual(cipher_before, cipher_after)
        self.assertEqual(len(self.audit_rows(cred["id"])), 3)

    def test_audit_log_has_no_write_routes(self):
        cred = self.create()
        log_id = self.audit_rows(cred["id"])[0]["id"]
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            for path in ("/api/scan-credentials/audit-log", f"/api/scan-credentials/audit-log/{log_id}"):
                status, _ = self.admin.call(method, path, {})
                self.assertIn(status, (404, 405, 422), (method, path))
        self.assertEqual(len(self.audit_rows(cred["id"])), 1)

    # ---------- sửa ----------

    def test_changing_kind_requires_a_new_secret(self):
        cred = self.create()
        body = {"name": cred["name"], "kind": "snmp_v2c"}
        status, data = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", body)
        self.assertEqual(status, 422, data)
        self.assertEqual(data["detail"], {"message": "Đổi loại thì phải nhập giá trị bí mật mới.", "field": "community"})
        self.assertEqual(self.stored_secret(cred["id"]), {"password": MARK + "-winrm"})  # chưa đổi gì

        status, data = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", {**body, "community": MARK + "-c2"})
        self.assertEqual(status, 200, data)
        self.assertEqual((data["kind"], data["username"]), ("snmp_v2c", None))
        self.assertEqual(self.stored_secret(cred["id"]), {"community": MARK + "-c2"})
        self.assertEqual(self.rows("SELECT COUNT(*) FROM scan_credential_account WHERE credential_id = :i", i=cred["id"])[0][0], 0)

        # Sang SNMP v3 rồi bật / tắt mã hóa: bí mật đang lưu không còn khớp nên phải nhập lại
        v3 = {"name": cred["name"], "kind": "snmp_v3", "username": "itam", "auth_protocol": "SHA"}
        status, data = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", {**v3, "auth_password": MARK + "-a1"})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.stored_secret(cred["id"]), {"auth_password": MARK + "-a1", "priv_password": None})
        status, data = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", {**v3, "priv_protocol": "AES"})
        self.assertEqual(status, 422, data)
        self.assertEqual(data["detail"]["field"], "auth_password")
        status, data = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", {
            **v3, "priv_protocol": "AES", "auth_password": MARK + "-a2", "priv_password": MARK + "-p2"})
        self.assertEqual(status, 200, data)
        # Đổi thuật toán mà không bật / tắt mã hóa thì giữ bí mật được
        status, data = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", {
            **v3, "auth_protocol": "MD5", "priv_protocol": "DES"})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.stored_secret(cred["id"]), {"auth_password": MARK + "-a2", "priv_password": MARK + "-p2"})
        self.assertEqual([tuple(r) for r in self.rows(
            "SELECT auth_protocol, priv_protocol FROM scan_credential_snmp_v3 WHERE credential_id = :i", i=cred["id"])],
            [("MD5", "DES")])

    def test_missing_credential_is_404(self):
        for method, body in (("GET", None), ("PUT", {"name": "x", "kind": "snmp_v2c", "community": "c"}), ("DELETE", None)):
            status, data = self.infra.call(method, "/api/scan-credentials/99999999", body)
            self.assertEqual(status, 404)
            self.assertEqual(data["detail"], "Không tìm thấy bộ thông tin xác thực này.")

    # ---------- xóa ----------

    def test_delete_is_refused_while_a_target_uses_the_credential(self):
        cred = self.create(name=self.unique("Đang dùng"))
        target_names = [self.unique("Mạng văn phòng"), self.unique("Kho máy chủ")]
        with self.engine.begin() as conn:
            for position, name in enumerate(target_names):
                conn.execute(text("INSERT INTO scan_target (name, enabled) VALUES (:n, :e)"), {"n": name, "e": True})
                target_id = conn.execute(text("SELECT id FROM scan_target WHERE name = :n"), {"n": name}).scalar_one()
                conn.execute(text("INSERT INTO scan_target_credential (target_id, credential_id, position) "
                                  "VALUES (:t, :c, :p)"), {"t": target_id, "c": cred["id"], "p": position})
        status, listing = self.infra.call("GET", "/api/scan-credentials")
        mine = next(c for c in listing if c["id"] == cred["id"])
        self.assertEqual(sorted(mine["targets"]), sorted(target_names))

        status, data = self.infra.call("DELETE", f"/api/scan-credentials/{cred['id']}")
        self.assertEqual(status, 409, data)
        self.assertIn(cred["name"], data["detail"])
        for name in target_names:
            self.assertIn(f'"{name}"', data["detail"])
        self.assertEqual(self.infra.call("GET", f"/api/scan-credentials/{cred['id']}")[0], 200)
        self.assertNotIn("delete", [r["action"] for r in self.audit_rows(cred["id"])])

        # Gỡ khỏi mục tiêu thì xóa được
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM scan_target_credential WHERE credential_id = :c"), {"c": cred["id"]})
        self.assertEqual(self.infra.call("DELETE", f"/api/scan-credentials/{cred['id']}")[0], 204)

    def test_deleted_credential_keeps_its_name_in_the_log(self):
        cred = self.create(kind="snmp_v3", name=self.unique("Sẽ xóa"), username="itam", auth_protocol="SHA",
                           priv_protocol="AES", auth_password=MARK + "-a", priv_password=MARK + "-p")
        renamed = self.unique("Tên cuối")
        status, _ = self.infra.call("PUT", f"/api/scan-credentials/{cred['id']}", {
            "name": renamed, "kind": "snmp_v3", "username": "itam", "auth_protocol": "SHA", "priv_protocol": "AES"})
        self.assertEqual(status, 200)
        status, data = self.admin.call("DELETE", f"/api/scan-credentials/{cred['id']}")
        self.assertEqual(status, 204, data)
        self.assertEqual(self.infra.call("GET", f"/api/scan-credentials/{cred['id']}")[0], 404)
        for table in ("scan_credential_secret", "scan_credential_account", "scan_credential_snmp_v3"):
            self.assertEqual(self.rows(f"SELECT COUNT(*) FROM {table} WHERE credential_id = :i", i=cred["id"])[0][0], 0)

        rows = self.audit_rows(cred["id"])
        self.assertEqual([r["action"] for r in rows], ["delete", "update", "create"])
        for row in rows:
            self.assertEqual(row["object_name"], renamed)
            self.assertTrue(row["object_deleted"])
        self.assertEqual(rows[0]["actor"]["username"], "admin")
        self.assertEqual(rows[0]["changes"], [{"field": "name", "old_value": renamed, "new_value": None}])
        # id của bộ đã xóa không được cấp lại, nếu không nhật ký cũ sẽ dính sang bộ mới
        self.assertGreater(self.create()["id"], cred["id"])

    # ---------- xóa tài khoản ----------

    def test_user_with_audit_rows_cannot_be_deleted(self):
        username = "xoa-" + base64.b16encode(os.urandom(3)).decode().lower()
        status, user = Client(self.server).call("POST", "/api/auth/register", {
            "username": username, "full_name": "Sẽ Bị Xóa", "password": USER_PASSWORD, "role": "infra"})
        self.assertEqual(status, 201)
        self.assertEqual(self.admin.call("PATCH", f"/api/users/{user['id']}", {"status": "active"})[0], 200)
        cred = self.create(Client(self.server).login(username, USER_PASSWORD))
        status, data = self.admin.call("DELETE", f"/api/users/{user['id']}")
        self.assertEqual(status, 409, data)
        self.assertEqual(data["detail"], "Tài khoản này đã có thao tác trong nhật ký kiểm toán nên không xóa được. "
                                         "Hãy khóa tài khoản thay cho xóa.")
        self.assertEqual(self.audit_rows(cred["id"])[0]["actor"]["username"], username)
        # Tài khoản chưa có dòng nhật ký nào thì vẫn xóa được như trước
        status, clean = Client(self.server).call("POST", "/api/auth/register", {
            "username": username + "-2", "full_name": "Chưa Làm Gì", "password": USER_PASSWORD})
        self.assertEqual(self.admin.call("DELETE", f"/api/users/{clean['id']}")[0], 204)

    # ---------- cuối cùng: bí mật không lọt ra đâu ----------

    def test_zz_secret_marker_appears_nowhere(self):
        """Chạy sau cùng (tên bắt đầu bằng zz): dò dấu của mọi bí mật đã gửi trong các response,
        log của server và dữ liệu đã lưu."""
        self.assertGreater(len(Client.seen), 50)
        for content in Client.seen:
            self.assertNotIn(MARK, content)
        self.assertNotIn(MARK, self.server.log_text())
        self.assertNotIn(USER_PASSWORD, self.server.log_text())
        if self.db_url.startswith("sqlite"):
            self.assertNotIn(MARK.encode(), Path(self.db_url.removeprefix("sqlite:///")).read_bytes())
        for table, columns in (("scan_credential", "name, kind"), ("scan_credential_secret", "ciphertext"),
                               ("scan_credential_account", "username"),
                               ("audit_log_change", "field, old_value, new_value")):
            self.assertNotIn(MARK, repr(self.rows(f"SELECT {columns} FROM {table}")))


class MissingKeyTests(unittest.TestCase):
    """Thiếu hoặc sai SCAN_SECRET_KEY: server vẫn chạy, chỉ thao tác cần khóa bị từ chối."""

    BODY = {"name": "Không lưu được", "kind": "winrm", "username": "u", "password": MARK + "-khong-khoa"}

    def check(self, secret_key: str, expected: str):
        with tempfile.TemporaryDirectory(prefix="itam-test-") as tmp:
            server = Server(f"sqlite:///{tmp}/test.db", secret_key)
            try:
                admin = Client(server).login("admin", ADMIN_PASSWORD)
                self.assertEqual(admin.call("GET", "/api/scan-credentials"), (200, []))
                self.assertEqual(admin.call("GET", "/api/assets?page=1")[0], 200)
                status, data = admin.call("POST", "/api/scan-credentials", self.BODY)
                self.assertEqual(status, 503, data)
                self.assertIn(expected, data["detail"])
                self.assertIn("SCAN_SECRET_KEY", data["detail"])
                self.assertNotIn(MARK, json.dumps(data))
                self.assertEqual(admin.call("GET", "/api/scan-credentials"), (200, []))
                self.assertEqual(admin.call("GET", "/api/scan-credentials/audit-log")[1], {"items": [], "total": 0})
                self.assertIn(expected, server.log_text())  # lúc khởi động có cảnh báo cùng nội dung
                self.assertNotIn(MARK, server.log_text())
                if secret_key:
                    self.assertNotIn(secret_key, server.log_text())
            finally:
                server.cleanup()

    def test_missing_key(self):
        self.check("", "Máy chủ chưa có khóa mã hóa")

    def test_malformed_key(self):
        self.check("khoa-sai-dinh-dang", "không hợp lệ: khóa phải là 32 byte")

    def test_key_of_wrong_length(self):
        self.check(base64.b64encode(os.urandom(16)).decode(), "không hợp lệ: khóa phải là 32 byte")


if __name__ == "__main__":
    unittest.main()
