"""Mã hóa và giải mã giá trị bí mật của bộ thông tin xác thực dùng để quét (NV-1.1.1).

Bí mật chỉ đi một chiều: form gửi lên → mã hóa → cột scan_credential_secret.ciphertext. Chỉ lõi
quét (và bước thử kết nối) gọi decrypt(); không route nào trả bí mật hay bản mã ra ngoài.

Định dạng bản mã: "v1:" + base64(nonce 12 byte + kết quả AES-256-GCM). Bản rõ là JSON các giá trị
bí mật theo loại của bộ:
    winrm     {"password"}
    ssh       {"password"}  hoặc  {"private_key", "passphrase"}
    snmp_v2c  {"community"}
    snmp_v3   {"auth_password", "priv_password"}
Dữ liệu xác thực kèm theo (AAD) là id của dòng scan_credential viết bằng chữ số ASCII, nên chép bản
mã sang dòng khác thì không giải mã được. Vì vậy phải flush để có id rồi mới mã hóa.

Tệp này không import database hay models, để dùng được ở mọi nơi mà không mở kết nối nào. Không
thông báo lỗi nào ở đây chứa bí mật, khóa hay nội dung ngoại lệ của thư viện.
"""
import base64
import binascii
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .. import config

PREFIX = "v1:"
NONCE_BYTES = 12
KEY_BYTES = 32


class SecretError(Exception):
    """Không mã hóa hoặc giải mã được: thiếu khóa, khóa sai định dạng, hoặc bản mã không khớp khóa.
    main.py đổi lỗi này thành {"detail": message} với mã 503."""

    status_code = 503

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def key_problem() -> str | None:
    """Vì sao chưa dùng được SCAN_SECRET_KEY; None nếu khóa dùng được."""
    raw = config.SCAN_SECRET_KEY
    if not raw:
        return (
            "Máy chủ chưa có khóa mã hóa nên chưa lưu hay dùng được thông tin xác thực. Người quản trị "
            "cần thêm SCAN_SECRET_KEY vào server/.env (cách sinh khóa có trong .env.example) rồi chạy lại máy chủ."
        )
    try:
        # Nhận cả base64 thường lẫn dạng dùng trong URL (- và _)
        key = base64.b64decode(raw.replace("-", "+").replace("_", "/"), validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != KEY_BYTES:
        return (
            "SCAN_SECRET_KEY trong server/.env không hợp lệ: khóa phải là 32 byte viết dạng base64. "
            "Người quản trị cần sửa lại khóa (cách sinh khóa có trong .env.example) rồi chạy lại máy chủ."
        )
    return None


def require_key() -> None:
    """Ném SecretError nếu khóa chưa dùng được. Gọi đầu các thao tác cần khóa để từ chối sớm."""
    _cipher()


def _cipher() -> AESGCM:
    problem = key_problem()
    if problem:
        raise SecretError(problem)
    return AESGCM(base64.b64decode(config.SCAN_SECRET_KEY.replace("-", "+").replace("_", "/")))


def _aad(credential_id: int) -> bytes:
    return str(int(credential_id)).encode("ascii")


def encrypt(credential_id: int, values: dict) -> str:
    """Mã hóa các giá trị bí mật của bộ có id này. Giá trị được giữ đúng nguyên văn."""
    cipher = _cipher()
    plaintext = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce = os.urandom(NONCE_BYTES)  # mỗi lần mã hóa một nonce mới
    sealed = cipher.encrypt(nonce, plaintext, _aad(credential_id))
    return PREFIX + base64.b64encode(nonce + sealed).decode("ascii")


def decrypt(credential_id: int, ciphertext: str) -> dict:
    """Giải mã bí mật của bộ có id này, trả về dict như lúc gọi encrypt()."""
    cipher = _cipher()
    unreadable = SecretError(
        "Không giải mã được bí mật của bộ thông tin xác thực này: SCAN_SECRET_KEY đã bị đổi hoặc dữ liệu "
        "đã lưu bị hỏng. Hãy mở bộ này và nhập lại bí mật."
    )
    if not ciphertext.startswith(PREFIX):
        raise unreadable
    try:
        blob = base64.b64decode(ciphertext[len(PREFIX):], validate=True)
        plaintext = cipher.decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], _aad(credential_id))
        return json.loads(plaintext)
    except (InvalidTag, binascii.Error, ValueError):
        # "from None": không kéo theo ngoại lệ gốc vào traceback
        raise unreadable from None
