"""Ghim hành vi của phần quét qua agent (NV-1.3.1): kết nạp, báo cáo, so khớp, gắn và bỏ gắn.

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_agents -v

Tệp này có trước khi phần quét mạng bắt đầu ghi vào bảng asset và dùng chung hàm so khớp với
agent. Mọi khẳng định ở đây mô tả hành vi agent ĐANG CÓ; thay đổi nào làm một khẳng định phải sửa
là đổi hành vi của agent.

Mọi thứ đi qua API thật: máy trạm giả (api_harness.AgentMachine) kết nạp bằng mã kết nạp và báo
cáo bằng token riêng, người dùng thao tác bằng phiên đăng nhập. Dữ liệu kỹ thuật của một tài sản
(BIOS UUID, MAC, tên máy) chỉ ghi được bằng báo cáo, nên tài sản "đã có hồ sơ" được dựng bằng
cách: một agent tự gắn theo serial, rồi bị thu hồi (thu hồi nhả tài sản nhưng giữ dữ liệu).

Serial, MAC, tên máy đều có đuôi ngẫu nhiên, nên chạy lại trên cùng một database (MySQL qua
ITAM_TEST_DATABASE_URL) vẫn được.
"""
import base64
import os
import tempfile
import unittest

from sqlalchemy import create_engine, text

from tests.api_harness import ADMIN_PASSWORD, AgentMachine, Client, Server, random_mac, register_users

SECRET_KEY = base64.b64encode(os.urandom(32)).decode()
ROLES = ("infra", "manager", "helpdesk", "auditor", "enduser")

NO_MATCH = "Không khớp tài sản nào đã có."
JUST_ENROLLED = "Vừa kết nạp, chưa gửi báo cáo nào."
# Các trường do người quản lý: không báo cáo nào được đổi
MANAGED = ("asset_tag", "name", "serial_number", "manufacturer", "model", "category_id", "category",
           "notes", "status", "assigned_employee", "assigned_location", "assigned_at")


def rand(n: int = 4) -> str:
    return base64.b16encode(os.urandom(n)).decode().lower()


def many(label: str, tags: list[str]) -> str:
    return (f"Có nhiều tài sản cùng {label} với máy này ({', '.join(tags)}). "
            "Kiểm tra rồi gắn bằng tay vào đúng tài sản.")


def other_agent(tag: str, label: str, machine: str) -> str:
    return (f"Khớp tài sản {tag} theo {label}, nhưng tài sản này đang gắn với agent khác ({machine}). "
            "Nếu đây là cùng một máy vừa cài lại agent thì thu hồi agent cũ.")


def serial_differs(label: str, tag: str, reported: str, recorded: str) -> str:
    return (f"Trùng {label} với tài sản {tag} nhưng serial khác nhau (máy báo {reported}, tài sản ghi "
            f"{recorded}). Kiểm tra rồi gắn bằng tay nếu đúng là một máy.")


class AgentApiTests(unittest.TestCase):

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
            status, code = cls.admin.call("POST", "/api/enrollment-codes", {"name": "Mã thử " + rand()})
            assert status == 201, (status, code)
            cls.code = code["code"]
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

    def machine(self, hostname: str | None = None) -> AgentMachine:
        return AgentMachine(self.server, self.code, hostname=hostname)

    def new_asset(self, **fields) -> dict:
        fields.setdefault("name", "Máy thử " + rand())
        return self.ok(self.admin.call("POST", "/api/assets", fields), 201)

    def agent(self, machine: AgentMachine) -> dict:
        return self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))

    def asset(self, asset_id: int) -> dict:
        return self.ok(self.admin.call("GET", f"/api/assets/{asset_id}"))

    def inventory(self, asset_id: int) -> dict:
        return self.ok(self.admin.call("GET", f"/api/assets/{asset_id}/inventory"))

    def history(self, asset_id: int) -> list[dict]:
        return self.ok(self.admin.call("GET", f"/api/assets/{asset_id}/history"))

    def asset_with_profile(self, *, keep_agent: bool = False, serial: str | None = None, **report):
        """Một tài sản đã có hồ sơ kỹ thuật: agent tự gắn theo serial và ghi `report` vào tài sản.
        Mặc định agent đó bị thu hồi ngay (tài sản được nhả ra, dữ liệu ở lại). Trả (tài sản,
        máy trạm của agent)."""
        serial = serial or "SN-" + rand(5).upper()
        asset = self.new_asset(serial_number=serial)
        machine = self.machine(hostname="may-cu-" + rand())
        data = self.ok(machine.report(serial_number=serial, **report))
        self.assertEqual(data["asset_tag"], asset["asset_tag"])
        self.assertEqual(self.agent(machine)["matched_by"], "serial")
        if not keep_agent:
            self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        return asset, machine

    def assert_pending(self, machine: AgentMachine, reason: str) -> dict:
        agent = self.agent(machine)
        self.assertIsNone(agent["asset"])
        self.assertIsNone(agent["matched_by"])
        self.assertEqual(agent["pending_reason"], reason)
        return agent

    def assert_linked(self, machine: AgentMachine, asset: dict, matched_by: str) -> dict:
        agent = self.agent(machine)
        self.assertIsNotNone(agent["asset"], agent["pending_reason"])
        self.assertEqual(agent["asset"]["id"], asset["id"])
        self.assertEqual(agent["matched_by"], matched_by)
        self.assertIsNone(agent["pending_reason"])
        return agent

    # ---------- kết nạp và báo cáo lần đầu ----------

    def test_enroll_then_first_report(self):
        host = "may-moi-" + rand()
        machine = self.machine(hostname=host)
        agent = self.agent(machine)
        self.assertEqual((agent["status"], agent["hostname"], agent["pending_reason"]), ("active", host, JUST_ENROLLED))
        self.assertIsNone(agent["asset"])
        self.assertIsNone(agent["last_seen"])

        data = self.ok(machine.report(hostname=host, serial_number="SN-" + rand(5), os_name="Ubuntu 24.04"))
        self.assertEqual(data["ok"], True)
        self.assertIsNone(data["asset_tag"])
        self.assertGreater(data["interval_seconds"], 0)
        agent = self.assert_pending(machine, NO_MATCH)
        self.assertIsNotNone(agent["last_seen"])
        self.assertEqual(agent["os_name"], "Ubuntu 24.04")

    def test_wrong_code_and_wrong_token(self):
        with self.assertRaises(AssertionError) as caught:
            AgentMachine(self.server, "ITAM-sai-" + rand(8))
        self.assertEqual(caught.exception.args[0][0], 403)
        machine = self.machine()
        machine.token = "sai-" + rand(8)
        status, _ = machine.report(hostname="x")
        self.assertEqual(status, 401)

    def test_revoked_agent_is_rejected(self):
        machine = self.machine()
        self.ok(machine.report(hostname="may-" + rand()))
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        status, _ = machine.report(hostname="may-" + rand())
        self.assertEqual(status, 401)

    # ---------- tự gắn theo từng khóa ----------

    def test_match_by_serial_ignores_case(self):
        tail = rand(5)
        asset = self.new_asset(serial_number="AbC-" + tail.upper())
        machine = self.machine()
        data = self.ok(machine.report(serial_number="aBc-" + tail.lower(), hostname="may-" + rand()))
        self.assertEqual(data["asset_tag"], asset["asset_tag"])
        self.assert_linked(machine, asset, "serial")
        # Tự gắn không có người thao tác: chuỗi lưu ký chỉ có dòng tạo tài sản
        self.assertEqual([log["action"] for log in self.history(asset["id"])], ["create"])

    def test_match_by_bios_uuid(self):
        uuid = f"{rand(4)}-{rand(2)}-{rand(2)}-{rand(2)}-{rand(6)}"
        asset, _ = self.asset_with_profile(bios_uuid=uuid)
        self.assertEqual(self.inventory(asset["id"])["bios_uuid"], uuid)
        machine = self.machine()
        # Không có serial dùng được; BIOS UUID viết hoa vẫn khớp
        self.ok(machine.report(serial_number="To be filled by O.E.M.", bios_uuid=uuid.upper()))
        self.assert_linked(machine, asset, "bios_uuid")
        self.assertEqual([log["action"] for log in self.history(asset["id"])], ["create"])

    def test_match_by_primary_mac(self):
        mac = random_mac()
        asset, _ = self.asset_with_profile(mac_address=mac)
        machine = self.machine()
        # MAC gửi lên ở dạng khác (chữ hoa, gạch ngang) được đưa về dạng chuẩn trước khi so
        self.ok(machine.report(mac_address=mac.upper().replace(":", "-")))
        self.assert_linked(machine, asset, "mac")

    def test_match_by_mac_of_a_secondary_card(self):
        mac, other = random_mac(), random_mac()
        asset, _ = self.asset_with_profile(mac_address=mac)
        machine = self.machine()
        # Card đang dùng mang MAC khác; MAC của tài sản nằm ở một card phụ, viết hoa
        self.ok(machine.report(mac_address=other, nics=[
            {"name": "wlan0", "mac": other, "ipv4": ["10.9.9.9"]},
            {"name": "eth0", "mac": mac.upper(), "ipv4": []},
        ]))
        self.assert_linked(machine, asset, "mac")

    def test_match_by_hostname_ignores_case(self):
        host = "ws-" + rand(5)
        asset, _ = self.asset_with_profile(hostname=host)
        machine = self.machine()
        self.ok(machine.report(hostname=host.upper()))
        self.assert_linked(machine, asset, "hostname")

    def test_serial_wins_over_another_asset_matching_by_mac(self):
        mac = random_mac()
        by_mac, _ = self.asset_with_profile(mac_address=mac)
        serial = "SN-" + rand(5)
        by_serial = self.new_asset(serial_number=serial)
        machine = self.machine()
        self.ok(machine.report(serial_number=serial, mac_address=mac))
        self.assert_linked(machine, by_serial, "serial")
        self.assertIsNone(self.inventory(by_mac["id"])["agent"])

    def test_asset_without_serial_links_by_weaker_key(self):
        """Tài sản không ghi serial thì không có gì để mâu thuẫn: máy có serial vẫn gắn theo MAC."""
        mac = random_mac()
        asset, _ = self.asset_with_profile(mac_address=mac)
        self.ok(self.admin.call("PUT", f"/api/assets/{asset['id']}", {"name": asset["name"]}))
        self.assertIsNone(self.asset(asset["id"])["serial_number"])
        machine = self.machine()
        self.ok(machine.report(serial_number="SN-" + rand(5), mac_address=mac))
        self.assert_linked(machine, asset, "mac")

    # ---------- các câu lý do chờ ----------

    def test_no_match(self):
        machine = self.machine()
        self.ok(machine.report(serial_number="SN-" + rand(5), bios_uuid=f"{rand(4)}-{rand(6)}",
                               mac_address=random_mac(), hostname="may-" + rand()))
        self.assert_pending(machine, NO_MATCH)

    def test_several_assets_match_by_hostname(self):
        host = "trung-ten-" + rand(4)
        first, _ = self.asset_with_profile(hostname=host)
        second, _ = self.asset_with_profile(hostname=host)
        machine = self.machine()
        self.ok(machine.report(hostname=host))
        self.assert_pending(machine, many("tên máy", [first["asset_tag"], second["asset_tag"]]))

    def test_more_than_three_assets_are_shortened(self):
        host = "nhieu-may-" + rand(4)
        tags = [self.asset_with_profile(hostname=host)[0]["asset_tag"] for _ in range(4)]
        machine = self.machine()
        self.ok(machine.report(hostname=host))
        self.assert_pending(machine, (f"Có nhiều tài sản cùng tên máy với máy này ({', '.join(tags[:3])}…). "
                                      "Kiểm tra rồi gắn bằng tay vào đúng tài sản."))

    def test_several_matches_at_a_stronger_key_do_not_fall_through(self):
        """Hai tài sản cùng BIOS UUID: dừng ngay với câu "nhiều tài sản", không xét tiếp MAC dù
        MAC khớp đúng một tài sản khác."""
        uuid = f"{rand(4)}-{rand(2)}-{rand(6)}"
        first, _ = self.asset_with_profile(bios_uuid=uuid)
        second, _ = self.asset_with_profile(bios_uuid=uuid)
        mac = random_mac()
        by_mac, _ = self.asset_with_profile(mac_address=mac)
        machine = self.machine()
        self.ok(machine.report(bios_uuid=uuid, mac_address=mac))
        self.assert_pending(machine, many("BIOS UUID", [first["asset_tag"], second["asset_tag"]]))
        self.assertIsNone(self.inventory(by_mac["id"])["agent"])

    def test_asset_already_has_another_agent(self):
        serial, old_host = "SN-" + rand(5), "may-cu-" + rand()
        asset = self.new_asset(serial_number=serial)
        old = self.machine(hostname=old_host)
        self.ok(old.report(serial_number=serial, hostname=old_host))
        self.assert_linked(old, asset, "serial")

        new = self.machine(hostname="may-moi-" + rand())
        data = self.ok(new.report(serial_number=serial, hostname="may-moi-" + rand()))
        self.assertIsNone(data["asset_tag"])
        self.assert_pending(new, other_agent(asset["asset_tag"], "serial", old_host))
        self.assert_linked(old, asset, "serial")

        # Thu hồi agent cũ thì máy mới tự gắn ở lần báo cáo kế tiếp
        self.ok(self.admin.call("POST", f"/api/agents/{old.id}/revoke"))
        data = self.ok(new.report(serial_number=serial))
        self.assertEqual(data["asset_tag"], asset["asset_tag"])
        self.assert_linked(new, asset, "serial")

    def test_other_agent_without_hostname_is_named_by_number(self):
        serial = "SN-" + rand(5)
        asset = self.new_asset(serial_number=serial)
        old = self.machine()  # kết nạp và báo cáo đều không có tên máy
        self.ok(old.report(serial_number=serial))
        new = self.machine()
        self.ok(new.report(serial_number=serial))
        self.assert_pending(new, other_agent(asset["asset_tag"], "serial", f"số {old.id}"))

    def test_same_mac_but_different_serial(self):
        mac, recorded, reported = random_mac(), "SN-" + rand(5).upper(), "SN-" + rand(5).upper()
        asset, _ = self.asset_with_profile(serial=recorded, mac_address=mac)
        machine = self.machine()
        self.ok(machine.report(serial_number=reported, mac_address=mac))
        self.assert_pending(machine, serial_differs("địa chỉ MAC", asset["asset_tag"], reported, recorded))

    def test_same_hostname_but_different_serial(self):
        host, recorded, reported = "ws-" + rand(5), "SN-" + rand(5).upper(), "SN-" + rand(5).upper()
        asset, _ = self.asset_with_profile(serial=recorded, hostname=host)
        machine = self.machine()
        self.ok(machine.report(serial_number=reported, hostname=host))
        self.assert_pending(machine, serial_differs("tên máy", asset["asset_tag"], reported, recorded))

    def test_same_bios_uuid_but_different_serial(self):
        uuid, recorded, reported = f"{rand(4)}-{rand(6)}", "SN-" + rand(5).upper(), "SN-" + rand(5).upper()
        asset, _ = self.asset_with_profile(serial=recorded, bios_uuid=uuid)
        machine = self.machine()
        self.ok(machine.report(serial_number=reported, bios_uuid=uuid))
        self.assert_pending(machine, serial_differs("BIOS UUID", asset["asset_tag"], reported, recorded))

    def test_other_agent_is_checked_before_serial_difference(self):
        """Tài sản khớp theo MAC đang gắn agent khác VÀ serial cũng khác: câu về agent khác thắng."""
        mac, old_host = random_mac(), "may-cu-" + rand()
        asset, old = self.asset_with_profile(keep_agent=True, mac_address=mac, hostname=old_host)
        machine = self.machine()
        self.ok(machine.report(serial_number="SN-" + rand(5), mac_address=mac))
        self.assert_pending(machine, other_agent(asset["asset_tag"], "địa chỉ MAC", old_host))
        self.assert_linked(old, asset, "serial")

    def test_reason_is_refreshed_at_every_report(self):
        host = "ws-" + rand(5)
        first, _ = self.asset_with_profile(hostname=host)
        second, _ = self.asset_with_profile(hostname=host)
        machine = self.machine()
        self.ok(machine.report(hostname=host))
        self.assert_pending(machine, many("tên máy", [first["asset_tag"], second["asset_tag"]]))
        self.ok(machine.report(hostname="khac-" + rand(5)))
        self.assert_pending(machine, NO_MATCH)

    # ---------- giá trị vô nghĩa ----------

    def test_junk_values_never_match(self):
        """Tài sản mang đúng những giá trị mặc định của nhà sản xuất; máy báo các giá trị đó
        không được gắn vào chúng, và hai máy như vậy không bị gộp vào nhau."""
        junk_serial = "To be filled by O.E.M."
        status, _ = self.admin.call("POST", "/api/assets", {"name": "Máy lắp ráp", "serial_number": junk_serial})
        self.assertIn(status, (201, 409))  # 409: lần chạy trước trên cùng database đã tạo
        zero_uuid, zero_mac = "00000000-0000-0000-0000-000000000000", "00:00:00:00:00:00"
        # Một tài sản có tên máy localhost và BIOS UUID mẫu của bo mạch (ghi qua một báo cáo)
        self.asset_with_profile(hostname="localhost", bios_uuid="03000200-0400-0500-0006-000700080009")

        reports = [
            dict(serial_number=junk_serial, bios_uuid=zero_uuid, mac_address=zero_mac, hostname="localhost"),
            dict(serial_number="0000000000", bios_uuid="03000200-0400-0500-0006-000700080009", hostname="LOCALHOST"),
            dict(serial_number="", bios_uuid="", hostname="localhost.localdomain"),
            dict(serial_number="Default string", bios_uuid="FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF"),
        ]
        for report in reports:
            machine = self.machine()
            data = self.ok(machine.report(**report))
            self.assertIsNone(data["asset_tag"], report)
            self.assert_pending(machine, NO_MATCH)

    def test_zero_mac_is_dropped_from_the_report(self):
        machine = self.machine()
        self.ok(machine.report(mac_address="00-00-00-00-00-00", nics=[{"name": "lo", "mac": "00:00:00:00:00:00"}]))
        self.assertIsNone(self.agent(machine)["mac_address"])

    # ---------- báo cáo ghi gì vào tài sản ----------

    def test_report_never_changes_managed_fields(self):
        serial = "SN-" + rand(5)
        employee = self.ok(self.admin.call("POST", "/api/employees", {"code": "NV-" + rand(), "full_name": "Trần Thị Thử"}), 201)
        asset = self.new_asset(name="Laptop kế toán " + rand(), serial_number=serial, manufacturer="Dell " + rand(),
                               model="Latitude 5420", notes="Ghi chú của người quản lý")
        self.ok(self.admin.call("POST", f"/api/assets/{asset['id']}/checkout", {"employee_id": employee["id"]}))
        before = self.asset(asset["id"])
        self.assertEqual(before["status"], "deployed")

        machine = self.machine()
        report = dict(
            hostname="KT-" + rand(), serial_number=serial.upper(), manufacturer="LENOVO", model="20UES1K600",
            bios_uuid=f"{rand(4)}-{rand(6)}", bios_version="1.2.3", os_name="Windows 11 Pro", os_version="10.0.22631",
            kernel="10.0", cpu_model="Intel Core i5", cpu_cores=4, cpu_threads=8, memory_mb=16384,
            mac_address=random_mac(), ip_address="10.1.2.3", platform="windows",
            disks=[{"name": "disk0", "model": "Samsung", "serial": "D1", "size_gb": 512.1, "kind": "ssd"}],
            nics=[{"name": "eth0", "mac": random_mac(), "ipv4": ["10.1.2.3"]}],
            software=[{"name": "Phần mềm A", "version": "1.0"}],
        )
        for _ in range(2):  # báo cáo lúc tự gắn và báo cáo khi đã gắn
            self.ok(machine.report(**report))
            after = self.asset(asset["id"])
            self.assertEqual({k: after[k] for k in MANAGED}, {k: before[k] for k in MANAGED})
        self.assert_linked(machine, asset, "serial")

        # Phần kỹ thuật thì được ghi đủ; serial, hãng, model máy tự báo nằm trong hardware
        inv = self.inventory(asset["id"])
        for key in ("hostname", "bios_uuid", "mac_address", "ip_address", "os_name", "os_version"):
            self.assertEqual(inv[key], report[key], key)
        self.assertEqual(inv["hardware"], {
            "platform": "windows", "serial_number": serial.upper(), "manufacturer": "LENOVO", "model": "20UES1K600",
            "bios_version": "1.2.3", "kernel": "10.0", "cpu_model": "Intel Core i5", "cpu_cores": 4,
            "cpu_threads": 8, "memory_mb": 16384, "disks": report["disks"], "nics": report["nics"],
        })
        self.assertEqual(inv["software"], [{"name": "Phần mềm A", "version": "1.0"}])
        self.assertEqual(inv["agent"]["id"], machine.id)
        self.assertIsNotNone(inv["first_seen"])
        self.assertEqual(inv["serial_differs"], False)
        self.assertEqual([log["action"] for log in self.history(asset["id"])], ["checkout", "create"])

    def test_a_field_missing_from_a_later_report_is_cleared(self):
        """Báo cáo của agent là toàn bộ sự thật về máy: trường lần này không có thì cột của tài
        sản về trống (khác với quét mạng, nơi thiếu khóa không được xóa cột)."""
        serial = "SN-" + rand(5)
        asset = self.new_asset(serial_number=serial)
        machine = self.machine()
        self.ok(machine.report(serial_number=serial, hostname="may-" + rand(), ip_address="10.1.1.1",
                               mac_address=random_mac(), os_name="Ubuntu", cpu_model="CPU"))
        first = self.inventory(asset["id"])
        self.ok(machine.report(serial_number=serial, os_name="Ubuntu"))
        inv = self.inventory(asset["id"])
        self.assertEqual((inv["hostname"], inv["ip_address"], inv["mac_address"]), (None, None, None))
        self.assertEqual(inv["os_name"], "Ubuntu")
        self.assertIsNone(inv["hardware"]["cpu_model"])
        self.assertEqual(inv["first_seen"], first["first_seen"])

    def test_second_report_only_writes_changed_software(self):
        serial = "SN-" + rand(5)
        asset = self.new_asset(serial_number=serial)
        machine = self.machine()
        self.ok(machine.report(serial_number=serial, software=[
            {"name": "Trình duyệt", "version": "1.0"}, {"name": "Soạn thảo", "version": "2.0"},
            {"name": "TRÌNH DUYỆT", "version": "1.0"},  # lặp, chỉ khác hoa thường
            {"name": "Không phiên bản"},
        ]))
        sql = "SELECT id, name, version FROM asset_software WHERE asset_id = :a ORDER BY id"
        first = self.rows(sql, a=asset["id"])
        self.assertEqual(sorted((r.name, r.version) for r in first),
                         [("Không phiên bản", ""), ("Soạn thảo", "2.0"), ("Trình duyệt", "1.0")])
        self.assertEqual(self.agent(machine)["software_count"], 3)

        # Lần hai: giữ một, bỏ một, đổi phiên bản một, thêm một
        self.ok(machine.report(serial_number=serial, software=[
            {"name": "Trình duyệt", "version": "1.0"}, {"name": "Không phiên bản", "version": "9"},
            {"name": "Nén tệp", "version": "3"},
        ]))
        second = self.rows(sql, a=asset["id"])
        self.assertEqual(sorted((r.name, r.version) for r in second),
                         [("Không phiên bản", "9"), ("Nén tệp", "3"), ("Trình duyệt", "1.0")])
        kept = {r.id for r in first} & {r.id for r in second}
        self.assertEqual([r.name for r in second if r.id in kept], ["Trình duyệt"])  # dòng không đổi còn nguyên id

        # Lần ba y hệt lần hai: không dòng nào bị ghi lại
        self.ok(machine.report(serial_number=serial, software=[
            {"name": "Trình duyệt", "version": "1.0"}, {"name": "Không phiên bản", "version": "9"},
            {"name": "Nén tệp", "version": "3"},
        ]))
        self.assertEqual([tuple(r) for r in self.rows(sql, a=asset["id"])], [tuple(r) for r in second])

    def test_pending_agent_report_writes_nothing_to_any_asset(self):
        before = self.rows("SELECT COUNT(*) AS n FROM asset_software")[0].n
        machine = self.machine()
        self.ok(machine.report(hostname="may-" + rand(), software=[{"name": "Phần mềm " + rand(), "version": "1"}]))
        self.assert_pending(machine, NO_MATCH)
        self.assertEqual(self.rows("SELECT COUNT(*) AS n FROM asset_software")[0].n, before)
        detail = self.agent(machine)
        self.assertEqual(len(detail["software"]), 1)

    def test_revoke_releases_the_asset_but_keeps_its_data(self):
        host = "ws-" + rand(5)
        asset, machine = self.asset_with_profile(hostname=host)  # đã thu hồi
        inv = self.inventory(asset["id"])
        self.assertIsNone(inv["agent"])
        self.assertEqual(inv["hostname"], host)
        self.assertIsNotNone(inv["last_seen"])
        agent = self.agent(machine)
        self.assertEqual((agent["status"], agent["asset"], agent["pending_reason"]), ("revoked", None, None))

    # ---------- thao tác bằng tay ----------

    def test_manual_link_writes_report_and_custody_log(self):
        asset = self.new_asset()
        host = "may-cho-" + rand()
        machine = self.machine(hostname=host)
        self.ok(machine.report(hostname=host, serial_number="SN-" + rand(5), os_name="Debian 12",
                               software=[{"name": "Gói " + rand(), "version": "1"}]))
        self.assert_pending(machine, NO_MATCH)

        manager_id, manager = self.users["manager"]
        agent = self.ok(manager.call("POST", f"/api/agents/{machine.id}/link", {"asset_tag": asset["asset_tag"].lower()}))
        self.assertEqual((agent["asset"]["id"], agent["matched_by"], agent["pending_reason"]), (asset["id"], "manual", None))
        inv = self.inventory(asset["id"])
        self.assertEqual((inv["hostname"], inv["os_name"], len(inv["software"])), (host, "Debian 12", 1))
        self.assertEqual(inv["agent"]["matched_by"], "manual")

        log = self.history(asset["id"])[0]
        self.assertEqual((log["action"], log["note"], log["actor"]["id"]),
                         ("agent_link", f"Gắn với máy {host} do agent báo cáo", manager_id))
        self.assertEqual((log["from_status"], log["to_status"]), (None, None))

        # Đã gắn rồi thì không gắn hay tạo tài sản lần nữa
        status, body = manager.call("POST", f"/api/agents/{machine.id}/link", {"asset_tag": asset["asset_tag"]})
        self.assertEqual((status, body["detail"]), (409, f"Agent này đã gắn với tài sản {asset['asset_tag']}."))
        status, body = manager.call("POST", f"/api/agents/{machine.id}/asset")
        self.assertEqual((status, body["detail"]), (409, f"Agent này đã gắn với tài sản {asset['asset_tag']}."))

    def test_manual_link_refusals(self):
        machine = self.machine(hostname="may-" + rand())
        self.ok(machine.report(hostname="may-" + rand()))
        missing = "TS-KHONG-CO-" + rand()
        status, body = self.admin.call("POST", f"/api/agents/{machine.id}/link", {"asset_tag": missing})
        self.assertEqual((status, body["detail"]), (404, {"message": f"Không có tài sản nào mang mã {missing}.", "field": "asset_tag"}))

        taken, holder = self.asset_with_profile(keep_agent=True, hostname="dang-giu-" + rand())
        holder_name = self.agent(holder)["hostname"]
        status, body = self.admin.call("POST", f"/api/agents/{machine.id}/link", {"asset_tag": taken["asset_tag"]})
        self.assertEqual((status, body["detail"]), (409, {
            "message": f"Tài sản {taken['asset_tag']} đang gắn với agent khác ({holder_name}). "
                       "Thu hồi hoặc bỏ gắn agent đó trước.",
            "field": "asset_tag"}))
        self.assert_pending(machine, NO_MATCH)

        status, _ = self.admin.call("POST", "/api/agents/999999999/link", {"asset_tag": taken["asset_tag"]})
        self.assertEqual(status, 404)
        revoked = self.machine()
        self.ok(self.admin.call("POST", f"/api/agents/{revoked.id}/revoke"))
        status, body = self.admin.call("POST", f"/api/agents/{revoked.id}/link", {"asset_tag": taken["asset_tag"]})
        self.assertEqual((status, body["detail"]), (409, "Agent này đã bị thu hồi."))

    def test_unlink_clears_technical_data_and_returns_to_pending(self):
        asset = self.new_asset()
        host = "may-nham-" + rand()
        machine = self.machine(hostname=host)
        self.ok(machine.report(hostname=host, bios_uuid=f"{rand(4)}-{rand(6)}", mac_address=random_mac(),
                               ip_address="10.2.2.2", os_name="Debian 12", os_version="12.5", cpu_model="CPU",
                               software=[{"name": "Gói " + rand(), "version": "1"}]))
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/link", {"asset_tag": asset["asset_tag"]}))
        before = self.asset(asset["id"])

        infra_id, infra = self.users["infra"]
        agent = self.ok(infra.call("POST", f"/api/agents/{machine.id}/unlink"))
        self.assertEqual((agent["asset"], agent["matched_by"]), (None, None))
        self.assertEqual(agent["pending_reason"], f"Người Thử đã bỏ gắn khỏi tài sản {asset['asset_tag']}.")

        inv = self.inventory(asset["id"])
        for key in ("hostname", "ip_address", "mac_address", "bios_uuid", "os_name", "os_version", "hardware",
                    "first_seen", "last_seen", "agent"):
            self.assertIsNone(inv[key], key)
        self.assertEqual(inv["software"], [])
        self.assertEqual(self.rows("SELECT COUNT(*) AS n FROM asset_software WHERE asset_id = :a", a=asset["id"])[0].n, 0)
        after = self.asset(asset["id"])
        self.assertEqual({k: after[k] for k in MANAGED}, {k: before[k] for k in MANAGED})

        log = self.history(asset["id"])[0]
        self.assertEqual((log["action"], log["note"], log["actor"]["id"]),
                         ("agent_unlink", f"Bỏ gắn máy {host}, xóa dữ liệu kỹ thuật do agent báo cáo", infra_id))
        self.assertEqual([entry["action"] for entry in self.history(asset["id"])], ["agent_unlink", "agent_link", "create"])

        # Agent vẫn giữ báo cáo của nó, và được so khớp lại ở lần báo cáo sau
        self.assertEqual(self.agent(machine)["os_name"], "Debian 12")
        status, body = infra.call("POST", f"/api/agents/{machine.id}/unlink")
        self.assertEqual((status, body["detail"]), (409, "Agent này chưa gắn với tài sản nào."))
        self.ok(machine.report(hostname=host))
        self.assert_pending(machine, NO_MATCH)

    def test_create_asset_from_pending_machine(self):
        host, serial, maker = "may-moi-" + rand(), "SN-" + rand(5).upper(), "Hãng " + rand()
        machine = self.machine(hostname=host)
        self.ok(machine.report(hostname=host, serial_number=serial, manufacturer=maker, model="Model X",
                               os_name="Windows 11", software=[{"name": "Gói " + rand(), "version": "1"}]))
        manager_id, manager = self.users["manager"]
        agent = self.ok(manager.call("POST", f"/api/agents/{machine.id}/asset"), 201)
        self.assertEqual((agent["matched_by"], agent["pending_reason"]), ("created", None))
        asset = self.asset(agent["asset"]["id"])
        self.assertEqual(asset["asset_tag"], f"TS-{asset['id']:06d}")
        self.assertEqual((asset["name"], asset["serial_number"], asset["manufacturer"], asset["model"], asset["status"]),
                         (f"{maker} Model X", serial, maker, "Model X", "ready"))
        inv = self.inventory(asset["id"])
        self.assertEqual((inv["hostname"], inv["os_name"], len(inv["software"])), (host, "Windows 11", 1))
        logs = self.history(asset["id"])
        self.assertEqual(len(logs), 1)
        self.assertEqual((logs[0]["action"], logs[0]["note"], logs[0]["actor"]["id"], logs[0]["to_status"]),
                         ("create", f"Tạo từ máy {host} do agent báo cáo", manager_id, "ready"))

        # Máy khác báo đúng serial đó: không tạo tài sản thứ hai
        twin = self.machine(hostname="sinh-doi-" + rand())
        self.ok(twin.report(serial_number=serial.lower()))
        self.assert_pending(twin, other_agent(asset["asset_tag"], "serial", host))
        status, body = manager.call("POST", f"/api/agents/{twin.id}/asset")
        self.assertEqual((status, body["detail"]), (409, f"Serial {serial.lower()} đã thuộc về tài sản {asset['asset_tag']}. "
                                                         "Gắn agent vào tài sản đó thay vì tạo tài sản mới."))

    def test_create_asset_skips_junk_identity(self):
        host = "lap-rap-" + rand()
        machine = self.machine(hostname=host)
        self.ok(machine.report(hostname=host, serial_number="To be filled by O.E.M.",
                               manufacturer="System manufacturer", model="System Product Name"))
        agent = self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/asset"), 201)
        asset = self.asset(agent["asset"]["id"])
        self.assertEqual((asset["name"], asset["serial_number"], asset["manufacturer"], asset["model"]),
                         (host, None, None, None))

        # Có hãng mà model vô nghĩa thì bỏ cả hai; không có tên máy thì tên lấy theo số agent
        nameless = self.machine()
        self.ok(nameless.report(manufacturer="Dell " + rand(), model="Default string"))
        agent = self.ok(self.admin.call("POST", f"/api/agents/{nameless.id}/asset"), 201)
        asset = self.asset(agent["asset"]["id"])
        self.assertEqual((asset["name"], asset["manufacturer"], asset["model"]),
                         (f"Máy do agent số {nameless.id} báo cáo", None, None))

    def test_create_asset_needs_a_report(self):
        machine = self.machine(hostname="chua-bao-" + rand())
        status, body = self.admin.call("POST", f"/api/agents/{machine.id}/asset")
        self.assertEqual((status, body["detail"]),
                         (409, "Agent này chưa gửi báo cáo nào nên chưa có dữ liệu để tạo tài sản."))

    # ---------- quyền theo vai trò ----------

    def test_permissions_by_role(self):
        asset = self.new_asset()
        machines = {}
        for role in ("admin",) + ROLES:
            machines[role] = self.machine(hostname=f"quyen-{role}-{rand()}")
            self.ok(machines[role].report(hostname=f"quyen-{role}-{rand()}"))

        # Đọc: mọi vai trò có asset.view_all; Nhân viên thì không
        for role, expected in (("admin", 200), ("infra", 200), ("manager", 200), ("helpdesk", 200),
                               ("auditor", 200), ("enduser", 403)):
            client = self.client(role)
            self.assertEqual(client.call("GET", "/api/agents")[0], expected, role)
            self.assertEqual(client.call("GET", f"/api/agents/{machines['admin'].id}")[0], expected, role)
        self.assertEqual(Client(self.server).call("GET", "/api/agents")[0], 401)

        # Mã kết nạp, thu hồi, xóa agent: agent.manage
        for role, expected in (("admin", 200), ("infra", 200), ("manager", 403), ("helpdesk", 403),
                               ("auditor", 403), ("enduser", 403)):
            self.assertEqual(self.client(role).call("GET", "/api/enrollment-codes")[0], expected, role)

        # Gắn và bỏ gắn: agent.link
        for role, allowed in (("admin", True), ("infra", True), ("manager", True), ("helpdesk", False),
                              ("auditor", False), ("enduser", False)):
            client, machine = self.client(role), machines[role]
            status, _ = client.call("POST", f"/api/agents/{machine.id}/link", {"asset_tag": asset["asset_tag"]})
            self.assertEqual(status, 200 if allowed else 403, role)
            status, _ = client.call("POST", f"/api/agents/{machine.id}/unlink")
            self.assertEqual(status, 200 if allowed else 403, role)
            self.assertIsNone(self.agent(machine)["asset"], role)
            if allowed and role != "admin":
                self.assert_pending(machine, f"Người Thử đã bỏ gắn khỏi tài sản {asset['asset_tag']}.")
            elif not allowed:
                self.assert_pending(machine, NO_MATCH)

        # Tạo tài sản từ máy chờ: asset.write
        for role, allowed in (("admin", True), ("manager", True), ("infra", False), ("helpdesk", False),
                              ("auditor", False), ("enduser", False)):
            status, _ = self.client(role).call("POST", f"/api/agents/{machines[role].id}/asset")
            self.assertEqual(status, 201 if allowed else 403, role)
            self.assertEqual(self.agent(machines[role])["asset"] is not None, allowed, role)

        # Thu hồi: agent.manage
        for role, expected in (("manager", 403), ("helpdesk", 403), ("auditor", 403), ("enduser", 403), ("infra", 200)):
            status, _ = self.client(role).call("POST", f"/api/agents/{machines['helpdesk'].id}/revoke")
            self.assertEqual(status, expected, role)


if __name__ == "__main__":
    unittest.main()
