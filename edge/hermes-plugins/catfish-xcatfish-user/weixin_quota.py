"""微信一次能连着发几条 (12/26)。

腾讯 iLink: 员工每说一句话, 机器人最多接着发 10 条, 第 11 条起被拒, 报的是跟「会话过期」一样的
`ret=-2 prepare failed`, 要等他再说一句。12/26 真机: 员工发来一句话, 补发先推昨天的日报 (7 条),
再推内容一样的 watcher 那份, 到第 10 条被拒; 小鲶给他的回复随后也被拒, 他什么回答都没收到。

这里数每个微信号从上一句话起发了几条 (包微信适配器的 `_send_items`, 文字和图片文件都走它),
并记下一条长消息被拒时没发出去的那几段, 补发时接着发, 不从头重来。计数只在内存里: 网关重启后按 0 算,
下一句话来了就准了; 数少了也只是被拒后接着等, 不丢内容。
"""
from __future__ import annotations

import functools
import logging
import re
import threading
import time
from typing import Any, Optional

logger = logging.getLogger("catfish.xcatfish_user.weixin_quota")

#: 员工说一句话之后最多连着发几条
QUOTA = 10
#: 补发时留出来的: 审批提示、马上要到点的提醒还得发得出去
RESERVE = 2
#: hermes 给定时任务结尾加的说明 (英文一段), 算条数时留出它的位置
_FOOTER_ROOM = "\n\n" + "x" * 160
_FOOTER_RE = re.compile(r"\n+To stop or manage this job, send me a new message \(e\.g\. .*\)\.?\s*$", re.S)

_lock = threading.Lock()
_used: dict[str, int] = {}
#: 这句话到的时候已经归零过的 (weixin_held: 分发前先补旧回答), 分发时不再归零, 不然补掉的几条就漏数了
_counted: set[str] = set()
_partial: Optional[tuple[float, str]] = None


def reset(chat_id: Any) -> None:
    """员工说话了: 重新从 0 数 (这句话已经归零过的就不再归)。"""
    with _lock:
        if str(chat_id) in _counted:
            _counted.discard(str(chat_id))
            return
        _used[str(chat_id)] = 0


def inbound(chat_id: Any) -> None:
    """员工的话刚到、还没分发: 现在就归零, 分发时的 reset 不再归一次。"""
    with _lock:
        _used[str(chat_id)] = 0
        _counted.add(str(chat_id))


def add(chat_id: Any, n: int = 1) -> None:
    with _lock:
        _used[str(chat_id)] = _used.get(str(chat_id), 0) + n


def left(chat_id: Any) -> int:
    """员工上一句话之后还能发几条。"""
    with _lock:
        return QUOTA - _used.get(str(chat_id), 0)


def left_for_resend(chat_id: Any, extra_used: int = 0) -> int:
    with _lock:
        return QUOTA - RESERVE - _used.get(str(chat_id), 0) - extra_used


def take_partial(since: float) -> Optional[str]:
    """since 之后有长消息只发出去一部分: 返回没发出去的正文 (取一次就清掉)。"""
    global _partial
    with _lock:
        got, _partial = _partial, None
    if got is None or got[0] < since:
        return None
    return _FOOTER_RE.sub("", got[1]).strip() or None


def _accepted(resp: Any) -> bool:
    if not isinstance(resp, dict):
        return True
    return resp.get("ret") in (None, 0) and resp.get("errcode") in (None, 0)


def apply(mod: Any) -> None:
    """包网关真正用的微信适配器模块。`_send_message` 和发文件都按模块全局名调 `_send_items`, 换属性能生效。"""
    orig = mod._send_items
    if getattr(orig, "_catfish_quota", False):
        return

    @functools.wraps(orig)
    async def _send_items(*args, **kwargs):
        resp = await orig(*args, **kwargs)
        if _accepted(resp):
            add(kwargs.get("to"))
        return resp

    _send_items._catfish_quota = True
    mod._send_items = _send_items

    cls = mod.WeixinAdapter
    orig_chunks = cls._send_text_chunks

    @functools.wraps(orig_chunks)
    async def _send_text_chunks(self, *args, **kwargs):
        global _partial
        result = await orig_chunks(self, *args, **kwargs)
        raw = getattr(result, "raw_response", None)
        rest = raw.get("undelivered_chunks") if isinstance(raw, dict) else None
        if rest:
            with _lock:
                _partial = (time.time(), "\n\n".join(rest))
        return result

    cls._send_text_chunks = _send_text_chunks


# ── 一条内容要发几条、放得下多少 ─────────────────────────────────────

def count(adapter: Any, text: str) -> int:
    """微信会把它拆成几条。用适配器自己的拆法; 拿不到就按每条 1800 字估。"""
    try:
        return len([c for c in adapter._split_text(adapter.format_message(text)) if c.strip()])
    except Exception:  # noqa: BLE001
        return max(1, -(-len(text) // 1800))


def fit(adapter: Any, head: str, content: str, tail_note: str, limit: int) -> tuple[str, str]:
    """把 content 切成 (这次发的, 剩下的): head + 这次发的 (+ tail_note) 不超过 limit 条。
    按空行分的段落切, 表格不会从中间断开; 单独一段就放不下时才按行切。全放得下时剩下的是空串。"""
    if count(adapter, head + content + _FOOTER_ROOM) <= limit:
        return content, ""
    for sep in ("\n\n", "\n"):
        parts = content.split(sep)
        lo, hi = 0, len(parts) - 1
        while lo < hi:  # 放得下的最多段数
            mid = (lo + hi + 1) // 2
            if count(adapter, head + sep.join(parts[:mid]) + tail_note + _FOOTER_ROOM) <= limit:
                lo = mid
            else:
                hi = mid - 1
        now = sep.join(parts[:lo]).strip()
        if now:
            return now, sep.join(parts[lo:]).strip()
    return "", content
