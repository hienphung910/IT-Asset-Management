"""Test của lõi quét (`app/scanner/`). Chạy trong thư mục `server/`:

    .venv/bin/python -m unittest discover -s tests

Hai nhóm:
- Test logic thuần: không mở socket nào, dùng bộ dò và bộ kết nối giả. Địa chỉ mẫu thuộc dải
  192.0.2.0/24 (TEST-NET-1, dành cho tài liệu) để lỡ có gói nào lọt ra cũng không tới máy thật.
- Lớp `Loopback...`: chạy thật qua socket nhưng CHỈ với 127.0.0.1, với máy chủ SSH và agent SNMP thử
  nghiệm trong `tests/ssh_server.py`, `tests/snmp_agent.py`. Đặt `ITAM_SCANNER_SKIP_LIVE=1` để bỏ nhóm này.
"""
from __future__ import annotations

import base64
import http.server
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from app.scanner import (
    Credential, CredentialGuard, ScanError, ScanOptions, check_address, count_addresses, expand_addresses,
    guess_device_type, run_scan, scan_host, test_credential,
)
from app.scanner import discovery, errors, machine, via_snmp, via_ssh, via_winrm
from app.scanner.__main__ import main as cli_main
from app.scanner.discovery import ProbeResult
from app.scanner.report import DeepData, clean_mac, pick_primary_nic, tidy_report, tidy_software

test_credential.__test__ = False  # tên hàm bắt đầu bằng test_ nhưng không phải test

LIVE = os.environ.get("ITAM_SCANNER_SKIP_LIVE") != "1"
SECRET = "Bi-Mat-Khong-Duoc-Lo-9731"


def resolver_of(table):
    return lambda name: table.get(name, [])


# ============================== Địa chỉ ==============================

class AddressTests(unittest.TestCase):
    def test_valid_forms(self):
        cidr = check_address(" 192.168.1.10/24 ")
        self.assertEqual((cidr.kind, cidr.text, cidr.count), ("cidr", "192.168.1.0/24", 254))
        self.assertEqual(check_address("10.0.0.0/31").count, 2)
        self.assertEqual(check_address("10.0.0.7/32").count, 1)
        full = check_address("192.168.1.10-192.168.1.50")
        self.assertEqual((full.kind, full.count), ("range", 41))
        self.assertEqual(check_address("192.168.1.10-50").text, "192.168.1.10-192.168.1.50")
        self.assertEqual(check_address("192.168.1.10 - 192.168.1.12").count, 3)
        self.assertEqual(check_address("10.1.2.3").kind, "ip")
        name = check_address("May-In.Cty.Local.")
        self.assertEqual((name.kind, name.text), ("hostname", "may-in.cty.local"))
        self.assertEqual(check_address("srv-01").kind, "hostname")

    def test_invalid_forms_raise_vietnamese_error(self):
        for text in ["", "   ", "1.2.3", "300.1.1.1", "10.0.0.0/33", "10.0.0.0/", "10.0.0.5-10.0.0.1", "fe80::1",
                     "1.2.3.4:22", "a b", "-x", "ten_may-.local", "224.0.0.1", "0.1.2.3", "1.2.3.4/24/1",
                     "10.0.0.1-10.0.0", "10.0.0.1-300", "1.2.3.4.5", "abc..def", "x" * 300]:
            with self.subTest(text=text), self.assertRaises(ValueError) as caught:
                check_address(text)
            self.assertRegex(str(caught.exception), "[Đđ]ịa chỉ")

    def test_expand_removes_exclusions_and_duplicates(self):
        plan = expand_addresses(["192.0.2.0/29", "192.0.2.3", "192.0.2.5-192.0.2.9"],
                                ["192.0.2.4", "192.0.2.8-192.0.2.200"])
        self.assertEqual([h.ip for h in plan.hosts],
                         ["192.0.2.1", "192.0.2.2", "192.0.2.3", "192.0.2.5", "192.0.2.6", "192.0.2.7"])
        self.assertEqual(plan.excluded_count, 3)  # .4, .8, .9
        self.assertEqual(plan.address_count, 6)
        self.assertEqual(plan.hosts[0].source, "192.0.2.0/29")

    def test_cidr_exclusion_covers_whole_network(self):
        plan = expand_addresses(["192.0.2.0-192.0.2.255"], ["192.0.2.0/25"])
        self.assertEqual(plan.hosts[0].ip, "192.0.2.128")
        self.assertEqual(plan.excluded_count, 128)

    def test_limit(self):
        with self.assertRaises(ValueError):
            expand_addresses(["10.0.0.0/8"])  # phải bị từ chối ngay, không liệt kê 16 triệu địa chỉ
        self.assertEqual(expand_addresses(["10.0.0.0/20"]).address_count, 4094)
        with self.assertRaises(ValueError):
            expand_addresses(["10.0.0.0/20", "10.0.16.0/24"])
        with self.assertRaises(ValueError):
            expand_addresses(["192.0.2.0/24"], limit=100)
        # trùng nhau thì chỉ đếm một lần
        self.assertEqual(expand_addresses(["192.0.2.0/24", "192.0.2.1-192.0.2.254"], limit=254).address_count, 254)
        # giới hạn đếm trước khi trừ loại trừ
        with self.assertRaises(ValueError):
            expand_addresses(["192.0.2.0/24"], ["192.0.2.0/25"], limit=200)

    def test_count_addresses_for_form(self):
        self.assertEqual(count_addresses(["192.0.2.0/30", "192.0.2.1", "may-a", "MAY-A", "may-b"]), 4)
        with self.assertRaises(ValueError):
            count_addresses(["10.0.0.0/16"])

    def test_hostnames_resolve_and_follow_exclusions(self):
        resolve = resolver_of({"may-a.local": ["192.0.2.10"], "may-b.local": ["192.0.2.20", "192.0.2.21"],
                               "cam.local": ["192.0.2.30"]})
        plan = expand_addresses(["may-a.local", "may-b.local", "192.0.2.10", "khong-co.local", "cam.local"],
                                ["192.0.2.21", "cam.local"], resolver=resolve)
        self.assertEqual([(h.ip, h.source) for h in plan.hosts],
                         [("192.0.2.10", "192.0.2.10"), ("192.0.2.20", "may-b.local")])
        self.assertEqual(plan.unresolved, ["khong-co.local"])
        self.assertEqual(plan.excluded_count, 2)  # 192.0.2.21 và cam.local

    def test_hostname_pointing_to_excluded_ip_is_excluded(self):
        plan = expand_addresses(["may-a.local"], ["192.0.2.0/24"], resolver=resolver_of({"may-a.local": ["192.0.2.10"]}))
        self.assertEqual(plan.hosts, [])
        self.assertEqual(plan.excluded_count, 1)

    def test_excluded_name_resolves_to_ip_inside_range(self):
        plan = expand_addresses(["192.0.2.8/30"], ["tong-dai.local"], resolver=resolver_of({"tong-dai.local": ["192.0.2.9"]}))
        self.assertEqual([h.ip for h in plan.hosts], ["192.0.2.10"])

    def test_unresolvable_exclusion_stops_the_scan(self):
        with self.assertRaises(ValueError) as caught:
            expand_addresses(["192.0.2.0/30"], ["khong-co.local"], resolver=resolver_of({}))
        self.assertIn("khong-co.local", str(caught.exception))

    def test_bad_exclusion_line_raises(self):
        with self.assertRaises(ValueError):
            expand_addresses(["192.0.2.1"], ["192.0.2.999"])


# ============================== Bộ thông tin xác thực và bí mật ==============================

class CredentialTests(unittest.TestCase):
    def test_validation(self):
        Credential("a", "ssh", "root", {"password": "x"})
        Credential("b", "ssh", "root", {"private_key": "k", "passphrase": ""})
        Credential("c", "snmp_v2c", secrets={"community": "public"})
        Credential("d", "snmp_v3", "u", {"auth_password": "12345678"}, "sha")
        Credential.from_dict({"name": "e", "kind": "winrm", "username": "u", "password": "p"})
        bad = [dict(name="", kind="ssh", username="u", secrets={"password": "x"}),
               dict(name="a", kind="telnet", username="u", secrets={"password": "x"}),
               dict(name="a", kind="ssh", secrets={"password": "x"}),
               dict(name="a", kind="ssh", username="u"),
               dict(name="a", kind="winrm", username="u", secrets={"password": ""}),
               dict(name="a", kind="snmp_v2c"),
               dict(name="a", kind="snmp_v3", username="u", secrets={"auth_password": "12345678"}),
               dict(name="a", kind="snmp_v3", username="u", secrets={"auth_password": "short"}, auth_protocol="SHA"),
               dict(name="a", kind="snmp_v3", username="u", secrets={"auth_password": "12345678"},
                    auth_protocol="SHA", priv_protocol="AES"),
               dict(name="a", kind="snmp_v3", username="u", secrets={"auth_password": "12345678"},
                    auth_protocol="SHA", priv_protocol="3DES")]
        for item in bad:
            with self.subTest(item={k: v for k, v in item.items() if k != "secrets"}), self.assertRaises(ValueError):
                Credential(**item)

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ValueError):
            scan_host("192.0.2.1", [Credential("a", "ssh", "u", {"password": "x"}),
                                    {"name": "A", "kind": "snmp_v2c", "community": "c"}],
                      probe=ProbeResult(ip="192.0.2.1", alive=False))

    def test_secrets_never_in_repr(self):
        creds = [Credential("ssh1", "ssh", "root", {"password": SECRET}),
                 Credential("ssh2", "ssh", "root", {"private_key": SECRET, "passphrase": SECRET}),
                 Credential("win", "winrm", "admin", {"password": SECRET}),
                 Credential("v2", "snmp_v2c", secrets={"community": SECRET}),
                 Credential("v3", "snmp_v3", "u", {"auth_password": SECRET, "priv_password": SECRET}, "SHA", "AES")]
        for cred in creds:
            for text in (repr(cred), str(cred), "%s" % [cred], f"{cred!r}"):
                self.assertNotIn(SECRET, text)
        net = FakeNet(lambda protocol, ip, cred: ScanError(errors.AUTH, "Sai thông tin xác thực."))
        result = scan_host("192.0.2.1", creds, probe=alive("192.0.2.1", [22, 5985]), connect=net.connect)
        self.assertNotIn(SECRET, repr(result))
        self.assertNotIn(SECRET, json.dumps(result.to_dict(), ensure_ascii=False))
        tested = test_credential("192.0.2.1", creds[0], connect=net.connect)
        self.assertNotIn(SECRET, repr(tested))
        self.assertNotIn(SECRET, repr(via_snmp.SnmpConnection(("192.0.2.1", 161, creds[4], 1.0, 0), {})))
        self.assertNotIn(SECRET, repr(CredentialGuard()))

    def test_bad_private_key_is_credential_error_without_secret(self):
        with self.assertRaises(ScanError) as caught:
            via_ssh.load_private_key("-----BEGIN OPENSSH PRIVATE KEY-----\n" + SECRET + "\n-----END OPENSSH PRIVATE KEY-----", SECRET)
        self.assertEqual(caught.exception.kind, errors.CREDENTIAL)
        self.assertNotIn(SECRET, str(caught.exception))


# ============================== Dạng báo cáo ==============================

class ReportTests(unittest.TestCase):
    def test_tidy_report_has_every_field_and_cuts(self):
        report = tidy_report({"hostname": "  may\n  01 ", "os_name": "x" * 500, "serial_number": "",
                              "mac_address": "AA-BB-CC-DD-EE-FF", "bios_uuid": "ABCD-EF", "cpu_cores": "8",
                              "cpu_threads": 99999, "memory_mb": -5,
                              "disks": [{"name": "d", "model": "m" * 300, "size_gb": "512.11", "kind": "ssd"}] * 100,
                              "nics": [{"name": "n", "mac": "001122334455", "ipv4": ["10.0.0.%d" % i for i in range(40)]},
                                       {"name": "o", "mac": "khong-phai-mac", "ipv4": None}]})
        self.assertEqual(set(report), {
            "agent_version", "platform", "hostname", "serial_number", "bios_uuid", "manufacturer", "model",
            "bios_version", "os_name", "os_version", "kernel", "cpu_model", "cpu_cores", "cpu_threads", "memory_mb",
            "disks", "mac_address", "ip_address", "nics"})
        self.assertEqual(report["hostname"], "may 01")
        self.assertEqual(len(report["os_name"]), 150)
        self.assertIsNone(report["serial_number"])
        self.assertEqual(report["mac_address"], "aa:bb:cc:dd:ee:ff")
        self.assertEqual(report["bios_uuid"], "abcd-ef")
        self.assertEqual((report["cpu_cores"], report["cpu_threads"], report["memory_mb"]), (8, None, None))
        self.assertEqual(len(report["disks"]), 64)
        self.assertEqual((len(report["disks"][0]["model"]), report["disks"][0]["size_gb"]), (200, 512.1))
        self.assertEqual(len(report["nics"][0]["ipv4"]), 16)
        self.assertEqual(report["nics"][0]["mac"], "00:11:22:33:44:55")
        self.assertIsNone(report["nics"][1]["mac"])
        self.assertEqual(report["nics"][1]["ipv4"], [])

    def test_software_none_is_not_empty_list(self):
        self.assertIsNone(tidy_software(None))       # không thu được
        self.assertEqual(tidy_software([]), [])      # thu được, không có phần mềm nào
        items = tidy_software([{"name": "Zeta", "version": "1"}, {"name": "alpha", "version": None},
                               {"name": "ALPHA", "version": None}, {"name": "", "version": "2"},
                               {"name": "n" * 400, "version": "v" * 200}, {"name": "alpha", "version": "2"}])
        self.assertEqual([i["name"][:5] for i in items], ["alpha", "alpha", "nnnnn", "Zeta"])
        self.assertEqual((len(items[2]["name"]), len(items[2]["version"])), (255, 100))
        self.assertEqual(len(tidy_software([{"name": "p%d" % i} for i in range(10050)])), 10000)

    def test_clean_mac(self):
        self.assertEqual(clean_mac("00-0C-29-43-44-5A"), "00:0c:29:43:44:5a")
        self.assertIsNone(clean_mac("00:00:00:00:00:00"))
        self.assertIsNone(clean_mac("abc"))
        self.assertIsNone(clean_mac(None))

    def test_primary_nic_is_the_scanned_address(self):
        nics = [{"name": "a", "mac": "00:11:22:33:44:01", "ipv4": []},
                {"name": "b", "mac": "00:11:22:33:44:02", "ipv4": ["192.0.2.9"]},
                {"name": "c", "mac": "00:11:22:33:44:03", "ipv4": ["192.0.2.7"]}]
        report = tidy_report({"nics": nics})
        pick_primary_nic(report, "192.0.2.7", "00:11:22:33:44:ff")
        self.assertEqual((report["ip_address"], report["mac_address"]), ("192.0.2.7", "00:11:22:33:44:03"))
        pick_primary_nic(report, "192.0.2.50", "00-11-22-33-44-FF")  # không card nào mang địa chỉ này: lấy theo ARP
        self.assertEqual(report["mac_address"], "00:11:22:33:44:ff")
        pick_primary_nic(report, "192.0.2.50", None)                 # không có ARP: card đầu tiên có IP
        self.assertEqual(report["mac_address"], "00:11:22:33:44:02")

    def test_reports_fit_agent_report_schema(self):
        """Báo cáo của cả ba giao thức phải qua được `AgentReportIn` của server mà không bị sửa gì."""
        try:
            from app.schemas import AgentReportIn
        except Exception as exc:  # noqa: BLE001 - lõi quét không phụ thuộc server; thiếu thì bỏ qua test này
            self.skipTest("không nạp được app.schemas: %s" % type(exc).__name__)
        samples = [via_ssh.parse_linux(LINUX_OUTPUT), via_ssh.parse_macos(MACOS_OUTPUT),
                   DeepData(tidy_report(via_winrm.parse_hardware(WINDOWS_HARDWARE)),
                            tidy_software(via_winrm.parse_software(WINDOWS_SOFTWARE)), "windows"),
                   via_snmp.build_report(SNMP_SWITCH_DATA)]
        for data in samples:
            with self.subTest(platform=data.report["platform"]):
                pick_primary_nic(data.report, "192.0.2.7", "00:11:22:33:44:ff")
                model = AgentReportIn(**data.report, software=data.software or [])
                dumped = model.model_dump()
                dumped.pop("software")
                self.assertEqual(dumped, data.report)


# ============================== Dò máy (phần thuần) ==============================

class DiscoveryParsingTests(unittest.TestCase):
    def test_guess_device_type(self):
        self.assertEqual(guess_device_type([135, 445, 3389]), "windows")
        self.assertEqual(guess_device_type([5985]), "windows")
        self.assertEqual(guess_device_type([22, 80]), "linux")
        self.assertEqual(guess_device_type([22, 445]), "linux")
        self.assertEqual(guess_device_type([80, 443, 9100]), "printer")
        self.assertEqual(guess_device_type([445]), "windows")
        self.assertEqual(guess_device_type([23, 80]), "network")
        self.assertEqual(guess_device_type([80, 443]), "unknown")
        self.assertEqual(guess_device_type([]), "unknown")

    def test_parse_ip_neigh(self):
        text = ("192.0.2.216 dev wlp3s0 lladdr e4:24:6c:61:e2:5d STALE\n"
                "192.0.2.1 dev wlp3s0 lladdr 00:0C:29:43:44:5A REACHABLE\n"
                "192.0.2.77 dev wlp3s0 FAILED\n192.0.2.78 dev wlp3s0 INCOMPLETE\n")
        self.assertEqual(discovery.parse_ip_neigh(text, "192.0.2.1"), ("00:0c:29:43:44:5a", "REACHABLE"))
        self.assertEqual(discovery.parse_ip_neigh(text, "192.0.2.216"), ("e4:24:6c:61:e2:5d", "STALE"))
        self.assertEqual(discovery.parse_ip_neigh(text, "192.0.2.77"), (None, "FAILED"))
        self.assertEqual(discovery.parse_ip_neigh(text, "192.0.2.78"), (None, "INCOMPLETE"))
        self.assertEqual(discovery.parse_ip_neigh(text, "192.0.2.2"), (None, None))  # .216 không được khớp nhầm .2

    def test_parse_proc_arp(self):
        text = ("IP address       HW type     Flags       HW address            Mask     Device\n"
                "192.0.2.216      0x1         0x2         e4:24:6c:61:e2:5d     *        wlp3s0\n"
                "192.0.2.99       0x1         0x0         00:00:00:00:00:00     *        wlp3s0\n")
        self.assertEqual(discovery.parse_proc_arp(text, "192.0.2.216"), "e4:24:6c:61:e2:5d")
        self.assertIsNone(discovery.parse_proc_arp(text, "192.0.2.99"))
        self.assertIsNone(discovery.parse_proc_arp(text, "192.0.2.21"))

    def test_parse_arp_command_windows_and_macos(self):
        windows = ("\nInterface: 192.0.2.137 --- 0x12\n  Internet Address      Physical Address      Type\n"
                   "  192.0.2.1             00-0c-29-43-44-5a     dynamic\n"
                   "  192.0.2.255           ff-ff-ff-ff-ff-ff     static\n")
        self.assertEqual(discovery.parse_arp_command(windows, "192.0.2.1"), "00:0c:29:43:44:5a")
        self.assertIsNone(discovery.parse_arp_command(windows, "192.0.2.13"))
        macos = "? (192.0.2.1) at 0:c:29:43:44:5a on en0 ifscope [ethernet]\n? (192.0.2.9) at (incomplete) on en0\n"
        self.assertEqual(discovery.parse_arp_command(macos, "192.0.2.1"), "00:0c:29:43:44:5a")
        self.assertIsNone(discovery.parse_arp_command(macos, "192.0.2.9"))


# ============================== Đầu ra mẫu của từng giao thức ==============================

LINUX_OUTPUT = """
##ITAM:hostname
web01
##ITAM:dmi
sys_vendor=Dell Inc.
product_name=PowerEdge R640
product_serial=ABC1234
product_uuid=4C4C4544-0042-4310-8031-C2C04F4A5632
bios_version=2.19.1
bios_date=06/04/2023
##ITAM:os
PRETTY_NAME="Ubuntu 22.04.4 LTS"
NAME="Ubuntu"
VERSION_ID="22.04"
VERSION="22.04.4 LTS (Jammy Jellyfish)"
##ITAM:kernel
5.15.0-105-generic
##ITAM:cpuinfo
processor\t: 0
model name\t: Intel(R) Xeon(R) Silver 4210 CPU @ 2.20GHz
physical id\t: 0
core id\t\t: 0
processor\t: 1
model name\t: Intel(R) Xeon(R) Silver 4210 CPU @ 2.20GHz
physical id\t: 0
core id\t\t: 1
processor\t: 2
model name\t: Intel(R) Xeon(R) Silver 4210 CPU @ 2.20GHz
physical id\t: 0
core id\t\t: 0
processor\t: 3
model name\t: Intel(R) Xeon(R) Silver 4210 CPU @ 2.20GHz
physical id\t: 0
core id\t\t: 1
##ITAM:nproc
4
##ITAM:meminfo
MemTotal:       32780180 kB
##ITAM:disks
loop0\t126760\t0\t\t
sda\t1953525168\t1\tST1000NM0033    \tZ1W0ABCD
nvme0n1\t1000215216\t0\tSamsung SSD 970 EVO 500GB\tS466NX0M123456
sr0\t0\t1\tDVD-RW\t
sdb\t0\t1\tCard Reader\t
dm-0\t100\t0\t\t
##ITAM:nics
eno1\t24:6e:96:aa:bb:01
eno2\t24:6e:96:aa:bb:02
##ITAM:addrs
1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever
2: eno1    inet 192.0.2.7/24 brd 192.0.2.255 scope global eno1\\       valid_lft forever preferred_lft forever
2: eno1    inet 192.0.2.8/24 scope global secondary eno1\\       valid_lft forever preferred_lft forever
5: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\\       valid_lft forever preferred_lft forever
##ITAM:dpkg
nginx\t1.18.0-6ubuntu14.4\tii
openssl\t3.0.2-0ubuntu1.15\tii
old-package\t1.0\trc
##RC:0
##ITAM:snap
Name   Version   Rev    Tracking       Publisher   Notes
core22 20240111  1122   latest/stable  canonical   base
##RC:0
##ITAM:end
"""

MACOS_HARDWARE = {
    "SPHardwareDataType": [{"machine_model": "MacBookPro18,3", "machine_name": "MacBook Pro", "serial_number": "C02XXXXXXX",
                            "platform_UUID": "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", "boot_rom_version": "10151.101.3",
                            "chip_type": "Apple M1 Pro", "number_processors": "proc 8:6:2"}],
    "SPStorageDataType": [
        {"_name": "Macintosh HD", "size_in_bytes": 494384795648,
         "physical_drive": {"device_name": "APPLE SSD AP0512R", "medium_type": "ssd"}},
        {"_name": "Data", "size_in_bytes": 494384795648,
         "physical_drive": {"device_name": "APPLE SSD AP0512R", "medium_type": "ssd"}}],
    "SPNetworkDataType": [
        {"_name": "Wi-Fi", "Ethernet": {"MAC Address": "a4:83:e7:11:22:33"}, "IPv4": {"Addresses": ["192.0.2.7"]}},
        {"_name": "Thunderbolt Bridge", "Ethernet": {"MAC Address": "36:aa:bb:cc:dd:00"}},
        {"_name": "VPN"}],
}
MACOS_APPS = {"SPApplicationsDataType": [{"_name": "Safari", "version": "17.4"}, {"_name": "Xcode", "version": "15.3"},
                                         {"version": "1.0"}]}
MACOS_OUTPUT = "\n".join([
    "##ITAM:hostname", "mbp-ketoan.local", "##ITAM:kernel", "23.4.0", "##ITAM:osver", "14.4.1",
    "##ITAM:sysctl", "8", "8", "17179869184",
    "##ITAM:hardware", json.dumps(MACOS_HARDWARE, indent=2),
    "##ITAM:apps", json.dumps(MACOS_APPS, indent=2), "##RC:0", "##ITAM:end", ""])

WINDOWS_HARDWARE = {
    "system": {"Manufacturer": "Dell Inc.", "Model": "Latitude 5420", "TotalPhysicalMemory": 16909926400,
               "DNSHostName": "KT-LAPTOP-07", "Name": "KT-LAPTOP-07"},
    "product": {"UUID": "4C4C4544-0051-3510-8052-B4C04F4D4D33", "IdentifyingNumber": "4Q5RMM3"},
    "bios": {"SerialNumber": "4Q5RMM3", "SMBIOSBIOSVersion": "1.31.0"},
    "os": {"Caption": "Microsoft Windows 11 Pro", "Version": "10.0.22631", "BuildNumber": "22631"},
    "cpu": [{"Name": "11th Gen Intel(R) Core(TM) i5-1145G7 @ 2.60GHz", "NumberOfCores": 4, "NumberOfLogicalProcessors": 8}],
    "disks": [{"Index": 0, "Model": "KXG60ZNV512G NVMe KIOXIA 512GB", "SerialNumber": "  8CE0_0000_0000_0001.", "Size": 512105932800},
              {"Index": 1, "Model": "Generic Card Reader", "SerialNumber": None, "Size": None}],
    "media": {"0": "SSD"},
    "nics": [{"Name": "Intel(R) Ethernet Connection I219-LM", "MACAddress": "A4:BB:6D:11:22:33", "InterfaceIndex": 12,
              "PNPDeviceID": "PCI\\VEN_8086&DEV_15FB"},
             {"Name": "VirtualBox Host-Only Ethernet Adapter", "MACAddress": "0A:00:27:00:00:0B", "InterfaceIndex": 11,
              "PNPDeviceID": "ROOT\\NET\\0000"},
             {"Name": "Bluetooth Device (Personal Area Network)", "MACAddress": "A4:BB:6D:11:22:37", "InterfaceIndex": 7,
              "PNPDeviceID": "BTH\\MS_BTHPAN\\6&1"},
             {"Name": "Intel(R) Wi-Fi 6 AX201", "MACAddress": None, "InterfaceIndex": 5, "PNPDeviceID": "PCI\\VEN_8086"}],
    # chỉ một card có IP: PowerShell trả một đối tượng thay vì mảng
    "ips": {"InterfaceIndex": 12, "IPAddress": ["192.0.2.7", "fe80::1c2d:3e4f:5a6b:7c8d"]},
}
WINDOWS_SOFTWARE = {"ok": True, "items": [{"DisplayName": "7-Zip 23.01 (x64)", "DisplayVersion": "23.01"},
                                          {"DisplayName": "Google Chrome", "DisplayVersion": "124.0.6367.61"},
                                          {"DisplayName": "Google Chrome", "DisplayVersion": "124.0.6367.61"},
                                          {"DisplayName": None, "DisplayVersion": "1"}]}

SNMP_SWITCH_DATA = {
    "system": {via_snmp.SYS_DESCR: b"Cisco IOS Software, C2960 Software, Version 15.0(2)SE11\x00",
               via_snmp.SYS_OBJECT_ID: "1.3.6.1.4.1.9.1.716", via_snmp.SYS_NAME: b"sw-tang2", via_snmp.SYS_SERVICES: 6},
    "if_mac": {1: bytes.fromhex("001b54aabbc0"), 10001: bytes.fromhex("001b54aabb81"), 10501: b"", 99: bytes(6)},
    "if_descr": {1: b"Vlan1", 10001: b"FastEthernet0/1", 10501: b"Null0"},
    "if_name": {1: b"Vl1"},
    "if_type": {1: 53, 10001: 6, 10501: 1},
    "ip_if": {"192.0.2.7": 1, "127.0.0.1": 1},
    "entity": {via_snmp.ENT_CLASS: {1001: 3, 1002: 6}, via_snmp.ENT_SERIAL: {1001: b"FOC1234X5YZ", 1002: b"PSU998877"},
               via_snmp.ENT_MFG: {1001: b"cisco"}, via_snmp.ENT_MODEL: {1001: b"WS-C2960-24TT-L"},
               via_snmp.ENT_SOFTWARE: {1001: b"15.0(2)SE11"}, via_snmp.ENT_FIRMWARE: {1001: b"12.2(53r)SEY3"}},
}


class SshParsingTests(unittest.TestCase):
    def test_linux_output_to_report(self):
        data = via_ssh.parse_linux(LINUX_OUTPUT)
        r = data.report
        self.assertEqual(data.device_type, "linux")
        self.assertEqual((r["platform"], r["hostname"], r["manufacturer"], r["model"]),
                         ("linux", "web01", "Dell Inc.", "PowerEdge R640"))
        self.assertEqual((r["serial_number"], r["bios_uuid"]), ("ABC1234", "4c4c4544-0042-4310-8031-c2c04f4a5632"))
        self.assertEqual(r["bios_version"], "2.19.1 06/04/2023")
        self.assertEqual((r["os_name"], r["os_version"], r["kernel"]),
                         ("Ubuntu", "22.04.4 LTS (Jammy Jellyfish)", "5.15.0-105-generic"))
        self.assertEqual((r["cpu_model"], r["cpu_cores"], r["cpu_threads"], r["memory_mb"]),
                         ("Intel(R) Xeon(R) Silver 4210 CPU @ 2.20GHz", 2, 4, 32011))
        self.assertEqual(r["disks"], [
            {"name": "nvme0n1", "model": "Samsung SSD 970 EVO 500GB", "serial": "S466NX0M123456", "size_gb": 512.1, "kind": "ssd"},
            {"name": "sda", "model": "ST1000NM0033", "serial": "Z1W0ABCD", "size_gb": 1000.2, "kind": "hdd"}])
        self.assertEqual(r["nics"], [{"name": "eno1", "mac": "24:6e:96:aa:bb:01", "ipv4": ["192.0.2.7", "192.0.2.8"]},
                                     {"name": "eno2", "mac": "24:6e:96:aa:bb:02", "ipv4": []}])
        self.assertEqual(data.software, [{"name": "core22 (snap)", "version": "20240111"},
                                         {"name": "nginx", "version": "1.18.0-6ubuntu14.4"},
                                         {"name": "openssl", "version": "3.0.2-0ubuntu1.15"}])
        self.assertEqual(data.notes, [])

    def test_linux_without_root_and_without_package_manager(self):
        output = ("##ITAM:hostname\nbox\n##ITAM:dmi\nsys_vendor=ACME\nproduct_name=X1\nproduct_serial=\n"
                  "product_uuid=\nbios_version=\nbios_date=\n##ITAM:os\n##ITAM:nproc\n2\n##ITAM:end\n")
        data = via_ssh.parse_linux(output)
        self.assertIsNone(data.report["serial_number"])
        self.assertIsNone(data.report["bios_uuid"])
        self.assertEqual((data.report["os_name"], data.report["cpu_cores"], data.report["cpu_threads"]), ("Linux", 2, 2))
        self.assertIsNone(data.software)  # không có trình quản lý gói nào trả lời: KHÔNG THU ĐƯỢC
        self.assertEqual(len(data.notes), 2)

    def test_linux_software_sources(self):
        base = "##ITAM:hostname\nbox\n"
        # dpkg chạy được nhưng không có gói nào: danh sách rỗng, không phải None
        self.assertEqual(via_ssh.parse_linux(base + "##ITAM:dpkg\n##RC:0\n##ITAM:end\n").software, [])
        # dpkg lỗi và không còn nguồn nào khác: không thu được
        self.assertIsNone(via_ssh.parse_linux(base + "##ITAM:dpkg\nrác\n##RC:2\n##ITAM:end\n").software)
        # không có dpkg thì dùng rpm; có dpkg rồi thì bỏ qua rpm (như agent)
        rpm = "##ITAM:rpm\nbash\t5.1.8-9.el9\nopenssl\t3.0.7-27.el9\n##RC:0\n"
        self.assertEqual(via_ssh.parse_linux(base + rpm + "##ITAM:end\n").software,
                         [{"name": "bash", "version": "5.1.8-9.el9"}, {"name": "openssl", "version": "3.0.7-27.el9"}])
        both = via_ssh.parse_linux(base + "##ITAM:dpkg\nnginx\t1.0\tii \n##RC:0\n" + rpm + "##ITAM:end\n").software
        self.assertEqual([i["name"] for i in both], ["nginx"])
        pacman = via_ssh.parse_linux(base + "##ITAM:pacman\nlinux 6.8.7.arch1-1\n##RC:0\n"
                                            "##ITAM:flatpak\norg.gimp.GIMP\t2.10.36\n##RC:0\n##ITAM:end\n").software
        self.assertEqual(pacman, [{"name": "linux", "version": "6.8.7.arch1-1"},
                                  {"name": "org.gimp.GIMP (flatpak)", "version": "2.10.36"}])

    def test_macos_output_to_report(self):
        data = via_ssh.parse_macos(MACOS_OUTPUT)
        r = data.report
        self.assertEqual((data.device_type, r["platform"], r["manufacturer"], r["model"]),
                         ("macos", "macos", "Apple", "MacBookPro18,3"))
        self.assertEqual((r["hostname"], r["os_name"], r["os_version"], r["kernel"]),
                         ("mbp-ketoan.local", "macOS", "14.4.1", "23.4.0"))
        self.assertEqual((r["serial_number"], r["bios_uuid"]), ("C02XXXXXXX", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"))
        self.assertEqual((r["cpu_model"], r["cpu_cores"], r["cpu_threads"], r["memory_mb"]), ("Apple M1 Pro", 8, 8, 16384))
        self.assertEqual(r["disks"], [{"name": "APPLE SSD AP0512R", "model": "APPLE SSD AP0512R", "serial": None,
                                       "size_gb": 494.4, "kind": "ssd"}])
        self.assertEqual(r["nics"], [{"name": "Wi-Fi", "mac": "a4:83:e7:11:22:33", "ipv4": ["192.0.2.7"]},
                                     {"name": "Thunderbolt Bridge", "mac": "36:aa:bb:cc:dd:00", "ipv4": []}])
        self.assertEqual(data.software, [{"name": "Safari", "version": "17.4"}, {"name": "Xcode", "version": "15.3"}])

    def test_macos_apps_failure_gives_none(self):
        output = MACOS_OUTPUT.replace("##RC:0", "##RC:1")
        self.assertIsNone(via_ssh.parse_macos(output).software)
        broken = "##ITAM:hostname\nmac\n##ITAM:hardware\n{khong phai json\n##ITAM:apps\n##RC:0\n##ITAM:end\n"
        data = via_ssh.parse_macos(broken)
        self.assertEqual(data.report["hostname"], "mac")
        self.assertIsNone(data.software)

    def test_key_types_follow_known_keys(self):
        self.assertEqual(via_ssh._key_type_of("rsa-sha2-512"), "ssh-rsa")
        self.assertEqual(via_ssh._key_type_of("ssh-ed25519-cert-v01@openssh.com"), "ssh-ed25519")
        self.assertEqual(via_ssh._key_type_of("ecdsa-sha2-nistp256"), "ecdsa-sha2-nistp256")


class WinrmParsingTests(unittest.TestCase):
    def test_command_lines_fit_cmd_limit(self):
        for script in (via_winrm.HARDWARE_SCRIPT, via_winrm.SOFTWARE_SCRIPT):
            self.assertLess(via_winrm.command_line_length(script), via_winrm.MAX_COMMAND_LINE)

    def test_encoded_script_round_trip(self):
        decoded = base64.b64decode(via_winrm.encode_script(via_winrm.SOFTWARE_SCRIPT)).decode("utf-16-le")
        self.assertIn("Registry::HKEY_LOCAL_MACHINE", decoded)
        self.assertNotIn("\n\n", decoded)

    def test_decode_output_base64_and_raw(self):
        raw = json.dumps(WINDOWS_HARDWARE)
        encoded = base64.b64encode(raw.encode("utf-8"))
        self.assertEqual(via_winrm.decode_output(b"#< CLIXML noise\r\n" + encoded + b"\r\n"), WINDOWS_HARDWARE)
        self.assertEqual(via_winrm.decode_output(raw.encode("utf-8")), WINDOWS_HARDWARE)  # Constrained Language Mode
        self.assertIsNone(via_winrm.decode_output(b""))
        self.assertIsNone(via_winrm.decode_output(b"Access is denied."))

    def test_hardware_json_to_report(self):
        r = tidy_report(via_winrm.parse_hardware(WINDOWS_HARDWARE))
        self.assertEqual((r["platform"], r["hostname"], r["manufacturer"], r["model"]),
                         ("windows", "KT-LAPTOP-07", "Dell Inc.", "Latitude 5420"))
        self.assertEqual((r["serial_number"], r["bios_uuid"], r["bios_version"]),
                         ("4Q5RMM3", "4c4c4544-0051-3510-8052-b4c04f4d4d33", "1.31.0"))
        self.assertEqual((r["os_name"], r["os_version"], r["kernel"]), ("Microsoft Windows 11 Pro", "10.0.22631", "22631"))
        self.assertEqual((r["cpu_cores"], r["cpu_threads"], r["memory_mb"]), (4, 8, 16126))
        self.assertEqual(r["disks"], [{"name": "Disk 0", "model": "KXG60ZNV512G NVMe KIOXIA 512GB",
                                       "serial": "8CE0_0000_0000_0001", "size_gb": 512.1, "kind": "ssd"}])
        # card ảo (ROOT\, BTH) và card không có MAC bị bỏ; IPv6 bị bỏ
        self.assertEqual(r["nics"], [{"name": "Intel(R) Ethernet Connection I219-LM", "mac": "a4:bb:6d:11:22:33",
                                      "ipv4": ["192.0.2.7"]}])

    def test_hardware_with_single_objects_and_missing_parts(self):
        data = {"system": {"Name": "PC1"}, "cpu": {"Name": "CPU", "NumberOfCores": 2, "NumberOfLogicalProcessors": 4},
                "disks": {"Index": 0, "Model": "D", "SerialNumber": "S", "Size": "256060514304"}, "nics": None, "ips": None}
        r = tidy_report(via_winrm.parse_hardware(data))
        self.assertEqual((r["hostname"], r["cpu_cores"], r["cpu_threads"], r["disks"][0]["size_gb"], r["nics"]),
                         ("PC1", 2, 4, 256.1, []))
        with self.assertRaises(ScanError) as caught:
            via_winrm.parse_hardware(None)
        self.assertEqual(caught.exception.kind, errors.COLLECT)

    def test_software(self):
        items = tidy_software(via_winrm.parse_software(WINDOWS_SOFTWARE))
        self.assertEqual(items, [{"name": "7-Zip 23.01 (x64)", "version": "23.01"},
                                 {"name": "Google Chrome", "version": "124.0.6367.61"}])
        self.assertEqual(via_winrm.parse_software({"ok": True, "items": []}), [])          # máy không có phần mềm
        self.assertEqual(via_winrm.parse_software({"ok": True, "items": {"DisplayName": "A", "DisplayVersion": 1}}),
                         [{"name": "A", "version": 1}])
        self.assertIsNone(via_winrm.parse_software({"ok": False, "items": []}))            # không đọc được registry
        self.assertIsNone(via_winrm.parse_software(None))


class SnmpParsingTests(unittest.TestCase):
    def test_switch_data_to_report(self):
        data = via_snmp.build_report(SNMP_SWITCH_DATA)
        r = data.report
        self.assertEqual(data.device_type, "network")
        self.assertIsNone(data.software)  # SNMP không thu phần mềm
        self.assertEqual((r["platform"], r["hostname"], r["serial_number"], r["manufacturer"], r["model"]),
                         ("network", "sw-tang2", "FOC1234X5YZ", "cisco", "WS-C2960-24TT-L"))
        self.assertEqual((r["os_name"], r["os_version"], r["bios_version"]),
                         ("Cisco IOS Software, C2960 Software, Version 15.0(2)SE11", "15.0(2)SE11", "12.2(53r)SEY3"))
        self.assertEqual(r["nics"], [{"name": "Vl1", "mac": "00:1b:54:aa:bb:c0", "ipv4": ["192.0.2.7"]},
                                     {"name": "FastEthernet0/1", "mac": "00:1b:54:aa:bb:81", "ipv4": []}])

    def test_printer_and_ups(self):
        printer = via_snmp.build_report({
            "system": {via_snmp.SYS_DESCR: b"HP ETHERNET MULTI-ENVIRONMENT,JETDIRECT", via_snmp.SYS_OBJECT_ID: "1.3.6.1.4.1.11.2.3.9.1",
                       via_snmp.SYS_NAME: b"NPI1A2B3C", via_snmp.HR_MEMORY_SIZE: 262144},
            "printer_serial": [b"PHBQD12345"], "hr_types": {1: "1.3.6.1.2.1.25.3.1.5"},
            "hr_descr": {1: b"HP LaserJet Pro M404dn"}, "if_mac": {2: bytes.fromhex("a0d3c11a2b3c")}})
        self.assertEqual(printer.device_type, "printer")
        self.assertEqual((printer.report["serial_number"], printer.report["model"], printer.report["manufacturer"],
                          printer.report["memory_mb"], printer.report["nics"][0]["name"]),
                         ("PHBQD12345", "HP LaserJet Pro M404dn", "HP", 256, "if2"))
        ups = via_snmp.build_report({"system": {
            via_snmp.SYS_DESCR: b"APC Web/SNMP Management Card", via_snmp.SYS_OBJECT_ID: "1.3.6.1.4.1.318.1.3.27",
            via_snmp.UPS_IDENT_MANUFACTURER: b"American Power Conversion Corp.", via_snmp.UPS_IDENT_MODEL: b"Smart-UPS 1500",
            via_snmp.UPS_IDENT_SOFTWARE: b"UPS 09.3", via_snmp.APC_UPS_SERIAL: b"AS1234567890"}})
        self.assertEqual(ups.device_type, "ups")
        self.assertEqual((ups.report["serial_number"], ups.report["model"], ups.report["manufacturer"], ups.report["os_version"]),
                         ("AS1234567890", "Smart-UPS 1500", "American Power Conversion Corp.", "UPS 09.3"))

    def test_classify(self):
        c = via_snmp.classify
        self.assertEqual(c("Linux srv 5.15.0 #1 SMP x86_64", "1.3.6.1.4.1.8072.3.2.10"), "linux")
        self.assertEqual(c("Hardware: Intel64 - Software: Windows Version 6.3", "1.3.6.1.4.1.311.1.1.3.1.2"), "windows")
        self.assertEqual(c("Darwin mac 23.4.0", None), "macos")
        self.assertEqual(c("RouterOS RB4011", "1.3.6.1.4.1.14988.1"), "network")
        self.assertEqual(c("Linux router 5.4", "1.3.6.1.4.1.14988.1"), "network")
        self.assertEqual(c("ProCurve J9019B Switch 2510B-24", "1.3.6.1.4.1.11.2.3.7.11.87", 2), "network")
        self.assertEqual(c("KYOCERA Document Solutions Printing System", "1.3.6.1.4.1.1347.41"), "printer")
        self.assertEqual(c("Thiết bị lạ", "1.3.6.1.4.1.99999.1"), "unknown")
        self.assertEqual(c("Thiết bị lạ", None, has_ups_mib=True), "ups")
        self.assertEqual(c(None, None), "unknown")

    def test_value_helpers(self):
        self.assertEqual(via_snmp.mac_of(bytes.fromhex("001122334455")), "00:11:22:33:44:55")
        self.assertIsNone(via_snmp.mac_of(bytes(6)))
        self.assertIsNone(via_snmp.mac_of(b"\x00\x11"))
        self.assertEqual(via_snmp.text_of(b"abc\x00\r\n"), "abc")
        self.assertIsNone(via_snmp.text_of(b"\x00"))
        self.assertEqual(via_snmp.enterprise_of("1.3.6.1.4.1.9.1.716"), 9)
        self.assertIsNone(via_snmp.enterprise_of("1.3.6.1.2.1"))


# ============================== Bộ dò và bộ kết nối giả ==============================

def alive(ip, ports=(22,), mac=None):
    return ProbeResult(ip=ip, alive=True, open_ports=list(ports), seen_by=["tcp"], mac_address=mac,
                       device_type=guess_device_type(ports))


class FakeConnection:
    host_key = None

    def __init__(self, protocol, collect_error=None):
        self.protocol = protocol
        self.collect_error = collect_error
        self.closed = False

    def describe(self):
        return "máy giả"

    def collect(self):
        if self.collect_error is not None:
            raise self.collect_error
        report = tidy_report({"platform": "linux", "hostname": "gia", "nics": [{"name": "e0", "mac": "02:00:00:00:00:01"}]})
        return DeepData(report, [] if self.protocol != "snmp" else None, "network" if self.protocol == "snmp" else "linux")

    def close(self):
        self.closed = True


class FakeNet:
    """Thay cho `machine.default_connect`. `behave(protocol, ip, cred)` trả None (đăng nhập được), một
    ngoại lệ để ném, hoặc một FakeConnection."""

    def __init__(self, behave, delay=0.0):
        self.behave = behave
        self.delay = delay
        self.calls = []
        self.connections = []
        self.lock = threading.Lock()
        self.active = {}
        self.peak = {}
        self.threads = set()

    def connect(self, protocol, ip, cred, probe, options, known_keys):
        with self.lock:
            self.calls.append((protocol, ip, cred.name))
            self.threads.add(threading.get_ident())
            self.active[cred.name] = self.active.get(cred.name, 0) + 1
            self.peak[cred.name] = max(self.peak.get(cred.name, 0), self.active[cred.name])
        try:
            if self.delay:
                time.sleep(self.delay)
            out = self.behave(protocol, ip, cred)
        finally:
            with self.lock:
                self.active[cred.name] -= 1
        if isinstance(out, BaseException):
            raise out
        connection = out or FakeConnection(protocol)
        with self.lock:
            self.connections.append(connection)
        return connection

    def names(self, ip=None):
        return [name for _, host, name in self.calls if ip is None or host == ip]


def ssh_cred(name):
    return Credential(name, "ssh", "u", {"password": SECRET})


AUTH_ERROR = lambda *a: ScanError(errors.AUTH, "Sai thông tin xác thực.")  # noqa: E731


class NoNetworkTestCase(unittest.TestCase):
    """Bảo đảm các test dùng bộ giả không gửi gói tin nào: mọi hàm chạm mạng đều bị chặn."""

    def setUp(self):
        boom = AssertionError("test logic thuần không được chạm mạng")
        for target in ("app.scanner.machine.probe_host", "app.scanner.session.probe_host",
                       "app.scanner.machine._snmp_closed", "app.scanner.addresses.system_resolver"):
            patcher = mock.patch(target, side_effect=boom)
            patcher.start()
            self.addCleanup(patcher.stop)


class ScanHostTests(NoNetworkTestCase):
    def test_not_alive(self):
        result = scan_host("192.0.2.1", [ssh_cred("a")], probe=ProbeResult(ip="192.0.2.1", alive=False),
                           connect=FakeNet(AUTH_ERROR).connect)
        self.assertEqual((result.alive, result.outcome, result.reason), (False, None, "not_alive"))
        self.assertTrue(result.message)

    def test_shallow_without_credentials_or_matching_port(self):
        net = FakeNet(lambda *a: None)
        result = scan_host("192.0.2.1", [], probe=alive("192.0.2.1", [22], mac="00:11:22:33:44:55"), connect=net.connect)
        self.assertEqual((result.outcome, result.reason, result.mac_address, result.device_type),
                         ("shallow", "no_credentials", "00:11:22:33:44:55", "linux"))
        result = scan_host("192.0.2.1", [ssh_cred("a"), Credential("w", "winrm", "u", {"password": SECRET})],
                           probe=alive("192.0.2.1", [80, 443]), connect=net.connect)
        self.assertEqual((result.outcome, result.reason), ("shallow", "no_matching_port"))
        self.assertEqual(net.calls, [])  # không thử giao thức nào khi cổng của nó không mở

    def test_only_protocols_with_open_port_and_credential(self):
        net = FakeNet(AUTH_ERROR)
        creds = [ssh_cred("s"), Credential("w", "winrm", "u", {"password": SECRET}),
                 Credential("c", "snmp_v2c", secrets={"community": SECRET})]
        scan_host("192.0.2.1", creds, probe=alive("192.0.2.1", [5986]), connect=net.connect)
        self.assertEqual(net.calls, [("winrm", "192.0.2.1", "w"), ("snmp", "192.0.2.1", "c")])

    def test_deep_result_uses_first_working_credential(self):
        net = FakeNet(lambda protocol, ip, cred: None if cred.name == "dung" else AUTH_ERROR())
        result = scan_host("192.0.2.7", [ssh_cred("sai"), ssh_cred("dung"), ssh_cred("khong-toi")],
                           probe=alive("192.0.2.7", [22], mac="00:11:22:33:44:55"), connect=net.connect, source="192.0.2.0/24")
        self.assertEqual((result.outcome, result.protocol, result.credential, result.reason, result.message),
                         ("deep", "ssh", "dung", None, None))
        self.assertEqual(net.names(), ["sai", "dung"])
        self.assertEqual((result.report["ip_address"], result.report["mac_address"], result.hostname, result.source),
                         ("192.0.2.7", "00:11:22:33:44:55", "gia", "192.0.2.0/24"))
        self.assertEqual(result.software, [])
        self.assertEqual([(a.credential, a.kind) for a in result.attempts], [("sai", "auth"), ("dung", None)])
        self.assertTrue(net.connections[0].closed)

    def test_auth_failure_and_connection_failure_are_told_apart(self):
        wrong = scan_host("192.0.2.1", [ssh_cred("a")], probe=alive("192.0.2.1"), connect=FakeNet(AUTH_ERROR).connect)
        self.assertEqual((wrong.outcome, wrong.reason), ("shallow", "auth"))
        self.assertIn("«a»", wrong.message)
        for kind in (errors.UNREACHABLE, errors.TIMEOUT):
            net = FakeNet(lambda *a, kind=kind: ScanError(kind, "Không kết nối được."))
            down = scan_host("192.0.2.1", [ssh_cred("a"), ssh_cred("b")], probe=alive("192.0.2.1"), connect=net.connect)
            self.assertEqual((down.outcome, down.reason), ("shallow", kind))
            self.assertEqual(net.names(), ["a"])  # cổng không kết nối được thì không thử bộ thứ hai cùng giao thức

    def test_rule1_stops_after_three_consecutive_auth_failures(self):
        net = FakeNet(AUTH_ERROR)
        creds = [Credential("w1", "winrm", "u", {"password": SECRET}), Credential("w2", "winrm", "u", {"password": SECRET}),
                 ssh_cred("s1"), ssh_cred("s2"), ssh_cred("s3"),
                 Credential("v3", "snmp_v3", "u", {"auth_password": SECRET}, "SHA")]
        result = scan_host("192.0.2.1", creds, probe=alive("192.0.2.1", [22, 5985]), connect=net.connect)
        self.assertEqual(net.names(), ["w1", "w2", "s1"])  # đúng 3 lần, kể cả khi đổi giao thức
        self.assertEqual((result.outcome, result.reason), ("shallow", "auth"))
        self.assertIn("3 lần sai", result.message)

    def test_rule1_still_tries_snmp_v2c_which_has_no_account(self):
        net = FakeNet(lambda protocol, ip, cred: None if protocol == "snmp" else AUTH_ERROR())
        creds = [ssh_cred("s1"), ssh_cred("s2"), ssh_cred("s3"), ssh_cred("s4"),
                 Credential("v3", "snmp_v3", "u", {"auth_password": SECRET}, "SHA"),
                 Credential("cong-dong", "snmp_v2c", secrets={"community": SECRET})]
        result = scan_host("192.0.2.1", creds, probe=alive("192.0.2.1"), connect=net.connect)
        self.assertEqual(net.names(), ["s1", "s2", "s3", "cong-dong"])  # s4 và v3 (có tài khoản) bị bỏ
        self.assertEqual((result.outcome, result.protocol, result.credential), ("deep", "snmp", "cong-dong"))
        self.assertIsNone(result.software)

    def test_rule1_other_errors_neither_count_nor_reset(self):
        def behave(protocol, ip, cred):
            if cred.name == "khoa-hong":
                return ScanError(errors.CREDENTIAL, "Khóa riêng hỏng.")
            if cred.name == "bi-tu-choi":
                return ScanError(errors.REFUSED, "Máy không nhận mật khẩu.")
            return AUTH_ERROR()
        net = FakeNet(behave)
        creds = [ssh_cred("a"), ssh_cred("khoa-hong"), ssh_cred("b"), ssh_cred("bi-tu-choi"), ssh_cred("c"), ssh_cred("d")]
        scan_host("192.0.2.1", creds, probe=alive("192.0.2.1"), connect=net.connect)
        self.assertEqual(net.names(), ["a", "khoa-hong", "b", "bi-tu-choi", "c"])  # a, b, c là 3 lần sai; d không được thử

    def test_rule1_resets_after_a_successful_login(self):
        def behave(protocol, ip, cred):
            if cred.name == "vao-duoc":
                return FakeConnection(protocol, ScanError(errors.UNSUPPORTED, "Không phải Linux hay macOS."))
            return AUTH_ERROR()
        net = FakeNet(behave)
        creds = [Credential("w1", "winrm", "u", {"password": SECRET}), Credential("w2", "winrm", "u", {"password": SECRET}),
                 ssh_cred("vao-duoc"), ssh_cred("s2"),
                 Credential("v3a", "snmp_v3", "u", {"auth_password": SECRET}, "SHA"),
                 Credential("v3b", "snmp_v3", "u", {"auth_password": SECRET}, "SHA"),
                 Credential("v3c", "snmp_v3", "u", {"auth_password": SECRET}, "SHA"),
                 Credential("v3d", "snmp_v3", "u", {"auth_password": SECRET}, "SHA")]
        result = scan_host("192.0.2.1", creds, probe=alive("192.0.2.1", [22, 5985]), connect=net.connect)
        # w1, w2 sai (2 lần); vao-duoc đăng nhập được nên đếm lại từ 0 và bỏ qua s2; rồi v3a, v3b, v3c là 3 lần sai
        self.assertEqual(net.names(), ["w1", "w2", "vao-duoc", "v3a", "v3b", "v3c"])
        self.assertEqual((result.outcome, result.reason), ("shallow", "auth"))

    def test_login_ok_but_collect_fails_is_error(self):
        net = FakeNet(lambda protocol, ip, cred: FakeConnection(protocol, ScanError(errors.COLLECT, "PowerShell bị chặn.")))
        result = scan_host("192.0.2.1", [Credential("w", "winrm", "u", {"password": SECRET})],
                           probe=alive("192.0.2.1", [5985]), connect=net.connect)
        self.assertEqual((result.outcome, result.reason, result.protocol, result.credential),
                         ("error", "collect", "winrm", "w"))
        self.assertIsNone(result.report)
        self.assertTrue(net.connections[0].closed)

    def test_unexpected_exception_becomes_error_result(self):
        net = FakeNet(lambda *a: RuntimeError("chi tiết nội bộ " + SECRET))
        result = scan_host("192.0.2.1", [ssh_cred("a")], probe=alive("192.0.2.1"), connect=net.connect)
        self.assertEqual((result.outcome, result.reason), ("error", "internal"))
        self.assertIn("RuntimeError", result.message)
        self.assertNotIn(SECRET, result.message)  # không ghép nội dung ngoại lệ của thư viện vào thông báo
        boom = FakeNet(lambda protocol, ip, cred: FakeConnection(protocol, RuntimeError("x")))
        result = scan_host("192.0.2.1", [ssh_cred("a")], probe=alive("192.0.2.1"), connect=boom.connect)
        self.assertEqual((result.outcome, result.reason), ("error", "internal"))

    def test_host_key_mismatch_skips_other_ssh_credentials(self):
        net = FakeNet(lambda *a: ScanError(errors.HOST_KEY, "Khóa máy chủ đã đổi.", host_key="ssh-ed25519 SHA256:moi"))
        result = scan_host("192.0.2.1", [ssh_cred("a"), ssh_cred("b")], probe=alive("192.0.2.1"), connect=net.connect,
                           known_host_keys={"192.0.2.1": ["ssh-ed25519 SHA256:cu"]})
        self.assertEqual(net.names(), ["a"])
        self.assertEqual((result.outcome, result.reason, result.ssh_host_key), ("shallow", "host_key", "ssh-ed25519 SHA256:moi"))

    def test_known_host_keys_are_passed_per_host(self):
        seen = []

        def connect(protocol, ip, cred, probe, options, known_keys):
            seen.append(known_keys)
            return FakeConnection(protocol)
        scan_host("192.0.2.1", [ssh_cred("a")], probe=alive("192.0.2.1"), connect=connect,
                  known_host_keys={"192.0.2.1": ["k1"], "192.0.2.2": ["k2"]})
        self.assertEqual(seen, [["k1"]])

    def test_messages_fit_database_column(self):
        net = FakeNet(lambda protocol, ip, cred: ScanError(errors.REFUSED, "Lý do rất dài. " * 30 + cred.name))
        result = scan_host("192.0.2.1", [ssh_cred("bo-%d" % i) for i in range(30)], probe=alive("192.0.2.1"), connect=net.connect)
        self.assertLessEqual(len(result.message), 500)


class CredentialTestTests(NoNetworkTestCase):
    def test_ok_and_failures(self):
        ok = test_credential("192.0.2.1", ssh_cred("a"), connect=FakeNet(lambda *a: None).connect)
        self.assertTrue(ok.ok)
        self.assertEqual(ok.protocol, "ssh")
        self.assertIn("SSH", ok.message)
        self.assertIn("máy giả", ok.message)
        self.assertGreaterEqual(ok.seconds, 0)
        wrong = test_credential("may-a.local", {"name": "w", "kind": "winrm", "username": "u", "password": SECRET},
                                connect=FakeNet(AUTH_ERROR).connect)
        self.assertEqual((wrong.ok, wrong.kind, wrong.protocol), (False, "auth", "winrm"))
        down = test_credential("192.0.2.1", ssh_cred("a"),
                               connect=FakeNet(lambda *a: ScanError(errors.UNREACHABLE, "Không kết nối được.")).connect)
        self.assertEqual((down.ok, down.kind), (False, "unreachable"))
        crash = test_credential("192.0.2.1", ssh_cred("a"), connect=FakeNet(lambda *a: RuntimeError(SECRET)).connect)
        self.assertEqual((crash.ok, crash.kind), (False, "internal"))
        self.assertNotIn(SECRET, crash.message)

    def test_one_login_only(self):
        net = FakeNet(AUTH_ERROR)
        test_credential("192.0.2.1", ssh_cred("a"), connect=net.connect)
        self.assertEqual(len(net.calls), 1)

    def test_rejects_ranges(self):
        with self.assertRaises(ValueError):
            test_credential("192.0.2.0/24", ssh_cred("a"), connect=FakeNet(AUTH_ERROR).connect)
        with self.assertRaises(ValueError):
            test_credential("192.0.2.1", {"name": "a", "kind": "ssh"}, connect=FakeNet(AUTH_ERROR).connect)


# ============================== Phiên quét ==============================

def all_alive(ports=(22,)):
    return lambda ip: alive(ip, ports)


class RunScanTests(NoNetworkTestCase):
    def test_summary_plan_and_callbacks_on_calling_thread(self):
        net = FakeNet(lambda protocol, ip, cred: None if ip.endswith((".1", ".2")) else AUTH_ERROR(), delay=0.01)
        main_thread = threading.get_ident()
        threads = {"result": set(), "stop": set(), "plan": set()}
        results, plans = [], []

        def prober(ip):
            return ProbeResult(ip=ip, alive=False) if ip.endswith(".4") else alive(ip)

        def on_result(result):
            threads["result"].add(threading.get_ident())
            results.append(result)

        def should_stop():
            threads["stop"].add(threading.get_ident())
            return False

        def on_plan(plan):
            threads["plan"].add(threading.get_ident())
            plans.append((plan.address_count, plan.excluded_count, len(results)))

        summary = run_scan(["192.0.2.1-192.0.2.6"], ["192.0.2.5"], [ssh_cred("a")], on_result=on_result,
                           should_stop=should_stop, on_plan=on_plan, prober=prober, connect=net.connect, scan_workers=2)
        self.assertEqual(plans, [(5, 1, 0)])  # biết số địa chỉ trước kết quả đầu tiên
        self.assertEqual((summary.address_count, summary.excluded_count, summary.probed, summary.alive),
                         (5, 1, 5, 4))
        self.assertEqual((summary.deep, summary.shallow, summary.error, summary.stopped), (2, 2, 0, False))
        self.assertEqual(summary.used_credentials, ["a"])
        self.assertEqual(sorted(r.ip for r in results), ["192.0.2.1", "192.0.2.2", "192.0.2.3", "192.0.2.6"])
        self.assertEqual(threads, {"result": {main_thread}, "stop": {main_thread}, "plan": {main_thread}})
        self.assertNotIn(main_thread, net.threads)  # việc với mạng chạy trên luồng worker

    def test_rule2_unproven_credential_stops_after_five_hosts(self):
        net = FakeNet(lambda protocol, ip, cred: None if cred.name == "dung" else AUTH_ERROR(), delay=0.02)
        results = []
        summary = run_scan(["192.0.2.1-192.0.2.40"], [], [ssh_cred("sai"), ssh_cred("dung")], on_result=results.append,
                           prober=all_alive(), connect=net.connect, probe_workers=16, scan_workers=16)
        self.assertEqual(len(net.names()) - net.names().count("dung"), 5)  # đúng 5 lần cho bộ sai, dù 16 luồng
        self.assertLessEqual(net.peak["sai"], 5)
        self.assertEqual(net.names().count("dung"), 40)
        self.assertEqual((summary.deep, summary.shallow), (40, 0))
        self.assertEqual(list(summary.disabled_credentials), ["sai"])
        self.assertIn("5 máy", summary.disabled_credentials["sai"])
        self.assertEqual(sorted(summary.used_credentials), ["dung", "sai"])

    def test_rule2_all_wrong_sixteen_threads_at_most_five_attempts(self):
        net = FakeNet(AUTH_ERROR, delay=0.02)
        results = []
        summary = run_scan(["192.0.2.0/26"], [], [ssh_cred("sai")], on_result=results.append,
                           prober=all_alive(), connect=net.connect, probe_workers=16, scan_workers=16)
        self.assertEqual(len(net.calls), 5)
        self.assertEqual(len({ip for _, ip, _ in net.calls}), 5)
        self.assertEqual((summary.alive, summary.shallow, len(results)), (62, 62, 62))
        skipped = [r for r in results if not r.attempts]
        self.assertEqual(len(skipped), 57)
        self.assertTrue(all(r.reason == "locked_out" and "ngừng dùng" in r.message for r in skipped))

    def test_rule2_does_not_apply_once_credential_has_worked(self):
        net = FakeNet(lambda protocol, ip, cred: None if ip == "192.0.2.1" else AUTH_ERROR())
        summary = run_scan(["192.0.2.1-192.0.2.20"], [], [ssh_cred("a")], prober=all_alive(), connect=net.connect,
                           probe_workers=1, scan_workers=1)
        self.assertEqual(len(net.calls), 20)  # đã đúng ở máy đầu, nên 19 máy sau vẫn được thử
        self.assertEqual((summary.deep, summary.shallow, summary.disabled_credentials), (1, 19, {}))

    def test_rule2_connection_errors_do_not_count(self):
        net = FakeNet(lambda *a: ScanError(errors.TIMEOUT, "Hết thời gian chờ."))
        summary = run_scan(["192.0.2.1-192.0.2.12"], [], [ssh_cred("a")], prober=all_alive(), connect=net.connect)
        self.assertEqual(len(net.calls), 12)
        self.assertEqual(summary.disabled_credentials, {})

    def test_broken_credential_is_tried_once_and_not_reported_as_used(self):
        net = FakeNet(lambda protocol, ip, cred: ScanError(errors.CREDENTIAL, "Khóa riêng hỏng.") if cred.name == "hong" else None)
        summary = run_scan(["192.0.2.1-192.0.2.10"], [], [ssh_cred("hong"), ssh_cred("tot")], prober=all_alive(),
                           connect=net.connect, probe_workers=1, scan_workers=1)
        self.assertEqual(net.names().count("hong"), 1)
        self.assertEqual((summary.deep, summary.used_credentials), (10, ["tot"]))
        self.assertIn("hong", summary.disabled_credentials)

    def test_guard_alone_with_sixteen_threads(self):
        guard = CredentialGuard(5)
        cred = ssh_cred("a")
        attempts = []
        lock = threading.Lock()

        def worker():
            if guard.acquire(cred) != "granted":
                return
            try:
                with lock:
                    attempts.append(1)
                time.sleep(0.02)
            finally:
                guard.release(cred, errors.AUTH)

        threads = [threading.Thread(target=worker) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(attempts), 5)
        self.assertEqual(guard.acquire(cred), "disabled")
        self.assertEqual(guard.used, ["a"])
        community = Credential("c", "snmp_v2c", secrets={"community": SECRET})
        for _ in range(20):  # bộ không có tài khoản không bị giới hạn
            self.assertEqual(guard.acquire(community), "granted")

    def test_stop_midway(self):
        net = FakeNet(lambda *a: None, delay=0.01)
        results = []
        summary = run_scan(["192.0.2.0/24"], [], [ssh_cred("a")], on_result=results.append,
                           should_stop=lambda: len(results) >= 10, prober=all_alive(), connect=net.connect,
                           probe_workers=4, scan_workers=4)
        self.assertTrue(summary.stopped)
        self.assertGreaterEqual(len(results), 10)
        self.assertLess(len(results), 30)                 # không quét nốt 254 máy
        self.assertEqual(summary.probed, len(results))    # mọi máy đã bắt đầu đều được báo kết quả
        self.assertLess(summary.probed, summary.address_count)
        self.assertEqual(summary.alive, len(results))

    def test_stop_before_start_scans_nothing(self):
        net = FakeNet(lambda *a: None)
        probed = []
        summary = run_scan(["192.0.2.0/28"], [], [ssh_cred("a")], should_stop=lambda: True,
                           prober=lambda ip: probed.append(ip) or alive(ip), connect=net.connect)
        self.assertEqual((summary.stopped, summary.probed, probed, net.calls), (True, 0, [], []))

    def test_should_stop_is_polled_while_waiting(self):
        """Một dải toàn địa chỉ chậm vẫn phải cho bên gọi cơ hội dừng (và cập nhật nhịp tim)."""
        started = time.monotonic()
        polls = []

        def slow(ip):
            time.sleep(0.4)
            return ProbeResult(ip=ip, alive=False)

        def should_stop():
            polls.append(time.monotonic())
            return time.monotonic() - started > 0.3

        with mock.patch("app.scanner.parallel.POLL_SECONDS", 0.1), mock.patch("app.scanner.session.run_parallel") as patched:
            from app.scanner.parallel import run_parallel as real
            patched.side_effect = lambda *a, **kw: real(*a, poll=0.1, **kw)
            summary = run_scan(["192.0.2.0/24"], [], [], should_stop=should_stop, prober=slow, probe_workers=2)
        self.assertTrue(summary.stopped)
        self.assertGreaterEqual(len(polls), 3)  # được hỏi nhiều lần dù chưa có kết quả nào
        self.assertLessEqual(summary.probed, 4)

    def test_one_bad_host_does_not_break_the_session(self):
        def behave(protocol, ip, cred):
            if ip == "192.0.2.3":
                return RuntimeError("thư viện vỡ")
            return None

        def prober(ip):
            if ip == "192.0.2.5":
                raise OSError("bộ dò vỡ")
            return alive(ip)

        results = []
        summary = run_scan(["192.0.2.1-192.0.2.6"], [], [ssh_cred("a")], on_result=results.append,
                           prober=prober, connect=FakeNet(behave).connect)
        by_ip = {r.ip: r for r in results}
        self.assertEqual((summary.probed, summary.alive, summary.deep, summary.error), (6, 6, 4, 2))
        self.assertEqual((by_ip["192.0.2.3"].outcome, by_ip["192.0.2.3"].reason), ("error", "internal"))
        self.assertEqual((by_ip["192.0.2.5"].outcome, by_ip["192.0.2.5"].reason), ("error", "internal"))
        self.assertIn("OSError", by_ip["192.0.2.5"].message)

    def test_callback_exception_propagates_after_workers_finish(self):
        net = FakeNet(lambda *a: None, delay=0.01)

        def on_result(result):
            raise KeyError("database vỡ")

        started = time.monotonic()
        with self.assertRaises(KeyError):
            run_scan(["192.0.2.0/24"], [], [ssh_cred("a")], on_result=on_result, prober=all_alive(),
                     connect=net.connect, probe_workers=4)
        self.assertLess(time.monotonic() - started, 5)
        self.assertLess(len(net.calls), 20)   # không quét tiếp sau khi bên gọi lỗi
        self.assertEqual(sum(net.active.values()), 0)  # không còn luồng nào đang chạy

    def test_invalid_input_raises_before_any_probe(self):
        probed = []
        prober = lambda ip: probed.append(ip) or alive(ip)  # noqa: E731
        with self.assertRaises(ValueError):
            run_scan(["192.0.2.1", "sai dang"], [], [], prober=prober)
        with self.assertRaises(ValueError):
            run_scan(["192.0.2.1"], [], [{"name": "a", "kind": "ssh"}], prober=prober)
        with self.assertRaises(ValueError):
            run_scan(["10.0.0.0/8"], [], [], prober=prober)
        self.assertEqual(probed, [])

    def test_unresolved_names_are_reported_not_fatal(self):
        summary = run_scan(["may-a.local", "khong-co.local"], [], [], prober=all_alive(),
                           resolver=resolver_of({"may-a.local": ["192.0.2.10"]}))
        self.assertEqual((summary.address_count, summary.alive, summary.unresolved), (1, 1, ["khong-co.local"]))

    def test_discovery_only_when_no_credentials(self):
        results = []
        summary = run_scan(["192.0.2.1-192.0.2.3"], [], [], on_result=results.append, prober=all_alive([80]))
        self.assertEqual((summary.shallow, summary.used_credentials), (3, []))
        self.assertTrue(all(r.reason == "no_credentials" for r in results))


# ============================== Ràng buộc của module ==============================

class ModuleConstraintTests(unittest.TestCase):
    def test_import_does_not_pull_server_or_protocol_libraries(self):
        code = ("import sys, app.scanner, app.scanner.__main__\n"
                "bad = sorted(m for m in sys.modules if m.split('.')[0] in "
                "('sqlalchemy', 'fastapi', 'pydantic', 'dotenv', 'paramiko', 'winrm', 'pysnmp') "
                "or (m.startswith('app.') and not m.startswith('app.scanner')))\n"
                "print(','.join(bad))\n")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "")

    def test_source_does_not_import_server_modules(self):
        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "scanner")
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                for number, line in enumerate(handle, 1):
                    stripped = line.strip()
                    if stripped.startswith(("import ", "from ")):
                        for banned in ("sqlalchemy", "fastapi", "dotenv", "app.models", "app.database",
                                       "app.schemas", "app.routes", "app.services", "app.config"):
                            self.assertNotIn(banned, stripped, "%s:%d" % (name, number))

    def test_cli_check_command(self):
        buffer = io.StringIO()
        with mock.patch("sys.stdout", buffer):
            self.assertEqual(cli_main(["check", "192.0.2.0/24", "may-a.local"]), 0)
            self.assertEqual(cli_main(["check", "192.0.2.999"]), 1)
        self.assertIn("254 địa chỉ", buffer.getvalue())
        self.assertIn("SAI", buffer.getvalue())

    def test_cli_has_no_secret_arguments(self):
        buffer = io.StringIO()
        with mock.patch("sys.stdout", buffer), self.assertRaises(SystemExit):
            cli_main(["scan", "--help"])
        for word in ("--password", "--community", "--passphrase", "--secret"):
            self.assertNotIn(word, buffer.getvalue())

    def test_cli_reads_secrets_from_environment(self):
        from app.scanner import __main__ as cli
        captured = []
        with mock.patch.dict(os.environ, {"ITAM_SCAN_MAY_LINUX_PASSWORD": SECRET}), \
                mock.patch.object(cli, "scan_host", side_effect=lambda host, creds, **kw: captured.append(creds) or
                                  machine.HostResult(ip=host, alive=True, outcome="shallow")), \
                mock.patch("sys.stdout", io.StringIO()):
            cli_main(["scan", "192.0.2.1", "--cred", "may-linux:ssh:root"])
        self.assertEqual(captured[0][0].secret("password"), SECRET)


# ============================== Chạy thật với 127.0.0.1 ==============================

def free_tcp_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@unittest.skipUnless(LIVE, "ITAM_SCANNER_SKIP_LIVE=1")
class LoopbackDiscoveryTests(unittest.TestCase):
    def test_tcp_probe_open_refused(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        open_port, closed_port = listener.getsockname()[1], free_tcp_port()
        self.assertEqual(discovery.tcp_probe("127.0.0.1", [open_port, closed_port], 1.0), ([open_port], True))
        self.assertEqual(discovery.tcp_probe("127.0.0.1", [closed_port], 1.0), ([], True))

    def test_probe_host_loopback(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        result = discovery.probe_host("127.0.0.1", ports=[port], use_ping=False, resolve_names=False)
        self.assertEqual((result.alive, result.open_ports, result.seen_by), (True, [port], ["tcp"]))
        self.assertIsNone(result.mac_address)  # loopback không có trong bảng ARP

    def test_discover_runs_callbacks_on_calling_thread(self):
        seen = []
        found = discovery.discover(["127.0.0.1", "127.0.0.2"], ports=[free_tcp_port()], use_ping=False,
                                   resolve_names=False, workers=2, on_host=lambda p: seen.append(threading.get_ident()))
        self.assertEqual(sorted(p.ip for p in found), ["127.0.0.1", "127.0.0.2"])
        self.assertEqual(set(seen), {threading.get_ident()})

    def test_udp_port_closed(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        self.assertFalse(via_snmp.udp_port_closed("127.0.0.1", port, wait=0.2))  # có nơi nghe nhưng im lặng
        sock.close()
        self.assertTrue(via_snmp.udp_port_closed("127.0.0.1", port, wait=0.5))


@unittest.skipUnless(LIVE, "ITAM_SCANNER_SKIP_LIVE=1")
class LoopbackSshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import paramiko
        from tests.ssh_server import SshTestServer
        cls.paramiko = paramiko
        cls.SshTestServer = SshTestServer
        cls.host_key = paramiko.RSAKey.generate(2048)

    def server(self, **kwargs):
        server = self.SshTestServer(host_key=self.host_key, **kwargs)
        self.addCleanup(server.stop)
        return server

    def password_cred(self, server, name="mat-khau"):
        return Credential(name, "ssh", server.username, {"password": server.password})

    @unittest.skipUnless(sys.platform.startswith("linux"), "script thu thập Linux chỉ chạy thật được trên Linux")
    def test_password_login_and_real_linux_collection(self):
        server = self.server()
        options = ScanOptions(ssh_port=server.port, use_ping=False, resolve_names=False)
        result = scan_host("127.0.0.1", [self.password_cred(server)], options=options)
        self.assertEqual((result.outcome, result.protocol, result.credential, result.device_type),
                         ("deep", "ssh", "mat-khau", "linux"))
        report = result.report
        self.assertEqual((report["platform"], report["ip_address"]), ("linux", "127.0.0.1"))
        self.assertEqual(report["hostname"], socket.gethostname())
        self.assertEqual(report["cpu_threads"], os.cpu_count())
        self.assertGreater(report["memory_mb"], 0)
        self.assertTrue(report["os_name"])
        self.assertTrue(report["kernel"])
        self.assertTrue(result.ssh_host_key.startswith("ssh-rsa SHA256:"))
        self.assertIn("sh", server.commands)
        self.assertNotIn(server.password, repr(result))
        if result.software is not None:
            self.assertTrue(all(set(item) == {"name", "version"} for item in result.software))

    def test_wrong_password_is_auth_error(self):
        server = self.server()
        with self.assertRaises(ScanError) as caught:
            via_ssh.connect("127.0.0.1", Credential("sai", "ssh", server.username, {"password": "sai-" + SECRET}),
                            port=server.port, timeout=5)
        self.assertEqual(caught.exception.kind, errors.AUTH)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertTrue(caught.exception.host_key.startswith("ssh-rsa SHA256:"))
        self.assertEqual(server.password_attempts, 1)

    def test_changed_host_key_blocks_before_password_is_sent(self):
        server = self.server()
        cred = self.password_cred(server)
        with self.assertRaises(ScanError) as caught:
            via_ssh.connect("127.0.0.1", cred, port=server.port, timeout=5,
                            known_host_keys=["ssh-rsa SHA256:KhoaCuDaLuuTruocDayKhongConDung0000000000000"])
        self.assertEqual(caught.exception.kind, errors.HOST_KEY)
        self.assertEqual(caught.exception.host_key, via_ssh.host_key_text(self.host_key))
        self.assertEqual((server.password_attempts, server.key_attempts), (0, 0))  # bí mật chưa hề được gửi
        # đúng khóa đã biết thì vào được, kể cả khi danh sách có thêm khóa khác
        connection = via_ssh.connect("127.0.0.1", cred, port=server.port, timeout=5,
                                     known_host_keys=["ssh-ed25519 SHA256:khac", via_ssh.host_key_text(self.host_key)])
        connection.close()
        self.assertEqual(server.password_attempts, 1)

    def test_unknown_host_key_policy(self):
        server = self.server()
        cred = self.password_cred(server)
        connection = via_ssh.connect("127.0.0.1", cred, port=server.port, timeout=5)  # mặc định: tin ở lần đầu
        self.assertEqual(connection.host_key, via_ssh.host_key_text(self.host_key))
        connection.close()
        with self.assertRaises(ScanError) as caught:
            via_ssh.connect("127.0.0.1", cred, port=server.port, timeout=5, require_known_host_key=True)
        self.assertEqual(caught.exception.kind, errors.HOST_KEY)
        self.assertEqual(server.password_attempts, 1)  # lần thứ hai không gửi mật khẩu

    def test_scan_host_reports_changed_key(self):
        server = self.server()
        options = ScanOptions(ssh_port=server.port, use_ping=False, resolve_names=False)
        result = scan_host("127.0.0.1", [self.password_cred(server, "a"), self.password_cred(server, "b")],
                           options=options, known_host_keys={"127.0.0.1": ["ssh-rsa SHA256:cu"]})
        self.assertEqual((result.outcome, result.reason), ("shallow", "host_key"))
        self.assertEqual(result.ssh_host_key, via_ssh.host_key_text(self.host_key))
        self.assertEqual(server.password_attempts, 0)

    def test_private_key_with_passphrase(self):
        key = self.paramiko.RSAKey.generate(2048)
        buffer = io.StringIO()
        key.write_private_key(buffer, password="cum-mat-khau-" + SECRET)
        server = self.server(client_key=key, allowed_auths=("publickey",))
        good = Credential("khoa", "ssh", server.username,
                          {"private_key": buffer.getvalue(), "passphrase": "cum-mat-khau-" + SECRET})
        connection = via_ssh.connect("127.0.0.1", good, port=server.port, timeout=5)
        self.assertIn("tên máy", connection.describe())
        connection.close()
        self.assertEqual(server.key_attempts, 1)
        # sai passphrase: lỗi của bộ, không gửi gì tới máy đích
        for passphrase in ("sai", ""):
            bad = Credential("khoa", "ssh", server.username, {"private_key": buffer.getvalue(), "passphrase": passphrase})
            with self.assertRaises(ScanError) as caught:
                via_ssh.connect("127.0.0.1", bad, port=server.port, timeout=5)
            self.assertEqual(caught.exception.kind, errors.CREDENTIAL)
        self.assertEqual(server.key_attempts, 1)
        # khóa khác: máy đích từ chối
        other = io.StringIO()
        self.paramiko.RSAKey.generate(2048).write_private_key(other)
        with self.assertRaises(ScanError) as caught:
            via_ssh.connect("127.0.0.1", Credential("k2", "ssh", server.username, {"private_key": other.getvalue()}),
                            port=server.port, timeout=5)
        self.assertEqual(caught.exception.kind, errors.AUTH)

    def test_openssh_format_ed25519_key(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
        private = ed25519.Ed25519PrivateKey.generate()
        text = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                     serialization.BestAvailableEncryption(b"cum-mat-khau")).decode("ascii")
        key = via_ssh.load_private_key(text, "cum-mat-khau")
        self.assertEqual(key.get_name(), "ssh-ed25519")
        server = self.server(client_key=key, allowed_auths=("publickey",))
        connection = via_ssh.connect("127.0.0.1", Credential("ed", "ssh", server.username,
                                                             {"private_key": text, "passphrase": "cum-mat-khau"}),
                                     port=server.port, timeout=5)
        connection.close()
        with self.assertRaises(ScanError) as caught:
            via_ssh.load_private_key(text, None)
        self.assertEqual(caught.exception.kind, errors.CREDENTIAL)

    def test_server_that_takes_keys_only_is_not_an_auth_failure(self):
        server = self.server(allowed_auths=("publickey",))
        with self.assertRaises(ScanError) as caught:
            via_ssh.connect("127.0.0.1", self.password_cred(server), port=server.port, timeout=5)
        self.assertEqual(caught.exception.kind, errors.REFUSED)  # không tính vào quy tắc chống khóa tài khoản

    def test_network_device_is_unsupported_and_falls_through(self):
        server = self.server(mode="device")
        connection = via_ssh.connect("127.0.0.1", self.password_cred(server), port=server.port, timeout=5)
        self.assertIn("không phải Linux hay macOS", connection.describe())
        with self.assertRaises(ScanError) as caught:
            connection.collect()
        connection.close()
        self.assertEqual(caught.exception.kind, errors.UNSUPPORTED)
        options = ScanOptions(ssh_port=server.port, snmp_port=free_tcp_port(), use_ping=False, resolve_names=False)
        result = scan_host("127.0.0.1", [self.password_cred(server)], options=options)
        self.assertEqual((result.outcome, result.reason), ("shallow", "unsupported"))
        tested = test_credential("127.0.0.1", self.password_cred(server), options=options)
        self.assertTrue(tested.ok)

    def test_port_without_ssh_and_closed_port(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        cred = Credential("a", "ssh", "u", {"password": SECRET})
        with self.assertRaises(ScanError) as caught:
            via_ssh.connect("127.0.0.1", cred, port=listener.getsockname()[1], timeout=1)
        self.assertIn(caught.exception.kind, (errors.PROTOCOL, errors.TIMEOUT))
        with self.assertRaises(ScanError) as caught:
            via_ssh.connect("127.0.0.1", cred, port=free_tcp_port(), timeout=1)
        self.assertEqual(caught.exception.kind, errors.UNREACHABLE)


@unittest.skipUnless(LIVE, "ITAM_SCANNER_SKIP_LIVE=1")
class LoopbackSnmpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import snmp_samples
        from tests.snmp_agent import SnmpTestAgent
        cls.samples = snmp_samples
        cls.agent = SnmpTestAgent(snmp_samples.SWITCH, community="cong-dong-thu", users=[
            ("itam", "SHA", "mat-khau-xac-thuc", "AES", "mat-khau-ma-hoa"),
            ("itam256", "SHA256", "mat-khau-xac-thuc", None, None),
            ("itamdes", "MD5", "mat-khau-xac-thuc", "DES", "mat-khau-ma-hoa")])
        cls.options = ScanOptions(snmp_port=cls.agent.port, ports=(free_tcp_port(),), ssh_port=free_tcp_port(),
                                  winrm_ports=(free_tcp_port(),), snmp_timeout=1.0, snmp_retries=0,
                                  use_ping=False, resolve_names=False)

    @classmethod
    def tearDownClass(cls):
        cls.agent.stop()

    def check_switch(self, result):
        self.assertEqual((result.outcome, result.protocol, result.device_type), ("deep", "snmp", "network"))
        self.assertIsNone(result.software)
        report = result.report
        self.assertEqual((report["hostname"], report["serial_number"], report["model"], report["manufacturer"]),
                         ("sw-tang2.cty.local", "FOC1234X5YZ", "WS-C2960-24TT-L", "cisco"))
        self.assertEqual([n["mac"] for n in report["nics"]],
                         ["00:1b:54:aa:bb:c0", "00:1b:54:aa:bb:81", "00:1b:54:aa:bb:82"])
        self.assertEqual(report["nics"][0]["name"], "Vl1")
        self.assertEqual(report["ip_address"], "127.0.0.1")

    def test_v2c(self):
        cred = Credential("v2", "snmp_v2c", secrets={"community": "cong-dong-thu"})
        self.check_switch(scan_host("127.0.0.1", [cred], options=self.options))

    def test_v3_variants(self):
        for cred in (Credential("v3", "snmp_v3", "itam", {"auth_password": "mat-khau-xac-thuc", "priv_password": "mat-khau-ma-hoa"}, "SHA", "AES"),
                     Credential("v3-256", "snmp_v3", "itam256", {"auth_password": "mat-khau-xac-thuc"}, "SHA256"),
                     Credential("v3-des", "snmp_v3", "itamdes", {"auth_password": "mat-khau-xac-thuc", "priv_password": "mat-khau-ma-hoa"}, "MD5", "DES")):
            with self.subTest(cred=cred.name):
                self.check_switch(scan_host("127.0.0.1", [cred], options=self.options))

    def test_wrong_community_is_no_response_not_auth(self):
        result = scan_host("127.0.0.1", [Credential("sai", "snmp_v2c", secrets={"community": "sai-" + SECRET})],
                           options=self.options)
        self.assertEqual((result.outcome, result.reason), ("shallow", "no_response"))
        self.assertNotIn(SECRET, repr(result))

    def test_v3_wrong_secrets_are_auth(self):
        cases = [Credential("sai-mk", "snmp_v3", "itam", {"auth_password": "sai-mat-khau-1", "priv_password": "mat-khau-ma-hoa"}, "SHA", "AES"),
                 Credential("sai-mh", "snmp_v3", "itam", {"auth_password": "mat-khau-xac-thuc", "priv_password": "sai-mat-khau-2"}, "SHA", "AES"),
                 Credential("sai-ten", "snmp_v3", "ai-do", {"auth_password": "mat-khau-xac-thuc"}, "SHA")]
        for cred in cases:
            with self.subTest(cred=cred.name), self.assertRaises(ScanError) as caught:
                via_snmp.connect("127.0.0.1", cred, port=self.agent.port, timeout=1.0, retries=0)
            self.assertEqual(caught.exception.kind, errors.AUTH)

    def test_test_credential(self):
        tested = test_credential("127.0.0.1", Credential("v2", "snmp_v2c", secrets={"community": "cong-dong-thu"}),
                                 options=self.options)
        self.assertTrue(tested.ok)
        self.assertIn("sw-tang2", tested.message)
        closed = ScanOptions(snmp_port=free_tcp_port())
        tested = test_credential("127.0.0.1", Credential("v2", "snmp_v2c", secrets={"community": "x"}), options=closed)
        self.assertEqual((tested.ok, tested.kind), (False, "unreachable"))

    def test_printer_and_ups_agents(self):
        from tests.snmp_agent import SnmpTestAgent
        cred = Credential("v2", "snmp_v2c", secrets={"community": "public"})
        for sample, device, serial, model in ((self.samples.PRINTER, "printer", "PHBQD12345", "HP LaserJet Pro M404dn"),
                                              (self.samples.UPS, "ups", "AS1234567890", "Smart-UPS 1500")):
            with self.subTest(device=device), SnmpTestAgent(sample) as agent:
                data = via_snmp.connect("127.0.0.1", cred, port=agent.port, timeout=1.0, retries=0).collect()
                self.assertEqual((data.device_type, data.report["serial_number"], data.report["model"]),
                                 (device, serial, model))

    def test_ten_threads_at_once(self):
        cred = Credential("v2", "snmp_v2c", secrets={"community": "cong-dong-thu"})
        out = []

        def work():
            try:
                out.append(via_snmp.connect("127.0.0.1", cred, port=self.agent.port, timeout=3.0, retries=1).collect().report["serial_number"])
            except Exception as exc:  # noqa: BLE001
                out.append(repr(exc))

        threads = [threading.Thread(target=work) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(out, ["FOC1234X5YZ"] * 10)


@unittest.skipUnless(LIVE, "ITAM_SCANNER_SKIP_LIVE=1")
class LoopbackWinrmErrorTests(unittest.TestCase):
    """Không có máy Windows: chỉ kiểm cách đổi lỗi kết nối của pywinrm với một máy chủ HTTP giả."""

    cred = Credential("win", "winrm", "itamscan", {"password": SECRET})

    def http_server(self, status):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(status)
                if status == 401:
                    self.send_header("WWW-Authenticate", "Negotiate")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def kind_of(self, ports, timeout=3):
        with self.assertRaises(ScanError) as caught:
            via_winrm.connect("127.0.0.1", self.cred, ports=ports, timeout=timeout)
        self.assertNotIn(SECRET, str(caught.exception))
        return caught.exception.kind

    def test_error_mapping(self):
        self.assertEqual(self.kind_of([free_tcp_port()]), errors.UNREACHABLE)
        self.assertEqual(self.kind_of([self.http_server(404)]), errors.PROTOCOL)   # cổng của dịch vụ web khác
        self.assertEqual(self.kind_of([self.http_server(401)]), errors.REFUSED)    # không đưa thử thách NTLM
        self.assertEqual(self.kind_of([]), errors.UNREACHABLE)

    def test_falls_through_to_second_port_only_on_connection_errors(self):
        self.assertEqual(self.kind_of([free_tcp_port(), self.http_server(404)]), errors.PROTOCOL)
        self.assertEqual(self.kind_of([self.http_server(401), self.http_server(404)]), errors.REFUSED)


@unittest.skipUnless(LIVE, "ITAM_SCANNER_SKIP_LIVE=1")
class LoopbackWinrmTests(unittest.TestCase):
    """Đường đi qua pywinrm với máy chủ WinRM thử nghiệm (`tests/winrm_server.py`): NTLM thật, mã hóa
    nội dung qua HTTP, HTTPS với chứng chỉ tự ký. Lệnh PowerShell KHÔNG được chạy thật: máy chủ thử
    trả đầu ra mẫu. Hai đoạn PowerShell vẫn phải thử trên một máy Windows."""

    PASSWORD = "Mat-Khau-Dung-" + SECRET

    def server(self, tls=False):
        from tests.winrm_server import WinrmTestServer, encoded
        server = WinrmTestServer("itamscan", self.PASSWORD, [
            ("Win32_ComputerSystem", encoded(WINDOWS_HARDWARE)), ("Uninstall", encoded(WINDOWS_SOFTWARE)),
            ("hostname", b"KT-LAPTOP-07\r\n")], tls=tls)
        self.addCleanup(server.stop)
        return server

    def options(self, *servers):
        return ScanOptions(ports=tuple(s.port for s in servers), winrm_ports=tuple(s.port for s in servers),
                           winrm_tls_ports=tuple(s.port for s in servers if s.tls), ssh_port=free_tcp_port(),
                           use_ping=False, resolve_names=False, connect_timeout=5)

    def good(self):
        return Credential("win", "winrm", "itamscan", {"password": self.PASSWORD})

    def bad(self, name="win-sai"):
        return Credential(name, "winrm", "itamscan", {"password": "sai-" + SECRET})

    def test_deep_scan_over_http_and_https(self):
        for tls in (False, True):
            with self.subTest(tls=tls):
                server = self.server(tls)
                result = scan_host("127.0.0.1", [self.bad(), self.good()], options=self.options(server))
                self.assertEqual((result.outcome, result.protocol, result.credential, result.device_type),
                                 ("deep", "winrm", "win", "windows"))
                self.assertEqual([(a.credential, a.kind) for a in result.attempts], [("win-sai", "auth"), ("win", None)])
                report = result.report
                self.assertEqual((report["hostname"], report["serial_number"], report["os_name"], report["ip_address"]),
                                 ("KT-LAPTOP-07", "4Q5RMM3", "Microsoft Windows 11 Pro", "127.0.0.1"))
                self.assertEqual([i["name"] for i in result.software], ["7-Zip 23.01 (x64)", "Google Chrome"])
                self.assertEqual(server.open_shells, set())   # shell đã được đóng
                self.assertEqual(server.logins, 2)            # mỗi bộ đúng một lần đăng nhập
                # máy đích nhận đúng hai script, nguyên vẹn sau khi mã hóa -EncodedCommand
                self.assertEqual(len(server.scripts), 2)
                self.assertIn("Get-CimInstance Win32_BIOS", server.scripts[0])
                self.assertIn("HKEY_USERS", server.scripts[1])
                self.assertNotIn(SECRET, repr(result))

    def test_software_none_when_registry_script_returns_nothing(self):
        from tests.winrm_server import WinrmTestServer, encoded
        server = WinrmTestServer("itamscan", self.PASSWORD, [("Win32_ComputerSystem", encoded(WINDOWS_HARDWARE))])
        self.addCleanup(server.stop)
        result = scan_host("127.0.0.1", [self.good()], options=self.options(server))
        self.assertEqual(result.outcome, "deep")
        self.assertIsNone(result.software)
        self.assertEqual(len(result.notes), 1)

    def test_blocked_powershell_is_error_after_login(self):
        from tests.winrm_server import WinrmTestServer
        server = WinrmTestServer("itamscan", self.PASSWORD, [])
        self.addCleanup(server.stop)
        result = scan_host("127.0.0.1", [self.good()], options=self.options(server))
        self.assertEqual((result.outcome, result.reason, result.protocol, result.credential),
                         ("error", "collect", "winrm", "win"))
        self.assertEqual(server.open_shells, set())

    def test_wrong_password_is_auth_and_not_retried_on_second_port(self):
        first, second = self.server(), self.server(tls=True)
        with self.assertRaises(ScanError) as caught:
            via_winrm.connect("127.0.0.1", self.bad(), ports=(first.port, second.port), tls_ports=(second.port,), timeout=5)
        self.assertEqual(caught.exception.kind, errors.AUTH)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertEqual((first.logins, second.logins), (1, 0))  # không thử lại cùng tài khoản ở cổng 5986

    def test_test_credential(self):
        server = self.server()
        tested = test_credential("127.0.0.1", self.good(), options=self.options(server))
        self.assertTrue(tested.ok)
        self.assertIn("KT-LAPTOP-07", tested.message)
        tested = test_credential("127.0.0.1", self.bad(), options=self.options(server))
        self.assertEqual((tested.ok, tested.kind), (False, "auth"))


@unittest.skipUnless(LIVE, "ITAM_SCANNER_SKIP_LIVE=1")
class LoopbackSessionTests(unittest.TestCase):
    def test_full_session_on_loopback(self):
        from tests import snmp_samples
        from tests.snmp_agent import SnmpTestAgent
        from tests.ssh_server import SshTestServer
        with SshTestServer(mode="device") as ssh, SnmpTestAgent(snmp_samples.SWITCH) as snmp:
            options = ScanOptions(ports=(ssh.port,), ssh_port=ssh.port, winrm_ports=(free_tcp_port(),),
                                  snmp_port=snmp.port, snmp_timeout=1.0, snmp_retries=0, use_ping=False,
                                  resolve_names=False)
            creds = [Credential("ssh-sai", "ssh", ssh.username, {"password": "sai-" + SECRET}),
                     Credential("ssh-dung", "ssh", ssh.username, {"password": ssh.password}),
                     Credential("snmp", "snmp_v2c", secrets={"community": "public"})]
            results = []
            summary = run_scan(["127.0.0.1-127.0.0.4"], ["127.0.0.3"], creds, options=options, on_result=results.append)
        by_ip = {r.ip: r for r in results}
        self.assertEqual((summary.address_count, summary.excluded_count, summary.probed, summary.alive), (3, 1, 3, 3))
        self.assertEqual(sorted(by_ip), ["127.0.0.1", "127.0.0.2", "127.0.0.4"])
        first = by_ip["127.0.0.1"]
        # SSH: bộ sai, rồi bộ đúng nhưng máy là "thiết bị mạng"; chuyển sang SNMP và quét sâu được
        self.assertEqual((first.outcome, first.protocol, first.credential, first.device_type),
                         ("deep", "snmp", "snmp", "network"))
        self.assertEqual([(a.credential, a.kind) for a in first.attempts],
                         [("ssh-sai", "auth"), ("ssh-dung", "unsupported"), ("snmp", None)])
        self.assertEqual(by_ip["127.0.0.2"].outcome, "shallow")  # máy chủ thử chỉ nghe ở 127.0.0.1
        self.assertEqual((summary.deep, summary.shallow), (1, 2))
        self.assertEqual(summary.used_credentials, ["ssh-sai", "ssh-dung", "snmp"])
        self.assertNotIn(SECRET, repr(results) + repr(summary))


if __name__ == "__main__":
    unittest.main()
