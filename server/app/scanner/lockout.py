"""Quy tắc chống khóa tài khoản áp cho cả phiên: một bộ sai trên 5 máy liên tiếp mà chưa đăng nhập
được máy nào thì ngừng dùng trong phiên (Active Directory khóa theo tài khoản, không theo máy).

Các máy được quét song song, nên chỉ đếm số lần đã sai là không đủ: 16 luồng cùng thử một bộ sai sẽ
gửi đi 16 lần đăng nhập trước khi lần sai thứ 5 kịp được ghi nhận. Vì vậy `CredentialGuard` giữ
(số lần đã sai + số lần đang thử) không quá giới hạn chừng nào bộ đó chưa đăng nhập được máy nào;
luồng đến sau phải chờ kết quả của các lần đang thử.
"""
from __future__ import annotations

import threading

from . import errors
from .credentials import ACCOUNT_KINDS, Credential

DEFAULT_LIMIT = 5

GRANTED = "granted"
DISABLED = "disabled"
STOPPED = "stopped"


class CredentialGuard:
    """Dùng chung cho mọi luồng của một phiên quét."""

    def __init__(self, limit: int = DEFAULT_LIMIT, stop_event: threading.Event | None = None):
        self.limit = max(1, int(limit))
        self._stop = stop_event
        self._cond = threading.Condition()
        self._failures: dict[str, int] = {}
        self._in_flight: dict[str, int] = {}
        self._proven: set[str] = set()
        self._disabled: dict[str, str] = {}
        self._used: list[str] = []

    def acquire(self, credential: Credential) -> str:
        """Xin phép thử một bộ với một máy. Trả `granted` (được thử, xong phải gọi `release`),
        `disabled` (bộ đã bị ngừng dùng, xem `reason`) hoặc `stopped` (phiên dừng khi đang chờ)."""
        name = credential.name
        with self._cond:
            while True:
                if name in self._disabled:
                    return DISABLED
                if credential.kind not in ACCOUNT_KINDS or name in self._proven:
                    break
                if self._failures.get(name, 0) + self._in_flight.get(name, 0) < self.limit:
                    break
                if self._stop is not None and self._stop.is_set():
                    return STOPPED
                self._cond.wait(0.25)
            self._in_flight[name] = self._in_flight.get(name, 0) + 1
            return GRANTED

    def release(self, credential: Credential, kind: str | None) -> None:
        """Báo kết quả một lần thử: `kind=None` là đăng nhập được, còn lại là `ScanError.kind`."""
        name = credential.name
        with self._cond:
            self._in_flight[name] = max(0, self._in_flight.get(name, 0) - 1)
            if kind != errors.CREDENTIAL and name not in self._used:
                self._used.append(name)  # bộ đã thực sự được gửi tới ít nhất một máy
            if kind is None:
                self._proven.add(name)
                self._failures[name] = 0
            elif kind == errors.AUTH and name not in self._proven:
                self._failures[name] = self._failures.get(name, 0) + 1
                if self._failures[name] >= self.limit:
                    self._disabled[name] = (f"Bộ «{name}» sai trên {self.limit} máy liên tiếp mà chưa đăng nhập "
                                            "được máy nào, nên đã ngừng dùng trong phiên này để tránh khóa tài khoản.")
            elif kind == errors.CREDENTIAL:
                # Bộ hỏng ngay tại máy chủ (khóa riêng không đọc được): thử máy nào cũng vậy
                self._disabled[name] = f"Bộ «{name}» không dùng được nên đã bỏ qua trong phiên này."
            self._cond.notify_all()

    def reason(self, name: str) -> str | None:
        """Vì sao một bộ bị ngừng dùng; None nếu vẫn đang dùng."""
        with self._cond:
            return self._disabled.get(name)

    @property
    def disabled(self) -> dict[str, str]:
        """Các bộ đã bị ngừng dùng trong phiên: {tên: lý do}."""
        with self._cond:
            return dict(self._disabled)

    @property
    def used(self) -> list[str]:
        """Tên các bộ đã thực sự được gửi tới ít nhất một máy, theo thứ tự dùng lần đầu."""
        with self._cond:
            return list(self._used)
