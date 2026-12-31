"""Điểm khởi động server.

Chạy (trong thư mục server):  .venv\\Scripts\\python -m uvicorn app.main:app --reload --port 8000
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError

from . import config
from .config import SERVER_DIR
from .database import init_db
from .routes import (
    agents, assets, auth, catalog, notifications, scan_credentials, scan_devices, scan_runs, scan_targets, software,
)
from .services import scan_secrets
from .services.custody import BusinessError

log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        init_db()  # tự tạo database + bảng nếu chưa có
    except OperationalError as exc:
        raise RuntimeError(
            "Không kết nối được MySQL. Kiểm tra: (1) đã bật service MySQL80 chưa, "
            "(2) DB_USER / DB_PASSWORD trong server/.env đã đúng chưa."
        ) from exc
    problem = scan_secrets.key_problem()
    if problem:  # server vẫn chạy; chỉ thao tác cần khóa bị từ chối với đúng câu này
        log.warning("Thông tin xác thực dùng để quét: %s", problem)
    # Luồng nền của phiên quét: đóng các phiên mà tiến trình chạy chúng đã chết, và (khi bộ lập
    # lịch bật) chạy phiên cho các mục tiêu tới giờ. Tắt bộ lập lịch bằng SCAN_SCHEDULER_ENABLED=0.
    if not config.SCAN_SCHEDULER_ENABLED:
        log.warning("Bộ lập lịch quét đang tắt (SCAN_SCHEDULER_ENABLED=0): chỉ còn phiên do người bấm \"Quét ngay\".")
    scan_runs.runner.start_background(schedule=config.SCAN_SCHEDULER_ENABLED)
    try:
        yield
    finally:
        scan_runs.runner.close()  # báo các phiên đang chạy dừng lại và chờ vài giây


class NoCacheStaticFiles(StaticFiles):
    """Giao diện không có bước build nên tên file không đổi khi sửa code. Header này bắt trình
    duyệt hỏi lại server trước khi dùng bản đã lưu (file chưa đổi thì server trả 304, vẫn nhanh),
    nhờ vậy không ai bị kẹt với app.js hay style.css cũ."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app = FastAPI(title="ITAM · Quản lý tài sản CNTT", lifespan=lifespan)


@app.exception_handler(BusinessError)
async def business_error_handler(request: Request, exc: BusinessError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status_code)


@app.exception_handler(scan_secrets.SecretError)
async def secret_error_handler(request: Request, exc: scan_secrets.SecretError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status_code)


# Các khóa của ctx mà giao diện đọc (validationMessage trong app.js); đều là giới hạn, không phải dữ liệu
_SAFE_CTX_KEYS = ("max_length", "min_length", "ge", "le", "gt", "lt", "expected")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """Lỗi 422 mặc định của FastAPI kèm khóa "input" lặp lại nguyên văn dữ liệu vừa gửi, với lỗi ở
    cấp model là cả body: mật khẩu đăng nhập hay bí mật của bộ thông tin xác thực sẽ nằm trong
    response. Ở đây chỉ trả những gì giao diện cần (type, loc, msg và vài giới hạn trong ctx);
    dữ liệu gửi lên không bao giờ được lặp lại. Đừng gỡ trình xử lý này."""
    errors = []
    for err in exc.errors():
        item = {"type": err.get("type"), "loc": list(err.get("loc", ())), "msg": err.get("msg")}
        ctx = {k: v for k, v in (err.get("ctx") or {}).items()
               if k in _SAFE_CTX_KEYS and isinstance(v, (int, float, str))}
        if ctx:
            item["ctx"] = ctx
        errors.append(item)
    return JSONResponse({"detail": errors}, status_code=422)


app.include_router(auth.router)
app.include_router(auth.users_router)
app.include_router(catalog.router)
app.include_router(assets.router)
app.include_router(agents.machine_router)
app.include_router(agents.router)
app.include_router(scan_credentials.router)
app.include_router(scan_targets.router)
app.include_router(scan_runs.router)
app.include_router(scan_devices.router)
app.include_router(software.router)
app.include_router(notifications.router)

# Web UI (đặt cuối cùng để không che các đường dẫn /api và /docs)
app.mount("/", NoCacheStaticFiles(directory=SERVER_DIR / "static", html=True), name="static")
