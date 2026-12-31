"""Nhật ký kiểm toán của trang Agent (NV-1.2.1): ai thu hồi agent, ai thu hồi mã kết nạp.

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_agent_audit -v

Cùng khung với tests/test_agents.py: server uvicorn thật, máy trạm giả kết nạp bằng mã kết nạp,
người dùng thao tác bằng phiên đăng nhập, rồi đọc thẳng database. Mọi phép đếm dòng nhật ký đều theo
đúng một đối tượng (object_type + object_id), nên chạy lại trên cùng một database vẫn được.
"""
import base64
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine, text

from tests.api_harness import ADMIN_PASSWORD, USER_PASSWORD, AgentMachine, Client, Server, register_users

SECRET_KEY = base64.b64encode(os.urandom(32)).decode()
ROLES = ("infra", "manager", "helpdesk", "auditor", "enduser")
# Vai trò không có quyền agent.manage: Quản lý tài sản, Helpdesk, Kiểm toán, Nhân viên
WITHOUT_MANAGE = ("manager", "helpdesk", "auditor", "enduser")
LOG_URL = "/api/agents/audit-log"


def rand(n: int = 4) -> str:
    return base64.b16encode(os.urandom(n)).decode().lower()


class AgentAuditTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="itam-test-")
        cls.db_url = os.environ.get("ITAM_TEST_DATABASE_URL") or f"sqlite:///{cls.tmp.name}/test.db"
        cls.engine = create_engine(cls.db_url)
        cls.server = None
        try:
            cls.server = Server(cls.db_url, SECRET_KEY)
            cls.admin = Client(cls.server).login("admin", ADMIN_PASSWORD)
            cls.users = register_users(cls.server, cls.admin, ROLES)
            cls.code = cls.new_code()["code"]
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        if cls.server is not None:
            cls.server.cleanup()
        cls.engine.dispose()
        cls.tmp.cleanup()

    # ---------- tiện ích ----------

    @classmethod
    def new_code(cls, name: str | None = None) -> dict:
        status, code = cls.admin.call("POST", "/api/enrollment-codes", {"name": name or "Mã thử " + rand()})
        assert status == 201, (status, code)
        return code

    def client(self, role: str) -> Client:
        return self.admin if role == "admin" else self.users[role][1]

    def rows(self, sql: str, **params) -> list:
        with self.engine.connect() as conn:
            return conn.execute(text(sql), params).all()

    def ok(self, result, expected: int = 200):
        status, data = result
        self.assertEqual(status, expected, data)
        return data

    def machine(self, hostname: str | None = None, code: str | None = None) -> AgentMachine:
        return AgentMachine(self.server, code or self.code, hostname=hostname)

    def linked_machine(self) -> tuple[dict, AgentMachine, str]:
        """Một agent đang gắn với một tài sản (tự gắn theo serial). Trả (tài sản, máy trạm, tên máy)."""
        serial, host = "SN-" + rand(5).upper(), "may-" + rand()
        asset = self.ok(self.admin.call("POST", "/api/assets", {"name": "Máy thử " + rand(),
                                                                 "serial_number": serial}), 201)
        machine = self.machine(hostname=host)
        self.assertEqual(self.ok(machine.report(hostname=host, serial_number=serial))["asset_tag"],
                         asset["asset_tag"])
        return asset, machine, host

    def log_rows(self, object_type: str, object_id: int) -> list:
        """Các dòng audit_log của đúng một đối tượng, đọc thẳng từ database."""
        return self.rows("SELECT id, created_at, actor_id, actor_ip, action FROM audit_log "
                         "WHERE object_type = :t AND object_id = :i ORDER BY id", t=object_type, i=object_id)

    def changes(self, log_id: int) -> dict:
        return {r.field: (r.old_value, r.new_value) for r in self.rows(
            "SELECT field, old_value, new_value FROM audit_log_change WHERE audit_log_id = :i", i=log_id)}

    def api_items(self, object_type: str, object_id: int, client: Client | None = None) -> list[dict]:
        """Các dòng của một đối tượng theo API đọc (lấy trang lớn nhất rồi lọc)."""
        page = self.ok((client or self.admin).call("GET", LOG_URL + "?limit=200"))
        return [i for i in page["items"] if i["object_type"] == object_type and i["object_id"] == object_id]

    def total(self) -> int:
        return self.ok(self.admin.call("GET", LOG_URL + "?limit=1"))["total"]

    # ---------- thu hồi agent ----------

    def test_revoking_a_linked_agent_writes_exactly_one_row(self):
        asset, machine, host = self.linked_machine()
        history_before = self.ok(self.admin.call("GET", f"/api/assets/{asset['id']}/history"))
        self.assertEqual(self.log_rows("agent", machine.id), [])
        infra_id, infra = self.users["infra"]

        before = datetime.now().replace(microsecond=0)
        revoked = self.ok(infra.call("POST", f"/api/agents/{machine.id}/revoke"))
        after = datetime.now()
        # Hành vi thu hồi giữ nguyên: agent chuyển sang đã thu hồi và nhả tài sản
        self.assertEqual((revoked["status"], revoked["asset"], revoked["pending_reason"]), ("revoked", None, None))

        rows = self.log_rows("agent", machine.id)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row.action, row.actor_id, row.actor_ip), ("revoke", infra_id, "127.0.0.1"))
        at = datetime.fromisoformat(str(row.created_at))
        self.assertTrue(before <= at <= after + timedelta(seconds=1), (before, at, after))
        self.assertEqual(self.changes(row.id), {"name": (host, host), "asset": (asset["asset_tag"], None)})

        # API đọc trả đúng dòng đó, kèm người thao tác, địa chỉ IP, thời điểm, tên máy và mã tài sản
        items = self.api_items("agent", machine.id)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual((item["id"], item["action"], item["object_name"], item["object_deleted"]),
                         (row.id, "revoke", host, False))
        self.assertEqual((item["actor"]["id"], item["actor"]["full_name"], item["actor_ip"]),
                         (infra_id, "Người Thử", "127.0.0.1"))
        self.assertEqual(datetime.fromisoformat(item["created_at"]), at)
        self.assertIn({"field": "asset", "old_value": asset["asset_tag"], "new_value": None}, item["changes"])

        # Thu hồi agent không ghi thêm dòng nào vào chuỗi lưu ký của tài sản
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/assets/{asset['id']}/history")), history_before)

    def test_agent_without_hostname_is_named_by_its_number(self):
        machine = self.machine()  # kết nạp không kèm tên máy, chưa báo cáo, chưa gắn tài sản
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        rows = self.log_rows("agent", machine.id)
        self.assertEqual(len(rows), 1)
        name = f"agent số {machine.id}"
        self.assertEqual(self.changes(rows[0].id), {"name": (name, name)})  # không có trường asset
        item = self.api_items("agent", machine.id)[0]
        self.assertEqual(item["object_name"], name)
        self.assertEqual([c["field"] for c in item["changes"]], ["name"])

    def test_second_revoke_of_an_agent_adds_nothing(self):
        asset, machine, host = self.linked_machine()
        self.ok(self.client("infra").call("POST", f"/api/agents/{machine.id}/revoke"))
        first = self.log_rows("agent", machine.id)
        self.assertEqual(len(first), 1)
        total = self.total()
        for role in ("infra", "admin"):
            again = self.ok(self.client(role).call("POST", f"/api/agents/{machine.id}/revoke"))
            self.assertEqual((again["status"], again["asset"]), ("revoked", None))
        self.assertEqual(self.log_rows("agent", machine.id), first)
        self.assertEqual(self.changes(first[0].id), {"name": (host, host), "asset": (asset["asset_tag"], None)})
        self.assertEqual(self.total(), total)

    def test_revoked_agent_can_no_longer_report(self):
        machine = self.machine(hostname="may-" + rand())
        self.ok(machine.report(hostname="may-" + rand()))
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        self.assertEqual(machine.report(hostname="x")[0], 401)

    # ---------- thu hồi mã kết nạp ----------

    def test_revoking_a_code_writes_one_row_without_the_code(self):
        name = "Đợt cài " + rand()
        code = self.new_code(name)
        plain, hint = code["code"], code["hint"]
        enrolled = self.machine(hostname="may-" + rand(), code=plain)
        infra_id, infra = self.users["infra"]

        before = datetime.now().replace(microsecond=0)
        out = self.ok(infra.call("POST", f"/api/enrollment-codes/{code['id']}/revoke"))
        after = datetime.now()
        self.assertIsNotNone(out["revoked_at"])
        self.assertEqual(out["agent_count"], 1)

        rows = self.log_rows("enrollment_code", code["id"])
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row.action, row.actor_id, row.actor_ip), ("revoke", infra_id, "127.0.0.1"))
        at = datetime.fromisoformat(str(row.created_at))
        self.assertTrue(before <= at <= after + timedelta(seconds=1), (before, at, after))
        self.assertEqual(self.changes(row.id), {"name": (name, name)})

        # Nguyên văn mã (và cả mấy ký tự đầu của nó) không nằm ở cột nào của nhật ký
        stored = self.rows(
            "SELECT l.object_type, l.action, l.actor_ip, c.field, c.old_value, c.new_value FROM audit_log l "
            "JOIN audit_log_change c ON c.audit_log_id = l.id WHERE l.id = :i", i=row.id)
        for value in (v for r in stored for v in r if v is not None):
            self.assertNotIn(plain, str(value))
            self.assertNotIn(hint, str(value))

        # ... và không nằm trong response của API đọc nhật ký
        status, page = self.admin.call("GET", LOG_URL + "?limit=200")
        self.assertEqual(status, 200)
        body = json.dumps(page, ensure_ascii=False)
        self.assertNotIn(plain, body)
        self.assertNotIn(hint, body)
        item = self.api_items("enrollment_code", code["id"])[0]
        self.assertEqual((item["action"], item["object_name"], item["object_deleted"]), ("revoke", name, False))
        self.assertEqual(item["actor"]["id"], infra_id)

        # Hành vi thu hồi giữ nguyên: không kết nạp thêm được, agent đã kết nạp vẫn báo cáo được
        with self.assertRaises(AssertionError) as caught:
            self.machine(code=plain)
        self.assertEqual(caught.exception.args[0][0], 403)
        self.assertEqual(enrolled.report(hostname="may-" + rand())[0], 200)

    def test_second_revoke_of_a_code_adds_nothing(self):
        code = self.new_code()
        first_out = self.ok(self.client("infra").call("POST", f"/api/enrollment-codes/{code['id']}/revoke"))
        first = self.log_rows("enrollment_code", code["id"])
        self.assertEqual(len(first), 1)
        total = self.total()
        for role in ("infra", "admin"):
            again = self.ok(self.client(role).call("POST", f"/api/enrollment-codes/{code['id']}/revoke"))
            self.assertEqual(again["revoked_at"], first_out["revoked_at"])
        self.assertEqual(self.log_rows("enrollment_code", code["id"]), first)
        self.assertEqual(self.total(), total)

    # ---------- thu hồi thất bại ----------

    def test_revoking_a_missing_object_writes_nothing(self):
        missing = 10 ** 8 + int.from_bytes(os.urandom(3), "big")
        total = self.total()
        status, body = self.client("infra").call("POST", f"/api/agents/{missing}/revoke")
        self.assertEqual((status, body["detail"]), (404, "Không tìm thấy agent này."))
        status, body = self.client("infra").call("POST", f"/api/enrollment-codes/{missing}/revoke")
        self.assertEqual((status, body["detail"]), (404, "Không tìm thấy mã kết nạp này."))
        self.assertEqual(self.log_rows("agent", missing), [])
        self.assertEqual(self.log_rows("enrollment_code", missing), [])
        self.assertEqual(self.total(), total)

    def test_refused_revoke_writes_nothing(self):
        machine = self.machine(hostname="may-" + rand())
        code = self.new_code()
        total = self.total()
        attempts = [(self.client(role), 403, role) for role in WITHOUT_MANAGE]
        attempts.append((Client(self.server), 401, "chưa đăng nhập"))
        for client, expected, who in attempts:
            self.assertEqual(client.call("POST", f"/api/agents/{machine.id}/revoke")[0], expected, who)
            self.assertEqual(client.call("POST", f"/api/enrollment-codes/{code['id']}/revoke")[0], expected, who)
        self.assertEqual(self.log_rows("agent", machine.id), [])
        self.assertEqual(self.log_rows("enrollment_code", code["id"]), [])
        self.assertEqual(self.total(), total)
        # Không ai trong số đó thu hồi được gì
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))["status"], "active")
        codes = {c["id"]: c for c in self.ok(self.admin.call("GET", "/api/enrollment-codes"))}
        self.assertIsNone(codes[code["id"]]["revoked_at"])

    # ---------- đối tượng đã xóa ----------

    def test_deleted_agent_keeps_its_name_in_the_log(self):
        asset, machine, host = self.linked_machine()
        self.ok(self.client("infra").call("POST", f"/api/agents/{machine.id}/revoke"))
        row = self.log_rows("agent", machine.id)[0]
        self.assertFalse(self.api_items("agent", machine.id)[0]["object_deleted"])

        self.ok(self.admin.call("DELETE", f"/api/agents/{machine.id}"), 204)
        self.assertEqual(self.rows("SELECT COUNT(*) AS n FROM agent WHERE id = :i", i=machine.id)[0].n, 0)
        # Máy kết nạp sau đó không được nhận lại id của agent vừa xóa (bảng agent đặt AUTOINCREMENT
        # trên SQLite), nếu không dòng nhật ký cũ sẽ trỏ nhầm sang agent mới
        newer = self.machine(hostname="may-moi-" + rand())
        self.assertGreater(newer.id, machine.id)

        self.assertEqual([r.id for r in self.log_rows("agent", machine.id)], [row.id])
        items = self.api_items("agent", machine.id)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual((item["id"], item["object_name"], item["object_deleted"]), (row.id, host, True))
        self.assertIn({"field": "asset", "old_value": asset["asset_tag"], "new_value": None}, item["changes"])

    def test_deleted_code_keeps_its_name_in_the_log(self):
        name = "Mã sẽ xóa " + rand()
        code = self.new_code(name)  # chưa kết nạp máy nào nên xóa được
        self.ok(self.client("infra").call("POST", f"/api/enrollment-codes/{code['id']}/revoke"))
        row = self.log_rows("enrollment_code", code["id"])[0]
        self.ok(self.admin.call("DELETE", f"/api/enrollment-codes/{code['id']}"), 204)
        self.assertGreater(self.new_code()["id"], code["id"])

        self.assertEqual([r.id for r in self.log_rows("enrollment_code", code["id"])], [row.id])
        items = self.api_items("enrollment_code", code["id"])
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]["id"], items[0]["object_name"], items[0]["object_deleted"]),
                         (row.id, name, True))

    def test_agent_and_code_with_the_same_id_are_told_apart(self):
        # Agent và mã kết nạp đánh số riêng nên trùng id được: "đã xóa" phải xét theo từng loại.
        # Tạo thêm mã hoặc máy (bên nào đang có id nhỏ hơn) cho tới khi có một cặp cùng id.
        codes, machines = {}, {}
        for _ in range(400):
            if set(codes) & set(machines):
                break
            if max(codes, default=0) <= max(machines, default=0):
                code = self.new_code("Mã trùng số " + rand())
                codes[code["id"]] = code
            else:
                machine = self.machine(hostname="may-" + rand())
                machines[machine.id] = machine
        else:
            self.skipTest("Hai bộ đếm id của database này cách nhau quá xa để tạo một cặp trùng id.")
        same = (set(codes) & set(machines)).pop()
        self.ok(self.admin.call("POST", f"/api/enrollment-codes/{same}/revoke"))
        self.ok(self.admin.call("POST", f"/api/agents/{same}/revoke"))
        self.ok(self.admin.call("DELETE", f"/api/agents/{same}"), 204)
        agent_row, code_row = self.api_items("agent", same), self.api_items("enrollment_code", same)
        self.assertEqual((len(agent_row), len(code_row)), (1, 1))
        self.assertTrue(agent_row[0]["object_deleted"])    # agent số đó đã bị xóa
        self.assertFalse(code_row[0]["object_deleted"])    # mã cùng số thì vẫn còn
        self.assertEqual(code_row[0]["object_name"], codes[same]["name"])

    # ---------- API đọc ----------

    def test_reading_the_log_needs_agent_manage(self):
        for role in ("admin", "infra"):
            page = self.ok(self.client(role).call("GET", LOG_URL))
            self.assertEqual(set(page), {"items", "total"}, role)
        for role in WITHOUT_MANAGE:
            status, body = self.client(role).call("GET", LOG_URL)
            self.assertEqual(status, 403, role)
            self.assertNotIn("items", body)
        self.assertEqual(Client(self.server).call("GET", LOG_URL)[0], 401)

    def test_log_is_newest_first_and_paged(self):
        machines = [self.machine(hostname=f"trang-{n}-{rand()}") for n in range(3)]
        for machine in machines:
            self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        code = self.new_code()
        self.ok(self.admin.call("POST", f"/api/enrollment-codes/{code['id']}/revoke"))

        first = self.ok(self.admin.call("GET", LOG_URL + "?limit=2"))
        self.assertGreaterEqual(first["total"], 4)
        self.assertEqual([(i["object_type"], i["object_id"]) for i in first["items"]],
                         [("enrollment_code", code["id"]), ("agent", machines[2].id)])
        second = self.ok(self.admin.call("GET", LOG_URL + "?limit=2&offset=2"))
        self.assertEqual([(i["object_type"], i["object_id"]) for i in second["items"]],
                         [("agent", machines[1].id), ("agent", machines[0].id)])
        everything = self.ok(self.admin.call("GET", LOG_URL + "?limit=200"))["items"]
        ids = [i["id"] for i in everything]
        self.assertEqual(ids, sorted(ids, reverse=True))
        # Chỉ có nhật ký của agent và mã kết nạp, không lẫn nhật ký của đối tượng khác
        self.assertLessEqual({i["object_type"] for i in everything}, {"agent", "enrollment_code"})
        for query in ("?limit=0", "?limit=201", "?offset=-1"):
            self.assertEqual(self.admin.call("GET", LOG_URL + query)[0], 422, query)

    def test_log_leaves_out_other_audited_objects(self):
        # Một dòng nhật ký của loại đối tượng khác (bộ thông tin xác thực) không hiện ở trang Agent
        name = "Bộ thử " + rand()
        cred = self.ok(self.admin.call("POST", "/api/scan-credentials", {
            "name": name, "kind": "snmp_v2c", "community": "chuoi-" + rand()}), 201)
        self.assertEqual(len(self.rows("SELECT id FROM audit_log WHERE object_type = 'scan_credential' "
                                       "AND object_id = :i", i=cred["id"])), 1)
        page = self.ok(self.admin.call("GET", LOG_URL + "?limit=200"))
        self.assertNotIn(name, json.dumps(page, ensure_ascii=False))

    # ---------- nhật ký không sửa, không xóa được ----------

    def test_no_route_changes_or_deletes_a_log_row(self):
        spec = self.ok(self.admin.call("GET", "/openapi.json"))
        self.assertEqual(set(spec["paths"]["/api/agents/audit-log"]), {"get"})
        for path, methods in spec["paths"].items():
            if "audit" in path:
                self.assertEqual(set(methods), {"get"}, path)

        machine = self.machine(hostname="may-" + rand())
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        row = self.log_rows("agent", machine.id)[0]
        saved = self.changes(row.id)
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            for path in (LOG_URL, f"{LOG_URL}/{row.id}"):
                status, _ = self.admin.call(method, path, {"action": "x"} if method != "DELETE" else None)
                self.assertIn(status, (404, 405, 422), (method, path))
        self.assertEqual(self.log_rows("agent", machine.id), [row])
        self.assertEqual(self.changes(row.id), saved)

    # ---------- tài khoản đã thu hồi thì không xóa được ----------

    def test_account_that_revoked_cannot_be_deleted(self):
        # audit_log.actor_id là khóa ngoại tới user: tài khoản đã thao tác chỉ khóa được
        username = "thu-hoi-" + rand()
        user = self.ok(Client(self.server).call("POST", "/api/auth/register", {
            "username": username, "full_name": "Người Thu Hồi", "password": USER_PASSWORD, "role": "infra"}), 201)
        self.ok(self.admin.call("PATCH", f"/api/users/{user['id']}", {"status": "active"}))
        machine = self.machine(hostname="may-" + rand())
        self.ok(Client(self.server).login(username, USER_PASSWORD).call("POST", f"/api/agents/{machine.id}/revoke"))
        item = self.api_items("agent", machine.id)[0]
        self.assertEqual((item["actor"]["username"], item["actor"]["full_name"]), (username, "Người Thu Hồi"))
        status, body = self.admin.call("DELETE", f"/api/users/{user['id']}")
        self.assertEqual(status, 409, body)
        self.assertEqual(len(self.log_rows("agent", machine.id)), 1)


if __name__ == "__main__":
    unittest.main()
