"""Kiểm tra API thiết bị quét (NV-1.1.3, đợt 2): gắn bằng tay, bỏ gắn, tạo tài sản.

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_scan_device_api -v

Hai nửa dùng chung MỘT database:
- máy chủ thật (uvicorn, app.main:app, bộ lập lịch tắt) nhận mọi lời gọi API, kể cả báo cáo của
  máy trạm giả (api_harness.AgentMachine), nên MAC trên tài sản là do đúng đường của agent ghi;
- phiên quét chạy ngay trong tiến trình test bằng `Runner` với bộ dò và bộ kết nối giả của
  tests/test_scan_runs.py, nên không test nào gửi một gói tin ra ngoài 127.0.0.1 (chỉ có lời gọi
  HTTP tới máy chủ thử).

Serial, MAC, tên máy đều ngẫu nhiên, nên chạy lại trên cùng một database (MySQL qua
ITAM_TEST_DATABASE_URL) vẫn được.
"""
import os
from datetime import datetime, timedelta

from sqlalchemy import func, select, update

from app.models import Asset, CustodyLog, ScanDevice, ScanDevicePending, ScanDeviceSshKeySeen, ScanResult
from app.services import scan_merge
from tests import test_scan_merge as merge_base
from tests import test_scan_runs as base
from tests.api_harness import ADMIN_PASSWORD, AgentMachine, Client, Server, register_users
from tests.test_scan_merge import MANAGED, TECHNICAL, serial
from tests.test_scan_runs import MARK, rand, rand_mac

ROLES = ("infra", "manager", "helpdesk", "auditor", "enduser")


class ApiTestCase(merge_base.MergeTestCase):
    """Khung chung: database và `Runner` của lớp dịch vụ, cộng một máy chủ thật trên cùng database."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = None
        try:
            url = os.environ.get("ITAM_TEST_DATABASE_URL") or f"sqlite:///{cls.tmp.name}/service.db"
            cls.server = Server(url, base.SECRET_KEY)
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
            cls.server = None
        super().tearDownClass()

    # ---------- tiện ích ----------

    def client(self, role: str) -> Client:
        return self.admin if role == "admin" else self.users[role][1]

    def user_id(self, role: str) -> int:
        if role == "admin":
            return self.ok(self.admin.call("GET", "/api/auth/me"))["id"]
        return self.users[role][0]

    def ok(self, result, expected: int = 200):
        status, data = result
        self.assertEqual(status, expected, data)
        return data

    def refused(self, result, expected: int) -> str:
        """Lời gọi bị từ chối với đúng mã; trả về câu thông báo."""
        status, data = result
        self.assertEqual(status, expected, data)
        detail = data["detail"]
        return detail["message"] if isinstance(detail, dict) else detail

    def api_asset(self, **fields) -> Asset:
        """Tài sản tạo qua API (có dòng custody_log `create`), trả về dòng ORM."""
        fields.setdefault("name", "Máy thử " + rand())
        data = self.ok(self.admin.call("POST", "/api/assets", fields), 201)
        return self.fresh().get(Asset, data["id"])

    def pending(self, *lasts: int) -> list[int]:
        """Mỗi địa chỉ một máy chỉ dò được, không MAC: thiết bị chờ xác nhận, không bao giờ tự gắn."""
        for last in lasts:
            self.shallow_host(last)
        self.scan(*lasts)
        return [self.device_at(last).id for last in lasts]

    def link(self, device_or_id, tag: str | None = None, role: str = "admin"):
        """Không có `tag`: dòng scan_device_link (như lớp cha). Có `tag`: gọi API gắn bằng tay."""
        if tag is None:
            return super().link(device_or_id)
        return self.client(role).call("POST", f"/api/scan-devices/{device_or_id}/link", {"asset_tag": tag})

    def unlink(self, device_id: int, role: str = "admin"):
        return self.client(role).call("POST", f"/api/scan-devices/{device_id}/unlink")

    def create(self, device_id: int, role: str = "admin"):
        return self.client(role).call("POST", f"/api/scan-devices/{device_id}/asset")

    def assert_no_hold_field(self, data: dict):
        """Trạng thái "đang giữ" không lộ ra ở response: không có khóa nào nói về nó."""
        self.assertEqual([key for key in data if "hold" in key or "held" in key], [], data)

    def assert_blank(self, values: dict):
        self.assertEqual(values, dict.fromkeys(values))

    def custody(self, asset_id: int) -> list[tuple]:
        rows = self.fresh().scalars(select(CustodyLog).where(CustodyLog.asset_id == asset_id)
                                    .order_by(CustodyLog.id)).all()
        return [(row.action, row.actor_id, row.note) for row in rows]


# ============================== MAC do agent thật ghi ==============================

class RealAgentMacTests(ApiTestCase):

    def test_mac_written_by_a_real_agent_report_links_a_shallow_scan(self):
        """Chuẩn hóa MAC của hai nguồn phải gặp nhau: báo cáo của agent đi qua API ghi MAC vào tài
        sản, kết quả quét nông với cùng MAC (viết kiểu khác) tự gắn vào đúng tài sản đó."""
        sn, mac, host = serial(), rand_mac(), "may-" + rand()
        asset = self.api_asset(serial_number=sn)
        machine = AgentMachine(self.server, self.code, hostname=host)
        raw = mac.replace(":", "-").upper()  # kiểu Windows: AA-BB-CC-DD-EE-FF
        self.ok(machine.report(hostname=host, serial_number=sn, mac_address=raw,
                               nics=[{"name": "Ethernet", "mac": raw, "ipv4": ["10.9.9.9"]}]))
        agent = self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))
        self.assertEqual((agent["asset"]["id"], agent["matched_by"]), (asset.id, "serial"))
        stored = self.ok(self.admin.call("GET", f"/api/assets/{asset.id}/inventory"))["mac_address"]
        self.assertEqual(stored, mac)  # chính máy chủ chuẩn hóa, test không tự ghi cột này
        before = self.snapshot(asset)

        self.shallow_host(1, mac=mac.upper())                # cùng MAC, viết hoa có dấu hai chấm
        self.shallow_host(2, hostname=host)                  # cùng tên máy (DNS ngược), không MAC
        self.shallow_host(3, mac=rand_mac(), hostname=host)  # cùng tên máy, MAC khác
        self.scan(1, 2, 3)

        # Tài sản đang gắn một agent không phải là xung đột
        self.assert_linked(1, asset, "mac")
        self.assert_pending(2, scan_merge.NO_MAC)
        self.assert_pending(3, scan_merge.SHALLOW_NO_MATCH)
        # Tài sản có agent: lần quét chỉ đẩy last_seen, không đổi gì khác và không ghi nhật ký
        after = self.snapshot(asset)
        self.assertGreaterEqual(after.pop("last_seen"), before.pop("last_seen"))
        self.assertEqual(after, before)
        self.assertEqual([action for action, _, _ in self.custody(asset.id)], ["create"])


# ============================== Gắn bằng tay ==============================

class ManualLinkTests(ApiTestCase):

    def test_link_writes_the_link_and_a_custody_log(self):
        asset = self.api_asset()
        (device_id,) = self.pending(1)
        before = self.snapshot(asset, MANAGED)

        data = self.ok(self.link(device_id, asset.asset_tag.lower(), "manager"))  # mã không phân biệt hoa thường

        self.assertEqual((data["state"], data["matched_by"], data["pending_reason"]), ("linked", "manual", None))
        self.assertEqual(data["asset"], {"id": asset.id, "asset_tag": asset.asset_tag, "name": asset.name})
        device = self.assert_linked(1, asset, "manual")
        self.assertEqual(device.id, device_id)
        self.assertEqual(self.custody(asset.id)[-1],
                         ("scan_link", self.user_id("manager"), f"Gắn với thiết bị {self.ip(1)} do quét mạng phát hiện"))
        self.assertEqual(self.snapshot(asset, MANAGED), before)
        # Thiết bị chỉ dò được: tài sản chỉ nhận thời điểm thấy
        after = self.snapshot(asset, TECHNICAL)
        self.assertIsNotNone(after.pop("last_seen"))
        self.assertIsNotNone(after.pop("first_seen"))
        self.assert_blank(after)

    def test_link_copies_stored_deep_data_to_an_asset_without_agent(self):
        asset = self.api_asset()
        host = "may-" + rand()
        self.deep_host(1, mac=rand_mac(), hostname=host, serial_number=serial(), os_name="Ubuntu 24.04",
                       software=[{"name": "bash", "version": "5.2"}])
        self.scan(1)
        device = self.assert_pending(1, "Không khớp tài sản nào đã có.")

        self.ok(self.link(device.id, asset.asset_tag))

        after = self.snapshot(asset)
        self.assertEqual((after["hostname"], after["os_name"], after["ip_address"]), (host, "Ubuntu 24.04", self.ip(1)))
        self.assertIsNone(after["serial_number"])  # serial do người quản lý ghi, quét không đụng tới
        self.assertEqual([(name, version) for _, name, version in self.asset_software(asset)], [("bash", "5.2")])

    def test_link_to_an_asset_with_an_agent_keeps_the_agent_data_and_its_last_seen(self):
        sn, host = serial(), "may-" + rand()
        asset = self.api_asset(serial_number=sn)
        self.deep_host(1, mac=rand_mac(), hostname="ten-khac-" + rand(), os_name="Hệ điều hành do quét báo")
        self.scan(1)
        device = self.device_at(1)
        # Lần thấy của thiết bị cũ hơn báo cáo của agent
        self.db.execute(update(ScanResult).where(ScanResult.device_id == device.id)
                        .values(scanned_at=datetime.now().replace(microsecond=0) - timedelta(hours=3)))
        self.db.commit()
        machine = AgentMachine(self.server, self.code, hostname=host)
        self.ok(machine.report(hostname=host, serial_number=sn, os_name="Hệ điều hành do agent báo"))
        before = self.snapshot(asset)
        self.assertEqual(before["hostname"], host)

        self.ok(self.link(device.id, asset.asset_tag, "infra"))

        self.assert_linked(1, asset, "manual")
        self.assertEqual(self.snapshot(asset), before)  # agent thắng; last_seen không lùi về 3 giờ trước

    def test_link_refusals(self):
        asset, taken = self.api_asset(), self.api_asset()
        first, second, third = self.pending(1, 2, 3)
        self.ok(self.link(first, taken.asset_tag))

        # Tài sản đang gắn một thiết bị quét khác: nêu tên thiết bị đó, đánh dấu ô mã tài sản
        status, data = self.link(second, taken.asset_tag)
        self.assertEqual(status, 409, data)
        self.assertEqual(data["detail"], {
            "message": f"Tài sản {taken.asset_tag} đang gắn với thiết bị quét khác ({self.ip(1)}). "
                       "Bỏ gắn thiết bị quét đó trước.",
            "field": "asset_tag"})
        # Thiết bị đã gắn rồi
        self.assertEqual(self.refused(self.link(first, asset.asset_tag), 409),
                         f"Thiết bị này đã gắn với tài sản {taken.asset_tag}.")
        # Mã tài sản không có, thiết bị không có
        status, data = self.link(second, "KHONG-CO-" + rand())
        self.assertEqual((status, data["detail"]["field"]), (404, "asset_tag"))
        self.assertEqual(self.refused(self.link(10 ** 9, asset.asset_tag), 404), "Không tìm thấy thiết bị này.")
        # Không lần từ chối nào để lại dấu vết
        self.assertIsNone(self.link(self.fresh().get(ScanDevice, second)))
        self.assertEqual([action for action, _, _ in self.custody(asset.id)], ["create"])
        self.assertEqual([action for action, _, _ in self.custody(taken.id)],
                         ["create", "scan_link"])
        self.ok(self.link(third, asset.asset_tag))

    def test_permissions_by_role(self):
        """Gắn và bỏ gắn cần agent.link (admin, infra, manager); tạo tài sản cần asset.write
        (admin, manager). Vai trò Nhân viên không gọi được route nào."""
        lasts = list(range(1, 7))
        devices = dict(zip(("admin", *ROLES), self.pending(*lasts)))
        for role, device_id in devices.items():
            asset = self.api_asset()
            allowed = role in ("admin", "infra", "manager")
            with self.subTest(route="link", role=role):
                status, _ = self.link(device_id, asset.asset_tag, role)
                self.assertEqual(status, 200 if allowed else 403)
            if not allowed:
                self.ok(self.link(device_id, asset.asset_tag))
            with self.subTest(route="unlink", role=role):
                status, _ = self.unlink(device_id, role)
                self.assertEqual(status, 200 if allowed else 403)
                self.assertEqual(self.link(self.fresh().get(ScanDevice, device_id)) is None, allowed)

        lasts = list(range(11, 17))
        for last in lasts:
            self.shallow_host(last, mac=rand_mac())
        self.scan(*lasts)
        for role, last in zip(("admin", *ROLES), lasts):
            with self.subTest(route="asset", role=role):
                status, _ = self.create(self.device_at(last).id, role)
                self.assertEqual(status, 201 if role in ("admin", "manager") else 403)


# ============================== Bỏ gắn ==============================

class UnlinkTests(ApiTestCase):

    def deep_linked(self, last: int, **asset_fields):
        """Một tài sản không agent đang gắn (tự động, theo serial) một thiết bị quét sâu."""
        sn, host = serial(), "may-" + rand()
        asset = self.api_asset(serial_number=sn, **asset_fields)
        self.deep_host(last, mac=rand_mac(), hostname=host, serial_number=sn, os_name="Ubuntu 24.04",
                       software=[{"name": "bash", "version": "5.2"}])
        self.scan(last)
        device = self.assert_linked(last, asset, "serial")
        return asset, device, host

    def test_unlink_clears_scan_data_and_holds_the_device(self):
        asset, device, host = self.deep_linked(1)
        self.assertEqual(self.snapshot(asset)["hostname"], host)
        before = self.snapshot(asset, MANAGED)
        actor = self.ok(self.client("manager").call("GET", "/api/auth/me"))

        data = self.ok(self.unlink(device.id, "manager"))

        reason = f"{actor['full_name']} đã bỏ gắn khỏi tài sản {asset.asset_tag}." + scan_merge.HELD_NOTE
        self.assertEqual((data["state"], data["asset"], data["pending_reason"]), ("pending", None, reason))
        self.assert_pending(1, reason)
        self.assertTrue(self.held(device))
        self.assert_no_hold_field(data)
        self.assert_no_hold_field(self.ok(self.admin.call("GET", f"/api/scan-devices/{device.id}")))
        self.assert_blank(self.snapshot(asset, TECHNICAL))
        self.assertEqual(self.asset_software(asset), [])
        self.assertEqual(self.snapshot(asset, MANAGED), before)
        self.assertEqual(self.custody(asset.id)[-1], (
            "scan_unlink", actor["id"],
            f"Bỏ gắn thiết bị {host} do quét mạng phát hiện, xóa dữ liệu kỹ thuật do quét mạng ghi"))

        # Phiên sau: serial vẫn khớp, nhưng người đã bỏ gắn thì máy không tự gắn lại, câu lý do giữ nguyên
        self.scan(1)
        self.assert_pending(1, reason)
        self.assert_blank(self.snapshot(asset, TECHNICAL))

        # Trạng thái giữ không nằm ở câu chữ: câu lý do bị đổi thành câu khác thì vẫn không gắn lại
        self.db.execute(update(ScanDevicePending).where(ScanDevicePending.device_id == device.id)
                        .values(reason="Một câu lý do khác."))
        self.db.commit()
        self.scan(1)
        self.assert_pending(1, "Một câu lý do khác.")
        self.assertTrue(self.held(device))

        # Người gắn lại bằng tay: hết giữ, dữ liệu đã lưu của thiết bị được chép lại ngay
        self.ok(self.link(device.id, asset.asset_tag))
        self.assert_linked(1, asset, "manual")  # kèm khẳng định: dòng hold đã bị xóa
        self.assertEqual(self.snapshot(asset)["hostname"], host)
        self.scan(1)
        self.assert_linked(1, asset, "manual")
        self.assertEqual([action for action, _, _ in self.custody(asset.id)], ["create", "scan_unlink", "scan_link"])

    def test_unlink_keeps_the_data_when_the_asset_has_an_agent(self):
        sn, host = serial(), "may-" + rand()
        asset = self.api_asset(serial_number=sn)
        machine = AgentMachine(self.server, self.code, hostname=host)
        self.ok(machine.report(hostname=host, serial_number=sn, os_name="Hệ điều hành do agent báo",
                               software=[{"name": "agent-only", "version": "1"}]))
        self.deep_host(1, mac=rand_mac(), hostname="ten-khac-" + rand(), serial_number=sn)
        self.scan(1)
        device = self.assert_linked(1, asset, "serial")
        before = self.snapshot(asset)

        self.ok(self.unlink(device.id, "infra"))

        self.assertEqual(self.snapshot(asset), before)  # dữ liệu là của agent: giữ nguyên
        self.assertEqual([name for _, name, _ in self.asset_software(asset)], ["agent-only"])
        self.assertEqual(self.custody(asset.id)[-1][::2],
                         ("scan_unlink", f"Bỏ gắn thiết bị {device.hostname} do quét mạng phát hiện"))

    def test_unlink_of_a_device_never_scanned_deep_keeps_the_data(self):
        """Thiết bị chỉ quét nông chưa từng ghi dữ liệu kỹ thuật nào: dữ liệu trên tài sản (ở đây do
        một agent đã thu hồi để lại) không phải của nó."""
        sn, mac, host = serial(), rand_mac(), "may-" + rand()
        asset = self.api_asset(serial_number=sn)
        machine = AgentMachine(self.server, self.code, hostname=host)
        self.ok(machine.report(hostname=host, serial_number=sn, mac_address=mac))
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        self.shallow_host(1, mac=mac)
        self.scan(1)
        device = self.assert_linked(1, asset, "mac")
        before = self.snapshot(asset)

        self.ok(self.unlink(device.id))

        self.assertEqual(self.snapshot(asset), before)
        self.assertEqual(self.custody(asset.id)[-1][2], f"Bỏ gắn thiết bị {self.ip(1)} do quét mạng phát hiện")
        # MAC vẫn khớp, nhưng thiết bị đang được giữ: không tự gắn lại
        self.scan(1)
        self.assertIsNone(self.link(self.device_at(1)))

    def test_creating_an_asset_from_a_held_device_releases_it(self):
        asset, device, host = self.deep_linked(1)
        self.ok(self.unlink(device.id))
        self.assertTrue(self.held(device))
        # Serial của máy đang thuộc tài sản cũ nên chưa tạo được: thiết bị vẫn chờ và vẫn được giữ
        self.refused(self.create(device.id), 409)
        self.assertTrue(self.held(device))

        self.ok(self.admin.call("PUT", f"/api/assets/{asset.id}", {"name": asset.name, "serial_number": serial()}))
        created = self.ok(self.create(device.id), 201)
        self.assertEqual(created["matched_by"], "created")
        self.assertFalse(self.held(device))
        self.assertNotEqual(created["asset"]["id"], asset.id)
        self.scan(1)
        self.assert_linked(1, self.fresh().get(Asset, created["asset"]["id"]), "created")

    def test_unlink_of_a_pending_device_is_refused(self):
        (device_id,) = self.pending(1)
        self.assertEqual(self.refused(self.unlink(device_id), 409), "Thiết bị này chưa gắn với tài sản nào.")
        self.assertEqual(self.refused(self.unlink(10 ** 9), 404), "Không tìm thấy thiết bị này.")

    def test_agent_unlink_then_a_deep_scan_writes_again(self):
        """Chuỗi: tài sản gắn cả agent lẫn thiết bị quét. Bỏ gắn agent xóa dữ liệu kỹ thuật (hành vi
        cũ của agent, giữ nguyên); thiết bị quét vẫn gắn, nên lần quét sâu kế tiếp ghi lại dữ liệu."""
        sn, agent_host, scan_host = serial(), "agent-" + rand(), "quet-" + rand()
        asset = self.api_asset(serial_number=sn)
        machine = AgentMachine(self.server, self.code, hostname=agent_host)
        self.ok(machine.report(hostname=agent_host, serial_number=sn, os_name="Hệ điều hành do agent báo"))
        self.deep_host(1, mac=rand_mac(), hostname=scan_host, serial_number=sn, os_name="Hệ điều hành do quét báo",
                       software=[{"name": "bash", "version": "5.2"}])
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        self.assertEqual(self.snapshot(asset)["hostname"], agent_host)  # agent thắng

        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/unlink"))
        self.assert_blank(self.snapshot(asset, TECHNICAL))
        self.assert_linked(1, asset, "serial")  # bỏ gắn agent không đụng tới thiết bị quét

        self.scan(1)
        after = self.snapshot(asset)
        self.assertEqual((after["hostname"], after["os_name"]), (scan_host, "Hệ điều hành do quét báo"))
        self.assertEqual([name for _, name, _ in self.asset_software(asset)], ["bash"])
        self.assertEqual([action for action, _, _ in self.custody(asset.id)], ["create", "agent_unlink"])


# ============================== Tạo tài sản ==============================

class CreateAssetTests(ApiTestCase):

    def test_create_from_a_deep_device(self):
        sn, host, mac = serial(), "may-" + rand(), rand_mac()
        maker, model = "Hãng " + rand(), "Model " + rand()
        self.deep_host(1, mac=mac, hostname=host, serial_number=sn, manufacturer=maker, model=model,
                       os_name="Ubuntu 24.04", software=[{"name": "bash", "version": "5.2"}])
        self.scan(1)
        device = self.assert_pending(1, "Không khớp tài sản nào đã có.")

        data = self.ok(self.create(device.id, "manager"), 201)

        self.assertEqual((data["state"], data["matched_by"]), ("linked", "created"))
        asset = self.fresh().get(Asset, data["asset"]["id"])
        self.assert_linked(1, asset, "created")
        self.assertEqual((asset.name, asset.serial_number, asset.manufacturer, asset.model, asset.status),
                         (f"{maker} {model}", sn, maker, model, "ready"))
        self.assertRegex(asset.asset_tag, r"^TS-\d{6}$")
        self.assertEqual((asset.hostname, asset.mac_address, asset.os_name, asset.ip_address),
                         (host, mac, "Ubuntu 24.04", self.ip(1)))
        self.assertEqual([name for _, name, _ in self.asset_software(asset)], ["bash"])
        self.assertEqual(self.custody(asset.id), [
            ("create", self.user_id("manager"), f"Tạo từ thiết bị {host} do quét mạng phát hiện")])
        # Tạo lần nữa: thiết bị đã gắn
        self.assertEqual(self.refused(self.create(device.id), 409),
                         f"Thiết bị này đã gắn với tài sản {asset.asset_tag}.")

    def test_default_maker_values_are_not_saved(self):
        self.deep_host(1, mac=rand_mac(), hostname=None, manufacturer="To Be Filled By O.E.M.", model="Default string",
                       serial_number="0000000", os_name="Ubuntu 24.04")
        self.scan(1)
        asset = self.fresh().get(Asset, self.ok(self.create(self.device_at(1).id), 201)["asset"]["id"])
        self.assertEqual((asset.name, asset.serial_number, asset.manufacturer, asset.model),
                         (f"Thiết bị tại {self.ip(1)}", None, None, None))

    def test_serial_of_an_existing_asset_is_refused(self):
        sn = serial()
        self.deep_host(1, mac=rand_mac(), serial_number=sn, os_name="Ubuntu 24.04")
        self.scan(1)
        device = self.device_at(1)
        # Tài sản mang serial đó xuất hiện sau lần quét (nếu có trước thì thiết bị đã tự gắn)
        asset = self.api_asset(serial_number=sn.lower())
        count = self.fresh().query(Asset).count()

        self.assertEqual(self.refused(self.create(device.id), 409),
                         f"Serial {sn} đã thuộc về tài sản {asset.asset_tag}. "
                         "Gắn thiết bị vào tài sản đó thay vì tạo tài sản mới.")
        self.assertEqual(self.fresh().query(Asset).count(), count)
        self.assertIsNone(self.link(self.device_at(1)))

    def test_create_from_a_shallow_device_needs_a_mac(self):
        host = "may-in-" + rand()
        self.shallow_host(1, mac=rand_mac(), hostname=host)
        self.shallow_host(2, mac=rand_mac())
        self.shallow_host(3, hostname="khong-mac-" + rand())
        self.scan(1, 2, 3)
        count = self.fresh().query(Asset).count()

        named = self.fresh().get(Asset, self.ok(self.create(self.device_at(1).id), 201)["asset"]["id"])
        by_ip = self.fresh().get(Asset, self.ok(self.create(self.device_at(2).id), 201)["asset"]["id"])
        self.assertEqual((named.name, by_ip.name), (host, f"Thiết bị tại {self.ip(2)}"))
        # Máy chỉ quét nông: tài sản nhận thời điểm thấy và địa chỉ MAC của thiết bị, không gì khác
        technical = self.snapshot(named, TECHNICAL)
        self.assertIsNotNone(technical.pop("last_seen"))
        self.assertIsNotNone(technical.pop("first_seen"))
        self.assertEqual(technical.pop("mac_address"), self.device_at(1).mac_address)
        self.assert_blank(technical)
        self.assertEqual(self.custody(named.id)[0][2], f"Tạo từ thiết bị {host} do quét mạng phát hiện")

        self.assertEqual(self.refused(self.create(self.device_at(3).id), 409),
                         "Thiết bị này chưa quét sâu được và chưa biết địa chỉ MAC nên chưa đủ căn cứ để tạo "
                         "tài sản. Quét sâu được máy này, hoặc gắn bằng tay vào tài sản có sẵn.")
        self.assertEqual(self.fresh().query(Asset).count(), count + 2)


# ============================== MAC của thiết bị chỉ quét nông ==============================

class ShallowMacTests(ApiTestCase):
    """Một NGƯỜI tạo tài sản từ, hoặc gắn bằng tay, một thiết bị chưa quét sâu được nhưng đã biết
    MAC: tài sản (không agent, chưa có MAC) nhận MAC của thiết bị, để agent cài sau trên chính máy
    đó tự gắn vào đúng tài sản. Bỏ gắn thì MAC đó được xóa."""

    UNLINK_MAC = "Bỏ gắn thiết bị {} do quét mạng phát hiện, xóa địa chỉ MAC của thiết bị khỏi tài sản"
    UNLINK = "Bỏ gắn thiết bị {} do quét mạng phát hiện"

    def shallow_pending(self, last: int, mac: str | None) -> ScanDevice:
        self.shallow_host(last, mac=mac.upper() if mac else None)  # máy trả lời viết hoa: lưu ở dạng chuẩn
        self.scan(last)
        return self.assert_pending(last, scan_merge.SHALLOW_NO_MATCH if mac else scan_merge.NO_MAC)

    def only_mac_and_sightings(self, asset: Asset, mac: str | None) -> None:
        technical = self.snapshot(asset, TECHNICAL)
        self.assertIsNotNone(technical.pop("first_seen"))
        self.assertIsNotNone(technical.pop("last_seen"))
        self.assertEqual(technical.pop("mac_address"), mac)
        self.assert_blank(technical)

    def test_created_asset_takes_the_mac_and_a_later_real_agent_links_to_it(self):
        mac, host = rand_mac(), "may-" + rand()
        device = self.shallow_pending(1, mac)
        created = self.ok(self.create(device.id, "manager"), 201)
        asset = self.fresh().get(Asset, created["asset"]["id"])
        self.only_mac_and_sightings(asset, mac)
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/assets/{asset.id}/inventory"))["mac_address"], mac)
        self.assertEqual([action for action, _, _ in self.custody(asset.id)], ["create"])

        # Agent thật cài sau trên chính máy đó: báo cáo qua API, card mạng mang đúng MAC ấy (viết
        # kiểu Windows), không serial nào khớp. Agent tự gắn theo MAC, không thành máy chờ.
        machine = AgentMachine(self.server, self.code, hostname=host)
        raw = mac.replace(":", "-").upper()
        self.ok(machine.report(hostname=host, serial_number=serial(), os_name="Windows 11", mac_address=raw,
                               nics=[{"name": "Wi-Fi", "mac": rand_mac(), "ipv4": []},
                                     {"name": "Ethernet", "mac": raw, "ipv4": ["10.9.9.9"]}]))
        agent = self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))
        self.assertEqual((agent["asset"]["id"], agent["matched_by"], agent["pending_reason"]), (asset.id, "mac", None))
        after = self.snapshot(asset)
        self.assertEqual((after["hostname"], after["os_name"], after["mac_address"]), (host, "Windows 11", mac))
        self.assert_linked(1, asset, "created")  # tài sản gắn cả hai nguồn

        # Tài sản đã có agent: bỏ gắn thiết bị quét không xóa gì, dữ liệu là của agent
        before = self.snapshot(asset)
        self.ok(self.unlink(device.id))
        self.assertEqual(self.snapshot(asset), before)
        self.assertEqual(self.custody(asset.id)[-1][2], self.UNLINK.format(self.ip(1)))

    def test_manual_link_writes_the_mac_to_an_asset_without_one(self):
        mac = rand_mac()
        asset = self.api_asset()
        device = self.shallow_pending(1, mac)
        before = self.snapshot(asset, MANAGED)

        self.ok(self.link(device.id, asset.asset_tag, "manager"))

        self.assert_linked(1, asset, "manual")
        self.only_mac_and_sightings(asset, mac)
        self.assertEqual(self.snapshot(asset, MANAGED), before)
        # Phiên sau thấy lại máy: không đổi gì ngoài thời điểm thấy
        self.scan(1)
        self.only_mac_and_sightings(asset, mac)

        self.ok(self.unlink(device.id, "manager"))
        self.only_mac_and_sightings(asset, None)  # MAC được xóa, thời điểm thấy giữ như quy tắc cũ
        self.assertEqual(self.custody(asset.id)[-2:], [
            ("scan_link", self.user_id("manager"), f"Gắn với thiết bị {self.ip(1)} do quét mạng phát hiện"),
            ("scan_unlink", self.user_id("manager"), self.UNLINK_MAC.format(self.ip(1)))])

    def test_unlink_of_a_created_asset_removes_the_mac(self):
        mac = rand_mac()
        device = self.shallow_pending(1, mac)
        asset = self.fresh().get(Asset, self.ok(self.create(device.id), 201)["asset"]["id"])
        self.only_mac_and_sightings(asset, mac)

        self.ok(self.unlink(device.id))

        self.only_mac_and_sightings(asset, None)
        self.assertEqual(self.custody(asset.id)[-1][2], self.UNLINK_MAC.format(self.ip(1)))
        # Thiết bị đang được giữ và tài sản không còn MAC đó: phiên sau không gắn lại
        self.scan(1)
        self.assertIsNone(self.link(self.device_at(1)))

    def test_manual_link_keeps_another_mac_of_the_asset(self):
        other, mac = rand_mac(), rand_mac()
        asset = self.make_asset(mac_address=other, hostname="ten-da-ghi")
        device = self.shallow_pending(1, mac)

        self.ok(self.link(device.id, asset.asset_tag))
        self.assertEqual(self.snapshot(asset)["mac_address"], other)

        # MAC của tài sản không phải của thiết bị này: bỏ gắn không xóa
        before = self.snapshot(asset)
        self.ok(self.unlink(device.id))
        self.assertEqual(self.snapshot(asset), before)
        self.assertEqual(self.custody(asset.id)[-1][2], self.UNLINK.format(self.ip(1)))

    def test_manual_link_to_an_asset_with_an_agent_writes_no_mac(self):
        sn, host = serial(), "may-" + rand()
        asset = self.api_asset(serial_number=sn)
        machine = AgentMachine(self.server, self.code, hostname=host)
        self.ok(machine.report(hostname=host, serial_number=sn))  # agent không báo MAC nào
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))["asset"]["id"], asset.id)
        device = self.shallow_pending(1, rand_mac())
        before = self.snapshot(asset)
        self.assertIsNone(before["mac_address"])

        self.ok(self.link(device.id, asset.asset_tag))

        after = self.snapshot(asset)
        self.assertGreaterEqual(after.pop("last_seen"), before.pop("last_seen"))
        self.assertEqual(after, before)  # agent thắng: MAC vẫn trống

        self.ok(self.unlink(device.id))
        self.assertEqual(self.custody(asset.id)[-1][2], self.UNLINK.format(self.ip(1)))

    def test_manual_link_of_a_device_without_mac_writes_no_mac(self):
        asset = self.api_asset()
        device = self.shallow_pending(1, None)
        self.ok(self.link(device.id, asset.asset_tag))
        self.only_mac_and_sightings(asset, None)
        self.ok(self.unlink(device.id))
        self.assertEqual(self.custody(asset.id)[-1][2], self.UNLINK.format(self.ip(1)))

    def test_auto_link_by_mac_writes_nothing_and_its_unlink_keeps_the_mac(self):
        mac = rand_mac()
        asset = self.make_asset(mac_address=mac)
        self.shallow_host(1, mac=mac)
        self.scan(1)
        device = self.assert_linked(1, asset, "mac")
        self.only_mac_and_sightings(asset, mac)

        self.ok(self.unlink(device.id))

        self.only_mac_and_sightings(asset, mac)  # lần gắn không phải của người: MAC là của tài sản
        self.assertEqual(self.custody(asset.id)[-1][2], self.UNLINK.format(self.ip(1)))

    def carrying(self, mac: str) -> list[int]:
        """Id của mọi tài sản đang mang địa chỉ MAC này (so không phân biệt hoa thường)."""
        return sorted(self.fresh().scalars(select(Asset.id).where(func.lower(Asset.mac_address) == mac.lower())))

    def auto_linked_then_unlinked(self, last: int, mac: str) -> tuple[Asset, ScanDevice]:
        """Tài sản A mang MAC, thiết bị nông tự gắn vào A theo MAC, rồi một người bỏ gắn: A giữ MAC
        (lần gắn không phải của người), thiết bị về chờ và không tự gắn lại."""
        first = self.make_asset(mac_address=mac)
        self.shallow_host(last, mac=mac)
        self.scan(last)
        device = self.assert_linked(last, first, "mac")
        self.ok(self.unlink(device.id))
        self.assertEqual(self.carrying(mac), [first.id])
        return first, device

    def test_created_asset_takes_no_mac_that_another_asset_carries(self):
        """Thiết bị tự gắn theo MAC vào A, người bỏ gắn rồi tạo tài sản B từ chính thiết bị đó: B
        không nhận MAC, A giữ nguyên, không có hai tài sản cùng MAC. Agent thật cài sau trên máy đó
        vì vậy tự gắn theo MAC vào A, tài sản duy nhất còn mang địa chỉ ấy."""
        mac, host = rand_mac(), "may-" + rand()
        first, device = self.auto_linked_then_unlinked(1, mac)
        before = self.snapshot(first)

        created = self.ok(self.create(device.id, "manager"), 201)

        second = self.fresh().get(Asset, created["asset"]["id"])
        self.assertNotEqual(second.id, first.id)
        self.assert_linked(1, second, "created")
        self.only_mac_and_sightings(second, None)
        self.assertEqual(self.snapshot(first), before)
        self.assertEqual(self.carrying(mac), [first.id])
        self.scan(1)  # phiên sau thấy lại máy: vẫn không ghi MAC
        self.only_mac_and_sightings(second, None)
        self.assertEqual(self.carrying(mac), [first.id])

        machine = AgentMachine(self.server, self.code, hostname=host)
        raw = mac.replace(":", "-").upper()
        self.ok(machine.report(hostname=host, serial_number=serial(), mac_address=raw,
                               nics=[{"name": "Ethernet", "mac": raw, "ipv4": ["10.9.9.9"]}]))
        agent = self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))
        self.assertEqual((agent["asset"]["id"], agent["matched_by"], agent["pending_reason"]), (first.id, "mac", None))
        self.assertEqual(self.carrying(mac), [first.id])

        # Bỏ gắn B: B không mang MAC nào nên không có gì để xóa, và MAC của A không bị đụng tới
        self.ok(self.unlink(device.id))
        self.assertEqual(self.custody(second.id)[-1][2], self.UNLINK.format(self.ip(1)))
        self.assertEqual(self.carrying(mac), [first.id])

    def test_manual_link_writes_no_mac_that_another_asset_carries(self):
        mac = rand_mac()
        first, device = self.auto_linked_then_unlinked(1, mac)
        # MAC của A viết hoa (dữ liệu cũ, nhập ngoài luồng chuẩn hóa): vẫn là cùng một địa chỉ
        db = self.fresh()
        db.get(Asset, first.id).mac_address = mac.upper()
        db.commit()
        before = self.snapshot(first)
        other = self.api_asset()
        managed = self.snapshot(other, MANAGED)

        self.ok(self.link(device.id, other.asset_tag, "manager"))

        self.assert_linked(1, other, "manual")
        self.only_mac_and_sightings(other, None)
        self.assertEqual(self.snapshot(other, MANAGED), managed)
        self.assertEqual(self.snapshot(first), before)
        self.assertEqual(self.carrying(mac), [first.id])
        self.assertEqual(self.custody(other.id)[-1],
                         ("scan_link", self.user_id("manager"), f"Gắn với thiết bị {self.ip(1)} do quét mạng phát hiện"))

        self.ok(self.unlink(device.id, "manager"))
        self.assertEqual(self.custody(other.id)[-1][2], self.UNLINK.format(self.ip(1)))
        self.assertEqual(self.snapshot(first), before)

    def test_unlink_after_the_device_was_scanned_deep_follows_the_deep_rule(self):
        """Gắn tay lúc thiết bị còn nông (tài sản nhận MAC), sau đó quét sâu được: dữ liệu trên tài
        sản là do quét ghi, bỏ gắn xóa toàn bộ theo quy tắc của thiết bị đã quét sâu."""
        mac, host = rand_mac(), "may-" + rand()
        asset = self.api_asset()
        device = self.shallow_pending(1, mac)
        self.ok(self.link(device.id, asset.asset_tag))
        self.only_mac_and_sightings(asset, mac)

        self.deep_host(1, mac=mac, hostname=host, os_name="Ubuntu 24.04")
        self.scan(1)
        self.assert_linked(1, asset, "manual")
        self.assertEqual(self.snapshot(asset)["hostname"], host)

        self.ok(self.unlink(device.id))
        self.assert_blank(self.snapshot(asset, TECHNICAL))
        self.assertEqual(self.custody(asset.id)[-1][2],
                         f"Bỏ gắn thiết bị {host} do quét mạng phát hiện, xóa dữ liệu kỹ thuật do quét mạng ghi")


# ============================== API đọc ==============================

class ReadApiTests(ApiTestCase):

    def devices(self, query: str = "", role: str = "admin") -> dict:
        return self.ok(self.client(role).call("GET", "/api/scan-devices" + query))

    def all_items(self, query: str) -> list[dict]:
        """Đi hết các trang của một bộ lọc (database của lớp test có cả thiết bị của test khác)."""
        items, offset = [], 0
        while True:
            page = self.devices(f"{query}&limit=200&offset={offset}")
            items += page["items"]
            offset += 200
            if offset >= page["total"]:
                return items

    def test_list_shows_state_reason_asset_and_latest_sighting(self):
        sn, host, mac = serial(), "may-" + rand(), rand_mac()
        asset = self.api_asset(serial_number=sn)
        self.deep_host(1, mac=mac, hostname=host, serial_number=sn, os_name="Ubuntu 24.04")
        self.shallow_host(2)
        run_id = self.scan(1, 2)
        linked, waiting = self.device_at(1), self.device_at(2)

        rows = {row["id"]: row for row in self.all_items(f"?q={self.prefix}")}
        self.assertEqual(set(rows), {linked.id, waiting.id})
        self.assertEqual(rows[linked.id], {
            "id": linked.id, "mac_address": mac, "hostname": host, "device_type": "linux",
            "ip_address": self.ip(1), "outcome": "deep", "protocol": "ssh",
            "last_seen": rows[linked.id]["last_seen"], "last_run_id": run_id, "has_deep_data": True,
            "state": "linked", "pending_reason": None, "matched_by": "serial",
            "asset": {"id": asset.id, "asset_tag": asset.asset_tag, "name": asset.name}})
        self.assertIsNotNone(rows[linked.id]["last_seen"])
        row = rows[waiting.id]
        self.assertEqual((row["state"], row["asset"], row["matched_by"], row["pending_reason"], row["outcome"],
                          row["has_deep_data"], row["ip_address"]),
                         ("pending", None, None, scan_merge.NO_MAC, "shallow", False, self.ip(2)))

        # Lọc theo trạng thái, tìm theo tên máy / MAC / IP; % và _ là chữ thường
        self.assertEqual([r["id"] for r in self.all_items(f"?q={self.prefix}&state=linked")], [linked.id])
        self.assertEqual([r["id"] for r in self.all_items(f"?q={self.prefix}&state=pending")], [waiting.id])
        self.assertEqual([r["id"] for r in self.all_items(f"?q={host.upper()}")], [linked.id])
        self.assertEqual([r["id"] for r in self.all_items(f"?q={mac[3:]}")], [linked.id])
        self.assertEqual(self.devices("?q=%25")["total"], 0)
        self.assertEqual(self.devices("?q=_")["total"], 0)
        status, _ = self.admin.call("GET", "/api/scan-devices?state=khac")
        self.assertEqual(status, 422)

    def test_list_counts_and_pagination(self):
        lasts = list(range(1, 6))
        ids = self.pending(*lasts)
        whole = self.devices("?limit=1")
        self.assertEqual(len(whole["items"]), 1)
        counts = whole["counts"]
        self.assertEqual(counts["pending"] + counts["linked"], self.fresh().query(ScanDevice).count())
        self.assertEqual(self.devices("?state=pending&limit=1")["total"], counts["pending"])
        self.assertEqual(self.devices("?state=linked&limit=1")["total"], counts["linked"])
        # Máy vừa thấy gần nhất đứng trước; đi từng trang không lặp, không sót
        seen = []
        for offset in (0, 2, 4):
            page = self.devices(f"?q={self.prefix}&limit=2&offset={offset}")
            self.assertEqual(page["total"], 5)
            seen += [row["id"] for row in page["items"]]
        self.assertEqual(sorted(seen), sorted(ids))
        self.assertEqual(len(set(seen)), 5)
        # Gắn một máy: số đếm đổi theo
        self.ok(self.link(ids[0], self.api_asset().asset_tag))
        after = self.devices("?limit=1")["counts"]
        self.assertEqual((after["pending"], after["linked"]), (counts["pending"] - 1, counts["linked"] + 1))

    def test_detail_and_software(self):
        sn, host, mac = serial(), "may-" + rand(), rand_mac()
        software = [{"name": f"goi-{i:03d}", "version": str(i)} for i in range(7)] + [{"name": "Zsh_100%", "version": None}]
        self.deep_host(1, mac=mac, hostname=host, serial_number=sn, bios_uuid="uuid-" + rand(), manufacturer="Dell Inc.",
                       model="OptiPlex", bios_version="1.2", os_name="Ubuntu 24.04", os_version="24.04", kernel="6.8",
                       cpu_model="Xeon", cpu_cores=4, cpu_threads=8, memory_mb=16000,
                       disks=[{"name": "sda", "model": "SSD", "serial": "D1", "size_gb": 512.0, "kind": "ssd"}],
                       software=software)
        machine = self.net.hosts[self.ip(1)]
        first = self.scan(1)
        second = self.scan(1)
        device = self.device_at(1)

        data = self.ok(self.client("helpdesk").call("GET", f"/api/scan-devices/{device.id}"))

        self.assertEqual({key: data[key] for key in (
            "hostname", "mac_address", "serial_number", "bios_uuid", "manufacturer", "model", "bios_version",
            "os_name", "os_version", "kernel", "cpu_model", "cpu_cores", "cpu_threads", "memory_mb")}, {
            "hostname": host, "mac_address": mac, "serial_number": sn, "bios_uuid": data["bios_uuid"],
            "manufacturer": "Dell Inc.", "model": "OptiPlex", "bios_version": "1.2", "os_name": "Ubuntu 24.04",
            "os_version": "24.04", "kernel": "6.8", "cpu_model": "Xeon", "cpu_cores": 4, "cpu_threads": 8,
            "memory_mb": 16000})
        self.assertEqual(data["disks"], [{"name": "sda", "model": "SSD", "serial": "D1", "size_gb": 512.0, "kind": "ssd"}])
        self.assertEqual(data["nics"], [{"name": "eth0", "mac": mac, "ipv4": [self.ip(1)]}])
        self.assertEqual((data["software_count"], data["seen_total"], data["state"]), (8, 2, "pending"))
        self.assertEqual([(s["run_id"], s["ip_address"], s["outcome"], s["protocol"]) for s in data["seen"]],
                         [(second, self.ip(1), "deep", "ssh"), (first, self.ip(1), "deep", "ssh")])
        self.assertEqual(data["first_seen"], data["seen"][-1]["scanned_at"])
        self.assertFalse({"message", "ssh_key_pending", "ssh_key_approved"} & (set(data) | set(data["seen"][0])))

        page = self.ok(self.admin.call("GET", f"/api/scan-devices/{device.id}/software?limit=3&offset=6"))
        self.assertEqual((page["total"], page["items"]),
                         (8, [{"name": "goi-006", "version": "6"}, {"name": "Zsh_100%", "version": ""}]))
        found = self.ok(self.admin.call("GET", f"/api/scan-devices/{device.id}/software?q=H_100%25"))
        self.assertEqual([s["name"] for s in found["items"]], ["Zsh_100%"])
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/scan-devices/{device.id}/software?q=_"))["total"], 1)
        self.assertEqual(self.refused(self.admin.call("GET", "/api/scan-devices/999999999"), 404),
                         "Không tìm thấy thiết bị này.")
        self.assertEqual(self.refused(self.admin.call("GET", "/api/scan-devices/999999999/software"), 404),
                         "Không tìm thấy thiết bị này.")

        # Máy nay đưa ra một khóa máy chủ SSH chưa duyệt: khóa đó và câu lý do (nêu dấu vân tay)
        # chỉ có ở trang phiên quét (scan.view), không ra ở API thiết bị quét
        machine.host_key = base.KEY_A
        third = self.scan(1)
        self.assertEqual(self.fresh().get(ScanDeviceSshKeySeen, device.id).fingerprint, base.KEY_A)
        self.assertIn(base.KEY_A, str(self.ok(self.admin.call("GET", f"/api/scan-runs/{third}"))))
        detail = self.ok(self.admin.call("GET", f"/api/scan-devices/{device.id}"))
        self.assertEqual((detail["seen_total"], detail["outcome"], detail["has_deep_data"]), (3, "shallow", True))
        for body in (detail, self.devices(f"?q={self.prefix}")):
            self.assertNotIn("SHA256", str(body))

    def test_links_list_names_the_device_of_each_linked_asset(self):
        named, by_ip = self.api_asset(), self.api_asset()
        host = "may-" + rand()
        self.shallow_host(1, hostname=host)
        self.shallow_host(2)
        self.scan(1, 2)
        first, second = self.device_at(1).id, self.device_at(2).id
        self.ok(self.link(first, named.asset_tag))
        self.ok(self.link(second, by_ip.asset_tag))

        links = {row["asset_id"]: row for row in self.ok(self.client("manager").call("GET", "/api/scan-devices/links"))}

        self.assertEqual(links[named.id], {"asset_id": named.id, "device_id": first, "device_name": host})
        self.assertEqual(links[by_ip.id], {"asset_id": by_ip.id, "device_id": second, "device_name": self.ip(2)})

    def test_run_detail_and_asset_inventory_show_the_link(self):
        sn, host = serial(), "may-" + rand()
        asset = self.api_asset(serial_number=sn)
        keys = set(self.ok(self.admin.call("GET", f"/api/assets/{asset.id}/inventory")))
        self.assertIsNone(self.ok(self.admin.call("GET", f"/api/assets/{asset.id}/inventory"))["scan_device"])
        self.deep_host(1, mac=rand_mac(), hostname=host, serial_number=sn, os_name="Ubuntu 24.04")
        self.shallow_host(2)
        run_id = self.scan(1, 2)
        device = self.device_at(1)

        for role in ("admin", "infra", "auditor"):  # ba vai trò có scan.view, đều có asset.view_all
            with self.subTest(role=role):
                run = self.ok(self.client(role).call("GET", f"/api/scan-runs/{run_id}"))
                results = {r["ip_address"]: r for r in run["results"]}
                self.assertEqual((results[self.ip(1)]["link_state"], results[self.ip(1)]["asset"]),
                                 ("linked", {"id": asset.id, "asset_tag": asset.asset_tag, "name": asset.name}))
                self.assertEqual((results[self.ip(2)]["link_state"], results[self.ip(2)]["asset"]), ("pending", None))

        inventory = self.ok(self.client("helpdesk").call("GET", f"/api/assets/{asset.id}/inventory"))
        self.assertEqual(set(inventory), keys)  # không khóa nào cũ bị đổi tên hay mất
        self.assertEqual(inventory["scan_device"], {
            "id": device.id, "hostname": host, "ip_address": self.ip(1), "matched_by": "serial", "outcome": "deep",
            "last_seen": inventory["scan_device"]["last_seen"]})
        self.assertEqual((inventory["hostname"], inventory["agent"]), (host, None))

        # Bỏ gắn: trạng thái ở chi tiết phiên là trạng thái HIỆN TẠI
        self.ok(self.unlink(device.id))
        run = self.ok(self.admin.call("GET", f"/api/scan-runs/{run_id}"))
        self.assertEqual({r["link_state"] for r in run["results"]}, {"pending"})
        self.assertIsNone(self.ok(self.admin.call("GET", f"/api/assets/{asset.id}/inventory"))["scan_device"])

    def test_asset_is_hidden_from_a_viewer_without_view_all(self):
        """Không vai trò nào trong bảng quyền có scan.view mà thiếu asset.view_all, nên nhánh "không
        nêu tài sản" không gọi được qua API bằng sáu vai trò: kiểm thẳng hàm route dùng."""
        asset = self.api_asset()
        (device_id,) = self.pending(1)
        self.ok(self.link(device_id, asset.asset_tag))
        (other_id,) = self.pending(2)
        hidden = scan_merge.result_links(self.fresh(), [device_id, other_id], with_assets=False)
        self.assertEqual(hidden, {device_id: {"link_state": "linked", "asset": None},
                                  other_id: {"link_state": "pending", "asset": None}})
        shown = scan_merge.result_links(self.fresh(), [device_id, other_id], with_assets=True)
        self.assertEqual(shown[device_id]["asset"].id, asset.id)

    def test_read_permissions_by_role(self):
        """Thiết bị quét đọc theo asset.view_all: Quản lý tài sản và Helpdesk xem được dù không có
        scan.view (nên không xem được phiên quét); Nhân viên không gọi được route nào."""
        asset = self.api_asset()
        (device_id,) = self.pending(1)
        self.ok(self.link(device_id, asset.asset_tag))
        run_id = self.fresh().scalar(select(ScanResult.run_id).where(ScanResult.device_id == device_id))
        device_paths = ("/api/scan-devices", "/api/scan-devices/links", f"/api/scan-devices/{device_id}",
                        f"/api/scan-devices/{device_id}/software", f"/api/assets/{asset.id}/inventory")
        for role in ("admin", *ROLES):
            for path in device_paths:
                with self.subTest(role=role, path=path):
                    status, _ = self.client(role).call("GET", path)
                    self.assertEqual(status, 403 if role == "enduser" else 200)
            with self.subTest(role=role, path="scan-runs"):
                status, _ = self.client(role).call("GET", f"/api/scan-runs/{run_id}")
                self.assertEqual(status, 200 if role in ("admin", "infra", "auditor") else 403)
        # Chưa đăng nhập
        for path in device_paths:
            status, _ = Client(self.server).call("GET", path)
            self.assertEqual(status, 401, path)
        for path in ("link", "unlink", "asset"):
            status, _ = Client(self.server).call("POST", f"/api/scan-devices/{device_id}/{path}", {"asset_tag": "x"})
            self.assertEqual(status, 401, path)


# ============================== Không lộ bí mật ==============================

class NoSecretTests(ApiTestCase):

    def test_no_response_contains_the_secret(self):
        asset = self.api_asset()
        self.deep_host(1, mac=rand_mac(), hostname="may-" + rand(), os_name="Ubuntu 24.04")
        self.shallow_host(2)
        self.scan(1, 2)
        start = len(Client.seen)
        first, second = self.device_at(1).id, self.device_at(2).id
        self.ok(self.link(first, asset.asset_tag))
        self.ok(self.unlink(first))
        self.ok(self.create(first), 201)
        self.link(second, "KHONG-CO")
        self.unlink(second)
        self.create(second)
        for path in ("/api/scan-devices?limit=200", "/api/scan-devices/links", f"/api/scan-devices/{first}",
                     f"/api/scan-devices/{second}", f"/api/scan-devices/{first}/software",
                     f"/api/assets/{asset.id}/inventory"):
            self.ok(self.admin.call("GET", path))
        seen = "\n".join(Client.seen[start:])
        self.assertGreater(len(seen), 200)
        self.assertNotIn(MARK, seen)
        self.assertNotIn("v1:", seen)
