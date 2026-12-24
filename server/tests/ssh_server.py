"""Máy chủ SSH thử nghiệm (paramiko) cho test của lõi quét.

Chỉ nghe ở 127.0.0.1 trên một cổng ngẫu nhiên. Ở chế độ `shell`, lệnh nhận được chạy bằng `sh`
thật của máy này, nên script thu thập Linux được chạy thật. Vì vậy mỗi lần chạy dùng một mật khẩu
ngẫu nhiên và phải gọi `stop()` (hoặc dùng `with`) khi xong.

Đây không phải OpenSSH: nó chứng tỏ phía kết nối (paramiko) và script chạy đúng, không chứng tỏ
mọi cấu hình sshd ngoài thực tế đều nhận.
"""
from __future__ import annotations

import logging
import secrets
import socket
import subprocess
import threading

import paramiko

# Phía máy chủ thử nghiệm ghi traceback mỗi khi máy khách chỉ dò cổng rồi ngắt; không in ra khi chạy test
logging.getLogger("paramiko").addHandler(logging.NullHandler())


class _Handler(paramiko.ServerInterface):
    def __init__(self, server: "SshTestServer"):
        self.server = server

    def get_allowed_auths(self, username):
        return ",".join(self.server.allowed_auths)

    def check_auth_password(self, username, password):
        self.server.password_attempts += 1
        if "password" in self.server.allowed_auths and username == self.server.username \
                and password == self.server.password:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        self.server.key_attempts += 1
        accepted = self.server.client_key
        if "publickey" in self.server.allowed_auths and accepted is not None \
                and username == self.server.username and key.asbytes() == accepted.asbytes():
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command):
        threading.Thread(target=self.server.run_command, args=(channel, command.decode("utf-8", "replace")),
                         daemon=True).start()
        return True


class SshTestServer:
    """`mode="shell"`: chạy lệnh bằng sh của máy này. `mode="device"`: giả một thiết bị mạng, mọi
    lệnh đều trả một dòng báo lỗi cú pháp."""

    def __init__(self, mode: str = "shell", allowed_auths=("password", "publickey"),
                 host_key: paramiko.PKey | None = None, client_key: paramiko.PKey | None = None,
                 host: str = "127.0.0.1", port: int = 0):
        """`host`: địa chỉ để nghe, phải nằm trong 127.0.0.0/8 (mặc định 127.0.0.1); `port`: 0 là
        một cổng ngẫu nhiên. Trong 127.0.0.0/8 mỗi địa chỉ có không gian cổng riêng, nên hai máy
        chủ thử nghe cùng một cổng ở hai địa chỉ được. Đổi `self.host_key` khi đang chạy thì các
        kết nối sau nhận khóa mới (giả máy đổi khóa)."""
        if not host.startswith("127."):
            raise ValueError("Máy chủ SSH thử nghiệm chỉ được nghe trong 127.0.0.0/8")
        self.mode = mode
        self.allowed_auths = tuple(allowed_auths)
        self.username = "itamscan"
        self.password = secrets.token_urlsafe(18)
        self.host_key = host_key or paramiko.RSAKey.generate(2048)
        self.client_key = client_key
        self.password_attempts = 0
        self.key_attempts = 0
        self.commands: list[str] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((host, port))
        self._sock.listen(16)
        self._sock.settimeout(0.2)  # để vòng accept thấy cờ dừng; đóng socket từ luồng khác không đánh thức accept
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._transports: list[paramiko.Transport] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()

    def stop(self):
        self._stop.set()
        self._thread.join(2)
        try:
            self._sock.close()
        except OSError:
            pass
        for transport in self._transports:
            transport.close()

    def _serve(self):
        while not self._stop.is_set():
            try:
                client, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            client.settimeout(None)
            try:
                transport = paramiko.Transport(client)
                transport.add_server_key(self.host_key)
                transport.start_server(server=_Handler(self))
                self._transports.append(transport)
            except Exception:  # noqa: BLE001 - máy khách ngắt giữa chừng
                client.close()

    def run_command(self, channel, command):
        self.commands.append(command)
        try:
            data = b""
            channel.settimeout(10)
            if self.mode == "shell" and command.strip() == "sh":
                while True:  # script đi qua stdin, đọc tới khi máy khách đóng chiều ghi
                    chunk = channel.recv(65536)
                    if not chunk:
                        break
                    data += chunk
            if self.mode == "device":
                channel.sendall(b"% Invalid input detected at '^' marker.\n")
                channel.send_exit_status(1)
                return
            done = subprocess.run(["sh", "-c", command], input=data, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=120, check=False)
            channel.sendall(done.stdout)
            channel.send_exit_status(done.returncode)
        except Exception:  # noqa: BLE001
            pass
        finally:
            channel.close()
