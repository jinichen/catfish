"""12/29 同步连接复用 (pg_sync) —— 真 PostgreSQL 上跑: 复用、回滚、库重启后换新、并发上限、查配额走新索引。

设 CATFISH_TEST_PG_URL 才跑 (CI 的 postgres 服务上跑)。"""
from __future__ import annotations

import asyncio
import os
import threading
import time

import pytest

URL = os.environ.get("CATFISH_TEST_PG_URL", "").strip()
pytestmark = pytest.mark.skipif(not URL, reason="没设 CATFISH_TEST_PG_URL")

from catfish_gateway import pg_sync  # noqa: E402


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("CATFISH_DB_IDLE_CONNS", raising=False)
    monkeypatch.delenv("CATFISH_DB_THREADS", raising=False)
    pg_sync.close_idle()
    yield
    pg_sync.close_idle()


def _pid(conn) -> int:
    return conn.execute("SELECT pg_backend_pid()").fetchone()[0]


def test_用完接着用同一条():
    with pg_sync.connect(URL) as c:
        a = _pid(c)
    with pg_sync.connect(URL) as c:
        assert _pid(c) == a


def test_同时借两条不会给同一条():
    with pg_sync.connect(URL) as c1, pg_sync.connect(URL) as c2:
        assert _pid(c1) != _pid(c2)


def test_出错回滚_下一个人看不到半截事务():
    with pg_sync.connect(URL) as c:
        c.execute("CREATE TEMP TABLE t_pg_sync (x int)")
    with pytest.raises(RuntimeError):
        with pg_sync.connect(URL) as c:
            c.execute("INSERT INTO t_pg_sync VALUES (1)")
            raise RuntimeError("中途出错")
    with pg_sync.connect(URL) as c:
        assert c.execute("SELECT count(*) FROM t_pg_sync").fetchone()[0] == 0


def test_SQL报错后连接还能用():
    with pytest.raises(Exception):
        with pg_sync.connect(URL) as c:
            c.execute("SELECT * FROM 没有这张表")
    with pg_sync.connect(URL) as c:
        assert c.execute("SELECT 1").fetchone()[0] == 1


def test_闲着时被库掐断_自动换新的(monkeypatch):
    monkeypatch.setattr(pg_sync, "_PING_AFTER_S", 0.0)
    with pg_sync.connect(URL) as c:
        dead = _pid(c)
    import psycopg

    with psycopg.connect(URL) as other:
        other.execute("SELECT pg_terminate_backend(%s)", (dead,))
    time.sleep(0.2)
    with pg_sync.connect(URL) as c:
        assert _pid(c) != dead


def test_闲着的不超过上限(monkeypatch):
    monkeypatch.setenv("CATFISH_DB_IDLE_CONNS", "2")
    cms = [pg_sync.connect(URL) for _ in range(5)]
    for cm in cms:
        cm.__enter__()
    for cm in cms:
        cm.__exit__(None, None, None)
    assert sum(len(q) for q in pg_sync._idle.values()) == 2


def test_连不上立刻报错_不排队():
    t = time.monotonic()
    with pytest.raises(Exception):
        with pg_sync.connect("postgresql://x:x@127.0.0.1:1/none"):
            pass
    assert time.monotonic() - t < 2


def test_run_不占事件循环_也不超过线程数():
    seen: set[int] = set()
    lock = threading.Lock()

    def slow() -> int:
        with pg_sync.connect(URL) as c:
            with lock:
                seen.add(_pid(c))
            c.execute("SELECT pg_sleep(0.1)")
        return 1

    async def main():
        worst = 0.0

        async def heartbeat():
            nonlocal worst
            while True:
                t = time.monotonic()
                await asyncio.sleep(0.005)
                worst = max(worst, time.monotonic() - t)

        hb = asyncio.create_task(heartbeat())
        out = await asyncio.gather(*(pg_sync.run(slow) for _ in range(24)))
        hb.cancel()
        return out, worst

    out, worst = asyncio.run(main())
    assert sum(out) == 24
    assert len(seen) <= pg_sync.threads()
    assert worst < 0.09, f"事件循环被卡了 {worst:.3f}s"


def test_run_异常原样带回来():
    def boom():
        raise ValueError("原因")

    async def main():
        await pg_sync.run(boom)

    with pytest.raises(ValueError, match="原因"):
        asyncio.run(main())


def test_run_soon_在循环里后台写_不在循环里当场写():
    here = threading.get_ident()
    got: list[int] = []
    pg_sync.run_soon(lambda: got.append(threading.get_ident()))
    assert got == [here]

    async def main():
        pg_sync.run_soon(lambda: got.append(threading.get_ident()))
        for _ in range(100):
            if len(got) == 2:
                return
            await asyncio.sleep(0.01)

    asyncio.run(main())
    assert len(got) == 2 and got[1] != here


def test_查一个人的用量走新索引():
    """老索引 (ts_ms, user_email) 要扫一整天全公司的; 新索引直接落到这个人。"""
    with pg_sync.connect(URL) as c:
        names = {r[0] for r in c.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'quota_events'").fetchall()}
        assert {"idx_quota_user_ts", "idx_quota_dept_ts", "idx_quota_model_ts", "idx_quota_ts"} <= names
        assert not names & {"idx_quota_ts_user", "idx_quota_ts_model", "idx_quota_ts_dept"}
        c.execute("SET LOCAL enable_seqscan = off")
        plan = "\n".join(r[0] for r in c.execute(
            "EXPLAIN SELECT SUM(tokens_in + tokens_out) FROM quota_events "
            "WHERE user_email = 'a@example-corp.cn' AND ts_ms >= 1 AND NOT background").fetchall())
    assert "idx_quota_user_ts" in plan, plan
