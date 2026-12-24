"""Lỗi của lõi quét.

Mọi lỗi khi nói chuyện với máy đích được đổi thành `ScanError(kind, message)`. `message` là câu
tiếng Việt hiện nguyên văn trên giao diện, nên không bao giờ ghép nội dung ngoại lệ của thư viện
(có thể chứa tên tệp, địa chỉ nội bộ) hay giá trị bí mật vào đó.
"""
from __future__ import annotations

# Các giá trị của ScanError.kind
AUTH = "auth"                # máy đích đã kiểm tra và từ chối thông tin xác thực
CREDENTIAL = "credential"    # bộ thông tin xác thực hỏng ngay tại máy chủ (khóa riêng sai dạng...)
UNREACHABLE = "unreachable"  # không kết nối được (bị từ chối, không có đường đi)
TIMEOUT = "timeout"          # hết thời gian chờ
NO_RESPONSE = "no_response"  # SNMP không trả lời: không phân biệt được sai community với tắt SNMP
HOST_KEY = "host_key"        # khóa máy chủ SSH không khớp khóa đã biết
PROTOCOL = "protocol"        # cổng mở nhưng máy đích không nói đúng giao thức (lỗi của cả cổng, không riêng bộ nào)
REFUSED = "refused"          # máy đích không cho bộ này vào mà CHƯA kiểm tra bí mật, hoặc bí mật đúng nhưng thiếu quyền
INTERNAL = "internal"        # lỗi không mong đợi trong lõi quét hoặc thư viện
UNSUPPORTED = "unsupported"  # đăng nhập được nhưng không phải loại máy lõi quét biết thu thập
COLLECT = "collect"          # đăng nhập được nhưng thu thập dữ liệu lỗi

KINDS = (AUTH, CREDENTIAL, UNREACHABLE, TIMEOUT, NO_RESPONSE, HOST_KEY, PROTOCOL, REFUSED, UNSUPPORTED, COLLECT, INTERNAL)

MAX_MESSAGE = 500  # scan_result_message.message và scan_credential_test.message là String(500)


class ScanError(Exception):
    """Một lần thử với máy đích không thành.

    Chỉ `kind == "auth"` được tính vào hai quy tắc chống khóa tài khoản: đó là trường hợp duy
    nhất mà máy đích đã thực sự kiểm tra tên đăng nhập và bí mật rồi từ chối.
    """

    def __init__(self, kind: str, message: str, host_key: str | None = None):
        super().__init__(message)
        self.kind = kind
        self.message = message[:MAX_MESSAGE]
        self.host_key = host_key  # dấu vân tay khóa máy chủ SSH đã thấy, khi lỗi liên quan tới khóa

    def __str__(self) -> str:
        return self.message
