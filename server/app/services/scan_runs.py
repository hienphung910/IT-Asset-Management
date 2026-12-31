"""Phiên quét không cần agent (NV-1.1.3): nhận phiên, chạy lõi quét, bộ lập lịch, dọn phiên mồ côi.

`Runner` là chỗ duy nhất gọi `app.scanner.run_scan`. Nó nhận `session_factory` từ bên gọi, nên
bộ kiểm tra chạy được nó trên một database riêng; routes/scan_runs.py giữ đối tượng dùng thật.

Một phiên đi qua ba bước:
1. NHẬN (`claim_manual`, `claim_scheduled`): khóa dòng scan_target, kiểm tra, chèn scan_run rồi
   commit. Mỗi mục tiêu nhiều nhất một phiên chưa kết thúc; phiên theo lịch còn được unique
   (target_id, scheduled_for) chặn khi hai tiến trình máy chủ cùng thấy một điểm lịch.
2. CHẠY (`start` → `execute`): mỗi phiên một luồng và một Session riêng. Không giữ transaction
   hay khóa dòng nào trong lúc chờ mạng: mỗi callback của lõi quét tự commit phần của nó.
3. KẾT THÚC: luôn có dòng scan_run_end (done / stopped / failed kèm một câu tiếng Việt), kể cả
   khi lõi quét từ chối đầu vào, thiếu khóa mã hóa hay gặp lỗi không mong đợi.

Phiên mồ côi là phiên chưa kết thúc mà heartbeat_at đã cũ quá `orphan_after`: tiến trình chạy nó
đã chết. `sweep` đóng các phiên đó với kết quả failed. Chỉ xét tuổi của heartbeat, không bao giờ
"đóng mọi phiên chưa xong": một tiến trình máy chủ khác có thể đang chạy chúng.

Không câu nào ghi ra log, scan_run_end hay scan_result_message ở đây chứa bí mật; nội dung ngoại
lệ của thư viện cũng không được ghép vào (log chỉ ghi tên lớp ngoại lệ).
"""
import dataclasses
import logging
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from ..models import (
    AUDIT_SCAN_CREDENTIAL, AUDIT_USE, RESULT_DEEP, RESULT_ERROR, RESULT_SHALLOW, RUN_DONE, RUN_FAILED,
    RUN_STOPPED, ScanDevice, ScanExclusion, ScanResult, ScanRun, ScanRunEnd, ScanRunStop, ScanTarget, User,
)
from ..scanner import Credential, HostResult, ScanOptions, ScanPlan, run_scan
from ..scanner.errors import CREDENTIAL as CREDENTIAL_BROKEN
from . import audit, scan_merge, scan_results, scan_schedule, scan_secrets, scan_targets
from .custody import BusinessError

log = logging.getLogger("uvicorn.error")

MESSAGE_MAX = 500  # scan_run_end.message

RESTARTED = "Máy chủ khởi động lại khi phiên đang chạy."
UNEXPECTED = "Phiên quét gặp lỗi không mong đợi nên đã dừng. Kết quả của các máy đã quét xong vẫn được giữ."
STOPPED_BY_USER = "Phiên dừng theo yêu cầu. Dữ liệu của các máy chưa quét lại vẫn giữ nguyên."
STOPPED_IN_QUEUE = "Phiên dừng theo yêu cầu trước khi tới lượt chạy."
TARGET_MISSING = "Không tìm thấy mục tiêu quét này."


def now() -> datetime:
    """Giờ máy chủ, không kèm múi giờ và không có phần lẻ của giây (cột DATETIME của MySQL làm
    tròn phần lẻ, nên bỏ hẳn để hai database cho cùng một giá trị)."""
    return datetime.now().replace(microsecond=0)


def unfinished():
    """Điều kiện "phiên chưa kết thúc": chưa có dòng scan_run_end."""
    return ~select(ScanRunEnd.run_id).where(ScanRunEnd.run_id == ScanRun.id).exists()


def last_scheduled(db: Session, target_id: int | None = None) -> dict[int, datetime]:
    """`scheduled_for` lớn nhất trong các phiên theo lịch của từng mục tiêu (hoặc chỉ một mục tiêu)."""
    stmt = (select(ScanRun.target_id, func.max(ScanRun.scheduled_for))
            .where(ScanRun.scheduled_for.is_not(None)).group_by(ScanRun.target_id))
    if target_id is not None:
        stmt = stmt.where(ScanRun.target_id == target_id)
    return {tid: at for tid, at in db.execute(stmt)}


def request_stop(db: Session, run: ScanRun, user: User) -> bool:
    """Ghi yêu cầu dừng một phiên đang chạy (tự commit). Trả False khi phiên đã kết thúc. Bấm Dừng
    hai lần, hoặc hai người cùng bấm, vẫn chỉ có một dòng: dòng của người bấm trước."""
    if db.get(ScanRunEnd, run.id) is not None:
        return False
    if db.get(ScanRunStop, run.id) is None:
        db.add(ScanRunStop(run_id=run.id, user_id=user.id, requested_at=now()))
        try:
            db.commit()
        except IntegrityError:  # người khác vừa bấm Dừng
            db.rollback()
    return True


# ----- Đọc phiên cho API -----

def with_details():
    """Các quan hệ của scan_run mà `out` đọc, nạp bằng vài câu SELECT chung cho cả danh sách."""
    return (selectinload(ScanRun.target), selectinload(ScanRun.requested_by), selectinload(ScanRun.end),
            selectinload(ScanRun.stop).selectinload(ScanRunStop.user))


def state_of(run: ScanRun) -> str:
    """running / stopping (đã có yêu cầu dừng, đang làm nốt) / done / stopped / failed."""
    if run.end is not None:
        return run.end.result
    return "stopping" if run.stop is not None else "running"


def counts(db: Session, run_ids: list[int]) -> dict[int, dict[str, int]]:
    """Số máy thấy / quét sâu / chưa quét sâu / lỗi của từng phiên, đếm từ scan_result."""
    result = {run_id: {"found": 0, "deep": 0, "shallow": 0, "error": 0} for run_id in run_ids}
    if not run_ids:
        return result
    stmt = (select(ScanResult.run_id, ScanResult.outcome, func.count())
            .where(ScanResult.run_id.in_(run_ids)).group_by(ScanResult.run_id, ScanResult.outcome))
    for run_id, outcome, number in db.execute(stmt):
        if outcome in (RESULT_DEEP, RESULT_SHALLOW, RESULT_ERROR):
            result[run_id][outcome] = number
        result[run_id]["found"] += number
    return result


def out(run: ScanRun, run_counts: dict[str, int]) -> dict:
    """Một phiên theo dạng schemas.ScanRunOut."""
    return {
        "id": run.id, "target": run.target, "scheduled_for": run.scheduled_for,
        "requested_by": run.requested_by, "started_at": run.started_at,
        "finished_at": run.end.finished_at if run.end is not None else None,
        "state": state_of(run), "message": run.end.message if run.end is not None else None,
        "address_count": run.address_count, "counts": run_counts,
        "stop_requested_by": run.stop.user if run.stop is not None else None,
        "stop_requested_at": run.stop.requested_at if run.stop is not None else None,
    }


def latest_runs(db: Session, target_id: int | None = None) -> dict[int, dict]:
    """Phiên gần nhất của từng mục tiêu (hoặc chỉ một mục tiêu), dạng schemas.ScanRunBrief."""
    newest = select(func.max(ScanRun.id)).group_by(ScanRun.target_id)
    if target_id is not None:
        newest = newest.where(ScanRun.target_id == target_id)
    runs = db.scalars(select(ScanRun).where(ScanRun.id.in_(newest))
                      .options(selectinload(ScanRun.end), selectinload(ScanRun.stop)))
    return {run.target_id: {"id": run.id, "started_at": run.started_at, "state": state_of(run)} for run in runs}


def _cut(text: str) -> str:
    return text if len(text) <= MESSAGE_MAX else text[:MESSAGE_MAX - 1] + "…"


class _Failed(Exception):
    """Phiên không chạy được; `message` là câu ghi vào scan_run_end."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class Runner:
    """Chạy các phiên quét của một tiến trình máy chủ.

    Các thuộc tính dưới đây là thông số vận hành; bộ kiểm tra đổi chúng trên đối tượng (cổng của
    máy chủ thử, nhịp ngắn hơn). Không route nào nhận chúng từ người dùng.
    """

    def __init__(self, session_factory, *, max_active: int = 2):
        self.session_factory = session_factory
        self.options: ScanOptions | None = None  # None = giá trị mặc định của lõi quét
        # Ba hàm thay thế của lõi quét, chỉ đặt khi viết test
        self.connect = None
        self.prober = None
        self.resolver = None
        self.heartbeat_seconds = 5.0            # nhịp cập nhật heartbeat_at và xem có yêu cầu dừng
        self.orphan_after = timedelta(minutes=3)
        self.tick_seconds = 20.0                # nhịp của bộ lập lịch
        # Số phiên thật sự quét cùng lúc trong tiến trình này. Phiên nhận thêm thì xếp hàng: luồng
        # của nó vẫn cập nhật heartbeat trong lúc chờ, nên không bị coi là mồ côi. Xếp hàng chứ
        # không từ chối, để mười mục tiêu cùng hẹn 2 giờ sáng đều được chạy.
        self._slots = threading.BoundedSemaphore(max_active)
        # Hai lần nhận phiên trong cùng tiến trình đi lần lượt. SQLite không có khóa dòng, nên
        # đây là thứ ngăn hai người bấm "Quét ngay" cùng lúc trên SQLite.
        self._claim_lock = threading.Lock()
        self._closing = threading.Event()
        self._threads: set[threading.Thread] = set()
        self._background: threading.Thread | None = None

    # ----- Nhận phiên -----

    def claim_manual(self, db: Session, target_id: int, user: User) -> ScanRun:
        """Nhận một phiên do người bấm "Quét ngay" (tự commit). Mục tiêu đang tắt vẫn quét được:
        tắt chỉ có nghĩa là không chạy theo lịch. Mục tiêu đang có phiên chạy thì từ chối (409)."""
        run = self._claim(db, target_id, user_id=user.id, moment=now())
        assert run is not None
        return run

    def claim_scheduled(self, db: Session, target_id: int, moment: datetime | None = None) -> ScanRun | None:
        """Nhận phiên theo lịch nếu mục tiêu đang bật và đã tới một điểm lịch (tự commit); None
        khi chưa tới giờ, mục tiêu đang tắt, mục tiêu đang có phiên chạy, hoặc một tiến trình
        khác vừa nhận đúng điểm lịch đó. Mọi điều kiện được xét lại SAU khi đã khóa dòng mục
        tiêu, nên sửa lịch hay tắt mục tiêu ngay trước đó vẫn có hiệu lực."""
        return self._claim(db, target_id, user_id=None, moment=moment or datetime.now())

    def _claim(self, db: Session, target_id: int, *, user_id: int | None, moment: datetime) -> ScanRun | None:
        """`user_id=None` là phiên theo lịch."""
        with self._claim_lock:
            for attempt in (1, 2):
                try:
                    return self._claim_once(db, target_id, user_id, moment)
                except IntegrityError:
                    # Tiến trình khác vừa nhận đúng điểm lịch này, hoặc vừa đóng cùng một phiên mồ côi
                    db.rollback()
                    if user_id is None:
                        return None
                    if attempt == 2:
                        raise BusinessError("Mục tiêu này vừa có một phiên quét khác bắt đầu. Tải lại trang rồi xem lại.")
        return None

    def _claim_once(self, db: Session, target_id: int, user_id: int | None, moment: datetime) -> ScanRun | None:
        # populate_existing: nếu Session đã nạp dòng này từ trước thì vẫn lấy giá trị vừa khóa
        target = db.execute(
            select(ScanTarget).where(ScanTarget.id == target_id).with_for_update()
            .execution_options(populate_existing=True)).scalar_one_or_none()
        if target is None:
            db.rollback()
            if user_id is None:
                return None
            raise BusinessError(TARGET_MISSING, 404)

        point = None
        if user_id is None:
            if target.enabled:
                point = scan_schedule.next_run(
                    scan_schedule.of_target(target), moment, last_scheduled(db, target.id).get(target.id),
                    not_before=scan_targets.schedule_set_at(db, target.id).get(target.id))
            if point is None or point > moment:
                db.rollback()
                return None

        started = now()
        self.sweep(db, started, target_id=target.id, commit=False)  # phiên chết của chính mục tiêu này
        db.flush()
        if self._running_run(db, target.id) is not None:
            return self._busy(db, target, user_id)
        run = ScanRun(target_id=target.id, scheduled_for=point, requested_by_id=user_id,
                      started_at=started, address_count=0, heartbeat_at=started)
        db.add(run)
        db.flush()
        # SQLite không khóa dòng: hai tiến trình có thể cùng qua bước kiểm tra ở trên. Sau flush,
        # tiến trình này đã giữ quyền ghi, nên xem lại một lần nữa trước khi commit.
        if self._running_run(db, target.id, other_than=run.id) is not None:
            return self._busy(db, target, user_id)
        db.commit()
        return run

    @staticmethod
    def _running_run(db: Session, target_id: int, other_than: int | None = None) -> int | None:
        stmt = select(ScanRun.id).where(ScanRun.target_id == target_id, unfinished())
        if other_than is not None:
            stmt = stmt.where(ScanRun.id != other_than)
        return db.scalar(stmt.limit(1))

    @staticmethod
    def _busy(db: Session, target: ScanTarget, user_id: int | None) -> None:
        name = target.name
        db.rollback()
        if user_id is None:
            # Điểm lịch này chưa có phiên. Nhịp sau xét lại: phiên đang chạy xong trong 5 phút
            # cho phép trễ thì điểm đó vẫn chạy, lâu hơn thì bỏ qua (không chạy bù).
            return None
        raise BusinessError(f'Mục tiêu "{name}" đang có một phiên quét chạy. Chờ phiên đó xong, hoặc dừng nó, rồi quét lại.')

    # ----- Phiên mồ côi -----

    def sweep(self, db: Session, moment: datetime | None = None, *, target_id: int | None = None,
              commit: bool = True) -> int:
        """Đóng các phiên chưa kết thúc mà heartbeat đã cũ quá `orphan_after`. Trả số phiên đã
        đóng. `commit=False` (dùng trong lúc nhận phiên): chỉ thêm dòng vào Session của bên gọi."""
        moment = moment or now()
        stmt = select(ScanRun.id).where(unfinished(), ScanRun.heartbeat_at < moment - self.orphan_after)
        if target_id is not None:
            stmt = stmt.where(ScanRun.target_id == target_id)
        closed = 0
        for run_id in db.scalars(stmt).all():
            db.add(ScanRunEnd(run_id=run_id, finished_at=moment, result=RUN_FAILED, message=RESTARTED))
            if not commit:
                closed += 1
                continue
            try:
                db.commit()
                closed += 1
                log.warning("Phiên quét #%s không còn tiến trình nào chạy: đã đóng với kết quả failed.", run_id)
            except IntegrityError:  # tiến trình khác vừa đóng phiên này
                db.rollback()
        if commit:
            db.rollback()  # kết thúc transaction đọc
        return closed

    # ----- Chạy -----

    def start(self, run_id: int, *, actor_ip: str | None = None) -> threading.Thread:
        """Chạy một phiên đã nhận trên một luồng riêng."""
        thread = threading.Thread(target=self._thread, args=(run_id, actor_ip), daemon=True,
                                  name=f"itam-scan-run-{run_id}")
        self._threads.add(thread)
        thread.start()
        return thread

    def _thread(self, run_id: int, actor_ip: str | None) -> None:
        try:
            while not self._slots.acquire(timeout=self.heartbeat_seconds):
                # Đang xếp hàng: vẫn báo là còn sống, và vẫn nghe yêu cầu dừng
                state = self._beat(run_id)
                if state == "ended":
                    return
                if state == "stop":
                    self._finish(run_id, RUN_STOPPED, STOPPED_IN_QUEUE)
                    return
                if self._closing.is_set():
                    self._finish(run_id, RUN_FAILED, RESTARTED)
                    return
            try:
                self.execute(run_id, actor_ip=actor_ip)
            finally:
                self._slots.release()
        except Exception as exc:  # noqa: BLE001 - luồng nền không được chết im lặng
            log.error("Phiên quét #%s: lỗi không mong đợi ở luồng chạy (%s).", run_id, type(exc).__name__)
        finally:
            self._threads.discard(threading.current_thread())

    def _beat(self, run_id: int) -> str | None:
        """Cập nhật heartbeat của một phiên bằng một Session ngắn. Trả "ended" khi phiên đã có
        dòng kết thúc (bị coi là mồ côi), "stop" khi có yêu cầu dừng."""
        try:
            with self.session_factory() as db:
                return self._beat_in(db, run_id)
        except Exception as exc:  # noqa: BLE001 - database bận: lần sau thử lại
            log.warning("Phiên quét #%s: chưa cập nhật được heartbeat (%s).", run_id, type(exc).__name__)
            return None

    @staticmethod
    def _beat_in(db: Session, run_id: int) -> str | None:
        try:
            if db.get(ScanRunEnd, run_id) is not None:
                return "ended"
            db.execute(update(ScanRun).where(ScanRun.id == run_id).values(heartbeat_at=now()))
            stop = db.get(ScanRunStop, run_id) is not None
            db.commit()
            return "stop" if stop else None
        except Exception:
            db.rollback()
            raise

    def execute(self, run_id: int, *, actor_ip: str | None = None) -> None:
        """Chạy một phiên đã nhận tới khi có dòng scan_run_end. Hàm chạy trên luồng gọi nó và
        không ném ngoại lệ ra ngoài: mọi lỗi thành kết quả failed của phiên."""
        result, message = RUN_FAILED, UNEXPECTED
        try:
            with self.session_factory() as db:
                result, message = self._scan(db, run_id, actor_ip)
        except _Failed as exc:
            message = exc.message
        except Exception as exc:  # noqa: BLE001
            log.error("Phiên quét #%s: lỗi không mong đợi (%s).", run_id, type(exc).__name__)
        finally:
            self._finish(run_id, result, message)

    def _finish(self, run_id: int, result: str, message: str | None) -> None:
        """Ghi dòng kết thúc nếu chưa có. Phiên đã bị đóng (coi là mồ côi) thì giữ dòng đó."""
        try:
            with self.session_factory() as db:
                if db.get(ScanRunEnd, run_id) is None:
                    db.add(ScanRunEnd(run_id=run_id, finished_at=now(), result=result,
                                      message=_cut(message) if message else None))
                    try:
                        db.commit()
                    except IntegrityError:
                        db.rollback()
        except Exception as exc:  # noqa: BLE001 - không ghi được thì sweep sẽ đóng phiên sau
            log.error("Phiên quét #%s: không ghi được dòng kết thúc (%s).", run_id, type(exc).__name__)

    def _load(self, db: Session, run_id: int) -> dict:
        """Đọc mọi thứ lõi quét cần cho một phiên, rồi kết thúc transaction đọc."""
        run = db.get(ScanRun, run_id)
        if run is None:
            raise _Failed(UNEXPECTED)
        target = db.get(ScanTarget, run.target_id)
        links = sorted(target.credential_links, key=lambda link: link.position)
        credentials: list[Credential] = []
        ids: dict[str, int] = {}
        if links:
            problem = scan_secrets.key_problem()
            if problem:
                raise _Failed(problem)
        for link in links:
            cred = link.credential
            ids[cred.name] = cred.id
            if cred.secret is None:
                raise _Failed(f"Bộ thông tin xác thực «{cred.name}» chưa có bí mật. Mở bộ này, nhập bí mật rồi quét lại.")
            try:
                secrets = scan_secrets.decrypt(cred.id, cred.secret.ciphertext)
            except scan_secrets.SecretError as exc:
                raise _Failed(f"Bộ «{cred.name}»: {exc.message}") from None
            try:
                credentials.append(Credential(
                    name=cred.name, kind=cred.kind, username=cred.username, secrets=secrets,
                    auth_protocol=cred.auth_protocol, priv_protocol=cred.priv_protocol))
            except (ValueError, TypeError, AttributeError):
                # Không ghép câu của ngoại lệ: bản rõ sai dạng không được lọt ra ngoài
                raise _Failed(f"Bộ thông tin xác thực «{cred.name}» không dùng được. Mở bộ này, "
                              "nhập lại bí mật rồi quét lại.") from None
        loaded = {
            "addresses": [row.address for row in target.addresses],
            "exclusions": list(db.scalars(select(ScanExclusion.address))),
            "credentials": credentials,
            "credential_ids": ids,
            "actor": db.get(User, run.requested_by_id) if run.requested_by_id is not None else None,
            "known": scan_results.known_host_keys(db),
            "target_name": target.name,
        }
        db.commit()  # chỉ đọc; không giữ transaction trong lúc quét
        return loaded

    def _scan(self, db: Session, run_id: int, actor_ip: str | None) -> tuple[str, str | None]:
        if db.get(ScanRunEnd, run_id) is not None:
            return RUN_FAILED, None  # đã bị đóng trước khi tới lượt; _finish giữ dòng đang có
        data = self._load(db, run_id)
        known: dict[str, list[str]] = data["known"]
        state = {"stop": False, "ended": False, "closing": False, "unsaved": 0, "unmerged": 0,
                 "beat": time.monotonic()}
        logged_use: set[str] = set()

        def log_use(names) -> list[str]:
            """Mỗi bộ đã dùng trong phiên một dòng audit_log "use" (chưa commit), ghi ngay ở kết
            quả đầu tiên có thử bộ đó, để máy chủ chết giữa phiên vẫn còn dấu. Trả các tên vừa ghi."""
            added = []
            for name in names:
                cred_id = data["credential_ids"].get(name)
                if cred_id is None or name in logged_use:
                    continue
                logged_use.add(name)
                added.append(name)
                audit.add_log(db, actor=data["actor"], ip=actor_ip, object_type=AUDIT_SCAN_CREDENTIAL,
                              object_id=cred_id, action=AUDIT_USE,
                              changes=[("scan_run", None, f'#{run_id} – {data["target_name"]}')])
            return added

        def on_plan(plan: ScanPlan) -> None:
            try:
                db.execute(update(ScanRun).where(ScanRun.id == run_id)
                           .values(address_count=plan.address_count, heartbeat_at=now()))
                db.commit()
            except Exception as exc:  # noqa: BLE001 - không để một lần ghi hỏng làm hỏng cả phiên
                db.rollback()
                log.warning("Phiên quét #%s: chưa ghi được số địa chỉ (%s).", run_id, type(exc).__name__)

        def on_result(result: HostResult) -> None:
            # Lõi quét dừng cả phiên nếu callback này ném ngoại lệ, nên mọi lỗi lưu trữ dừng ở đây:
            # máy đó không có dòng kết quả, phiên đi tiếp và câu kết thúc nêu số máy không lưu được.
            #
            # Mỗi lần thử là một transaction: lưu kết quả (scan_results.store) rồi so khớp và ghi
            # vào tài sản (scan_merge.merge). Phần sau tranh khóa dòng asset với người dùng và với
            # báo cáo của agent; nó hỏng thì KHÔNG được kéo theo dòng kết quả: rollback, rồi thử
            # lại, và sau hai lần hỏng thì lưu kết quả mà bỏ bước so khớp (phiên sau so khớp lại).
            # Không dùng SAVEPOINT: nạn nhân deadlock của InnoDB mất cả transaction.
            store_tries, merge_tries = 2, 2
            while store_tries > 0:
                added: list[str] = []
                stage = "store"
                try:
                    moment = now()
                    row, software_before = scan_results.store(
                        db, run_id, result, key_was_passed=bool(known.get(result.ip)), now=moment)
                    if merge_tries > 0:
                        stage = "merge"
                        scan_merge.merge(db, db.get(ScanDevice, row.device_id), result, now=moment,
                                         software_before=software_before)
                        db.flush()
                        stage = "store"
                    # Cùng quy ước với ScanSummary.used_credentials: bộ hỏng ngay tại máy chủ
                    # (kind = credential) chưa hề được gửi tới máy nào nên không tính là đã dùng
                    added = log_use(a.credential for a in result.attempts if a.kind != CREDENTIAL_BROKEN)
                    db.execute(update(ScanRun).where(ScanRun.id == run_id).values(heartbeat_at=now()))
                    db.commit()
                    return
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    logged_use.difference_update(added)
                    # Làm lại được: phiên khác vừa tạo thiết bị cùng MAC hoặc vừa gắn cùng tài sản,
                    # dòng khóa SSH chờ duyệt vừa được duyệt xong, deadlock, chờ khóa quá lâu
                    again = isinstance(exc, (IntegrityError, StaleDataError, OperationalError))
                    if stage == "merge":
                        merge_tries = merge_tries - 1 if again else 0
                        if merge_tries == 0:
                            state["unmerged"] += 1
                            log.error("Phiên quét #%s: không so khớp được một máy với tài sản (%s); "
                                      "kết quả quét của máy đó vẫn được lưu.", run_id, type(exc).__name__)
                        continue
                    store_tries = store_tries - 1 if again else 0
                    if not again:
                        log.error("Phiên quét #%s: không lưu được kết quả của một máy (%s).", run_id, type(exc).__name__)
            state["unsaved"] += 1

        def should_stop() -> bool:
            if state["stop"]:
                return True
            if self._closing.is_set():
                state["stop"] = state["closing"] = True
                return True
            if time.monotonic() - state["beat"] < self.heartbeat_seconds:
                return False
            state["beat"] = time.monotonic()
            try:
                beat = self._beat_in(db, run_id)
            except Exception as exc:  # noqa: BLE001 - database bận: nhịp sau thử lại
                log.warning("Phiên quét #%s: chưa cập nhật được heartbeat (%s).", run_id, type(exc).__name__)
                return False
            if beat == "ended":  # đã bị coi là mồ côi và đóng: ngừng ghi thêm
                state["stop"] = state["ended"] = True
            elif beat == "stop":
                state["stop"] = True
            return state["stop"]

        options = dataclasses.replace(self.options or ScanOptions(), require_known_host_key=True)
        try:
            summary = run_scan(
                data["addresses"], data["exclusions"], data["credentials"],
                on_result=on_result, should_stop=should_stop, on_plan=on_plan, options=options,
                known_host_keys=known, resolver=self.resolver, connect=self.connect, prober=self.prober)
        except ValueError as exc:
            # Câu của lõi quét khi địa chỉ, danh sách loại trừ hay bộ thông tin xác thực không hợp
            # lệ: tiếng Việt, chỉ nêu địa chỉ hoặc tên bộ, không có giá trị bí mật
            raise _Failed(_cut(str(exc))) from None

        try:
            log_use(summary.used_credentials)
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.error("Phiên quét #%s: không ghi được nhật ký dùng thông tin xác thực (%s).",
                      run_id, type(exc).__name__)

        if state["closing"]:
            return RUN_FAILED, RESTARTED
        notes = list(summary.disabled_credentials.values())
        if summary.unresolved:
            notes.append("Không phân giải được tên máy: " + ", ".join(summary.unresolved) + ".")
        if summary.excluded_count:
            notes.append(f"Đã bỏ qua {summary.excluded_count} địa chỉ theo danh sách loại trừ.")
        if state["unmerged"]:
            notes.append(f"Chưa so khớp được {state['unmerged']} máy với tài sản; kết quả quét của các máy "
                         "đó vẫn được lưu, phiên sau sẽ so khớp lại.")
        if state["unsaved"]:
            notes.append(f"Không lưu được kết quả của {state['unsaved']} máy; quét lại để lấy kết quả của các máy đó.")
        if summary.stopped:
            return RUN_STOPPED, " ".join([STOPPED_BY_USER] + notes)
        return RUN_DONE, " ".join(notes) or None

    # ----- Bộ lập lịch và luồng nền -----

    def due_targets(self, db: Session, moment: datetime) -> list[int]:
        """Các mục tiêu đang bật đã tới một điểm lịch, xét không khóa. Đây chỉ là bước lọc:
        `claim_scheduled` xét lại từng mục tiêu sau khi khóa dòng."""
        targets = db.scalars(select(ScanTarget).where(ScanTarget.enabled.is_(True))).all()
        last, set_at = last_scheduled(db), scan_targets.schedule_set_at(db)
        due = []
        for target in targets:
            point = scan_schedule.next_run(scan_schedule.of_target(target), moment, last.get(target.id),
                                           not_before=set_at.get(target.id))
            if point is not None and point <= moment:
                due.append(target.id)
        db.rollback()
        return due

    def tick(self, *, schedule: bool = True, moment: datetime | None = None) -> list[int]:
        """Một nhịp của luồng nền: đóng phiên mồ côi, rồi (nếu bộ lập lịch bật) nhận và chạy
        phiên cho các mục tiêu tới giờ. Trả id các phiên vừa bắt đầu."""
        started: list[int] = []
        with self.session_factory() as db:
            self.sweep(db)
            if not schedule:
                return started
            moment = moment or datetime.now()
            for target_id in self.due_targets(db, moment):
                if self._closing.is_set():
                    break
                run = self.claim_scheduled(db, target_id, moment)
                if run is not None:
                    started.append(run.id)
                    self.start(run.id)
        return started

    def start_background(self, *, schedule: bool) -> None:
        """Khởi động luồng nền (gọi trong lifespan). `schedule=False`: bộ lập lịch tắt, luồng chỉ
        dọn phiên mồ côi."""
        def loop() -> None:
            while True:
                try:
                    self.tick(schedule=schedule)
                except Exception as exc:  # noqa: BLE001 - database tạm mất: nhịp sau làm lại
                    log.error("Bộ lập lịch quét: một nhịp bị lỗi (%s).", type(exc).__name__)
                if self._closing.wait(self.tick_seconds):
                    return

        self._closing.clear()
        self._background = threading.Thread(target=loop, daemon=True, name="itam-scan-scheduler")
        self._background.start()

    def close(self, timeout: float = 5.0) -> None:
        """Dừng gọn khi tắt máy chủ: luồng nền thôi nhận phiên, các phiên đang chạy được báo
        dừng và đóng với câu "Máy chủ khởi động lại…". Chỉ chờ `timeout` giây; phiên nào chưa kịp
        đóng thì lần khởi động sau `sweep` sẽ đóng."""
        self._closing.set()
        deadline = time.monotonic() + timeout
        threads = ([self._background] if self._background is not None else []) + list(self._threads)
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        self._background = None
