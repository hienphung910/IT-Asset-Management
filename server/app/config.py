"""Đọc cấu hình từ file server/.env."""
import os
from pathlib import Path

from dotenv import load_dotenv

SERVER_DIR = Path(__file__).resolve().parent.parent  # thư mục server/
load_dotenv(SERVER_DIR / ".env")

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "root")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_NAME = os.getenv("DB_NAME", "itam")

# Tùy chọn: ghi đè toàn bộ chuỗi kết nối (VD: sqlite:///test.db để chạy thử không cần MySQL)
DATABASE_URL = os.getenv("DATABASE_URL")

# Tài khoản admin đầu tiên, chỉ dùng khi hệ thống chưa có admin nào
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin").strip().lower()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "").strip()

# Agent báo cáo cấu hình máy mỗi bao nhiêu phút. Server gửi con số này cho agent sau mỗi lần
# báo cáo, nên đổi ở đây là đủ, không phải sửa trên từng máy.
AGENT_REPORT_INTERVAL_MINUTES = max(5, int(os.getenv("AGENT_REPORT_INTERVAL_MINUTES", "360")))

# Khóa mã hóa bí mật của các bộ thông tin xác thực dùng để quét (AES-256-GCM): 32 byte viết dạng
# base64. Thiếu hoặc sai thì server vẫn chạy; chỉ các thao tác cần khóa bị từ chối kèm lý do
# (xem services/scan_secrets.py). Mất khóa thì phải nhập lại bí mật của mọi bộ.
SCAN_SECRET_KEY = os.getenv("SCAN_SECRET_KEY", "").strip()

# Bộ lập lịch quét: luồng nền tạo phiên quét khi một mục tiêu tới giờ. Mặc định bật. Đặt 0 (hoặc
# false / no / off) để tắt: khi đó chỉ còn phiên do người bấm "Quét ngay"; việc dọn phiên mồ côi
# vẫn chạy. Tắt khi chạy thử trên một database có mục tiêu trỏ tới mạng thật.
SCAN_SCHEDULER_ENABLED = os.getenv("SCAN_SCHEDULER_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")
