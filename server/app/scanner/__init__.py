"""Lõi quét mạng không cần agent (NV-1.1.3).

Thư viện Python thuần: không import `app.models`, `app.database`, `app.schemas`, FastAPI hay
SQLAlchemy, và không đọc `.env`. Bên gọi truyền địa chỉ, danh sách loại trừ và thông tin xác thực đã
giải mã; kết quả trả về là dataclass và dict thuần để bên gọi tự lưu.

Giao diện công khai:
- `check_address`, `count_addresses`, `expand_addresses`: kiểm tra và mở rộng địa chỉ.
- `probe_host`, `discover`: dò máy đang hoạt động.
- `scan_host`: dò và quét sâu một máy.
- `run_scan`: chạy cả một phiên, áp hai quy tắc chống khóa tài khoản.
- `test_credential`: thử một bộ thông tin xác thực với một máy.

Thư viện của từng giao thức (paramiko, pywinrm, pysnmp) chỉ được nạp khi thực sự kết nối, nên
`check_address` dùng được ở form mà không kéo chúng vào.
"""
from .addresses import (
    DEFAULT_LIMIT, Address, PlannedHost, ScanPlan, check_address, count_addresses, expand_addresses,
)
from .credentials import Credential
from .discovery import DEFAULT_PORTS, DEVICE_TYPES, ProbeResult, discover, guess_device_type, probe_host
from .errors import ScanError
from .lockout import CredentialGuard
from .machine import Attempt, CredentialTest, HostResult, ScanOptions, scan_host, test_credential
from .session import ScanSummary, run_scan

__all__ = [
    "Address", "Attempt", "Credential", "CredentialGuard", "CredentialTest", "DEFAULT_LIMIT", "DEFAULT_PORTS",
    "DEVICE_TYPES", "HostResult", "PlannedHost", "ProbeResult", "ScanError", "ScanOptions", "ScanPlan",
    "ScanSummary", "check_address", "count_addresses", "discover", "expand_addresses", "guess_device_type",
    "probe_host", "run_scan", "scan_host", "test_credential",
]
