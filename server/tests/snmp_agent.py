"""Agent SNMP thử nghiệm (pysnmp) cho test của lõi quét.

Nghe ở 127.0.0.1 trên một cổng UDP ngẫu nhiên, trả lời GET / GETNEXT / GETBULK từ một bảng
{OID: giá trị} cho v2c và v3. Vì agent chỉ trả đúng những OID được nạp vào, nó chứng tỏ phía hỏi
nói đúng giao thức (kể cả xác thực và mã hóa v3) chứ không chứng tỏ các OID là đúng với thiết bị thật.
"""
from __future__ import annotations

import asyncio
import socket
import threading

from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import cmdrsp, context
from pysnmp.proto import rfc1902, rfc1905
from pysnmp.smi import instrum

AUTH = {"SHA": config.USM_AUTH_HMAC96_SHA, "SHA256": config.USM_AUTH_HMAC192_SHA256, "MD5": config.USM_AUTH_HMAC96_MD5}
PRIV = {"AES": config.USM_PRIV_CFB128_AES, "DES": config.USM_PRIV_CBC56_DES, None: config.USM_PRIV_NONE}


def oid(text: str) -> tuple:
    return tuple(int(part) for part in text.strip(".").split("."))


class _Table(instrum.AbstractMibInstrumController):
    def __init__(self, values: dict):
        self.values = {oid(k): v for k, v in values.items()}
        self.order = sorted(self.values)

    def read_variables(self, *var_binds, **ctx):
        return [(name, self.values.get(tuple(name), rfc1905.noSuchObject)) for name, _ in var_binds]

    def read_next_variables(self, *var_binds, **ctx):
        result = []
        for name, _ in var_binds:
            following = next((o for o in self.order if o > tuple(name)), None)
            if following is None:
                result.append((name, rfc1905.endOfMibView))
            else:
                result.append((rfc1902.ObjectName(following), self.values[following]))
        return result


class SnmpTestAgent:
    """`users` là danh sách (tên, giao thức xác thực, mật khẩu, giao thức mã hóa hoặc None, mật khẩu mã hóa)."""

    def __init__(self, values: dict, community: str | None = "public", users=()):
        self.values = values
        self.community = community
        self.users = list(users)
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(10)
        if self._error:
            raise self._error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()

    def _run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            snmp_engine = engine.SnmpEngine()
            config.add_transport(snmp_engine, udp.DOMAIN_NAME,
                                 udp.UdpTransport(loop=loop).open_server_mode(("127.0.0.1", self.port)))
            if self.community:
                config.add_v1_system(snmp_engine, "area", self.community)
                config.add_vacm_user(snmp_engine, 2, "area", "noAuthNoPriv", (1, 3, 6))
            for name, auth, auth_key, priv, priv_key in self.users:
                config.add_v3_user(snmp_engine, name, AUTH[auth], auth_key, PRIV[priv], priv_key)
                config.add_vacm_user(snmp_engine, 3, name, "authPriv" if priv else "authNoPriv", (1, 3, 6))
            snmp_context = context.SnmpContext(snmp_engine)
            snmp_context.unregister_context_name(b"")
            snmp_context.register_context_name(b"", _Table(self.values))
            cmdrsp.GetCommandResponder(snmp_engine, snmp_context)
            cmdrsp.NextCommandResponder(snmp_engine, snmp_context)
            cmdrsp.BulkCommandResponder(snmp_engine, snmp_context)
            self._engine = snmp_engine
        except BaseException as exc:  # noqa: BLE001
            self._error = exc
            self._ready.set()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                snmp_engine.close_dispatcher()
            except Exception:  # noqa: BLE001
                pass
            loop.close()

    def stop(self):
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)
