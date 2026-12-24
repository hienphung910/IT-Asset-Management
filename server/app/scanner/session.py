"""Chạy một phiên quét: dò mọi địa chỉ của mục tiêu rồi quét sâu các máy đang sống.

Bên gọi (route "Quét ngay" hoặc bộ lập lịch) truyền địa chỉ, danh sách loại trừ và các bộ thông tin
xác thực đã giải mã, rồi tự lưu kết quả vào database trong `on_result`. Lõi quét không đụng database.
"""
from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Mapping

from . import errors
from .addresses import DEFAULT_LIMIT, PlannedHost, Resolver, ScanPlan, expand_addresses
from .credentials import Credential, check_credentials
from .discovery import DEFAULT_WORKERS, ProbeResult, probe_host
from .lockout import CredentialGuard
from .machine import DEEP, ERROR, Connector, HostResult, ScanOptions, scan_host
from .parallel import run_parallel

DEFAULT_SCAN_WORKERS = 8


@dataclass
class ScanSummary:
    """Tổng kết một phiên quét.

    - `address_count`: số địa chỉ phải dò (sau khi trừ loại trừ); `excluded_count`: số địa chỉ bị loại trừ.
    - `probed`: số địa chỉ đã dò xong; nhỏ hơn `address_count` khi phiên bị dừng giữa chừng.
    - `alive` = `deep` + `shallow` + `error`: số máy thấy được và cách chia theo kết quả.
    - `used_credentials`: tên các bộ đã thực sự được gửi tới ít nhất một máy (để ghi nhật ký `use`).
    - `disabled_credentials`: {tên bộ: lý do} các bộ bị ngừng dùng giữa phiên (quy tắc chống khóa tài khoản).
    - `unresolved`: tên máy của mục tiêu không phân giải được.
    """

    address_count: int = 0
    excluded_count: int = 0
    probed: int = 0
    alive: int = 0
    deep: int = 0
    shallow: int = 0
    error: int = 0
    stopped: bool = False
    used_credentials: list[str] = field(default_factory=list)
    disabled_credentials: dict[str, str] = field(default_factory=dict)
    unresolved: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_scan(addresses: Iterable[str], exclusions: Iterable[str] = (),
             credentials: Iterable[Credential | Mapping[str, Any]] = (), *,
             on_result: Callable[[HostResult], None] | None = None,
             should_stop: Callable[[], bool] | None = None,
             on_plan: Callable[[ScanPlan], None] | None = None,
             options: ScanOptions | None = None,
             known_host_keys: Mapping[str, Iterable[str]] | None = None,
             limit: int = DEFAULT_LIMIT, probe_workers: int = DEFAULT_WORKERS,
             scan_workers: int = DEFAULT_SCAN_WORKERS,
             resolver: Resolver | None = None, connect: Connector | None = None,
             prober: Callable[[str], ProbeResult] | None = None) -> ScanSummary:
    """Chạy một phiên quét và trả tổng kết.

    Mọi callback chạy trên CHÍNH LUỒNG GỌI hàm này (dùng chung một Session của SQLAlchemy được):
    - `on_plan(plan)`: gọi một lần trước khi gửi gói tin đầu tiên, cho biết số địa chỉ sẽ dò
      (`plan.address_count`), số bị loại trừ và các tên máy không phân giải được.
    - `on_result(result)`: gọi cho từng máy ĐANG SỐNG ngay khi quét xong máy đó. Địa chỉ không trả
      lời thì không gọi, chỉ được đếm ở `probed`. Callback ném ngoại lệ thì phiên dừng và ngoại lệ
      đó được ném lại cho bên gọi sau khi các luồng đang chạy kết thúc.
    - `should_stop()`: được hỏi giữa các máy và ít nhất mỗi nửa giây. Trả True thì không dò hay quét
      thêm máy nào; máy đang quét dở được làm nốt bước đang chạy rồi vẫn báo qua `on_result`.

    Song song: tối đa `probe_workers` địa chỉ được dò cùng lúc, trong đó tối đa `scan_workers` máy
    được quét sâu cùng lúc. Một máy lỗi chỉ thành kết quả `error` của máy đó.

    Ném `ValueError` (thông báo tiếng Việt) trước khi gửi gói tin nào nếu địa chỉ, danh sách loại trừ
    hay bộ thông tin xác thực không hợp lệ, hoặc mục tiêu vượt `limit` địa chỉ.

    `resolver`, `connect`, `prober` chỉ thay khi viết test.
    """
    started = time.monotonic()
    options = options or ScanOptions()
    creds = check_credentials(credentials)
    plan = expand_addresses(addresses, exclusions, limit=limit, resolver=resolver)
    summary = ScanSummary(address_count=plan.address_count, excluded_count=plan.excluded_count,
                          unresolved=list(plan.unresolved))
    if on_plan is not None:
        on_plan(plan)

    stop_event = threading.Event()
    guard = CredentialGuard(options.max_failed_hosts_per_credential, stop_event)
    deep_slots = threading.BoundedSemaphore(max(1, int(scan_workers)))
    probe_ports = options.probe_ports()

    def probe_one(ip: str) -> ProbeResult:
        if prober is not None:
            return prober(ip)
        return probe_host(ip, ports=probe_ports, timeout=options.probe_timeout, use_ping=options.use_ping,
                          resolve_names=options.resolve_names)

    def work(host: PlannedHost) -> HostResult | None:
        probe = probe_one(host.ip)
        if not probe.alive:
            return None
        if not creds:  # chỉ dò: không cần chờ lượt quét sâu
            return scan_host(host.ip, (), options=options, probe=probe, source=host.source)
        with deep_slots:
            return scan_host(host.ip, creds, options=options, known_host_keys=known_host_keys, probe=probe,
                             source=host.source, guard=guard, stop_event=stop_event, connect=connect)

    def done(host: PlannedHost, outcome: Any) -> None:
        summary.probed += 1
        if outcome is None:
            return
        if isinstance(outcome, BaseException):  # lỗi ngoài dự kiến ở bước dò: vẫn ghi nhận là một máy lỗi
            outcome = HostResult(ip=host.ip, source=host.source, alive=True, outcome=ERROR, reason=errors.INTERNAL,
                                 message=f"Lỗi không mong đợi khi dò máy này ({type(outcome).__name__}).")
        summary.alive += 1
        if outcome.outcome == DEEP:
            summary.deep += 1
        elif outcome.outcome == ERROR:
            summary.error += 1
        else:
            summary.shallow += 1
        if on_result is not None:
            on_result(outcome)

    try:
        summary.stopped = run_parallel(plan.hosts, work, workers=probe_workers, on_done=done,
                                       should_stop=should_stop, stop_event=stop_event)
    finally:
        summary.used_credentials = guard.used
        summary.disabled_credentials = guard.disabled
        summary.seconds = round(time.monotonic() - started, 2)
    return summary
