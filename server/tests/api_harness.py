"""Phần dùng chung của các bộ kiểm tra API: một server uvicorn thật và một phiên trình duyệt giả.

Mỗi bộ kiểm tra tự chạy uvicorn ở một cổng trống của 127.0.0.1 với database do nó chỉ định (SQLite
tạm, hoặc MySQL qua ITAM_TEST_DATABASE_URL), gọi API bằng urllib (chỉ dùng thư viện chuẩn) rồi đọc
thẳng database. Không đụng tới database trong server/.env.
"""
import base64
import http.cookiejar
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent.parent
ADMIN_PASSWORD = "kiem-tra-12345"
USER_PASSWORD = "mat-khau-thu-1"


# Điểm khởi động dành cho test phiên quét: ứng dụng thật, cộng cổng của máy chủ thử và hàng rào
# "chỉ 127.0.0.0/8" (xem tests/scan_app.py)
SCAN_TEST_APP = "tests.scan_app:app"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def loopback_ip() -> str:
    """Một địa chỉ ngẫu nhiên trong 127.0.0.0/8 (trừ 127.0.0.x), để mỗi test có "máy" riêng."""
    a, b, c = os.urandom(3)
    return f"127.{a % 254 + 1}.{b}.{c % 254 + 1}"


def scan_settings(*, ssh_port: int | None = None, winrm_port: int | None = None,
                  snmp_port: int | None = None, **knobs) -> dict:
    """Biến môi trường cho một Server chạy tests/scan_app.py. Cổng nào không có máy chủ thử thì
    nhận một cổng đang đóng của 127.0.0.1, không bao giờ là cổng thật (22 / 5985 / 161)."""
    settings = {"ssh_port": ssh_port or free_port(), "winrm_port": winrm_port or free_port(),
                "snmp_port": snmp_port or free_port(), **knobs}
    return {"ITAM_TEST_SCAN": json.dumps(settings)}


class Server:
    """Một server uvicorn chạy riêng cho bộ kiểm tra."""

    def __init__(self, database_url: str, secret_key: str, *, scheduler: bool = False,
                 app: str = "app.main:app", env: dict | None = None):
        """`scheduler`: bộ lập lịch quét TẮT theo mặc định, vì các bộ kiểm tra tạo mục tiêu có lịch
        trỏ tới địa chỉ mạng thật (192.168.x.x…). Test nào cần bộ lập lịch thì tự bật cho riêng nó,
        chỉ dùng mục tiêu 127.0.0.1 và chạy với `app=SCAN_TEST_APP` (tests/scan_app.py)."""
        self.port = free_port()
        self.log_path = Path(tempfile.mkstemp(prefix="itam-test-", suffix=".log")[1])
        env = {**os.environ, "DATABASE_URL": database_url, "ADMIN_USERNAME": "admin",
               "ADMIN_PASSWORD": ADMIN_PASSWORD, "SCAN_SECRET_KEY": secret_key, **(env or {}),
               "SCAN_SCHEDULER_ENABLED": "1" if scheduler else "0"}
        self._log = open(self.log_path, "w", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", app, "--port", str(self.port)],
            cwd=SERVER_DIR, env=env, stdout=self._log, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.process.poll() is not None:
                break
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("Server không khởi động được:\n" + self.log_text())

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        self._log.close()

    def kill(self) -> None:
        """Giết tiến trình ngay (SIGKILL), như khi máy chủ mất điện: không có bước dừng gọn nào chạy."""
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=10)
        self._log.close()

    def cleanup(self) -> None:
        self.stop()
        self.log_path.unlink(missing_ok=True)

    def log_text(self) -> str:
        return self.log_path.read_text(encoding="utf-8")


class Client:
    """Một phiên trình duyệt: giữ cookie đăng nhập và ghi lại mọi response đã nhận."""

    seen: list[str] = []  # nội dung mọi response của mọi client, để dò bí mật ở cuối

    def __init__(self, server: Server):
        self.base = f"http://127.0.0.1:{server.port}"
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, body=None, raw: bytes | None = None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json"} if data is not None else {})
        try:
            with self.opener.open(request) as response:
                status, content = response.status, response.read().decode()
        except urllib.error.HTTPError as err:
            with err:
                status, content = err.code, err.read().decode()
        Client.seen.append(content)
        return status, (json.loads(content) if content else None)

    def login(self, username: str, password: str) -> "Client":
        status, data = self.call("POST", "/api/auth/login", {"username": username, "password": password})
        assert status == 200, (status, data)
        return self


def register_users(server: Server, admin: Client, roles) -> dict:
    """Đăng ký và duyệt mỗi vai trò một tài khoản (tên có đuôi ngẫu nhiên, nên chạy lại trên cùng
    một database vẫn được). Trả về {vai trò: (id tài khoản, Client đã đăng nhập)}."""
    users = {}
    suffix = base64.b16encode(os.urandom(3)).decode().lower()
    for role in roles:
        username = f"{role}-{suffix}"
        status, user = Client(server).call("POST", "/api/auth/register", {
            "username": username, "full_name": "Người Thử", "password": USER_PASSWORD, "role": role})
        assert status == 201, (status, user)
        status, _ = admin.call("PATCH", f"/api/users/{user['id']}", {"status": "active"})
        assert status == 200
        users[role] = (user["id"], Client(server).login(username, USER_PASSWORD))
    return users


def random_mac() -> str:
    """Một MAC ngẫu nhiên dạng chuẩn aa:bb:cc:dd:ee:ff (bit "tự đặt" bật, không trùng card thật)."""
    return ":".join(f"{b:02x}" for b in (0x02, *os.urandom(5)))


class AgentMachine:
    """Một máy trạm giả: kết nạp bằng mã kết nạp rồi gửi báo cáo bằng token riêng, đúng hai lời
    gọi mà server/agent/itam_agent.py thực hiện. Không giữ cookie đăng nhập nào."""

    def __init__(self, server: Server, code: str, *, hostname: str | None = None, platform: str = "linux"):
        self.base = f"http://127.0.0.1:{server.port}"
        status, data = self._post("/api/agent/enroll", {
            "code": code, "hostname": hostname, "platform": platform, "agent_version": "0.0-test"})
        assert status == 201, (status, data)
        self.id, self.token = data["agent_id"], data["token"]

    def _post(self, path: str, body: dict, token: str | None = None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                         headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                status, content = response.status, response.read().decode()
        except urllib.error.HTTPError as err:
            with err:
                status, content = err.code, err.read().decode()
        Client.seen.append(content)
        return status, (json.loads(content) if content else None)

    def report(self, **fields):
        """Gửi một báo cáo; trả (mã HTTP, nội dung)."""
        return self._post("/api/agent/report", fields, self.token)
