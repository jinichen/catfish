"""失败切换的记录 (12/31): 管理员查「什么时候、为什么、换成了谁」, 员工端拿来在回答下面说一句。

不存对话内容, 只有模型名、原因、上游报错的前 200 字。留 90 天, 写的时候顺手清。
"""
from __future__ import annotations

import json
from typing import Any

from . import model_store
from .fallback import SwitchTrace

KEEP_DAYS = 90


def record(user: str, source: str, sessions: list[str], from_model: str, trace: SwitchTrace) -> None:
    if not model_store.is_enabled():
        return
    with model_store._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO model_switches (user_email, source, sessions, from_model, to_model, reason, steps) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)",
            (user, source, sessions, from_model, trace.used, trace.reason,
             json.dumps(trace.steps, ensure_ascii=False)),
        )
        cur.execute("DELETE FROM model_switches WHERE ts < now() - make_interval(days => %s)", (KEEP_DAYS,))
        conn.commit()


def recent(limit: int = 50) -> list[dict[str, Any]]:
    if not model_store.is_enabled():
        return []
    with model_store._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT extract(epoch FROM ts)::float8, user_email, source, from_model, to_model, reason, steps "
            "FROM model_switches ORDER BY ts DESC, id DESC LIMIT %s", (limit,),
        )
        keys = ("ts", "user", "source", "from_model", "to_model", "reason", "steps")
        return [dict(zip(keys, r)) for r in cur.fetchall()]


def last_for(user: str, sessions: tuple[str, ...], within_s: float) -> dict[str, Any] | None:
    """这位员工这个会话, 最近 within_s 秒里最后一次切成功的。时间按库的钟算, 不比客户端的钟。"""
    if not model_store.is_enabled() or not sessions:
        return None
    with model_store._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT from_model, to_model, reason FROM model_switches "
            "WHERE user_email = %s AND sessions && %s::text[] AND to_model <> '' "
            "AND source NOT LIKE 'hermes:aux:%%' "   # 起标题 / 压缩摘要换了模型, 不是回答换了
            "AND ts > now() - make_interval(secs => %s) ORDER BY ts DESC, id DESC LIMIT 1",
            (user, list(sessions), within_s),
        )
        r = cur.fetchone()
        return dict(zip(("from_model", "to_model", "reason"), r)) if r else None
