"""Thứ tự khóa ở lần gắn đầu của một agent (NV-1.1.3 đợt 2, vòng sửa 30/12/2026).

Chạy trong thư mục server/:
    .venv/bin/python -m unittest tests.test_agent_lock_order -v

Quy tắc: dòng asset phải được khóa ghi TRƯỚC khi câu lệnh nào ghi agent.asset_id được gửi đi.
Khóa ngoại của agent.asset_id tự lấy khóa chia sẻ trên dòng asset; khóa ghi mà tới sau thì là nâng
khóa chia sẻ lên khóa ghi, kiểu deadlock giữa một báo cáo của agent và một phiên quét cùng chạm một
tài sản.

Test gọi thẳng các hàm route của routes/agents.py với một Session thật và ghi lại mọi câu lệnh gửi
tới database. SQLite không viết "FOR UPDATE" vào câu lệnh, nên lần khóa được nhận ra ở tầng ORM
(sự kiện do_orm_execute: câu SELECT trên asset có with_for_update); trên MySQL
(ITAM_TEST_DATABASE_URL) test kiểm thêm đúng chữ FOR UPDATE của câu lệnh đứng ngay sau.

Mỗi đường chạy với hai kiểu Session: autoflush=False (cấu hình của ứng dụng, app/database.py) và
autoflush=True. Kiểu thứ hai là để quy tắc không phụ thuộc một thiết lập của Session: với
autoflush=True, `Session.refresh` flush mọi thay đổi đang chờ rồi mới SELECT.
"""
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy import event, select
from sqlalchemy.orm import sessionmaker

from app.models import Agent, Asset, CustodyLog, EnrollmentCode
from app.routes import agents
from app.schemas import AgentLinkIn, AgentReportIn
from tests import test_scan_runs as base
from tests.test_scan_runs import rand, rand_mac

LOCK = "<khóa ghi dòng asset>"
REQUEST = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))


def record(engine, db, call) -> list[str]:
    """Chạy `call()` và trả về mọi câu lệnh `db` gửi đi, theo thứ tự; trước mỗi câu SELECT khóa
    dòng asset có thêm dấu LOCK."""
    log: list[str] = []

    def before(conn, cursor, statement, parameters, context, executemany):
        log.append(" ".join(statement.split()))

    def orm(state):
        if state.is_select and state.statement._for_update_arg is not None \
                and any(mapper.class_ is Asset for mapper in state.all_mappers):
            log.append(LOCK)

    event.listen(engine, "before_cursor_execute", before)
    event.listen(db, "do_orm_execute", orm)
    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", before)
        event.remove(db, "do_orm_execute", orm)
    return log


def writes_asset_id(statement: str) -> bool:
    """Câu UPDATE agent có đặt asset_id (báo cáo còn sửa nhiều cột khác của agent trước đó)."""
    if not statement.startswith("UPDATE agent SET"):
        return False
    return "asset_id=" in statement.split(" WHERE ")[0].replace(" ", "")


class AgentLockOrderTests(base.ServiceTestCase):

    def setUp(self):
        super().setUp()
        self.mysql = self.engine.dialect.name == "mysql"

    # ---------- dựng dữ liệu ----------

    def make_asset(self, **fields) -> Asset:
        fields.setdefault("name", "Máy thử " + rand())
        fields.setdefault("asset_tag", "TS-K" + rand(5).upper())
        asset = Asset(**fields)
        self.db.add(asset)
        self.db.commit()
        return asset

    def make_agent(self, report: dict | None = None) -> Agent:
        """Một agent đang chờ xác nhận; `report` là báo cáo gần nhất đã lưu (None = chưa báo cáo)."""
        code = EnrollmentCode(name="Mã " + rand(), code_hash=rand(16), hint="ITAM-xxxx", created_by_id=self.user.id)
        self.db.add(code)
        self.db.flush()
        agent = Agent(token_hash=rand(16), enrollment_code_id=code.id, hostname="agent-" + rand(),
                      enrolled_at=datetime.now(), report=report, software=[] if report else None,
                      last_seen=datetime.now().replace(microsecond=0) if report else None)
        self.db.add(agent)
        self.db.commit()
        return agent

    def session(self, autoflush: bool):
        db = sessionmaker(bind=self.engine, autoflush=autoflush, expire_on_commit=False)()
        self.addCleanup(db.close)
        return db

    # ---------- khẳng định ----------

    def assert_locked_first(self, log: list[str], *, new_asset: bool = False) -> None:
        text = "\n".join(log)
        updates = [i for i, s in enumerate(log) if writes_asset_id(s)]
        self.assertTrue(updates, "không thấy câu UPDATE agent đặt asset_id:\n" + text)
        self.assertIn(LOCK, log, "dòng asset không được khóa ghi lần nào:\n" + text)
        lock = log.index(LOCK)
        self.assertLess(lock, updates[0], "agent.asset_id được ghi trước khi dòng asset được khóa:\n" + text)
        if self.mysql:
            self.assertIn("FROM asset", log[lock + 1])
            self.assertTrue(log[lock + 1].endswith("FOR UPDATE"), log[lock + 1])
        if new_asset:  # dòng asset vừa INSERT trong chính transaction này đã là của nó
            inserted = next(i for i, s in enumerate(log) if s.startswith("INSERT INTO asset "))
            self.assertLess(inserted, updates[0])

    def assert_linked(self, agent: Agent, asset_id: int, matched_by: str) -> None:
        row = self.db.execute(select(Agent.asset_id, Agent.matched_by).where(Agent.id == agent.id)).one()
        self.assertEqual(tuple(row), (asset_id, matched_by))

    # ---------- các đường gắn lần đầu ----------

    def auto_link(self, autoflush: bool) -> None:
        serial = "SN-" + rand(5).upper()
        asset = self.make_asset(serial_number=serial)
        agent = self.make_agent()
        db = self.session(autoflush)
        data = AgentReportIn(hostname="may-" + rand(), platform="linux", serial_number=serial,
                             mac_address=rand_mac(), software=[{"name": "Phần mềm thử", "version": "1.0"}])
        mine = db.get(Agent, agent.id)
        log = record(self.engine, db, lambda: agents.report(data=data, request=REQUEST, db=db, agent=mine))
        self.assert_linked(agent, asset.id, "serial")
        self.assert_locked_first(log)

    def manual_link(self, autoflush: bool, *, reported: bool) -> None:
        asset = self.make_asset()
        report = AgentReportIn(hostname="may-" + rand(), platform="linux", mac_address=rand_mac()).model_dump()
        report.pop("software")
        agent = self.make_agent(report if reported else None)
        db = self.session(autoflush)
        log = record(self.engine, db, lambda: agents.link_agent(
            agent.id, AgentLinkIn(asset_tag=asset.asset_tag), db=db, actor=db.get(type(self.user), self.user.id)))
        self.assert_linked(agent, asset.id, "manual")
        self.assert_locked_first(log)
        self.assertEqual(self.db.scalar(select(CustodyLog.action).where(CustodyLog.asset_id == asset.id)), "agent_link")

    def create_asset(self, autoflush: bool) -> None:
        report = AgentReportIn(hostname="may-" + rand(), platform="linux", mac_address=rand_mac()).model_dump()
        report.pop("software")
        agent = self.make_agent(report)
        db = self.session(autoflush)
        log = record(self.engine, db, lambda: agents.create_asset_from_agent(
            agent.id, db=db, actor=db.get(type(self.user), self.user.id)))
        asset_id = self.db.scalar(select(Agent.asset_id).where(Agent.id == agent.id))
        self.assertIsNotNone(asset_id)
        self.assert_linked(agent, asset_id, "created")
        self.assert_locked_first(log, new_asset=True)

    def test_auto_link_by_a_report(self):
        self.auto_link(False)

    def test_auto_link_by_a_report_with_autoflush(self):
        self.auto_link(True)

    def test_manual_link(self):
        self.manual_link(False, reported=True)

    def test_manual_link_with_autoflush(self):
        self.manual_link(True, reported=True)

    def test_manual_link_of_an_agent_that_never_reported(self):
        self.manual_link(False, reported=False)

    def test_manual_link_of_an_agent_that_never_reported_with_autoflush(self):
        self.manual_link(True, reported=False)

    def test_asset_created_from_an_agent(self):
        self.create_asset(False)

    def test_asset_created_from_an_agent_with_autoflush(self):
        self.create_asset(True)
