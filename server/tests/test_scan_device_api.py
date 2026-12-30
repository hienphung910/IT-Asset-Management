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

from sqlalchemy import select, update

from app.models import Asset, CustodyLog, ScanDevice, ScanResult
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
        self.assertEqual(set(after.values()), {None})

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

        reason = f"{actor['full_name']} đã bỏ gắn khỏi tài sản {asset.asset_tag}." + scan_merge.HELD
        self.assertEqual((data["state"], data["asset"], data["pending_reason"]), ("pending", None, reason))
        self.assert_pending(1, reason)
        self.assertEqual(set(self.snapshot(asset, TECHNICAL).values()), {None})
        self.assertEqual(self.asset_software(asset), [])
        self.assertEqual(self.snapshot(asset, MANAGED), before)
        self.assertEqual(self.custody(asset.id)[-1], (
            "scan_unlink", actor["id"],
            f"Bỏ gắn thiết bị {host} do quét mạng phát hiện, xóa dữ liệu kỹ thuật do quét mạng ghi"))

        # Phiên sau: serial vẫn khớp, nhưng người đã bỏ gắn thì máy không tự gắn lại, câu lý do giữ nguyên
        self.scan(1)
        self.assert_pending(1, reason)
        self.assertEqual(set(self.snapshot(asset, TECHNICAL).values()), {None})

        # Người gắn lại bằng tay: hết giữ, dữ liệu đã lưu của thiết bị được chép lại ngay
        self.ok(self.link(device.id, asset.asset_tag))
        self.assert_linked(1, asset, "manual")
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
        self.assertEqual(set(self.snapshot(asset, TECHNICAL).values()), {None})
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
        # Máy chỉ quét nông: tài sản chỉ nhận thời điểm thấy, kể cả MAC cũng chưa ghi
        technical = self.snapshot(named, TECHNICAL)
        self.assertIsNotNone(technical.pop("last_seen"))
        self.assertIsNotNone(technical.pop("first_seen"))
        self.assertEqual(set(technical.values()), {None})
        self.assertEqual(self.custody(named.id)[0][2], f"Tạo từ thiết bị {host} do quét mạng phát hiện")

        self.assertEqual(self.refused(self.create(self.device_at(3).id), 409),
                         "Thiết bị này chưa quét sâu được và chưa biết địa chỉ MAC nên chưa đủ căn cứ để tạo "
                         "tài sản. Quét sâu được máy này, hoặc gắn bằng tay vào tài sản có sẵn.")
        self.assertEqual(self.fresh().query(Asset).count(), count + 2)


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
        seen = "\n".join(Client.seen[start:])
        self.assertGreater(len(seen), 200)
        self.assertNotIn(MARK, seen)
        self.assertNotIn("v1:", seen)
