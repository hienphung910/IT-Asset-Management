"""Bộ thông tin xác thực mà bên gọi truyền vào lõi quét (đã giải mã).

Lõi quét không đọc database và không tự giải mã: bên gọi lấy bí mật ra rồi dựng `Credential`.
`repr()` của đối tượng không bao giờ chứa bí mật, để lỡ có in ra log cũng không lộ.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

WINRM = "winrm"
SSH = "ssh"
SNMP_V2C = "snmp_v2c"
SNMP_V3 = "snmp_v3"
KINDS = (WINRM, SSH, SNMP_V2C, SNMP_V3)

# Bộ có tài khoản: sai nhiều lần có thể làm khóa tài khoản. Chuỗi community của SNMP v2c không
# phải tài khoản, và thiết bị không báo "sai community" (chỉ im lặng).
ACCOUNT_KINDS = (WINRM, SSH, SNMP_V3)

AUTH_PROTOCOLS = ("SHA", "SHA256", "MD5")
PRIV_PROTOCOLS = ("AES", "DES")

KIND_LABELS = {WINRM: "WinRM", SSH: "SSH", SNMP_V2C: "SNMP v2c", SNMP_V3: "SNMP v3"}

# Giao thức (giá trị của scan_result.protocol) ứng với từng loại bộ
PROTOCOL_OF = {WINRM: "winrm", SSH: "ssh", SNMP_V2C: "snmp", SNMP_V3: "snmp"}


@dataclass(frozen=True)
class Credential:
    """Một bộ thông tin xác thực.

    `secrets` theo từng loại (cùng dạng với bản rõ lưu trong `scan_credential_secret`):
    - winrm: `{"password"}`
    - ssh: `{"password"}` hoặc `{"private_key", "passphrase"}` (passphrase có thể trống)
    - snmp_v2c: `{"community"}`
    - snmp_v3: `{"auth_password", "priv_password"}` (priv_password chỉ cần khi có priv_protocol)
    """

    name: str
    kind: str
    username: str | None = None
    secrets: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)
    auth_protocol: str | None = None
    priv_protocol: str | None = None

    def __post_init__(self) -> None:
        name = (self.name or "").strip()
        if not name:
            raise ValueError("Bộ thông tin xác thực phải có tên gợi nhớ.")
        if self.kind not in KINDS:
            raise ValueError(f"Bộ «{name}»: loại không hợp lệ (chỉ nhận winrm, ssh, snmp_v2c, snmp_v3).")
        secrets = {k: v for k, v in dict(self.secrets or {}).items() if v not in (None, "")}
        for key, value in secrets.items():
            if not isinstance(value, str):
                raise ValueError(f"Bộ «{name}»: giá trị bí mật «{key}» phải là chuỗi.")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "secrets", secrets)
        object.__setattr__(self, "username", (self.username or "").strip() or None)
        object.__setattr__(self, "auth_protocol", (self.auth_protocol or "").strip().upper() or None)
        object.__setattr__(self, "priv_protocol", (self.priv_protocol or "").strip().upper() or None)

        if self.kind in ACCOUNT_KINDS and not self.username:
            raise ValueError(f"Bộ «{name}»: thiếu tên đăng nhập.")
        if self.kind == WINRM and "password" not in secrets:
            raise ValueError(f"Bộ «{name}»: thiếu mật khẩu.")
        if self.kind == SSH and "password" not in secrets and "private_key" not in secrets:
            raise ValueError(f"Bộ «{name}»: cần mật khẩu hoặc khóa riêng.")
        if self.kind == SNMP_V2C and "community" not in secrets:
            raise ValueError(f"Bộ «{name}»: thiếu chuỗi community.")
        if self.kind == SNMP_V3:
            if self.auth_protocol not in AUTH_PROTOCOLS:
                raise ValueError(f"Bộ «{name}»: giao thức xác thực phải là SHA, SHA256 hoặc MD5.")
            if self.priv_protocol is not None and self.priv_protocol not in PRIV_PROTOCOLS:
                raise ValueError(f"Bộ «{name}»: giao thức mã hóa phải là AES, DES hoặc để trống.")
            # RFC 3414: mật khẩu USM dài ít nhất 8 ký tự
            if len(secrets.get("auth_password", "")) < 8:
                raise ValueError(f"Bộ «{name}»: mật khẩu xác thực SNMP v3 phải dài từ 8 ký tự.")
            if self.priv_protocol and len(secrets.get("priv_password", "")) < 8:
                raise ValueError(f"Bộ «{name}»: mật khẩu mã hóa SNMP v3 phải dài từ 8 ký tự.")

    @property
    def protocol(self) -> str:
        """`winrm` / `ssh` / `snmp`: giá trị ghi vào `scan_result.protocol`."""
        return PROTOCOL_OF[self.kind]

    @property
    def label(self) -> str:
        return KIND_LABELS[self.kind]

    def secret(self, key: str) -> str | None:
        return self.secrets.get(key)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Credential":
        """Dựng từ dict phẳng: các khóa bí mật có thể nằm trong `secrets` hoặc ngay ở tầng ngoài."""
        secret_keys = ("password", "private_key", "passphrase", "community", "auth_password", "priv_password")
        secrets = dict(data.get("secrets") or {})
        for key in secret_keys:
            if data.get(key):
                secrets[key] = data[key]
        return cls(name=data.get("name") or "", kind=data.get("kind") or "",
                   username=data.get("username"), secrets=secrets,
                   auth_protocol=data.get("auth_protocol"), priv_protocol=data.get("priv_protocol"))

    def __repr__(self) -> str:  # không in bí mật, kể cả tên các khóa có giá trị
        return f"Credential(name={self.name!r}, kind={self.kind!r}, username={self.username!r})"

    __str__ = __repr__


def check_credentials(credentials) -> list[Credential]:
    """Đưa danh sách bên gọi truyền vào (Credential hoặc dict) về list[Credential], giữ thứ tự.
    Tên trùng nhau bị từ chối vì kết quả chỉ nêu bộ theo tên."""
    result: list[Credential] = []
    seen: set[str] = set()
    for item in credentials or []:
        cred = item if isinstance(item, Credential) else Credential.from_dict(item)
        if cred.name.lower() in seen:
            raise ValueError(f"Có hai bộ thông tin xác thực cùng tên «{cred.name}».")
        seen.add(cred.name.lower())
        result.append(cred)
    return result
