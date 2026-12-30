"""Điểm khởi động máy chủ dành cho bộ kiểm tra phiên quét: `uvicorn tests.scan_app:app`.

Đây là đúng ứng dụng thật (app.main:app), chỉ khác hai điều, đều đặt ở đây chứ không mở ra API:

1. Thông số của lõi quét lấy từ biến môi trường ITAM_TEST_SCAN (JSON): cổng của các máy chủ thử
   trong tests/ thay cho cổng 22 / 5985 / 161 thật, và nhịp ngắn hơn cho heartbeat, bộ lập lịch,
   ngưỡng phiên mồ côi. Cả ba cổng bắt buộc phải có: thiếu một cổng thì tệp này không khởi động,
   để không lần chạy thử nào rơi về cổng thật của máy này (sshd ở cổng 22).
2. MỌI địa chỉ sắp được quét hay thử kết nối phải nằm trong 127.0.0.0/8 (tên máy thì chỉ nhận
   "localhost"). Địa chỉ khác làm phiên hỏng TRƯỚC khi gói tin đầu tiên được gửi, kể cả gói DNS.
   Không dò cổng nào ngoài các cổng thử, không ping, không tra DNS ngược.

Các khóa của ITAM_TEST_SCAN: ssh_port, winrm_port, snmp_port (bắt buộc); heartbeat_seconds,
orphan_seconds, tick_seconds, connect_timeout, max_active, probe_delay (giây chờ thêm ở mỗi địa
chỉ, để phiên đủ dài cho test dừng phiên và test giết tiến trình); cho "Thử kết nối": test_timeout
(giây, thay TEST_TIMEOUT_SECONDS), test_slots (số lần thử cùng lúc), resolve_delay (giây bộ phân giải
tên "localhost" chờ trước khi trả 127.0.0.1).
"""
import ipaddress
import json
import os
import time
from datetime import timedelta

from app.main import app  # noqa: F401 - uvicorn lấy `app` từ tệp này
from app.routes import scan_credentials as credential_routes
from app.routes import scan_runs as run_routes
from app.scanner import ScanOptions, check_address, probe_host
from app.services import scan_runs as run_service

LOOPBACK = ipaddress.ip_network("127.0.0.0/8")
_first, _last = int(LOOPBACK.network_address), int(LOOPBACK.broadcast_address)

settings = json.loads(os.environ["ITAM_TEST_SCAN"])
options = ScanOptions(
    ports=(), probe_timeout=0.5, use_ping=False, resolve_names=False,
    ssh_port=int(settings["ssh_port"]),
    winrm_ports=(int(settings["winrm_port"]),), winrm_tls_ports=(),
    snmp_port=int(settings["snmp_port"]),
    connect_timeout=float(settings.get("connect_timeout", 4.0)), snmp_timeout=0.5, snmp_retries=0,
)


class NotLoopback(RuntimeError):
    pass


def check_loopback(addresses) -> None:
    """Ném lỗi nếu có địa chỉ nào không chắc chắn nằm trong 127.0.0.0/8."""
    for text in addresses:
        address = check_address(text)
        if address.first is None:  # tên máy
            if address.text != "localhost":
                raise NotLoopback("bộ kiểm tra chỉ được quét 127.0.0.0/8")
        elif not (_first <= address.first and address.last <= _last):
            raise NotLoopback("bộ kiểm tra chỉ được quét 127.0.0.0/8")


def _check_plan(plan) -> None:
    check_loopback(host.ip for host in plan.hosts)


_real_run_scan = run_service.run_scan
_real_expand = credential_routes.expand_addresses
_real_test = credential_routes.test_credential


def guarded_run_scan(addresses, *args, on_plan=None, **kwargs):
    addresses = list(addresses)
    check_loopback(addresses)  # trước cả bước phân giải tên máy

    def guarded_on_plan(plan):
        _check_plan(plan)  # sau khi phân giải, trước gói tin đầu tiên
        if on_plan is not None:
            on_plan(plan)

    return _real_run_scan(addresses, *args, on_plan=guarded_on_plan, **kwargs)


def guarded_expand(addresses, *args, **kwargs):
    addresses = list(addresses)
    check_loopback(addresses)
    plan = _real_expand(addresses, *args, **kwargs)
    _check_plan(plan)
    return plan


def guarded_test(host, *args, **kwargs):
    check_loopback([host])
    return _real_test(host, *args, **kwargs)


def slow_prober(ip: str):
    check_loopback([ip])
    time.sleep(float(settings["probe_delay"]))
    return probe_host(ip, ports=options.probe_ports(), timeout=options.probe_timeout, use_ping=False,
                      resolve_names=False)


run_service.run_scan = guarded_run_scan
credential_routes.expand_addresses = guarded_expand
credential_routes.test_credential = guarded_test

runner = run_routes.runner
runner.options = options
if "probe_delay" in settings:
    runner.prober = slow_prober
if "heartbeat_seconds" in settings:
    runner.heartbeat_seconds = float(settings["heartbeat_seconds"])
if "orphan_seconds" in settings:
    runner.orphan_after = timedelta(seconds=float(settings["orphan_seconds"]))
if "tick_seconds" in settings:
    runner.tick_seconds = float(settings["tick_seconds"])
if "max_active" in settings:
    import threading
    runner._slots = threading.BoundedSemaphore(int(settings["max_active"]))
if "test_timeout" in settings:
    credential_routes.TEST_TIMEOUT_SECONDS = float(settings["test_timeout"])
if "test_slots" in settings:
    import threading
    credential_routes._test_slots = threading.BoundedSemaphore(int(settings["test_slots"]))
if "resolve_delay" in settings:
    def slow_resolver(name: str) -> list[str]:
        # check_loopback chỉ cho tên "localhost" đi tới đây; không gói DNS nào được gửi
        time.sleep(float(settings["resolve_delay"]))
        return ["127.0.0.1"]

    runner.resolver = slow_resolver
