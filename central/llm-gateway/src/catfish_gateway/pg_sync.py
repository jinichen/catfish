"""同步 psycopg 连接的复用 (12/29, docs/CENTRAL-SCALING.md)。

原来每个 `_pg_conn()` 都新建一条连接、用完关掉: 一次对话查配额就建 2~4 次, 每次要握手 + 认证,
PostgreSQL 还要 fork 一个进程。人多时库的 CPU 主要花在建连接上。

为什么不用 psycopg_pool: 它在「库连不上」时会让调用方等到超时。这些函数有的在事件循环里直接调
(get_config 每 3 秒查一次代次), 库一挂整个 gateway 就跟着卡住; 现在的约定是立刻失败、沿用缓存 / 放行。
这里只做「用完留着下次用」: 有空闲的拿空闲的, 没有就新建 (失败照旧马上抛), 不排队、不等待。

用法跟 `psycopg.connect()` 一样: `with connect(url) as conn:` —— 正常出来提交, 抛异常回滚。

在 `async def` 里用 `await run(fn, ...)` 把查库挪到线程里, 事件循环不等库 —— 不然一条慢查询
会让同一个 worker 上所有人的流式回答一起停顿。线程数固定 (CATFISH_DB_THREADS, 默认 8), 所以
每个 worker 占的连接数有上限: 线程数 + 1 (事件循环自己) + asyncpg 那个池。安装脚本据此算 max_connections。
写用量记录这种不用等结果的走 `run_soon(fn, ...)`。
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any, Callable, Iterator, TypeVar

logger = logging.getLogger("catfish.gateway.pg")
T = TypeVar("T")

_DEFAULT_THREADS = 8
# 排队等写的上限: 库卡死时别让内存一直涨
_MAX_PENDING = 10_000
# 闲超过这么久的, 拿出来先问一声还活着没 (库重启 / 防火墙掐断)
_PING_AFTER_S = 1.0
# 一条连接最多用多久: 免得一直占着库里的旧进程 (内存只涨不退)
_MAX_AGE_S = 1800.0

_lock = threading.Lock()
_idle: dict[tuple[int, str], deque[tuple[Any, float, float]]] = {}   # (conn, 建立时刻, 上次用完)


def _env_int(name: str, default: int, low: int) -> int:
    try:
        return max(low, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def threads() -> int:
    return _env_int("CATFISH_DB_THREADS", _DEFAULT_THREADS, 1)


def _max_idle() -> int:
    """闲着最多留几条 (每个 worker 进程), 默认跟线程数一样。CATFISH_DB_IDLE_CONNS=0 = 不复用。"""
    return _env_int("CATFISH_DB_IDLE_CONNS", threads(), 0)


def _close(conn: Any) -> None:
    try:
        conn.close()
    except Exception:  # noqa: BLE001 — 反正不要了
        pass


def _usable(conn: Any, last_used: float, now: float) -> bool:
    if conn.closed or conn.broken:
        return False
    if now - last_used < _PING_AFTER_S:
        return True
    try:
        conn.execute("SELECT 1")
        conn.rollback()
        return True
    except Exception:  # noqa: BLE001
        return False


def _take(url: str) -> tuple[Any, float]:
    key = (os.getpid(), url)   # 按进程分: 万一有人 fork, 子进程不能接着用父进程的 socket
    while True:
        with _lock:
            q = _idle.get(key)
            item = q.pop() if q else None   # 后进先出: 闲的那几条才会真的闲下来、到期关掉
        if item is None:
            break
        conn, born, last = item
        now = time.monotonic()
        if now - born < _MAX_AGE_S and _usable(conn, last, now):
            return conn, born
        _close(conn)

    import psycopg  # noqa: PLC0415 — 没装 PG 驱动也要能跑 yaml / sqlite 模式

    return psycopg.connect(url), time.monotonic()


def _give_back(url: str, conn: Any, born: float) -> None:
    if conn.closed or conn.broken:
        _close(conn)
        return
    key = (os.getpid(), url)
    with _lock:
        q = _idle.setdefault(key, deque())
        if len(q) < _max_idle():
            q.append((conn, born, time.monotonic()))
            return
    _close(conn)


@contextmanager
def connect(url: str) -> Iterator[Any]:
    """借一条连接。正常出来 commit, 抛异常 rollback, 然后留着给下一次。"""
    conn, born = _take(url)
    try:
        yield conn
        conn.commit()
    except BaseException:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001 — 连接已经断了: 下面 give_back 会关掉它
            pass
        raise
    finally:
        _give_back(url, conn, born)


def close_idle() -> None:
    """关掉所有闲着的 (退出时 / 测试用)。"""
    with _lock:
        items = [it for q in _idle.values() for it in q]
        _idle.clear()
    for conn, _, _ in items:
        _close(conn)


# ── 挪到线程里跑 ─────────────────────────────────────────────────────

_executor: tuple[int, ThreadPoolExecutor] | None = None
_pending = 0


def _pool() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None or _executor[0] != os.getpid():
            _executor = (os.getpid(), ThreadPoolExecutor(threads(), thread_name_prefix="catfish-db"))
        return _executor[1]


async def run(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """在库线程里跑一个同步函数, 结果 / 异常原样带回来。"""
    ctx = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(
        _pool(), functools.partial(ctx.run, functools.partial(fn, *args, **kwargs)))


def run_soon(fn: Callable[..., Any], *args: Any) -> None:
    """不等结果地写一条。不在事件循环里 (脚本 / 同步测试 / 已经在库线程里) 就当场写。

    进程正常退出时线程池会把排着的写完 (ThreadPoolExecutor 的 atexit), 不丢。"""
    global _pending
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        fn(*args)
        return
    with _lock:
        full = _pending >= _MAX_PENDING
        if not full:
            _pending += 1
    if full:
        logger.warning("库写不过来, 排队已满 %d 条, 丢掉一条 %s", _MAX_PENDING, getattr(fn, "__name__", fn))
        return

    def job() -> None:
        global _pending
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001 — 没人接这个异常, 记下来
            logger.warning("后台写库失败 (%s): %s", getattr(fn, "__name__", fn), e)
        finally:
            with _lock:
                _pending -= 1

    _pool().submit(job)
