"""Dòng lệnh thử tay lõi quét: `python -m app.scanner <lệnh> ...` (chạy trong thư mục `server/`).

    python -m app.scanner check 192.168.1.0/24 192.168.1.10-50 may-in.cty.local
    python -m app.scanner discover 192.168.1.0/24 --exclude 192.168.1.1
    python -m app.scanner scan 192.168.1.20 --cred linux:ssh:root --cred sw:snmp_v2c
    python -m app.scanner test 192.168.1.30 --cred win:winrm:itamscan
    python -m app.scanner run 192.168.1.0/24 --exclude 192.168.1.1 --cred linux:ssh:root

Mỗi `--cred` có dạng `TÊN:LOẠI[:TÊN_ĐĂNG_NHẬP[:GIAO_THỨC_XÁC_THỰC[:GIAO_THỨC_MÃ_HÓA]]]`, LOẠI là
winrm / ssh / snmp_v2c / snmp_v3. Bí mật KHÔNG nhận qua tham số dòng lệnh (sẽ lộ trong lịch sử shell
và danh sách tiến trình): lấy từ biến môi trường `ITAM_SCAN_<TÊN>_<TRƯỜNG>`, không có thì hỏi lúc chạy.
TRƯỜNG là PASSWORD, PASSPHRASE, COMMUNITY, AUTH_PASSWORD, PRIV_PASSWORD (tên bộ viết hoa, ký tự khác
chữ và số đổi thành `_`). Khóa riêng SSH đọc từ tệp: `--key-file TÊN=đường_dẫn`.

Chỉ quét những địa chỉ bạn được phép quét.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys

from .addresses import check_address, expand_addresses
from .credentials import SNMP_V2C, SNMP_V3, SSH, WINRM, Credential
from .discovery import DEFAULT_PORTS, discover
from .machine import HostResult, ScanOptions, scan_host, test_credential
from .session import run_scan


def _secret(name: str, field: str, prompt: str, required: bool = True) -> str | None:
    variable = "ITAM_SCAN_%s_%s" % (re.sub(r"[^A-Za-z0-9]", "_", name).upper(), field)
    value = os.environ.get(variable)
    if value:
        return value
    if not sys.stdin.isatty():
        if required:
            sys.exit(f"Thiếu bí mật của bộ «{name}»: đặt biến môi trường {variable}.")
        return None
    value = getpass.getpass(f"{prompt} của bộ «{name}» (hoặc đặt {variable}): ")
    return value or None


def _credentials(args: argparse.Namespace) -> list[Credential]:
    key_files = {}
    for item in args.key_file or []:
        name, sep, path = item.partition("=")
        if not sep:
            sys.exit("--key-file phải có dạng TÊN=đường_dẫn.")
        key_files[name] = path
    result = []
    for spec in args.cred or []:
        parts = spec.split(":")
        if len(parts) < 2:
            sys.exit(f"--cred «{spec}» sai dạng: cần TÊN:LOẠI[:TÊN_ĐĂNG_NHẬP[:XÁC_THỰC[:MÃ_HÓA]]].")
        name, kind = parts[0], parts[1]
        username = parts[2] if len(parts) > 2 and parts[2] else None
        secrets: dict[str, str | None] = {}
        if kind == WINRM:
            secrets["password"] = _secret(name, "PASSWORD", "Mật khẩu")
        elif kind == SSH and name in key_files:
            try:
                with open(key_files[name], "r", encoding="utf-8") as handle:
                    secrets["private_key"] = handle.read()
            except OSError as exc:
                sys.exit(f"Không đọc được tệp khóa riêng của bộ «{name}»: {exc.strerror}.")
            secrets["passphrase"] = _secret(name, "PASSPHRASE", "Passphrase của khóa riêng (Enter nếu không có)",
                                            required=False)
        elif kind == SSH:
            secrets["password"] = _secret(name, "PASSWORD", "Mật khẩu")
        elif kind == SNMP_V2C:
            secrets["community"] = _secret(name, "COMMUNITY", "Chuỗi community")
        elif kind == SNMP_V3:
            secrets["auth_password"] = _secret(name, "AUTH_PASSWORD", "Mật khẩu xác thực")
            if len(parts) > 4 and parts[4]:
                secrets["priv_password"] = _secret(name, "PRIV_PASSWORD", "Mật khẩu mã hóa")
        try:
            result.append(Credential(name=name, kind=kind, username=username,
                                     secrets={k: v for k, v in secrets.items() if v},
                                     auth_protocol=parts[3] if len(parts) > 3 else None,
                                     priv_protocol=parts[4] if len(parts) > 4 else None))
        except ValueError as exc:
            sys.exit(str(exc))
    return result


def _options(args: argparse.Namespace) -> ScanOptions:
    options = ScanOptions(probe_timeout=args.timeout, use_ping=not args.no_ping, resolve_names=not args.no_dns)
    if getattr(args, "ports", None):
        options.ports = tuple(int(p) for p in args.ports.split(","))
    for name in ("ssh_port", "snmp_port"):
        if getattr(args, name, None):
            setattr(options, name, getattr(args, name))
    if getattr(args, "strict_host_key", False):
        options.require_known_host_key = True
    return options


def _print_host(result: HostResult, as_json: bool, software_rows: int) -> None:
    if as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False))
        return
    labels = {"deep": "QUÉT SÂU", "shallow": "CHƯA QUÉT SÂU", "error": "LỖI", None: "KHÔNG TRẢ LỜI"}
    print("%-15s %-14s %-8s MAC %-17s cổng %s  %s" % (
        result.ip, labels.get(result.outcome, result.outcome), result.device_type, result.mac_address or "-",
        ",".join(str(p) for p in result.open_ports) or "-", result.hostname or ""))
    if result.outcome == "deep":
        print("    qua %s, bộ «%s», %.1f giây" % (result.protocol, result.credential, result.seconds))
        for key, value in (result.report or {}).items():
            if value not in (None, [], ""):
                print("    %-14s %s" % (key, json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value))
        if result.software is None:
            print("    phần mềm       KHÔNG THU ĐƯỢC")
        else:
            print("    phần mềm       %d mục" % len(result.software))
            for item in result.software[:software_rows]:
                print("        %s %s" % (item["name"], item["version"] or ""))
    if result.message:
        print("    lý do: %s" % result.message)
    for note in result.notes:
        print("    ghi chú: %s" % note)
    if result.ssh_host_key:
        print("    khóa máy chủ SSH: %s" % result.ssh_host_key)


def _cmd_check(args: argparse.Namespace) -> int:
    code = 0
    for text in args.addresses:
        try:
            address = check_address(text)
            print("%-40s hợp lệ: %s, %d địa chỉ, lưu là «%s»" % (text, address.kind, address.count, address.text))
        except ValueError as exc:
            print("%-40s SAI: %s" % (text, exc))
            code = 1
    return code


def _cmd_discover(args: argparse.Namespace) -> int:
    options = _options(args)
    plan = expand_addresses(args.addresses, args.exclude or [])
    print("Dò %d địa chỉ (loại trừ %d)%s..." % (plan.address_count, plan.excluded_count,
          ", không phân giải được: " + ", ".join(plan.unresolved) if plan.unresolved else ""), file=sys.stderr)

    def show(probe) -> None:
        if args.json:
            print(json.dumps(probe.to_dict(), ensure_ascii=False))
        else:
            print("%-15s %-8s MAC %-17s thấy qua %-13s cổng %s  %s" % (
                probe.ip, probe.device_type, probe.mac_address or "-", "+".join(probe.seen_by),
                ",".join(str(p) for p in probe.open_ports) or "-", probe.hostname or ""))

    alive = discover([h.ip for h in plan.hosts], ports=options.probe_ports(), timeout=options.probe_timeout,
                     use_ping=options.use_ping, resolve_names=options.resolve_names, on_host=show)
    print("Thấy %d máy đang hoạt động trên %d địa chỉ." % (len(alive), plan.address_count), file=sys.stderr)
    return 0


def _known_keys(args: argparse.Namespace, host: str) -> dict[str, list[str]]:
    return {host: list(args.known_host_key)} if args.known_host_key else {}


def _cmd_scan(args: argparse.Namespace) -> int:
    host = check_address(args.host).text
    result = scan_host(host, _credentials(args), options=_options(args), known_host_keys=_known_keys(args, host))
    _print_host(result, args.json, args.software)
    return 0 if result.outcome == "deep" else 1


def _cmd_test(args: argparse.Namespace) -> int:
    credentials = _credentials(args)
    if len(credentials) != 1:
        sys.exit("Lệnh test cần đúng một --cred.")
    result = test_credential(args.host, credentials[0], options=_options(args),
                             known_host_keys=args.known_host_key or ())
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False))
    else:
        print("%s (%.2f giây): %s" % ("THÀNH CÔNG" if result.ok else "KHÔNG THÀNH", result.seconds, result.message))
        if result.ssh_host_key:
            print("khóa máy chủ SSH: %s" % result.ssh_host_key)
    return 0 if result.ok else 1


def _cmd_run(args: argparse.Namespace) -> int:
    interrupted = []

    def plan_ready(plan) -> None:
        print("Phiên quét: %d địa chỉ, loại trừ %d." % (plan.address_count, plan.excluded_count), file=sys.stderr)

    try:
        summary = run_scan(args.addresses, args.exclude or [], _credentials(args), options=_options(args),
                           on_plan=plan_ready, on_result=lambda r: _print_host(r, args.json, args.software),
                           should_stop=lambda: bool(interrupted))
    except KeyboardInterrupt:
        print("Đã dừng theo yêu cầu.", file=sys.stderr)
        return 130
    print(json.dumps(summary.to_dict(), ensure_ascii=False) if args.json else
          "Xong%s: dò %d/%d địa chỉ, thấy %d máy (quét sâu %d, chưa quét sâu %d, lỗi %d). Bộ đã dùng: %s.%s" % (
              " (dừng giữa chừng)" if summary.stopped else "", summary.probed, summary.address_count, summary.alive,
              summary.deep, summary.shallow, summary.error, ", ".join(summary.used_credentials) or "không có",
              "".join(" " + text for text in summary.disabled_credentials.values())), file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.scanner", description="Thử tay lõi quét mạng của ITAM.",
                                     epilog="Chỉ quét những địa chỉ bạn được phép quét.")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser, creds: bool) -> None:
        p.add_argument("--timeout", type=float, default=1.0, help="thời gian chờ khi dò một máy, giây (mặc định 1)")
        p.add_argument("--no-ping", action="store_true", help="không gọi lệnh ping")
        p.add_argument("--no-dns", action="store_true", help="không tra tên máy qua DNS ngược")
        p.add_argument("--ports", help="các cổng TCP thử khi dò, cách nhau bằng dấu phẩy (mặc định %s)"
                                       % ",".join(str(x) for x in DEFAULT_PORTS))
        p.add_argument("--json", action="store_true", help="in mỗi kết quả thành một dòng JSON")
        if creds:
            p.add_argument("--cred", action="append", metavar="TÊN:LOẠI[:USER[:AUTH[:PRIV]]]",
                           help="một bộ thông tin xác thực; lặp lại được, thử theo thứ tự")
            p.add_argument("--key-file", action="append", metavar="TÊN=TỆP", help="tệp khóa riêng SSH của bộ TÊN")
            p.add_argument("--ssh-port", type=int, help="cổng SSH (mặc định 22)")
            p.add_argument("--snmp-port", type=int, help="cổng SNMP (mặc định 161)")
            p.add_argument("--known-host-key", action="append", metavar="'LOẠI SHA256:…'",
                           help="dấu vân tay khóa máy chủ SSH đã biết của máy đang quét; khóa khác thì không gửi bí mật")
            p.add_argument("--strict-host-key", action="store_true", help="không đăng nhập SSH vào máy chưa biết khóa")
            p.add_argument("--software", type=int, default=5, help="số dòng phần mềm in ra (mặc định 5)")

    p = sub.add_parser("check", help="kiểm tra cú pháp các dòng địa chỉ (không gửi gói tin nào)")
    p.add_argument("addresses", nargs="+")
    p.set_defaults(func=_cmd_check)

    p = sub.add_parser("discover", help="dò máy đang hoạt động trong các địa chỉ")
    p.add_argument("addresses", nargs="+")
    p.add_argument("--exclude", action="append", help="địa chỉ không được quét; lặp lại được")
    common(p, creds=False)
    p.set_defaults(func=_cmd_discover)

    p = sub.add_parser("scan", help="dò và quét sâu một máy")
    p.add_argument("host")
    common(p, creds=True)
    p.set_defaults(func=_cmd_scan)

    p = sub.add_parser("test", help="thử một bộ thông tin xác thực với một máy")
    p.add_argument("host")
    common(p, creds=True)
    p.set_defaults(func=_cmd_test)

    p = sub.add_parser("run", help="chạy cả một phiên: dò rồi quét sâu mọi máy sống")
    p.add_argument("addresses", nargs="+")
    p.add_argument("--exclude", action="append", help="địa chỉ không được quét; lặp lại được")
    common(p, creds=True)
    p.set_defaults(func=_cmd_run)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ValueError as exc:
        print("Lỗi: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
