"""Tìm tài sản theo tên máy hoặc địa chỉ IP ở danh sách tài sản (NV-1.4.2).

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_asset_search -v

Cùng khung với tests/test_agents.py: server uvicorn thật, người dùng tìm bằng phiên đăng nhập. Tên
máy và IP được ghi vào tài sản đúng như ngoài thực tế: một máy trạm giả kết nạp rồi gửi báo cáo, tự
gắn theo serial. Mọi từ khóa đều mang đuôi ngẫu nhiên và mỗi tài sản có dải IP riêng, nên chạy lại
trên cùng một database (hoặc chung database với tệp test khác) vẫn cho đúng kết quả.
"""
import base64
import os
import tempfile
import unittest
from urllib.parse import urlencode

from sqlalchemy import create_engine, text

from tests.api_harness import (
    ADMIN_PASSWORD, AgentMachine, Client, Server, random_mac, register_users,
)

SECRET_KEY = base64.b64encode(os.urandom(32)).decode()
# Năm vai trò xem được mọi tài sản; tài khoản admin có sẵn là vai trò thứ nhất
VIEW_ALL_ROLES = ("admin", "infra", "manager", "helpdesk", "auditor")
NOTHING = {"items": [], "total": 0, "page": 1, "size": 20}


def rand(n: int = 4) -> str:
    return base64.b16encode(os.urandom(n)).decode().lower()


class AssetSearchTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="itam-test-")
        cls.db_url = os.environ.get("ITAM_TEST_DATABASE_URL") or f"sqlite:///{cls.tmp.name}/test.db"
        cls.engine = create_engine(cls.db_url)
        cls.server = None
        cls.subnets = set()
        try:
            cls.server = Server(cls.db_url, SECRET_KEY)
            cls.admin = Client(cls.server).login("admin", ADMIN_PASSWORD)
            cls.users = register_users(cls.server, cls.admin, VIEW_ALL_ROLES[1:] + ("enduser",))
            status, code = cls.admin.call("POST", "/api/enrollment-codes", {"name": "Mã thử " + rand()})
            assert status == 201, (status, code)
            cls.code = code["code"]
            # Tài khoản Nhân viên đã nối với một hồ sơ nhân viên; họ tên chỉ gồm chữ cái nên không
            # bao giờ chứa một từ khóa tên máy hay IP của test
            status, cls.employee = cls.admin.call("POST", "/api/employees", {
                "code": "NV-" + rand(), "full_name": "Trần Thị Tìm"})
            assert status == 201, (status, cls.employee)
            status, user = cls.admin.call("PATCH", f"/api/users/{cls.users['enduser'][0]}",
                                          {"employee_id": cls.employee["id"]})
            assert status == 200, (status, user)
            # Một tài khoản Nhân viên khác, chưa nối với hồ sơ nhân viên nào
            cls.stranger = register_users(cls.server, cls.admin, ("enduser",))["enduser"][1]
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

    def ok(self, result, expected: int = 200):
        status, data = result
        self.assertEqual(status, expected, data)
        return data

    def new_ip(self) -> str:
        """Một địa chỉ 10.a.b.c mà ba số đầu chưa tài sản nào dùng, để "10.a.b." là từ khóa chỉ
        khớp đúng một tài sản: không trùng với địa chỉ đã cấp trong lần chạy này, cũng không trùng
        với tài sản có sẵn trong database (lần chạy trước, hoặc tệp test khác)."""
        while True:
            a, b, c = os.urandom(3)
            subnet = f"10.{a % 254 + 1}.{b % 254 + 1}."
            if any(subnet in other or other in subnet for other in self.subnets):
                continue
            with self.engine.connect() as conn:
                used = conn.execute(text("SELECT COUNT(*) FROM asset WHERE ip_address LIKE :p"),
                                    {"p": f"%{subnet}%"}).scalar()
            if not used:
                self.subnets.add(subnet)
                return f"{subnet}{c % 254 + 1}"

    def asset(self, *, hostname: str | None = None, ip: str | None = None, name: str | None = None,
              maker: str | None = None, model: str | None = None, **report) -> dict:
        """Một tài sản; có `hostname` / `ip` thì kèm hồ sơ kỹ thuật do một agent báo cáo (tự gắn
        theo serial). Tên, serial của tài sản mang đuôi ngẫu nhiên riêng."""
        body = {"name": name or "Máy thử " + rand(), "serial_number": "SN-" + rand(5).upper()}
        if maker:
            body.update(manufacturer=maker, model=model or "Model " + rand())
        asset = self.ok(self.admin.call("POST", "/api/assets", body), 201)
        if hostname is not None or ip is not None:
            machine = AgentMachine(self.server, self.code, hostname=hostname)
            sent = self.ok(machine.report(hostname=hostname, ip_address=ip, mac_address=random_mac(),
                                          serial_number=body["serial_number"], **report))
            self.assertEqual(sent["asset_tag"], asset["asset_tag"])
            # Tên máy và IP nằm trên tài sản đúng nguyên văn máy báo (không đổi hoa thường)
            self.assertEqual(self.technical(asset["id"]), (hostname, ip))
        return asset

    def technical(self, asset_id: int) -> tuple:
        with self.engine.connect() as conn:
            return tuple(conn.execute(text("SELECT hostname, ip_address FROM asset WHERE id = :i"),
                                      {"i": asset_id}).one())

    def give(self, asset: dict, employee: dict | None = None) -> None:
        """Cấp phát tài sản cho nhân viên đã nối với tài khoản Nhân viên của test."""
        self.ok(self.admin.call("POST", f"/api/assets/{asset['id']}/checkout",
                                {"employee_id": (employee or self.employee)["id"]}))

    def page(self, client: Client, q: str, **params) -> dict:
        return self.ok(client.call("GET", "/api/assets?" + urlencode({"q": q, **params})))

    def found(self, client: Client, q: str, **params) -> tuple[list[int], int]:
        """(id các tài sản của trang đầu, tổng số) cho một lần tìm."""
        page = self.page(client, q, **params)
        return [a["id"] for a in page["items"]], page["total"]

    def assert_finds(self, client: Client, q: str, assets: list[dict], **params) -> None:
        """Tìm ra đúng các tài sản đó (mới nhất trước), mỗi tài sản một dòng, tổng số khớp."""
        ids = sorted((a["id"] for a in assets), reverse=True)
        self.assertEqual(self.found(client, q, **params), (ids, len(ids)), q)

    # ---------- tiêu chí nghiệm thu của đặc tả, đúng các giá trị nêu trong đó ----------

    def test_spec_example(self):
        """`KT-LAP-07` / `10.0.3.25`: Helpdesk gõ `kt-lap`, `10.0.3`, `dell 10.0.3`; Nhân viên đang
        giữ đúng máy đó gõ `kt-lap`, `10.0.3.25` thì danh sách trống.

        Các giá trị này không ngẫu nhiên, nên chạy lại trên cùng một database thì còn tài sản cũ
        cùng khớp: phía Helpdesk chỉ kiểm "có / không có trong kết quả" (danh sách xếp mới nhất
        trước, tài sản vừa tạo luôn nằm ở trang đầu)."""
        target = self.asset(hostname="KT-LAP-07", ip="10.0.3.25", maker="Dell")
        other = self.asset(hostname="PC-" + rand(), ip="10.0.4.25", maker="Dell")
        helpdesk = self.client("helpdesk")

        for q in ("kt-lap", "10.0.3"):
            ids, total = self.found(helpdesk, q, size=100)
            self.assertIn(target["id"], ids, q)
            self.assertNotIn(other["id"], ids, q)
            self.assertGreaterEqual(total, 1)
        ids, _ = self.found(helpdesk, "dell 10.0.3", size=100)
        self.assertIn(target["id"], ids)
        self.assertNotIn(other["id"], ids)  # cũng là Dell nhưng IP khác
        self.assertIn(other["id"], self.found(helpdesk, "dell 10.0.4", size=100)[0])

        self.give(target)
        enduser = self.client("enduser")
        self.assertIn(target["id"], self.found(enduser, target["asset_tag"])[0])  # vẫn thấy máy của mình
        for q in ("kt-lap", "10.0.3.25", "KT-LAP-07", "10.0.3"):
            self.assertEqual(self.page(enduser, q), NOTHING, q)

    # ---------- tài khoản xem được mọi tài sản ----------

    def test_every_view_all_role_finds_by_hostname_and_ip(self):
        token, ip = rand(), self.new_ip()
        asset = self.asset(hostname=f"WS-{token.upper()}-01", ip=ip)
        prefix = ip.rsplit(".", 1)[0] + "."
        for role in VIEW_ALL_ROLES:
            with self.subTest(role=role):
                client = self.client(role)
                self.assert_finds(client, "ws-" + token, [asset])   # một phần tên máy
                self.assert_finds(client, token, [asset])
                self.assert_finds(client, prefix, [asset])          # một phần địa chỉ IP
                self.assert_finds(client, ip, [asset])              # cả địa chỉ
                # Hộp chọn tài sản khi gắn máy chờ / thiết bị quét gọi đúng API này với size=30
                self.assert_finds(client, token, [asset], size=30)

    def test_hostname_is_case_insensitive(self):
        token = rand()
        asset = self.asset(hostname=f"Kt-LaP-{token.upper()}", ip=self.new_ip())
        helpdesk = self.client("helpdesk")
        for q in (f"kt-lap-{token}", f"KT-LAP-{token.upper()}", f"kT-lAp-{token}", f"Kt-LaP-{token.upper()}"):
            self.assert_finds(helpdesk, q, [asset])

    def test_no_match_gives_an_empty_list(self):
        self.asset(hostname="WS-" + rand(), ip=self.new_ip())
        self.assertEqual(self.page(self.client("helpdesk"), "khong-co-" + rand()), NOTHING)

    def test_each_word_must_match_some_field(self):
        maker, token, ip = "Hang" + rand(), rand(), self.new_ip()
        prefix = ip.rsplit(".", 1)[0] + "."
        name = "Laptop " + rand()
        target = self.asset(hostname="WS-" + token, ip=ip, maker=maker, name=name)
        same_maker = self.asset(hostname="WS-" + rand(), ip=self.new_ip(), maker=maker)
        helpdesk = self.client("helpdesk")

        self.assert_finds(helpdesk, maker, [target, same_maker])
        self.assert_finds(helpdesk, f"{maker} {prefix}", [target])      # hãng + IP
        self.assert_finds(helpdesk, f"{prefix} {maker}", [target])      # thứ tự từ không quan trọng
        self.assert_finds(helpdesk, f"{maker} ws-{token}", [target])    # hãng + tên máy
        self.assert_finds(helpdesk, f"{token} {prefix}", [target])      # tên máy + IP của cùng một máy
        self.assert_finds(helpdesk, f"{name.split()[1]} {target['serial_number']} {token} {ip}", [target])
        # Mỗi từ khớp một tài sản khác nhau thì không tài sản nào khớp cả hai
        self.assertEqual(self.page(helpdesk, f"{token} {same_maker['serial_number']}"), NOTHING)
        self.assertEqual(self.page(helpdesk, f"{maker} {prefix} khong-co-{rand()}"), NOTHING)

    def test_only_the_first_eight_words_count(self):
        token = rand()
        asset = self.asset(hostname="WS-" + token, ip=self.new_ip())
        helpdesk, missing = self.client("helpdesk"), "khong-co-" + rand()
        self.assert_finds(helpdesk, " ".join([token] * 8 + [missing]), [asset])   # từ thứ chín bị bỏ
        self.assertEqual(self.page(helpdesk, " ".join([token] * 7 + [missing])), NOTHING)

    def test_asset_without_technical_profile_is_found_as_before(self):
        name_token, maker = rand(), "Hang" + rand()
        asset = self.asset(name="Màn hình " + name_token, maker=maker, model="Model " + rand())
        self.assertEqual(self.technical(asset["id"]), (None, None))
        self.give(asset)
        for role in ("helpdesk", "enduser"):
            with self.subTest(role=role):
                client = self.client(role)
                for q in (asset["asset_tag"], name_token, asset["serial_number"], maker, asset["model"],
                          asset["serial_number"].lower(),                 # LIKE không phân biệt hoa thường
                          f"{name_token} {asset['serial_number']}",
                          f"Tìm {name_token}"):                           # tên người giữ + tên tài sản
                    self.assert_finds(client, q, [asset])

    def test_other_filters_still_apply(self):
        token = rand()
        category = self.ok(self.admin.call("POST", "/api/categories", {"name": "Danh mục " + rand()}), 201)
        status, ready = self.admin.call("POST", "/api/assets", {
            "name": "Máy thử " + rand(), "serial_number": "SN-" + rand(5).upper(),
            "manufacturer": "Hang" + rand(), "model": "Model " + rand(), "category_id": category["id"]})
        self.assertEqual(status, 201, ready)
        machine = AgentMachine(self.server, self.code, hostname="WS-" + token)
        self.ok(machine.report(hostname="WS-" + token, serial_number=ready["serial_number"]))
        deployed = self.asset(hostname=f"WS-{token}-B", ip=self.new_ip())
        self.give(deployed)
        helpdesk = self.client("helpdesk")

        self.assert_finds(helpdesk, token, [ready, deployed])
        self.assert_finds(helpdesk, token, [ready], status="ready")
        self.assert_finds(helpdesk, token, [deployed], status="deployed")
        self.assertEqual(self.found(helpdesk, token, status="broken"), ([], 0))
        self.assert_finds(helpdesk, token, [ready], category_id=category["id"])

    def test_one_row_per_asset_and_total_matches_paging(self):
        """Một tài sản khớp cùng một từ ở nhiều trường (tên, tên máy), lại đang có người giữ, vẫn
        chỉ là một dòng; tổng số bằng số dòng đi qua các trang."""
        token = rand()
        assets = [self.asset(name=f"Máy {token} {i}", hostname=f"WS-{token}-{i}", ip=self.new_ip())
                  for i in range(3)]
        self.give(assets[0])
        helpdesk = self.client("helpdesk")
        self.assert_finds(helpdesk, token, assets)
        self.assert_finds(helpdesk, f"{token} ws-{token}", assets)

        seen = []
        for number in (1, 2, 3):
            page = self.page(helpdesk, token, size=1, page=number)
            self.assertEqual((page["total"], len(page["items"])), (3, 1))
            seen.append(page["items"][0]["id"])
        self.assertEqual(seen, sorted((a["id"] for a in assets), reverse=True))
        last = self.page(helpdesk, token, size=1, page=4)
        self.assertEqual((last["total"], last["items"]), (3, []))
        two = self.page(helpdesk, token, size=2, page=2)
        self.assertEqual((two["total"], [a["id"] for a in two["items"]]), (3, seen[2:]))

    def test_like_wildcards_are_plain_characters(self):
        """`%` và `_` trong từ khóa chỉ khớp đúng ký tự đó ở tên máy và IP; ký tự thoát `|` và dấu
        gạch chéo ngược cũng là chữ thường."""
        token, ip = rand(), self.new_ip()
        prefix = ip.rsplit(".", 1)[0] + "."
        underscore = self.asset(hostname=f"ab_cd{token}", ip=ip)
        letter = self.asset(hostname=f"abxcd{token}", ip=self.new_ip())
        percent = self.asset(hostname=f"p{token}%q{token}", ip=self.new_ip())
        between = self.asset(hostname=f"p{token}zzq{token}", ip=self.new_ip())
        pipe = self.asset(hostname=f"a|b{token}", ip=self.new_ip())
        slash = self.asset(hostname=f"dom\\pc{token}", ip=self.new_ip())
        helpdesk = self.client("helpdesk")

        self.assert_finds(helpdesk, f"cd{token}", [underscore, letter])
        self.assert_finds(helpdesk, f"ab_cd{token}", [underscore])
        self.assert_finds(helpdesk, f"abxcd{token}", [letter])
        self.assertEqual(self.page(helpdesk, f"a_xcd{token}"), NOTHING)
        self.assert_finds(helpdesk, f"p{token}%q{token}", [percent])
        self.assert_finds(helpdesk, f"p{token}zzq{token}", [between])
        self.assertEqual(self.page(helpdesk, f"p{token}%{token}"), NOTHING)
        self.assert_finds(helpdesk, f"a|b{token}", [pipe])
        self.assertEqual(self.page(helpdesk, f"a|{token}"), NOTHING)
        self.assert_finds(helpdesk, f"dom\\pc{token}", [slash])
        self.assert_finds(helpdesk, f"\\pc{token}", [slash])
        # Địa chỉ IP: `_` không thay cho một chữ số, `%` không thay cho phần còn lại
        self.assert_finds(helpdesk, ip, [underscore])
        self.assertEqual(self.page(helpdesk, prefix + "_"), NOTHING)
        self.assertEqual(self.page(helpdesk, prefix + "%"), NOTHING)
        self.assertEqual(self.page(helpdesk, prefix.replace(".", "_")), NOTHING)

    def test_only_the_address_in_use_is_searched(self):
        """Giới hạn đã ghi trong đặc tả: địa chỉ của các card mạng khác (trong phần cấu hình) không
        tìm được, chỉ địa chỉ đang dùng của tài sản."""
        ip, second = self.new_ip(), self.new_ip()
        asset = self.asset(hostname="WS-" + rand(), ip=ip,
                           nics=[{"name": "eth0", "ipv4": [ip]}, {"name": "eth1", "ipv4": [second]}])
        helpdesk = self.client("helpdesk")
        self.assert_finds(helpdesk, ip, [asset])
        self.assertEqual(self.page(helpdesk, second), NOTHING)

    def test_values_written_by_another_source_are_searched_the_same_way(self):
        """Tìm theo hai cột của tài sản, không theo nguồn đã ghi chúng: giá trị ghi thẳng vào hai
        cột đó (như phiên quét mạng ghi) cũng tìm được. Địa chỉ IPv6 có chữ thì không phân biệt
        hoa thường."""
        token = rand(2)
        asset = self.asset()
        address = f"FD00:{token.upper()}::{rand(2).upper()}"
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE asset SET hostname = :h, ip_address = :a WHERE id = :i"),
                         {"h": f"SRV-{token.upper()}-{rand().upper()}", "a": address, "i": asset["id"]})
        hostname = self.technical(asset["id"])[0]
        helpdesk = self.client("helpdesk")
        self.assert_finds(helpdesk, hostname.lower(), [asset])
        self.assert_finds(helpdesk, address.lower(), [asset])
        self.assert_finds(helpdesk, address, [asset])

    # ---------- vai trò Nhân viên ----------

    def test_enduser_cannot_search_their_own_machine_by_hostname_or_ip(self):
        token, ip = rand(), self.new_ip()
        prefix = ip.rsplit(".", 1)[0] + "."
        name_token = rand()
        asset = self.asset(name="Laptop " + name_token, hostname=f"WS-{token.upper()}", ip=ip, maker="Hang" + rand())
        self.give(asset)
        enduser, helpdesk = self.client("enduser"), self.client("helpdesk")

        # Đối chứng: Helpdesk tìm ra bằng tên máy, IP; Nhân viên thấy máy của mình qua các trường cũ
        for q in (token, ip):
            self.assert_finds(helpdesk, q, [asset])
        for q in (asset["asset_tag"], name_token, asset["serial_number"], asset["manufacturer"]):
            self.assert_finds(enduser, q, [asset])
        self.assert_finds(enduser, f"{name_token} Tìm", [asset], status="deployed")

        # Tên máy, IP: một phần hay cả giá trị, đúng hay khác hoa thường, đều không ra gì
        for q in (token, token.upper(), f"WS-{token.upper()}", f"ws-{token}", ip, prefix):
            self.assertEqual(self.page(enduser, q), NOTHING, q)
        # Ghép với một từ ĐANG khớp máy của mình: từ tên máy / IP vẫn phải khớp một trường được
        # thấy, nên kết quả trống chứ không xác nhận rằng đoán đúng
        for q in (f"{name_token} {token}", f"{asset['asset_tag']} {ip}", f"{token} {name_token}",
                  f"Tìm {prefix}", f"{asset['serial_number']} ws-{token}"):
            self.assertEqual(self.page(enduser, q), NOTHING, q)
        # Bộ lọc khác, trang khác, cỡ trang khác: tổng số luôn là 0
        for params in ({"status": "deployed"}, {"status": "ready"}, {"page": 2}, {"size": 1},
                       {"size": 100}, {"page": 2, "size": 1}):
            for q in (token, ip, f"{name_token} {token}"):
                page = self.page(enduser, q, **params)
                self.assertEqual((page["items"], page["total"]), ([], 0), (q, params))
        # Đoán đúng và đoán sai cho cùng một câu trả lời
        self.assertEqual(self.page(enduser, token), self.page(enduser, "khong-co-" + rand()))
        self.assertEqual(self.page(enduser, f"{name_token} {ip}"),
                         self.page(enduser, f"{name_token} khong-co-{rand()}"))

    def test_enduser_total_counts_only_matches_on_visible_fields(self):
        """Hai máy của cùng một nhân viên: một máy có từ khóa trong TÊN, máy kia có từ khóa trong
        TÊN MÁY. Helpdesk thấy cả hai; Nhân viên chỉ thấy máy khớp ở tên, tổng số là 1."""
        token = rand()
        by_name = self.asset(name="Máy " + token)
        by_hostname = self.asset(hostname="WS-" + token, ip=self.new_ip())
        for asset in (by_name, by_hostname):
            self.give(asset)
        self.assert_finds(self.client("helpdesk"), token, [by_name, by_hostname])
        self.assert_finds(self.client("enduser"), token, [by_name])
        page = self.page(self.client("enduser"), token, size=1, page=2)
        self.assertEqual((page["items"], page["total"]), ([], 1))

    def test_enduser_without_employee_profile_finds_nothing(self):
        token, ip = rand(), self.new_ip()
        asset = self.asset(hostname="WS-" + token, ip=ip)
        self.give(asset)
        for q in (token, ip, asset["asset_tag"], ""):
            self.assertEqual(self.page(self.stranger, q), NOTHING, q)

    def test_enduser_never_receives_hostname_or_ip(self):
        """Danh sách và chi tiết tài sản không mang tên máy hay IP, và hồ sơ kỹ thuật vẫn bị chặn."""
        token, ip = rand(), self.new_ip()
        asset = self.asset(hostname="WS-" + token, ip=ip)
        self.give(asset)
        enduser = self.client("enduser")
        page = self.page(enduser, asset["asset_tag"])
        detail = self.ok(enduser.call("GET", f"/api/assets/{asset['id']}"))
        for data in (page["items"][0], detail):
            self.assertNotIn("hostname", data)
            self.assertNotIn("ip_address", data)
            self.assertNotIn(token, str(data))
            self.assertNotIn(ip, str(data))
        self.assertEqual(enduser.call("GET", f"/api/assets/{asset['id']}/inventory")[0], 403)


if __name__ == "__main__":
    unittest.main()
