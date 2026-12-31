"""Bảng "Nhật ký thay đổi" của màn Mục tiêu và lịch quét (NV-1.1.2): API đọc nhật ký của mục tiêu
quét và danh sách loại trừ.

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_scan_target_audit -v

Cùng khung với tests/test_scan_targets.py: server uvicorn thật với database SQLite tạm, gọi API
bằng phiên đăng nhập của từng vai trò rồi đọc thẳng database. Việc GHI nhật ký đã được
tests/test_scan_targets.py kiểm; ở đây kiểm phần ĐỌC. Mọi phép so đều theo đúng các đối tượng test
vừa tạo (object_type + object_id), nên chạy lại trên cùng một database vẫn được.
"""
import base64
import json
import os
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, text

from tests.api_harness import ADMIN_PASSWORD, Client, Server, register_users

SECRET_KEY = base64.b64encode(os.urandom(32)).decode()
# Mọi giá trị bí mật dùng trong tệp này đều chứa dấu này, để dò xem nó có lọt ra response nào không
MARK = "BiMat-" + base64.b16encode(os.urandom(6)).decode()
ROLES = ("infra", "manager", "helpdesk", "auditor", "enduser")
CAN_READ = ("admin", "infra", "auditor")          # có scan.view
CANNOT_READ = ("manager", "helpdesk", "enduser")  # không có scan.view
LOG_URL = "/api/scan-targets/audit-log"
TARGET, EXCLUSION = "scan_target", "scan_exclusion"
APP_JS = Path(__file__).resolve().parent.parent / "static" / "app.js"


def rand(n: int = 4) -> str:
    return base64.b16encode(os.urandom(n)).decode().lower()


class ScanTargetAuditLogTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="itam-test-")
        cls.db_url = os.environ.get("ITAM_TEST_DATABASE_URL") or f"sqlite:///{cls.tmp.name}/test.db"
        cls.engine = create_engine(cls.db_url)
        cls.server = None
        try:
            cls.server = Server(cls.db_url, SECRET_KEY)
            cls.admin = Client(cls.server).login("admin", ADMIN_PASSWORD)
            # Trang đầu của bảng trước khi test nào tạo gì, cho test_log_starts_empty
            cls.at_start = cls.admin.call("GET", LOG_URL)
            with cls.engine.connect() as conn:
                cls.rows_at_start = conn.execute(text(
                    "SELECT COUNT(*) FROM audit_log WHERE object_type IN ('scan_target', 'scan_exclusion')")).scalar()
            cls.users = register_users(cls.server, cls.admin, ROLES)
            cls.infra_id, cls.infra = cls.users["infra"]
            cls.auditor = cls.users["auditor"][1]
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

    def client(self, role: str) -> Client:
        return self.admin if role == "admin" else self.users[role][1]

    def rows(self, sql: str, **params) -> list:
        with self.engine.connect() as conn:
            return conn.execute(text(sql), params).all()

    def ok(self, result, expected: int = 200):
        status, data = result
        self.assertEqual(status, expected, data)
        return data

    def unique_ip(self) -> str:
        a, b, c = os.urandom(3)
        return f"10.{a}.{b}.{c % 250 + 1}"

    def new_target(self, client: Client | None = None, **fields) -> dict:
        fields.setdefault("name", "Mục tiêu " + rand())
        fields.setdefault("addresses", ["192.168.50.0/24"])
        return self.ok((client or self.infra).call("POST", "/api/scan-targets", fields), 201)

    def rename(self, target: dict, name: str, client: Client | None = None) -> dict:
        body = {"name": name, "addresses": target["addresses"],
                "credential_ids": [c["id"] for c in target["credentials"]], "schedule_kind": "none"}
        return self.ok((client or self.infra).call("PUT", f"/api/scan-targets/{target['id']}", body))

    def set_enabled(self, target: dict, enabled: bool) -> dict:
        return self.ok(self.infra.call("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": enabled}))

    def delete_target(self, target: dict) -> None:
        self.ok(self.infra.call("DELETE", f"/api/scan-targets/{target['id']}"), 204)

    def new_exclusion(self, note: str | None = None) -> dict:
        body = {"address": self.unique_ip(), **({"note": note} if note is not None else {})}
        return self.ok(self.infra.call("POST", "/api/scan-exclusions", body), 201)

    def delete_exclusion(self, exclusion: dict) -> None:
        self.ok(self.infra.call("DELETE", f"/api/scan-exclusions/{exclusion['id']}"), 204)

    def page(self, query: str = "", client: Client | None = None) -> dict:
        return self.ok((client or self.infra).call("GET", LOG_URL + query))

    def everything(self, client: Client | None = None, size: int = 200) -> list[dict]:
        """Mọi dòng của bảng, đi qua từng trang cho tới hết."""
        items, offset = [], 0
        while True:
            page = self.page(f"?limit={size}&offset={offset}", client)
            items += page["items"]
            offset += size
            if offset >= page["total"]:
                return items

    def items_of(self, object_type: str, object_id: int, client: Client | None = None) -> list[dict]:
        """Các dòng của đúng một đối tượng theo API đọc, mới nhất trước."""
        return [i for i in self.everything(client)
                if i["object_type"] == object_type and i["object_id"] == object_id]

    def audit_size(self) -> tuple[int, int]:
        """Số dòng của CẢ hai bảng nhật ký (mọi loại đối tượng)."""
        return (self.rows("SELECT COUNT(*) FROM audit_log")[0][0],
                self.rows("SELECT COUNT(*) FROM audit_log_change")[0][0])

    def changes(self, item: dict) -> dict:
        return {c["field"]: (c["old_value"], c["new_value"]) for c in item["changes"]}

    def insert_log(self, object_type: str, object_id: int, action: str, changes=(), actor_id=None) -> int:
        """Thêm thẳng một dòng nhật ký vào database (cho loại đối tượng test không tạo được qua API,
        hoặc dòng của hệ thống). Dòng giả này bị xóa khi test kết thúc, kể cả khi test thất bại: để
        lại thì trên một database dùng chung, một agent hay mã kết nạp thật về sau nhận đúng id đó sẽ
        mang theo một dòng nhật ký không phải của nó."""
        with self.engine.begin() as conn:
            log_id = conn.execute(text(
                "INSERT INTO audit_log (created_at, actor_id, actor_ip, object_type, object_id, action) "
                "VALUES (:at, :actor, NULL, :t, :i, :a)"),
                {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S.000000"), "actor": actor_id,
                 "t": object_type, "i": object_id, "a": action}).lastrowid
            for field, old, new in changes:
                conn.execute(text("INSERT INTO audit_log_change (audit_log_id, field, old_value, new_value) "
                                  "VALUES (:l, :f, :o, :n)"), {"l": log_id, "f": field, "o": old, "n": new})
        self.addCleanup(self.remove_inserted_log, log_id)
        return log_id

    def remove_inserted_log(self, log_id: int) -> None:
        """Xóa một dòng do insert_log ghi, cùng các dòng thay đổi của nó (theo đúng id của dòng)."""
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_log_change WHERE audit_log_id = :l"), {"l": log_id})
            conn.execute(text("DELETE FROM audit_log WHERE id = :l"), {"l": log_id})

    # ---------- chưa có dòng nào ----------

    def test_log_starts_empty(self):
        if self.rows_at_start:
            self.skipTest("Database này đã có nhật ký mục tiêu quét từ trước (chạy lại trên MySQL).")
        self.assertEqual(self.at_start, (200, {"items": [], "total": 0}))
        # Câu giao diện hiện khi bảng trống
        self.assertIn('empty: "Chưa có thay đổi nào."', APP_JS.read_text(encoding="utf-8"))

    # ---------- bảy dòng của một vòng đời, mới nhất trước ----------

    def test_life_of_a_target_and_an_exclusion_is_seven_rows_newest_first(self):
        old_name, new_name = "Mục tiêu cũ " + rand(), "Mục tiêu mới " + rand()
        before = datetime.now().replace(microsecond=0)
        target = self.new_target(name=old_name)
        self.rename(target, new_name)
        self.set_enabled(target, False)
        self.set_enabled(target, True)
        self.delete_target(target)
        exclusion = self.new_exclusion(note="Máy chủ kế toán")
        self.delete_exclusion(exclusion)
        after = datetime.now()

        page = self.page("?limit=7")
        rows = page["items"]
        self.assertGreaterEqual(page["total"], 7)
        # Mới nhất trước: hai dòng của dòng loại trừ, rồi năm dòng của mục tiêu theo thứ tự ngược
        self.assertEqual([(r["object_type"], r["object_id"], r["action"]) for r in rows], [
            (EXCLUSION, exclusion["id"], "delete"),
            (EXCLUSION, exclusion["id"], "create"),
            (TARGET, target["id"], "delete"),
            (TARGET, target["id"], "update"),   # bật
            (TARGET, target["id"], "update"),   # tắt
            (TARGET, target["id"], "update"),   # sửa tên
            (TARGET, target["id"], "create"),
        ])
        ids = [r["id"] for r in rows]
        self.assertEqual(ids, sorted(ids, reverse=True))
        for row in rows:  # mỗi dòng có người thao tác, địa chỉ IP, thời điểm
            self.assertEqual(row["actor"]["id"], self.infra_id, row)
            self.assertTrue(row["actor"]["username"].startswith("infra-"), row)
            self.assertEqual(row["actor"]["full_name"], "Người Thử", row)
            self.assertEqual(row["actor_ip"], "127.0.0.1", row)
            at = datetime.fromisoformat(row["created_at"])
            self.assertTrue(before <= at <= after, (before, at, after))

        # Bật và tắt là dòng "update" chỉ đổi đúng trường enabled: giao diện dựa vào đó để ghi
        # hành động "Bật" / "Tắt" (targetLogAction trong static/app.js)
        self.assertEqual(self.changes(rows[3]), {"enabled": ("tắt", "bật")})
        self.assertEqual(self.changes(rows[4]), {"enabled": ("bật", "tắt")})
        # Dòng sửa tên: trường "name", giá trị trước và giá trị sau
        self.assertEqual(self.changes(rows[5]), {"name": (old_name, new_name)})
        # Dòng thêm: mọi phần của mục tiêu, trống → giá trị
        self.assertEqual(self.changes(rows[6]), {
            "name": (None, old_name), "enabled": (None, "bật"),
            "addresses": (None, "1 dòng: 192.168.50.0/24")})
        self.assertEqual(self.changes(rows[1]), {"name": (None, exclusion["address"]),
                                                 "note": (None, "Máy chủ kế toán")})

    def test_every_changed_part_has_its_before_and_after(self):
        cred = self.ok(self.infra.call("POST", "/api/scan-credentials", {
            "name": "Bộ nhật ký " + rand(), "kind": "snmp_v2c", "community": MARK + "-community"}), 201)
        target = self.new_target(addresses=["10.9.8.7"])
        body = {"name": target["name"], "addresses": ["10.9.8.7", "10.9.8.0/28"],
                "credential_ids": [cred["id"]], "schedule_kind": "interval",
                "starts_at": "2031-01-06T02:00", "every_minutes": 120}
        saved = self.ok(self.infra.call("PUT", f"/api/scan-targets/{target['id']}", body))

        row = self.items_of(TARGET, target["id"])[0]
        self.assertEqual(row["action"], "update")
        self.assertEqual(self.changes(row), {
            "addresses": ("1 dòng: 10.9.8.7", "2 dòng: 10.9.8.0/28, 10.9.8.7"),
            "credentials": (None, f"1. {cred['name']}"),   # chỉ tên của bộ, không tài khoản, không bí mật
            "schedule": (None, saved["schedule_text"]),
        })
        self.assertNotIn(MARK, json.dumps(self.everything(), ensure_ascii=False))

    def test_long_value_comes_back_cut_with_an_ellipsis(self):
        # Giới hạn đã có: giá trị dài hơn 255 ký tự bị cắt lúc ghi và kết thúc bằng "…"
        target = self.new_target(addresses=[f"10.77.{n}.9" for n in range(40)])
        new = self.changes(self.items_of(TARGET, target["id"])[0])["addresses"][1]
        self.assertEqual(len(new), 255)
        self.assertTrue(new.startswith("40 dòng: 10.77.0.9, 10.77.1.9, ") and new.endswith("…"), new)

    def test_system_row_has_no_actor(self):
        target = self.new_target()
        log_id = self.insert_log(TARGET, target["id"], "update", [("enabled", "bật", "tắt")])
        row = self.items_of(TARGET, target["id"])[0]
        self.assertEqual((row["id"], row["actor"], row["actor_ip"]), (log_id, None, None))

    def test_text_typed_by_the_user_comes_back_unchanged(self):
        # Tên, địa chỉ, ghi chú là chuỗi người dùng nhập: API trả đúng nguyên văn (không tự thoát ký
        # tự, không cắt bớt), việc thoát ký tự là của giao diện (esc() trong static/app.js)
        first, second = f'<img src=x onerror="alert(1)"> {rand()}', f"<script>alert('{rand()}')</script> & \"b\""
        note = "<b>ghi chú</b> & 'nháy'"
        target = self.rename(self.new_target(name=first), second)
        exclusion = self.new_exclusion(note=note)
        update, create = self.items_of(TARGET, target["id"])
        self.assertEqual(self.changes(update), {"name": (first, second)})
        self.assertEqual((update["object_name"], create["object_name"]), (second, second))
        self.assertEqual(self.changes(self.items_of(EXCLUSION, exclusion["id"])[0])["note"], (None, note))

    # ---------- tên của đối tượng, đối tượng đã xóa ----------

    def test_existing_objects_are_called_by_their_current_name(self):
        target = self.new_target()
        renamed = self.rename(target, "Đổi tên " + rand())
        self.set_enabled(target, False)
        exclusion = self.new_exclusion()
        rows = self.items_of(TARGET, target["id"])
        self.assertEqual([r["action"] for r in rows], ["update", "update", "create"])
        for row in rows:  # kể cả dòng bật / tắt, vốn không mang tên trong các thay đổi của nó
            self.assertEqual((row["object_name"], row["object_deleted"]), (renamed["name"], False), row)
        row, = self.items_of(EXCLUSION, exclusion["id"])
        self.assertEqual((row["object_name"], row["object_deleted"]), (exclusion["address"], False))

    def test_deleted_target_keeps_its_last_name_on_every_row(self):
        target = self.new_target(name="Sắp xóa " + rand())
        last = self.rename(target, "Tên cuối " + rand())["name"]
        self.set_enabled(target, False)
        self.delete_target(target)
        self.assertEqual(self.ok(self.infra.call("GET", f"/api/scan-targets/{target['id']}"), 404)["detail"],
                         "Không tìm thấy mục tiêu quét này.")
        rows = self.items_of(TARGET, target["id"])
        self.assertEqual([r["action"] for r in rows], ["delete", "update", "update", "create"])
        for row in rows:
            self.assertEqual((row["object_name"], row["object_deleted"]), (last, True), row)

    def test_deleted_exclusion_keeps_its_address_on_every_row(self):
        exclusion = self.new_exclusion(note="Tạm thời")
        self.delete_exclusion(exclusion)
        rows = self.items_of(EXCLUSION, exclusion["id"])
        self.assertEqual([r["action"] for r in rows], ["delete", "create"])
        for row in rows:
            self.assertEqual((row["object_name"], row["object_deleted"]), (exclusion["address"], True), row)

    def test_target_and_exclusion_with_the_same_id_are_told_apart(self):
        # Mục tiêu và dòng loại trừ đánh số riêng nên trùng id được: tên và "đã xóa" phải xét theo
        # từng loại. Tạo thêm bên đang có id nhỏ hơn cho tới khi có một cặp cùng id.
        targets, exclusions = {}, {}
        for _ in range(400):
            if set(targets) & set(exclusions):
                break
            if max(targets, default=0) <= max(exclusions, default=0):
                target = self.new_target(name="Trùng số " + rand())
                targets[target["id"]] = target
            else:
                exclusion = self.new_exclusion()
                exclusions[exclusion["id"]] = exclusion
        else:
            self.skipTest("Hai bộ đếm id của database này cách nhau quá xa để tạo một cặp trùng id.")
        same = (set(targets) & set(exclusions)).pop()

        self.delete_exclusion(exclusions[same])      # xóa dòng loại trừ, mục tiêu cùng số vẫn còn
        for row in self.items_of(TARGET, same):
            self.assertEqual((row["object_name"], row["object_deleted"]), (targets[same]["name"], False))
        for row in self.items_of(EXCLUSION, same):
            self.assertEqual((row["object_name"], row["object_deleted"]), (exclusions[same]["address"], True))

        self.delete_target(targets[same])            # giờ cả hai đã xóa: tên vẫn không lẫn sang nhau
        self.assertEqual({(r["object_name"], r["object_deleted"]) for r in self.items_of(TARGET, same)},
                         {(targets[same]["name"], True)})
        self.assertEqual({(r["object_name"], r["object_deleted"]) for r in self.items_of(EXCLUSION, same)},
                         {(exclusions[same]["address"], True)})

    # ---------- quyền ----------

    def test_roles_with_scan_view_read_the_same_log(self):
        target = self.new_target()
        expected = self.page("?limit=50", self.admin)
        self.assertEqual(set(expected), {"items", "total"})
        self.assertIn((TARGET, target["id"]), [(i["object_type"], i["object_id"]) for i in expected["items"]])
        for role in CAN_READ:
            self.assertEqual(self.page("?limit=50", self.client(role)), expected, role)

    def test_roles_without_scan_view_are_refused(self):
        self.new_target()
        size = self.audit_size()
        for role in CANNOT_READ:
            for query in ("", "?limit=5", "?limit=5&offset=5"):
                status, body = self.client(role).call("GET", LOG_URL + query)
                self.assertEqual(status, 403, (role, query, body))
                self.assertEqual(body, {"detail": "Tài khoản của bạn không có quyền làm thao tác này."})
        status, body = Client(self.server).call("GET", LOG_URL)
        self.assertEqual(status, 401, body)
        self.assertNotIn("items", body)
        self.assertEqual(self.audit_size(), size)

    def test_auditor_reads_the_log_but_cannot_write(self):
        target = self.new_target()
        exclusion = self.new_exclusion()
        rows = self.items_of(TARGET, target["id"], self.auditor)
        self.assertEqual([r["action"] for r in rows], ["create"])
        self.assertEqual(rows[0]["object_name"], target["name"])
        size = self.audit_size()
        refused = (
            ("POST", "/api/scan-targets", {"name": "Của kiểm toán " + rand(), "addresses": ["10.1.1.1"]}),
            ("PUT", f"/api/scan-targets/{target['id']}", {"name": "x", "addresses": ["10.1.1.1"]}),
            ("PUT", f"/api/scan-targets/{target['id']}/enabled", {"enabled": False}),
            ("DELETE", f"/api/scan-targets/{target['id']}", None),
            ("POST", "/api/scan-exclusions", {"address": self.unique_ip()}),
            ("DELETE", f"/api/scan-exclusions/{exclusion['id']}", None),
        )
        for method, path, body in refused:
            status, data = self.auditor.call(method, path, body)
            self.assertEqual(status, 403, (method, path, data))
        self.assertEqual(self.audit_size(), size)
        self.assertEqual([r["id"] for r in self.items_of(TARGET, target["id"], self.auditor)], [rows[0]["id"]])

    # ---------- đọc không ghi ----------

    def test_reading_the_log_writes_nothing(self):
        self.new_target()
        self.new_exclusion()
        size = self.audit_size()
        first = self.page()
        second = self.page()
        self.assertEqual(first, second)
        for role in CAN_READ:
            for query in ("", "?limit=1", "?limit=200&offset=3"):
                self.page(query, self.client(role))
        self.assertEqual(self.audit_size(), size)   # không dòng nào mới, ở bất kỳ loại đối tượng nào

    # ---------- phân trang ----------

    def test_log_is_paged(self):
        made = [self.new_target() for _ in range(5)]
        in_db = [r[0] for r in self.rows(
            "SELECT id FROM audit_log WHERE object_type IN ('scan_target', 'scan_exclusion') ORDER BY id DESC")]

        first = self.page("?limit=2")
        self.assertEqual(first["total"], len(in_db))
        self.assertEqual([(i["object_type"], i["object_id"]) for i in first["items"]],
                         [(TARGET, made[4]["id"]), (TARGET, made[3]["id"])])
        second = self.page("?limit=2&offset=2")
        self.assertEqual([(i["object_type"], i["object_id"]) for i in second["items"]],
                         [(TARGET, made[2]["id"]), (TARGET, made[1]["id"])])
        self.assertEqual(second["total"], len(in_db))

        # Đi hết các trang: đủ mọi dòng, không lặp, không sót, đúng thứ tự mới nhất trước
        self.assertEqual([i["id"] for i in self.everything(size=3)], in_db)
        self.assertEqual(len(self.page()["items"]), min(20, len(in_db)))   # mặc định 20 dòng một trang
        past_the_end = self.page(f"?limit=5&offset={len(in_db)}")
        self.assertEqual((past_the_end["items"], past_the_end["total"]), ([], len(in_db)))
        for query in ("?limit=0", "?limit=201", "?offset=-1", "?limit=abc"):
            self.assertEqual(self.infra.call("GET", LOG_URL + query)[0], 422, query)

    # ---------- không lẫn nhật ký của loại đối tượng khác ----------

    def test_log_leaves_out_other_audited_objects(self):
        mark = "khong-duoc-lan-" + rand(6)
        # Nhật ký của thông tin xác thực: thêm, xem, sửa, xóa một bộ qua API thật
        cred = self.ok(self.admin.call("POST", "/api/scan-credentials", {
            "name": f"Bộ {mark}", "kind": "snmp_v2c", "community": MARK + "-community"}), 201)
        self.ok(self.admin.call("GET", f"/api/scan-credentials/{cred['id']}"))
        self.ok(self.admin.call("PUT", f"/api/scan-credentials/{cred['id']}", {
            "name": f"Bộ {mark} đổi tên", "kind": "snmp_v2c"}))
        self.ok(self.admin.call("DELETE", f"/api/scan-credentials/{cred['id']}"), 204)
        # Nhật ký phân loại phần mềm qua API thật
        self.ok(self.admin.call("PUT", "/api/software-policies", {"name": f"PhanMem-{mark}", "policy": "banned"}))
        # Nhật ký duyệt khóa máy chủ SSH (scan_device), "dùng khi quét" và "thử kết nối" của một bộ,
        # thu hồi agent và mã kết nạp: ghi thẳng vào database, mỗi dòng mang dấu riêng
        target = self.new_target()
        for object_type, action in (("scan_device", "update"), ("scan_credential", "use"),
                                    ("scan_credential", "test"), ("agent", "revoke"),
                                    ("enrollment_code", "revoke")):
            # Trùng id với một mục tiêu đang có: lọc phải theo loại đối tượng, không theo id
            self.insert_log(object_type, target["id"], action,
                            [("name", None, f"{mark}-{object_type}-{action}"), ("ssh_host_key", None, mark)],
                            actor_id=self.infra_id)
        other = self.rows("SELECT COUNT(*) FROM audit_log WHERE object_type NOT IN ('scan_target', 'scan_exclusion')")
        self.assertGreaterEqual(other[0][0], 10)

        for role in CAN_READ:
            client = self.client(role)
            items = self.everything(client)
            self.assertLessEqual({i["object_type"] for i in items}, {TARGET, EXCLUSION}, role)
            self.assertLessEqual({i["action"] for i in items}, {"create", "update", "delete"}, role)
            self.assertNotIn(mark, json.dumps(items, ensure_ascii=False), role)
            in_db = self.rows("SELECT COUNT(*) FROM audit_log WHERE object_type IN ('scan_target', 'scan_exclusion')")
            self.assertEqual((len(items), self.page("?limit=1", client)["total"]), (in_db[0][0], in_db[0][0]), role)
        # Mục tiêu cùng id vẫn chỉ có đúng dòng của chính nó
        self.assertEqual([r["action"] for r in self.items_of(TARGET, target["id"])], ["create"])

    # ---------- nhật ký không sửa, không xóa được ----------

    def test_no_route_changes_or_deletes_a_log_row(self):
        spec = self.ok(self.admin.call("GET", "/openapi.json"))
        self.assertEqual(set(spec["paths"][LOG_URL]), {"get"})
        for path, methods in spec["paths"].items():
            if "audit" in path:
                self.assertEqual(set(methods), {"get"}, path)

        target = self.new_target()
        row = self.items_of(TARGET, target["id"])[0]
        size = self.audit_size()
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            for path in (LOG_URL, f"{LOG_URL}/{row['id']}"):
                status, _ = self.admin.call(method, path, {"action": "x"} if method != "DELETE" else None)
                self.assertIn(status, (404, 405, 422), (method, path))
        self.assertEqual(self.audit_size(), size)
        self.assertEqual(self.items_of(TARGET, target["id"]), [row])
        self.assertEqual(self.ok(self.infra.call("GET", f"/api/scan-targets/{target['id']}"))["name"], target["name"])

    # ---------- hai bảng nhật ký đã có vẫn như cũ ----------

    def test_credential_log_still_holds_only_credentials(self):
        target = self.new_target(name="Không thuộc bảng bộ " + rand())
        cred = self.ok(self.admin.call("POST", "/api/scan-credentials", {
            "name": "Bộ giữ nguyên " + rand(), "kind": "snmp_v2c", "community": MARK + "-community"}), 201)
        self.ok(self.admin.call("DELETE", f"/api/scan-credentials/{cred['id']}"), 204)
        page = self.ok(self.admin.call("GET", "/api/scan-credentials/audit-log?limit=200"))
        mine = [i for i in page["items"] if i["object_id"] == cred["id"]]
        self.assertEqual([(i["action"], i["object_name"], i["object_deleted"]) for i in mine],
                         [("delete", cred["name"], True), ("create", cred["name"], True)])
        self.assertEqual(set(mine[0]), {"id", "created_at", "actor", "actor_ip", "action", "object_id",
                                        "object_name", "object_deleted", "changes", "test"})
        self.assertNotIn(target["name"], json.dumps(page, ensure_ascii=False))
        self.assertEqual(page["total"], self.rows(
            "SELECT COUNT(*) FROM audit_log WHERE object_type = 'scan_credential'")[0][0])

    # ---------- nhãn tiếng Việt của giao diện ----------

    def test_every_logged_field_has_a_vietnamese_label_in_the_screen(self):
        """Tên các phần bị đổi hiện bằng tiếng Việt. Nhãn nằm ở TARGET_LOG_FIELDS trong static/app.js;
        test này đọc tệp đó để một trường nhật ký mới không lặng lẽ hiện ra bằng tên cột."""
        cred = self.ok(self.infra.call("POST", "/api/scan-credentials", {
            "name": "Bộ nhãn " + rand(), "kind": "snmp_v2c", "community": MARK + "-community"}), 201)
        target = self.new_target(addresses=["10.5.5.5"], credential_ids=[cred["id"]],
                                 schedule_kind="interval", starts_at="2031-01-06T02:00", every_minutes=60)
        exclusion = self.new_exclusion(note="Có ghi chú")
        logged = {
            TARGET: set(self.changes(self.items_of(TARGET, target["id"])[0])),
            EXCLUSION: set(self.changes(self.items_of(EXCLUSION, exclusion["id"])[0])),
        }
        self.assertEqual(logged, {TARGET: {"name", "enabled", "addresses", "credentials", "schedule"},
                                  EXCLUSION: {"name", "note"}})

        source = APP_JS.read_text(encoding="utf-8")
        block = re.search(r"const TARGET_LOG_FIELDS = \{(.*?)\n\};", source, re.S)
        self.assertIsNotNone(block, "Không thấy TARGET_LOG_FIELDS trong static/app.js")
        labels = {}
        for object_type in (TARGET, EXCLUSION):
            part = re.search(object_type + r": \{(.*?)\}", block.group(1), re.S)
            self.assertIsNotNone(part, object_type)
            labels[object_type] = dict(re.findall(r'(\w+): "([^"]+)"', part.group(1)))
        self.assertEqual({k: set(v) for k, v in labels.items()}, logged)
        self.assertEqual(labels[TARGET]["name"], "Tên")
        self.assertEqual(labels[EXCLUSION]["name"], "Địa chỉ")   # dòng loại trừ ghi địa chỉ dưới trường name
        for names in labels.values():
            for field, label in names.items():
                self.assertNotEqual(label, field)
                self.assertRegex(label, r"^[A-ZĐ]")


if __name__ == "__main__":
    unittest.main()
