"""Kiểm tra lịch sử cài / gỡ phần mềm, danh sách được phép / bị cấm, máy vi phạm và thông báo.

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_software -v

Dùng khung của tests/test_scan_device_api.py: một máy chủ thật nhận lời gọi API và báo cáo của
máy trạm giả, còn phiên quét chạy trong tiến trình test với bộ kết nối giả trên cùng database.
Không test nào gửi gói tin ra ngoài 127.0.0.1.

Tên phần mềm, serial đều ngẫu nhiên và mọi phép đếm đều lọc theo tên của chính test đó, nên chạy
lại trên cùng một database (MySQL qua ITAM_TEST_DATABASE_URL) vẫn được.
"""
import os
from urllib.parse import quote

from sqlalchemy import select

from app.models import AssetSoftwareChange, AuditLog, AuditLogChange, Notification, NotificationRead
from tests.api_harness import USER_PASSWORD, AgentMachine, Client
from tests.test_scan_device_api import ApiTestCase
from tests.test_scan_merge import serial
from tests.test_scan_runs import rand, rand_mac


def app(version: str = "1.0", name: str | None = None) -> dict:
    return {"name": name or "Phần mềm " + rand(), "version": version}


class SoftwareTestCase(ApiTestCase):

    def machine(self, *software, **asset_fields):
        """Một tài sản và một máy trạm giả tự gắn vào nó theo serial ở báo cáo đầu tiên.
        Trả (máy, tài sản dạng dict của API, serial)."""
        sn = serial()
        asset = self.ok(self.admin.call("POST", "/api/assets",
                                        dict({"name": "Máy thử " + rand(), "serial_number": sn}, **asset_fields)), 201)
        machine = AgentMachine(self.server, self.code, hostname="may-" + rand())
        self.report(machine, sn, *software)
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))["asset"]["id"], asset["id"])
        return machine, asset, sn

    def report(self, machine, sn, *software):
        return self.ok(machine.report(serial_number=sn, software=list(software)))

    def changes(self, asset_id: int) -> list[tuple]:
        """Lịch sử của một tài sản qua API, cũ nhất trước: [(tên, phiên bản, cài / gỡ)]."""
        page = self.ok(self.admin.call("GET", f"/api/software-changes?asset_id={asset_id}&limit=200"))
        self.assertEqual(page["total"], len(page["items"]))
        self.assertTrue(all(item["asset"]["id"] == asset_id for item in page["items"]))
        return sorted((item["name"], item["version"], item["action"]) for item in page["items"])

    def classify(self, name: str, policy: str, role: str = "admin"):
        return self.client(role).call("PUT", "/api/software-policies", {"name": name, "policy": policy})

    def ban(self, name: str, role: str = "admin") -> dict:
        return self.ok(self.classify(name, "banned", role))

    def violations(self, text: str, role: str = "admin") -> list[tuple]:
        page = self.ok(self.client(role).call("GET", f"/api/software-violations?q={quote(text)}&limit=200"))
        self.assertEqual(page["total"], len(page["items"]))
        return [(item["asset"]["id"], item["name"], item["version"]) for item in page["items"]]

    def notes(self, text: str, role: str = "admin", *, unread: bool = False) -> list[dict]:
        """Thông báo của một vai trò có chứa `text` (100 thông báo mới nhất)."""
        path = "/api/notifications?limit=100" + ("&unread=true" if unread else "")
        page = self.ok(self.client(role).call("GET", path))
        return [item for item in page["items"] if text in item["message"]]

    def unread(self, role: str = "admin") -> int:
        return self.ok(self.client(role).call("GET", "/api/notifications?limit=1"))["unread"]


# ============================== Lịch sử cài / gỡ ==============================

class HistoryTests(SoftwareTestCase):

    def test_first_inventory_is_not_an_install(self):
        """Báo cáo đầu tiên (lúc agent tự gắn vào tài sản) đưa cả danh sách vào asset_software
        nhưng không ghi dòng lịch sử nào."""
        _, asset, _ = self.machine(app(), app(), app())
        self.assertEqual(self.changes(asset["id"]), [])
        inv = self.ok(self.admin.call("GET", f"/api/assets/{asset['id']}/inventory"))
        self.assertEqual(len(inv["software"]), 3)

    def test_repeat_report_records_installs_and_removals(self):
        keep, gone, new = app(), app(), app("2.5")
        machine, asset, sn = self.machine(keep, gone)
        self.report(machine, sn, keep, new)
        self.assertEqual(self.changes(asset["id"]), sorted([
            (gone["name"], "1.0", "remove"), (new["name"], "2.5", "install")]))

        page = self.ok(self.admin.call("GET", f"/api/software-changes?asset_id={asset['id']}"))
        row = page["items"][0]
        self.assertEqual(row["asset"], {"id": asset["id"], "asset_tag": asset["asset_tag"], "name": asset["name"]})
        self.assertIsNotNone(row["detected_at"])

        # Báo cáo y hệt: không thêm dòng nào
        self.report(machine, sn, keep, new)
        self.assertEqual(len(self.changes(asset["id"])), 2)

    def test_upgrade_is_a_removal_and_an_install_at_the_same_time(self):
        keep, old = app(), app("1.0")
        machine, asset, sn = self.machine(keep, old)
        self.report(machine, sn, keep, dict(old, version="1.1"))
        self.assertEqual(self.changes(asset["id"]), [
            (old["name"], "1.0", "remove"), (old["name"], "1.1", "install")])
        rows = self.fresh().scalars(select(AssetSoftwareChange)
                                    .where(AssetSoftwareChange.asset_id == asset["id"])).all()
        self.assertEqual(len({row.detected_at for row in rows}), 1)

    def test_names_differing_only_by_case_are_not_a_change(self):
        one = app()
        machine, asset, sn = self.machine(one, app())
        self.report(machine, sn, dict(one, name=one["name"].upper()), app())
        names = {name for name, _, _ in self.changes(asset["id"])}
        self.assertNotIn(one["name"], names)
        self.assertNotIn(one["name"].upper(), names)

    def test_empty_list_on_either_side_records_nothing(self):
        """Agent không thu được phần mềm thì gửi danh sách rỗng: không phải "gỡ sạch", và lần
        thu lại được sau đó không phải "cài lại tất cả"."""
        one, two = app(), app()
        machine, asset, sn = self.machine(one, two)
        self.report(machine, sn)
        self.assertEqual(self.changes(asset["id"]), [])
        self.report(machine, sn, one, two, app())
        self.assertEqual(self.changes(asset["id"]), [])

    def test_manual_link_is_not_an_install_and_unlink_erases_the_history(self):
        one, two, three = app(), app(), app()
        asset = self.ok(self.admin.call("POST", "/api/assets", {"name": "Máy thử " + rand()}), 201)
        machine = AgentMachine(self.server, self.code, hostname="may-" + rand())
        self.ok(machine.report(hostname="may-" + rand(), software=[one, two]))  # máy chờ xác nhận
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/link", {"asset_tag": asset["asset_tag"]}))
        self.assertEqual(self.changes(asset["id"]), [])

        self.ok(machine.report(hostname="may-" + rand(), software=[one, three]))
        self.assertEqual(len(self.changes(asset["id"])), 2)

        # Bỏ gắn (sửa một lần gắn nhầm): phần mềm và lịch sử của máy kia không còn trên tài sản
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/unlink"))
        self.assertEqual(self.changes(asset["id"]), [])
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/assets/{asset['id']}/inventory"))["software"], [])

    def test_scan_records_history_only_from_the_second_deep_result(self):
        sn = serial()
        asset = self.api_asset(serial_number=sn)
        one, two, three = app(), app(), app()
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, software=[one, two])
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        self.assertEqual(self.changes(asset.id), [])

        host.software = None  # không thu được: giữ nguyên, không ghi gì
        self.scan(1)
        self.assertEqual(self.changes(asset.id), [])

        host.software = [one, three]
        self.scan(1)
        self.assertEqual(self.changes(asset.id), sorted([
            (two["name"], "1.0", "remove"), (three["name"], "1.0", "install")]))

    def test_scan_never_writes_history_on_an_asset_that_has_an_agent(self):
        one, two = app(), app()
        machine, asset, sn = self.machine(one, two)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, software=[app(), app()])
        self.scan(1)
        host.software = [app()]
        self.scan(1)
        self.assertEqual(self.changes(asset["id"]), [])
        inv = self.ok(self.admin.call("GET", f"/api/assets/{asset['id']}/inventory"))
        self.assertEqual(sorted(row["name"] for row in inv["software"]), sorted([one["name"], two["name"]]))

    def test_agent_taking_over_from_a_scan_is_not_a_change(self):
        """Tài sản đang mang phần mềm do quét ghi, rồi agent gắn vào: chỗ khác nhau giữa hai danh
        sách là khác nhau giữa hai nguồn, không phải cài hay gỡ."""
        sn = serial()
        asset = self.api_asset(serial_number=sn)
        one, two, three = app(), app(), app()
        self.deep_host(1, mac=rand_mac(), serial_number=sn, software=[one, two])
        self.scan(1)
        self.assert_linked(1, asset, "serial")
        machine = AgentMachine(self.server, self.code, hostname="may-" + rand())
        self.report(machine, sn, one, three)
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/agents/{machine.id}"))["asset"]["id"], asset.id)
        self.assertEqual(self.changes(asset.id), [])
        self.report(machine, sn, one, two)  # từ lần báo cáo sau mới là cài / gỡ
        self.assertEqual(self.changes(asset.id), sorted([
            (three["name"], "1.0", "remove"), (two["name"], "1.0", "install")]))

    def test_scan_linking_to_an_asset_that_kept_agent_data_is_not_a_change(self):
        """Thu hồi agent thì tài sản giữ phần mềm của lần báo cáo cuối; thiết bị quét vừa gắn vào
        ghi đè danh sách đó mà không sinh dòng lịch sử nào."""
        one, two, three, four = app(), app(), app(), app()
        machine, asset, sn = self.machine(one, two)
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, software=[one, three])
        self.scan(1)
        self.assertIsNotNone(self.link(self.device_at(1)))
        inv = self.ok(self.admin.call("GET", f"/api/assets/{asset['id']}/inventory"))
        self.assertEqual(sorted(row["name"] for row in inv["software"]), sorted([one["name"], three["name"]]))
        self.assertEqual(self.changes(asset["id"]), [])
        host.software = [one, four]
        self.scan(1)
        self.assertEqual(self.changes(asset["id"]), sorted([
            (three["name"], "1.0", "remove"), (four["name"], "1.0", "install")]))

    def software_of(self, asset_id: int) -> list[str]:
        inv = self.ok(self.admin.call("GET", f"/api/assets/{asset_id}/inventory"))
        return sorted(row["name"] for row in inv["software"])

    def test_scan_taking_over_after_the_agent_of_a_shared_asset_is_revoked_is_not_a_change(self):
        """Tài sản gắn CẢ agent lẫn thiết bị quét; agent bị thu hồi. Lần quét sâu kế tiếp chép danh
        sách của thiết bị đè lên danh sách agent để lại: chỗ khác nhau là khác nhau giữa hai nguồn,
        máy không cài hay gỡ gì. Từ lần quét sau đó mới là cài / gỡ."""
        one, two, three, four = app(), app(), app(), app()
        machine, asset, sn = self.machine(one, two)           # agent ghi [one, two]
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, software=[one, three])
        self.scan(1)                                          # thiết bị gắn; agent thắng, quét không ghi
        self.assertIsNotNone(self.link(self.device_at(1)))
        self.assertEqual(self.software_of(asset["id"]), sorted([one["name"], two["name"]]))
        self.assertEqual(self.changes(asset["id"]), [])

        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        self.scan(1)                                          # máy KHÔNG đổi gì giữa hai lần quét
        self.assertEqual(self.software_of(asset["id"]), sorted([one["name"], three["name"]]))
        self.assertEqual(self.changes(asset["id"]), [])

        host.software = [one, three, four]                    # máy thật sự cài thêm một phần mềm
        self.scan(1)
        self.assertEqual(self.changes(asset["id"]), [(four["name"], "1.0", "install")])

    def test_first_scan_after_the_agent_left_records_nothing_even_when_the_machine_changed(self):
        """Hai nguồn thấy hai danh sách khác nhau và máy còn đổi thật giữa lần quét cuối dưới thời
        agent và lần quét đầu sau khi agent rời đi: không tách được đâu là cài thật, nên lần quét
        đó không ghi dòng nào. Tài sản vẫn về đúng danh sách mới, lần sau ghi bình thường."""
        one, two, three, four = app(), app(), app(), app()
        machine, asset, sn = self.machine(one, two)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, software=[one, three])
        self.scan(1)
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        self.ok(self.admin.call("DELETE", f"/api/agents/{machine.id}"), 204)  # xóa agent đã thu hồi

        host.software = [one, three, four]
        self.scan(1)
        self.assertEqual(self.software_of(asset["id"]), sorted([one["name"], three["name"], four["name"]]))
        self.assertEqual(self.changes(asset["id"]), [])

        host.software = [one, four]
        self.scan(1)
        self.assertEqual(self.changes(asset["id"]), [(three["name"], "1.0", "remove")])

    def test_scan_after_the_agent_left_still_records_a_change_both_sources_agree_on(self):
        """Agent và quét mạng thấy cùng một danh sách; agent bị thu hồi rồi máy cài thêm một phần
        mềm. Danh sách trên tài sản đúng là danh sách của thiết bị ở lần quét trước, nên đây là
        một lần cài thật và được ghi."""
        one, two, three = app(), app(name="Editor " + rand()), app()  # tên so hoa thường: chữ ASCII
        machine, asset, sn = self.machine(one, two)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn,
                              software=[one, dict(two, name=two["name"].upper())])  # chỉ khác hoa thường
        self.scan(1)
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        self.scan(1)
        self.assertEqual(self.changes(asset["id"]), [])

        host.software = [one, dict(two, name=two["name"].upper()), three]
        self.scan(1)
        self.assertEqual(self.changes(asset["id"]), [(three["name"], "1.0", "install")])

    def test_first_deep_result_of_a_device_linked_while_shallow_is_not_a_change(self):
        """Thiết bị được gắn tay lúc mới quét nông, vào một tài sản còn mang phần mềm của agent đã
        thu hồi. Lần quét sâu đầu tiên là lần kiểm kê đầu của nguồn này, dù thiết bị đã gắn từ
        trước."""
        one, two, three, four = app(), app(), app(), app()
        machine, asset, sn = self.machine(one, two)
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        mac = rand_mac()
        self.shallow_host(1, mac=mac)
        self.scan(1)
        device = self.device_at(1)
        self.ok(self.link(device.id, asset["asset_tag"]))
        self.assertEqual(self.software_of(asset["id"]), sorted([one["name"], two["name"]]))

        host = self.deep_host(1, mac=mac, serial_number=sn, software=[one, three])
        self.scan(1)
        self.assertEqual(self.device_at(1).id, device.id)
        self.assertEqual(self.software_of(asset["id"]), sorted([one["name"], three["name"]]))
        self.assertEqual(self.changes(asset["id"]), [])

        host.software = [one, three, four]
        self.scan(1)
        self.assertEqual(self.changes(asset["id"]), [(four["name"], "1.0", "install")])

    def test_software_not_collected_right_after_the_agent_left_delays_the_first_inventory(self):
        """Lần quét đầu sau khi agent rời đi không thu được phần mềm: tài sản giữ danh sách của
        agent, và lần thu được kế tiếp vẫn là lần chép đầu tiên của nguồn quét, không ghi gì."""
        one, two, three = app(), app(), app()
        machine, asset, sn = self.machine(one, two)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, software=[one, three])
        self.scan(1)
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))
        host.software = None
        self.scan(1)
        self.assertEqual(self.software_of(asset["id"]), sorted([one["name"], two["name"]]))
        host.software = [one, three]
        self.scan(1)
        self.assertEqual(self.software_of(asset["id"]), sorted([one["name"], three["name"]]))
        self.assertEqual(self.changes(asset["id"]), [])

    def test_another_agent_taking_over_after_a_revoke_is_not_a_change(self):
        """Chiều ngược lại: agent cũ bị thu hồi, một agent khác (máy cài lại) tự gắn vào tài sản
        còn mang phần mềm của agent cũ. Báo cáo gắn nó vào không phải là cài / gỡ; báo cáo sau
        đó thì có."""
        one, two, three, four = app(), app(), app(), app()
        machine, asset, sn = self.machine(one, two)
        self.report(machine, sn, one, two, three)
        history = [(three["name"], "1.0", "install")]
        self.assertEqual(self.changes(asset["id"]), history)
        self.ok(self.admin.call("POST", f"/api/agents/{machine.id}/revoke"))

        other = AgentMachine(self.server, self.code, hostname="may-" + rand())
        self.report(other, sn, one, four)
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/agents/{other.id}"))["asset"]["id"], asset["id"])
        self.assertEqual(self.software_of(asset["id"]), sorted([one["name"], four["name"]]))
        self.assertEqual(self.changes(asset["id"]), history)

        self.report(other, sn, one)
        self.assertEqual(self.changes(asset["id"]), sorted(history + [(four["name"], "1.0", "remove")]))

    def test_filters_and_permissions(self):
        keep, gone, new = app(), app(), app()
        machine, asset, sn = self.machine(keep, gone)
        self.report(machine, sn, keep, new)

        def names(query: str) -> list[str]:
            page = self.ok(self.admin.call("GET", "/api/software-changes?" + query))
            return [item["name"] for item in page["items"]]

        self.assertEqual(names(f"asset_id={asset['id']}&action=install"), [new["name"]])
        self.assertEqual(names(f"asset_id={asset['id']}&action=remove"), [gone["name"]])
        self.assertEqual(names("q=" + quote(new["name"].upper())), [new["name"]])
        self.assertEqual(sorted(names("q=" + quote(asset["asset_tag"]))), sorted([gone["name"], new["name"]]))
        self.assertEqual(names("q=" + quote("100%_khong-co")), [])
        self.assertEqual(self.admin.call("GET", "/api/software-changes?action=khac")[0], 422)

        for role in ("infra", "manager", "helpdesk", "auditor"):
            self.ok(self.client(role).call("GET", f"/api/software-changes?asset_id={asset['id']}"))
        for path in ("/api/software-changes", "/api/software", "/api/software-policies", "/api/software-violations"):
            self.assertEqual(self.client("enduser").call("GET", path)[0], 403, path)
            self.assertEqual(Client(self.server).call("GET", path)[0], 401, path)


# ============================== Được phép / bị cấm, máy vi phạm ==============================

class PolicyTests(SoftwareTestCase):

    def audit(self, object_id: int) -> list[tuple]:
        db = self.fresh()
        rows = db.scalars(select(AuditLog).where(AuditLog.object_type == "software_policy",
                                                 AuditLog.object_id == object_id).order_by(AuditLog.id)).all()
        out = []
        for row in rows:
            changes = db.scalars(select(AuditLogChange).where(AuditLogChange.audit_log_id == row.id)
                                 .order_by(AuditLogChange.field)).all()
            out.append((row.action, row.actor_id, [(c.field, c.old_value, c.new_value) for c in changes]))
        return out

    def test_only_admin_and_infra_classify(self):
        for role in ("admin", "infra"):
            name = "Phần mềm " + rand()
            data = self.ok(self.classify(name, "banned", role))
            self.assertEqual((data["name"], data["policy"], data["machines"]), (name, "banned", 0))
            self.assertIsNotNone(data["id"])
        for role in ("manager", "helpdesk", "auditor", "enduser"):
            self.assertEqual(self.classify("Phần mềm " + rand(), "banned", role)[0], 403, role)
        self.assertEqual(Client(self.server).call("PUT", "/api/software-policies",
                                                  {"name": "x", "policy": "banned"})[0], 401)
        roles = self.ok(self.admin.call("GET", "/api/auth/roles"))
        self.assertIn("software.policy.manage", str(roles))

    def test_name_is_matched_without_case_and_audited(self):
        name = "Tro choi " + rand()  # ASCII: lower() của SQLite không đổi chữ có dấu
        first = self.ok(self.classify(name, "allowed", "infra"))
        again = self.ok(self.classify(name.upper(), "banned"))
        self.assertEqual((again["id"], again["name"], again["policy"]), (first["id"], name, "banned"))
        self.ok(self.classify(name, "banned"))  # lưu mà không đổi gì: không ghi nhật ký
        gone = self.ok(self.classify(name.lower(), "unclassified"))
        self.assertEqual((gone["id"], gone["policy"]), (None, "unclassified"))
        self.assertEqual(self.ok(self.classify(name, "unclassified"))["id"], None)  # chưa có thì không làm gì

        self.assertEqual(self.audit(first["id"]), [
            ("create", self.user_id("infra"), [("name", None, name), ("policy", None, "Được phép")]),
            ("update", self.user_id("admin"), [("policy", "Được phép", "Bị cấm")]),
            ("delete", self.user_id("admin"), [("name", name, None), ("policy", "Bị cấm", None)]),
        ])
        page = self.ok(self.admin.call("GET", "/api/software-policies?q=" + quote(name)))
        self.assertEqual(page["items"], [])

    def test_bad_input_is_refused_without_echoing_it(self):
        for body in ({"name": "", "policy": "banned"}, {"name": "   ", "policy": "banned"},
                     {"policy": "banned"}, {"name": "x" * 256, "policy": "banned"},
                     {"name": "Phần mềm " + rand(), "policy": "cam"}, {"name": "Phần mềm " + rand()}):
            status, data = self.admin.call("PUT", "/api/software-policies", body)
            self.assertEqual(status, 422, body)
            self.assertNotIn("input", str(data))

    def test_policy_list_counts_and_filters(self):
        mark = rand()
        bad, good, unused = f"Xau {mark}", f"Tot {mark}", f"Chua ai cai {mark}"
        self.machine(app(name=bad), app("2", name=bad.upper()), app(name=good))
        self.machine(app("3", name=bad))
        before = self.ok(self.admin.call("GET", "/api/software-policies?limit=1"))["counts"]
        self.ban(bad)
        self.ok(self.classify(good, "allowed"))
        self.ban(unused)

        page = self.ok(self.client("auditor").call("GET", "/api/software-policies?q=" + mark))
        self.assertEqual([(i["name"], i["policy"], i["machines"]) for i in page["items"]],
                         [(unused, "banned", 0), (bad, "banned", 2), (good, "allowed", 1)])
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["counts"], {"allowed": before["allowed"] + 1, "banned": before["banned"] + 2})
        only = self.ok(self.admin.call("GET", f"/api/software-policies?q={mark}&policy=allowed"))
        self.assertEqual([i["name"] for i in only["items"]], [good])
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/software-policies?q={mark}&policy=unclassified"))["total"], 0)

    def test_installed_software_list(self):
        mark = rand()
        bad, good, plain = f"Xau {mark}", f"Tot {mark}", f"Thuong {mark}"  # ASCII: lower() của SQLite
        self.machine(app(name=bad), app(name=good), app(name=plain))
        self.machine(app("2", name=bad), app("3", name=plain.upper()))
        self.ban(bad.upper())
        self.ok(self.classify(good, "allowed"))

        def listing(query: str = "") -> list[tuple]:
            page = self.ok(self.client("helpdesk").call("GET", f"/api/software?q={mark}{query}"))
            self.assertEqual(page["total"], len(page["items"]))
            return [(i["name"].casefold(), i["machines"], i["versions"], i["policy"]) for i in page["items"]]

        self.assertEqual(sorted(listing()), sorted([
            (bad.casefold(), 2, 2, "banned"), (good.casefold(), 1, 1, "allowed"),
            (plain.casefold(), 2, 2, "unclassified")]))
        self.assertEqual([row[0] for row in listing("&policy=banned")], [bad.casefold()])
        self.assertEqual([row[0] for row in listing("&policy=allowed")], [good.casefold()])
        self.assertEqual([row[0] for row in listing("&policy=unclassified")], [plain.casefold()])
        self.assertEqual(self.admin.call("GET", "/api/software?policy=khac")[0], 422)

    def test_violations_follow_the_policy_and_the_machines(self):
        mark = rand()
        bad, other = f"Cam {mark}", app()
        first, a1, sn1 = self.machine(app("1.0", name=bad), other, name="Máy A " + mark)
        _, a2, _ = self.machine(app("2.0", name=bad.upper()), name="Máy B " + mark)
        self.machine(other)
        self.assertEqual(self.violations(mark), [])

        self.ban(bad)
        self.assertEqual(sorted(self.violations(bad)), sorted([
            (a1["id"], bad, "1.0"), (a2["id"], bad.upper(), "2.0")]))
        self.assertEqual(self.violations(bad, "auditor"), self.violations(bad))
        page = self.ok(self.admin.call("GET", "/api/software-violations?q=" + quote(bad)))
        self.assertEqual(page["machines"], 2)
        self.assertEqual({item["holder"] for item in page["items"]}, {None})
        self.assertEqual({item["detected_at"] for item in page["items"]}, {None})  # có từ lần kiểm kê đầu
        self.assertTrue(all(item["last_seen"] for item in page["items"]))
        self.assertEqual(self.violations("Máy A " + mark), [(a1["id"], bad, "1.0")])
        self.assertEqual(self.violations(a2["asset_tag"].lower()), [(a2["id"], bad.upper(), "2.0")])

        inv = self.ok(self.admin.call("GET", f"/api/assets/{a1['id']}/inventory"))
        self.assertEqual(inv["banned_software"], [bad])
        self.assertEqual(sorted(row["name"] for row in inv["software"]), sorted([bad, other["name"]]))

        # Máy gỡ phần mềm đó: ra khỏi danh sách
        self.report(first, sn1, other, app())
        self.assertEqual(self.violations(bad), [(a2["id"], bad.upper(), "2.0")])
        self.assertEqual(self.ok(self.admin.call("GET", f"/api/assets/{a1['id']}/inventory"))["banned_software"], [])

        # Cài lại: vào lại, lần này có thời điểm phát hiện
        self.report(first, sn1, other, app("3.0", name=bad))
        page = self.ok(self.admin.call("GET", "/api/software-violations?q=" + quote(a1["asset_tag"])))
        self.assertEqual([(i["name"], i["version"]) for i in page["items"]], [(bad, "3.0")])
        self.assertIsNotNone(page["items"][0]["detected_at"])

        # Bỏ cấm: không còn máy nào vi phạm
        self.ok(self.classify(bad, "allowed"))
        self.assertEqual(self.violations(bad), [])

    def test_violation_shows_who_holds_the_machine(self):
        bad = "Cấm " + rand()
        _, asset, _ = self.machine(app(name=bad))
        employee = self.ok(self.admin.call("POST", "/api/employees", {
            "code": "NV-" + rand(), "full_name": "Trần Thị Giữ Máy"}), 201)
        self.ok(self.admin.call("POST", f"/api/assets/{asset['id']}/checkout", {"employee_id": employee["id"]}))
        self.ban(bad)
        page = self.ok(self.admin.call("GET", "/api/software-violations?q=" + quote(bad)))
        self.assertEqual([item["holder"] for item in page["items"]], ["Trần Thị Giữ Máy"])

    def test_violation_list_and_asset_page_always_agree(self):
        """Tên chỉ khác tên bị cấm ở dấu: MySQL (collation bỏ qua dấu) coi là vi phạm, SQLite thì
        không. Ở database nào thì danh sách máy vi phạm và trang tài sản cũng phải nói giống nhau."""
        mark = rand()
        installed = f"Bộ gõ {mark}"
        _, asset, _ = self.machine(app(name=installed))
        self.ban(f"Bo go {mark}")
        listed = [name for _, name, _ in self.violations(mark)]
        inv = self.ok(self.admin.call("GET", f"/api/assets/{asset['id']}/inventory"))
        self.assertEqual(inv["banned_software"], listed)
        on_mysql = os.environ.get("ITAM_TEST_DATABASE_URL", "").startswith("mysql")
        self.assertEqual(listed, [installed] if on_mysql else [])

    def test_pending_machines_are_not_violations(self):
        """Máy chờ xác nhận chưa là tài sản nào: phần mềm của nó không nằm trong asset_software."""
        bad = "Cấm " + rand()
        self.ban(bad)
        machine = AgentMachine(self.server, self.code, hostname="may-" + rand())
        self.ok(machine.report(hostname="may-" + rand(), software=[app(name=bad)]))
        self.assertEqual(self.violations(bad), [])
        self.assertEqual(self.notes(bad), [])


# ============================== Thông báo ==============================

class NotificationTests(SoftwareTestCase):

    def test_banned_software_appearing_on_a_machine_notifies_admin_and_infra_only(self):
        bad = "Cấm " + rand()
        self.ban(bad)
        machine, asset, sn = self.machine(app())
        self.assertEqual(self.notes(bad), [])

        self.report(machine, sn, app(), app("4.2", name=bad))
        for role in ("admin", "infra"):
            found = self.notes(bad, role)
            self.assertEqual(len(found), 1, role)
            note = found[0]
            self.assertEqual(note["kind"], "software_banned_found")
            self.assertEqual(note["message"],
                             f"Máy {asset['asset_tag']} ({asset['name']}) có phần mềm bị cấm: {bad} 4.2.")
            self.assertEqual(note["asset"], {"id": asset["id"], "asset_tag": asset["asset_tag"], "name": asset["name"]})
            self.assertFalse(note["read"])
        for role in ("manager", "helpdesk", "auditor", "enduser"):
            page = self.ok(self.client(role).call("GET", "/api/notifications"))
            self.assertEqual(page, {"items": [], "total": 0, "unread": 0}, role)
        self.assertEqual(Client(self.server).call("GET", "/api/notifications")[0], 401)

    def test_no_repeat_for_the_same_software_and_a_new_one_after_reinstall(self):
        bad, other = "Cam " + rand(), app()
        self.ban(bad)
        machine, _, sn = self.machine(other)
        self.report(machine, sn, other, app("1", name=bad))
        self.report(machine, sn, other, app("1", name=bad))  # báo cáo y hệt
        self.report(machine, sn, other, app("2", name=bad))  # nâng phiên bản
        self.report(machine, sn, other, app("3", name=bad.upper()))  # nâng phiên bản, tên đổi hoa thường
        self.assertEqual(len(self.notes(bad)) + len(self.notes(bad.upper())), 1)

        self.report(machine, sn, other)  # gỡ
        self.assertEqual(len(self.notes(bad)), 1)
        self.report(machine, sn, other, app("2", name=bad))  # cài lại
        self.assertEqual(len(self.notes(bad)), 2)

    def test_first_inventory_with_banned_software_notifies(self):
        """Lịch sử không ghi lần kiểm kê đầu, nhưng thông báo thì có: máy vừa gắn vào tài sản mà
        đã mang phần mềm bị cấm là điều người quản lý cần biết."""
        bad = "Cấm " + rand()
        self.ban(bad)
        _, asset, _ = self.machine(app(), app(name=bad))
        self.assertEqual(self.changes(asset["id"]), [])
        self.assertEqual([note["asset"]["id"] for note in self.notes(bad)], [asset["id"]])

    def test_scan_finding_banned_software_notifies(self):
        bad, sn = "Cấm " + rand(), serial()
        self.ban(bad)
        asset = self.api_asset(serial_number=sn)
        host = self.deep_host(1, mac=rand_mac(), serial_number=sn, software=[app()])
        self.scan(1)
        self.assertEqual(self.notes(bad), [])
        host.software = [app(), app(name=bad)]
        self.scan(1)
        self.scan(1)
        self.assertEqual([note["asset"]["id"] for note in self.notes(bad)], [asset.id])

    def test_banning_software_that_is_installed_notifies_the_others(self):
        bad = "Cấm " + rand()
        self.machine(app(name=bad))
        self.machine(app("2", name=bad), app())
        self.assertEqual(self.ban(bad, "infra")["machines"], 2)

        found = self.notes(bad, "admin")
        self.assertEqual([(note["kind"], note["message"], note["asset"], note["read"]) for note in found], [
            ("software_banned_marked", f"Phần mềm {bad} vừa bị cấm và đang cài trên 2 máy.", None, False)])
        self.assertEqual([note["read"] for note in self.notes(bad, "infra")], [True])  # người vừa bấm cấm

        # Cấm một tên chưa máy nào cài, hoặc lưu lại đúng phân loại cũ: không có thông báo
        unused = "Cấm " + rand()
        self.ban(unused)
        self.ban(bad)
        self.assertEqual(len(self.notes(bad)), 1)
        self.assertEqual(self.notes(unused), [])

    def test_read_marks_are_per_account(self):
        bad = "Cấm " + rand()
        self.ban(bad)
        self.machine(app(name=bad))
        self.machine(app(name=bad))
        mine = self.notes(bad)
        self.assertEqual(len(mine), 2)
        before_admin, before_infra = self.unread("admin"), self.unread("infra")

        status, _ = self.admin.call("POST", f"/api/notifications/{mine[0]['id']}/read")
        self.assertEqual(status, 204)
        self.assertEqual(self.admin.call("POST", f"/api/notifications/{mine[0]['id']}/read")[0], 204)  # lần hai
        self.assertEqual(self.unread("admin"), before_admin - 1)
        self.assertEqual(self.unread("infra"), before_infra)
        self.assertEqual(sorted(note["read"] for note in self.notes(bad)), [False, True])
        self.assertEqual([note["id"] for note in self.notes(bad, unread=True)], [mine[1]["id"]])
        self.assertEqual([note["read"] for note in self.notes(bad, "infra")], [False, False])

        marked = self.ok(self.admin.call("POST", "/api/notifications/read-all"))["marked"]
        self.assertEqual(marked, before_admin - 1)
        self.assertEqual(self.unread("admin"), 0)
        self.assertEqual(self.ok(self.admin.call("POST", "/api/notifications/read-all"))["marked"], 0)
        self.assertEqual(self.notes(bad, unread=True), [])
        self.assertEqual(self.unread("infra"), before_infra)
        marks = self.fresh().scalars(select(NotificationRead).where(
            NotificationRead.notification_id.in_([note["id"] for note in mine]))).all()
        self.assertEqual({row.user_id for row in marks}, {self.user_id("admin")})

    def test_notification_of_another_audience_is_not_found(self):
        bad = "Cấm " + rand()
        self.ban(bad)
        self.machine(app(name=bad))
        note = self.notes(bad)[0]
        for role in ("manager", "auditor", "enduser"):
            self.assertEqual(self.refused(self.client(role).call("POST", f"/api/notifications/{note['id']}/read"), 404),
                             "Không tìm thấy thông báo này.")
            self.assertEqual(self.ok(self.client(role).call("POST", "/api/notifications/read-all")), {"marked": 0})
        self.assertEqual(self.admin.call("POST", "/api/notifications/999999999/read")[0], 404)
        self.assertEqual(Client(self.server).call("POST", "/api/notifications/read-all")[0], 401)
        self.assertEqual(self.fresh().scalars(select(NotificationRead).where(
            NotificationRead.notification_id == note["id"])).all(), [])

    def test_very_long_names_never_break_the_report(self):
        """Câu thông báo bị cắt cho vừa cột; báo cáo sinh ra nó vẫn được nhận."""
        mark = rand()
        names = [f"Cấm {mark} {i} " + "x" * 230 for i in range(4)]
        for name in names:
            self.ban(name)
        machine, asset, sn = self.machine(app())
        self.report(machine, sn, app(), *[app("9" * 100, name=name) for name in names])
        found = self.notes(mark)
        self.assertEqual(len(found), 1)
        self.assertEqual(len(found[0]["message"]), 500)
        self.assertTrue(found[0]["message"].endswith("…"))
        self.assertEqual(len(self.violations(mark)), 4)
        row = self.fresh().get(Notification, found[0]["id"])
        self.assertEqual(row.about_asset.asset_id, asset["id"])

    def test_account_with_read_marks_can_still_be_deleted(self):
        bad = "Cấm " + rand()
        self.ban(bad)
        self.machine(app(name=bad))
        username = "infra-" + rand()
        user = self.ok(Client(self.server).call("POST", "/api/auth/register", {
            "username": username, "full_name": "Người Sắp Xóa", "password": USER_PASSWORD, "role": "infra"}), 201)
        self.ok(self.admin.call("PATCH", f"/api/users/{user['id']}", {"status": "active"}))
        client = Client(self.server).login(username, USER_PASSWORD)
        self.assertGreaterEqual(self.ok(client.call("POST", "/api/notifications/read-all"))["marked"], 1)

        self.assertEqual(self.admin.call("DELETE", f"/api/users/{user['id']}")[0], 204)
        self.assertEqual(self.fresh().scalars(select(NotificationRead).where(
            NotificationRead.user_id == user["id"])).all(), [])
        self.assertEqual(len(self.notes(bad)), 1)  # thông báo còn nguyên cho người khác

    def test_changing_role_changes_what_an_account_sees_at_once(self):
        bad = "Cấm " + rand()
        self.ban(bad)
        self.machine(app(name=bad))
        username = "auditor-" + rand()
        user = self.ok(Client(self.server).call("POST", "/api/auth/register", {
            "username": username, "full_name": "Người Đổi Vai", "password": USER_PASSWORD, "role": "auditor"}), 201)
        self.ok(self.admin.call("PATCH", f"/api/users/{user['id']}", {"status": "active"}))
        client = Client(self.server).login(username, USER_PASSWORD)
        self.assertEqual(self.ok(client.call("GET", "/api/notifications"))["total"], 0)
        self.ok(self.admin.call("PATCH", f"/api/users/{user['id']}", {"role": "infra"}))
        page = self.ok(client.call("GET", "/api/notifications?limit=100"))
        self.assertTrue(any(bad in item["message"] for item in page["items"]))
        self.assertEqual(self.admin.call("DELETE", f"/api/users/{user['id']}")[0], 204)

