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


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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
