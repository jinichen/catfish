"""失败切换 —— 真 PG 上跑迁移和 SQL。跑法见 test_provider_split_real_pg.py (CATFISH_TEST_PG_URL)。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PG_URL = os.environ.get("CATFISH_TEST_PG_URL", "").strip()
pytestmark = pytest.mark.skipif(not PG_URL, reason="没设 CATFISH_TEST_PG_URL —— 这个文件要真 PG")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setenv("CATFISH_DB_URL", PG_URL)
    from catfish_gateway import model_store

    with model_store._conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM model_switches")
        cur.execute("UPDATE gateway_config_meta SET auto_fallback = false WHERE id = 1")
        conn.commit()
    return model_store


def _trace(used="b", reason="rate_limit"):
    from catfish_gateway.fallback import SwitchTrace

    return SwitchTrace(reason=reason, used=used, steps=[{"model": "b", "result": "ok" if used else "失败: x"}])


def test_总开关存得住_代次会变(db):
    before = db.revision()
    assert db.auto_fallback() is False
    db.set_auto_fallback(True)
    assert db.auto_fallback() is True and db.revision() > before


def test_记录和员工查询(db):
    from catfish_gateway import model_switches as S

    S.record("u@x", "catfish-chat", ["s2", "s1"], "a", _trace())
    S.record("u@x", "catfish-chat", ["s2"], "a", _trace(used="", reason="timeout"))
    rows = S.recent(10)
    assert [r["reason"] for r in rows] == ["timeout", "rate_limit"]
    assert rows[1]["steps"] == [{"model": "b", "result": "ok"}] and rows[1]["ts"] > 1e9
    assert S.last_for("u@x", ("s1",), 60) == {"from_model": "a", "to_model": "b", "reason": "rate_limit"}
    assert S.last_for("other@x", ("s1",), 60) is None
    assert S.last_for("u@x", ("别的会话",), 60) is None
    S.record("u@x", "hermes:aux:title_generation", ["s9"], "a", _trace())
    assert S.last_for("u@x", ("s9",), 60) is None, "后台起标题换了模型, 不该说成回答换了"
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE model_switches SET ts = now() - interval '2 minutes'")
        conn.commit()
    assert S.last_for("u@x", ("s1",), 60) is None, "上一轮的不算"


def test_九十天前的顺手清掉(db):
    from catfish_gateway import model_switches as S

    S.record("u@x", "", ["s"], "old", _trace())
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE model_switches SET ts = now() - interval '91 days'")
        conn.commit()
    S.record("u@x", "", ["s"], "new", _trace())
    assert [r["from_model"] for r in S.recent(10)] == ["new"]


def test_迁移换算老的触发条件_能退回(db):
    def alembic(*args):  # 另起进程: alembic 的 fileConfig 会把本进程别的 logger 关掉
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, check=True, capture_output=True)

    old = {"name": "迁移测试", "fallback": {"chain": ["b"], "max_hops": 2, "on_errors": [429, 502, "upstream error"]}}

    def read():
        with db._conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT payload->'fallback' FROM gateway_models WHERE name = '迁移测试'")
            return cur.fetchone()[0]

    alembic("downgrade", "20261229_025")
    try:
        with db._conn() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO gateway_models (name, payload) VALUES ('迁移测试', %s::jsonb)", (json.dumps(old),))
            conn.commit()
        alembic("upgrade", "head")
        assert read() == {"chain": ["b"], "on_errors": ["rate_limit", "upstream"]}
        assert db.auto_fallback() is False
        alembic("downgrade", "20261229_025")
        assert read()["on_errors"] == [429, "rate limit", 502, 503, "upstream error"]
    finally:
        alembic("upgrade", "head")
        with db._conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM gateway_models WHERE name = '迁移测试'")
            conn.commit()
