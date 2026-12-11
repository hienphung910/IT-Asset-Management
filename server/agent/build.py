#!/usr/bin/env python3
"""Đóng gói agent thành một tệp chạy được, để máy trạm không phải cài Python.

Chạy trong thư mục server, trên đúng hệ điều hành cần bộ cài (PyInstaller không đóng gói chéo):

    python agent/build.py

Kết quả trên Windows là agent/dist/itam-agent.exe; máy chủ phát tệp này ở /api/agent/download/windows.
Lần đầu chạy, script tạo một môi trường Python riêng ở agent/build/venv và cài PyInstaller, pywin32
vào đó (cần mạng), để không lẫn với thư viện của máy chủ.
"""
import os
import subprocess
import sys
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
DIST = HERE / "dist"
VENV = BUILD / "venv"
NAME = "itam-agent"


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # console Windows mặc định không in được tiếng Việt
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if sys.version_info < (3, 9):  # pywin32 312 cần Python 3.9 trở lên
        sys.exit("Cần Python 3.9 trở lên để đóng gói agent.")
    if not venv_python().exists():
        print("Tạo môi trường build ở", VENV)
        venv.EnvBuilder(with_pip=True).create(VENV)
    py = str(venv_python())
    print("Cài thư viện build (PyInstaller, pywin32)...")
    subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q",
                    "-r", str(HERE / "requirements-build.txt")], check=True)

    cmd = [py, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
           "--name", NAME, "--distpath", str(DIST), "--workpath", str(BUILD / "work"),
           "--specpath", str(BUILD)]
    if os.name == "nt":
        # pywin32 nạp module này lúc chạy nên PyInstaller không tự thấy; thiếu nó dịch vụ không khởi động được
        cmd += ["--hidden-import", "win32timezone"]
    cmd.append(str(HERE / "itam_agent.py"))
    subprocess.run(cmd, check=True)

    out = DIST / (NAME + (".exe" if os.name == "nt" else ""))
    print("\nĐã đóng gói: %s (%.1f MB)" % (out, out.stat().st_size / 1e6))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as err:
        sys.exit("Đóng gói không thành công (lệnh trả mã %s)." % err.returncode)
