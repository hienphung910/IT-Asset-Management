"""Máy chủ WinRM thử nghiệm cho test của lõi quét.

Nghe ở 127.0.0.1 trên một cổng ngẫu nhiên, nói đủ phần WS-Management mà pywinrm dùng: xác thực NTLM
thật (pyspnego đóng vai máy chủ, kiểm tra mật khẩu thật), mã hóa nội dung qua HTTP như Windows, hoặc
HTTPS với chứng chỉ tự ký. Lệnh không được chạy: máy chủ trả đầu ra mẫu theo nội dung script.

Đây KHÔNG phải Windows. Nó chứng tỏ đường đi qua pywinrm (đăng nhập, mã hóa, mở shell, chạy lệnh,
đọc đầu ra, đổi lỗi) hoạt động trên bản Python đang dùng; nó không chứng tỏ hai đoạn PowerShell chạy
đúng trên Windows thật.
"""
from __future__ import annotations

import base64
import datetime
import http.server
import json
import os
import ssl
import struct
import tempfile
import threading
import uuid
import xml.etree.ElementTree as ET

import spnego

BOUNDARY = b"--Encrypted Boundary"
PROTOCOL = b"application/HTTP-SPNEGO-session-encrypted"
ENVELOPE = ('<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
            'xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
            'xmlns:w="http://schemas.dmtf.org/wbem/wsman/1/wsman.xsd" '
            'xmlns:rsp="http://schemas.microsoft.com/wbem/wsman/1/windows/shell">'
            '<s:Header><a:RelatesTo>%s</a:RelatesTo></s:Header><s:Body>%s</s:Body></s:Envelope>')
STATE = "http://schemas.microsoft.com/wbem/wsman/1/windows/shell/CommandState/"


class WinrmTestServer:
    """`outputs`: danh sách (chuỗi phải có trong lệnh hoặc script, đầu ra stdout dạng bytes)."""

    def __init__(self, username: str, password: str, outputs, tls: bool = False):
        self.username, self.password, self.outputs, self.tls = username, password, list(outputs), tls
        self.scripts: list[str] = []      # các script PowerShell đã nhận (đã giải mã)
        self.logins = 0                   # số lần xác thực NTLM tới bước cuối (đúng hoặc sai)
        self.open_shells: set[str] = set()
        self._folder = tempfile.TemporaryDirectory(prefix="itam-winrm-test-")
        self.user_file = os.path.join(self._folder.name, "ntlm-users")
        with open(self.user_file, "w", encoding="utf-8") as handle:
            handle.write(":%s:%s\n" % (username, password))
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # NTLM gắn với kết nối, nên phải giữ kết nối

            def setup(self):
                super().setup()
                self.context = None
                self.authenticated = False

            def log_message(self, *args):
                pass

            def reply(self, status, body=b"", headers=()):
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                token = self.headers.get("Authorization")
                if not self.authenticated:
                    if not token or not token.startswith("Negotiate "):
                        return self.reply(401, headers=[("WWW-Authenticate", "Negotiate")])
                    if self.context is None:
                        self.context = spnego.server(protocol="ntlm")
                    try:
                        answer = self.context.step(base64.b64decode(token.split(" ", 1)[1]))
                    except Exception:  # noqa: BLE001 - sai mật khẩu hoặc token hỏng
                        outer.logins += 1
                        self.context = None
                        return self.reply(401, headers=[("WWW-Authenticate", "Negotiate")])
                    if not self.context.complete:
                        return self.reply(401, headers=[("WWW-Authenticate", "Negotiate " + base64.b64encode(answer).decode())])
                    outer.logins += 1
                    self.authenticated = True
                if not body:
                    return self.reply(200)
                encrypted = b"multipart/encrypted" in (self.headers.get("Content-Type") or "").encode()
                if encrypted:
                    payload = body.split(BOUNDARY + b"\r\n")[2]
                    if payload.endswith(BOUNDARY + b"--\r\n"):
                        payload = payload[:-len(BOUNDARY + b"--\r\n")]
                    payload = payload.replace(b"\tContent-Type: application/octet-stream\r\n", b"", 1)
                    size = struct.unpack("<i", payload[:4])[0]
                    body = self.context.unwrap_winrm(payload[4:4 + size], payload[4 + size:])
                answer = outer.handle_soap(body).encode("utf-8")
                if not encrypted:
                    return self.reply(200, answer, [("Content-Type", "application/soap+xml;charset=UTF-8")])
                wrapped = self.context.wrap_winrm(answer)
                data = (BOUNDARY + b"\r\n\tContent-Type: " + PROTOCOL + b"\r\n"
                        b"\tOriginalContent: type=application/soap+xml;charset=UTF-8;Length=" + str(len(answer)).encode()
                        + b"\r\n" + BOUNDARY + b"\r\n\tContent-Type: application/octet-stream\r\n"
                        + struct.pack("<i", len(wrapped.header)) + wrapped.header + wrapped.data + BOUNDARY + b"--\r\n")
                self.reply(200, data, [("Content-Type", 'multipart/encrypted;protocol="%s";boundary="Encrypted Boundary"'
                                        % PROTOCOL.decode())])

        self._previous = os.environ.get("NTLM_USER_FILE")
        os.environ["NTLM_USER_FILE"] = self.user_file  # pyspnego đọc kho tài khoản NTLM từ biến này
        self._http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        if tls:
            cert, key = self._self_signed()
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            self._http.socket = context.wrap_socket(self._http.socket, server_side=True)
        self.port = self._http.server_address[1]
        self._commands: dict[str, bytes] = {}
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()

    def stop(self):
        self._http.shutdown()
        self._http.server_close()
        if self._previous is None:
            os.environ.pop("NTLM_USER_FILE", None)
        else:
            os.environ["NTLM_USER_FILE"] = self._previous
        self._folder.cleanup()

    def _self_signed(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "may-thu-khong-co-that")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256()))
        cert_path, key_path = os.path.join(self._folder.name, "cert.pem"), os.path.join(self._folder.name, "key.pem")
        with open(cert_path, "wb") as handle:
            handle.write(cert.public_bytes(serialization.Encoding.PEM))
        with open(key_path, "wb") as handle:
            handle.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                           serialization.NoEncryption()))
        return cert_path, key_path

    def handle_soap(self, body: bytes) -> str:
        root = ET.fromstring(body)
        find = lambda suffix: [n for n in root.iter() if n.tag.endswith(suffix)]  # noqa: E731
        action = find("}Action")[0].text or ""
        message_id = find("}MessageID")[0].text or ""
        if action.endswith("/transfer/Create"):
            shell = str(uuid.uuid4()).upper()
            self.open_shells.add(shell)
            return ENVELOPE % (message_id, '<rsp:Shell><rsp:ShellId>%s</rsp:ShellId></rsp:Shell>'
                                           '<w:SelectorSet><w:Selector Name="ShellId">%s</w:Selector></w:SelectorSet>' % (shell, shell))
        if action.endswith("/shell/Command"):
            command = (find("}Command")[0].text or "").strip('"')
            # pywinrm ghép mọi tham số vào một phần tử Arguments, cách nhau bằng dấu cách
            arguments = [part.strip('"') for n in find("}Arguments") for part in (n.text or "").split()]
            text = command
            if "-EncodedCommand" in arguments:
                text = base64.b64decode(arguments[arguments.index("-EncodedCommand") + 1]).decode("utf-16-le")
                self.scripts.append(text)
            output = next((out for marker, out in self.outputs if marker in text), b"")
            command_id = str(uuid.uuid4()).upper()
            self._commands[command_id] = output
            return ENVELOPE % (message_id, "<rsp:CommandResponse><rsp:CommandId>%s</rsp:CommandId></rsp:CommandResponse>" % command_id)
        if action.endswith("/shell/Receive"):
            command_id = find("}DesiredStream")[0].get("CommandId")
            output = base64.b64encode(self._commands.get(command_id, b"")).decode()
            return ENVELOPE % (message_id, '<rsp:ReceiveResponse><rsp:Stream Name="stdout" CommandId="%s">%s</rsp:Stream>'
                                           '<rsp:CommandState CommandId="%s" State="%sDone"><rsp:ExitCode>0</rsp:ExitCode>'
                                           '</rsp:CommandState></rsp:ReceiveResponse>' % (command_id, output, command_id, STATE))
        if action.endswith("/transfer/Delete"):
            selector = [n for n in root.iter() if n.get("Name") == "ShellId"]
            if selector:
                self.open_shells.discard(selector[0].text or "")
        return ENVELOPE % (message_id, "")


def encoded(data) -> bytes:
    """Đầu ra như hai script của lõi quét in ra: base64 của JSON."""
    return base64.b64encode(json.dumps(data).encode("utf-8")) + b"\r\n"
