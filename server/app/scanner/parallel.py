"""Chạy song song có giới hạn, nhưng mọi callback đều chạy trên luồng gọi.

Bên gọi (route hay bộ lập lịch) thường giữ một Session của SQLAlchemy, mà Session không dùng được
từ nhiều luồng. Vì vậy luồng worker chỉ làm việc với mạng rồi trả kết quả; `on_done` và
`should_stop` luôn được gọi trên chính luồng đã gọi `run_parallel`.
"""
from __future__ import annotations

import threading
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Any, Callable, Iterable

POLL_SECONDS = 0.5


def run_parallel(items: Iterable[Any], func: Callable[[Any], Any], *, workers: int,
                 on_done: Callable[[Any, Any], None],
                 should_stop: Callable[[], bool] | None = None,
                 stop_event: threading.Event | None = None,
                 poll: float = POLL_SECONDS) -> bool:
    """Gọi `func(item)` trên tối đa `workers` luồng, gọi `on_done(item, kết quả)` trên luồng gọi.

    - Việc chỉ được giao khi có luồng rảnh, nên khi dừng thì các `item` chưa giao không bao giờ chạy.
    - `should_stop()` được hỏi trên luồng gọi trước mỗi đợt giao việc và ít nhất mỗi `poll` giây
      (kể cả khi chưa có kết quả nào), nên bên gọi có thể tiện thể cập nhật nhịp tim của phiên.
    - Khi dừng, hoặc khi `on_done` / `should_stop` ném ngoại lệ, `stop_event` được bật để các việc
      đang chạy tự rút ngắn; hàm chờ chúng xong rồi mới trả về (hoặc ném lại ngoại lệ đó).
    - `func` ném ngoại lệ thì ngoại lệ đó được chuyển cho `on_done` thay cho kết quả.

    Trả True nếu dừng vì `should_stop()`, False nếu đã làm hết.
    """
    workers = max(1, int(workers))
    stop_event = stop_event or threading.Event()
    iterator = iter(items)
    pending: dict[Future, Any] = {}
    exhausted = False
    stopped = False

    def deliver(done: Iterable[Future]) -> None:
        for future in done:
            item = pending.pop(future)
            error = future.exception()
            on_done(item, error if error is not None else future.result())

    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="itam-scan")
    try:
        while True:
            if not stopped and should_stop is not None and should_stop():
                stopped = True
                stop_event.set()
            while not stopped and not exhausted and len(pending) < workers:
                try:
                    item = next(iterator)
                except StopIteration:
                    exhausted = True
                    break
                pending[pool.submit(func, item)] = item
            if not pending:
                break
            done, _ = wait(list(pending), timeout=poll, return_when=FIRST_COMPLETED)
            deliver(done)
    except BaseException:
        stop_event.set()
        raise
    finally:
        pool.shutdown(wait=True)
    return stopped
