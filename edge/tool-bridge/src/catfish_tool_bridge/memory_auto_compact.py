"""记忆快满了, 小鲶自己先把整理建议准备好, 再提醒员工去批 (12/12, Companion 1.3.22)。

12/12 本机 MEMORY.md 3853/4000 字 (96%), 员工问「不是有超过一个阈值就自动调整吗」—— 以前没有:
过了 80% 只拦新加条目 (hermes 插件 memory_budget.py), 合并照样往上涨; 整理建议要员工自己去点「整理记忆」。
hermes 不许后台自己删改记忆, 所以这里**不改记忆**, 只做员工点按钮那一步:

- tool-bridge 起来后每半小时看一次 USER.md / MEMORY.md 用量;
- 过了 90%、手上没有还没批的整理建议 → 跑一遍「整理记忆」(memory_compact.propose, 存成待确认),
  每份记忆一天最多跑一次 (模型连不上的话两小时后再试);
- 准备好了 → 弹系统通知, 绑了微信也推一条: 用了多少、准备了几条、能省多少字、去哪儿批;
- 建议放着没批 → 三天后再提醒一次 (不再调模型)。
员工点同意才真改 (跟手动「整理记忆」同一套待确认, MemoryPendingPanel)。

只在主 hermes home 跑: 专家 profile 的 tool-bridge 不提醒员工。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

AUTO_RATIO = 0.9
CHECK_EVERY_S = 30 * 60
START_DELAY_S = 120
RERUN_AFTER_S = 24 * 3600
RETRY_AFTER_FAIL_S = 2 * 3600
RENOTIFY_AFTER_S = 3 * 24 * 3600
STATE_FILE = "memory_auto_compact.json"
TARGETS = ("memory", "user")
LABEL = {"memory": "「项目 / 做事口径」那份记忆", "user": "「关于你」那份记忆"}
WHERE = "小鲶「设置 → 鲶鱼对你的认识 → 我的记忆」"


def _state_path() -> Path:
    return Path.home() / ".catfish" / STATE_FILE


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(state: dict[str, Any]) -> None:
    try:
        p = _state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        logger.warning("记忆自动整理: 状态写不进去", exc_info=True)


# ── 真实现 (测试里换掉) ─────────────────────────────────────────

def usage(target: str) -> tuple[int, int]:
    from tools.memory_tool import load_on_disk_store  # noqa: PLC0415

    from . import memory_compact  # noqa: PLC0415
    entries = [e for e in load_on_disk_store()._entries_for(target) if e.strip()]  # noqa: SLF001
    return sum(len(e) for e in entries), memory_compact._limit(target)  # noqa: SLF001


def pending(target: str) -> int:
    from tools import write_approval as wa  # noqa: PLC0415

    from .memory_compact import ORIGIN  # noqa: PLC0415
    return sum(1 for rec in wa.list_pending(wa.MEMORY)
               if rec.get("origin") == ORIGIN and (rec.get("payload") or {}).get("target") == target)


def propose(target: str) -> dict[str, Any]:
    from . import memory_compact  # noqa: PLC0415
    return memory_compact.propose({"target": target, "source": memory_compact.AUTO_SOURCE})


def notify(title: str, body: str) -> None:
    from .task_manager_notify import _send_system_notify  # noqa: PLC0415
    try:
        _send_system_notify(title, body)
    except Exception:  # noqa: BLE001 —— 弹不出来不影响微信那条
        logger.warning("记忆自动整理: 系统通知弹不出来", exc_info=True)
    from . import wechat_push  # noqa: PLC0415
    try:
        if wechat_push.target() is not None:
            wechat_push.push(f"{title}: {body}")
    except Exception:  # noqa: BLE001
        logger.warning("记忆自动整理: 推微信失败", exc_info=True)


# ── 一轮检查 ─────────────────────────────────────────────────────

def message(target: str, total: int, limit: int, n: int, saved: Optional[int]) -> str:
    pct = total * 100 // max(limit, 1)
    gain = f", 能省约 {saved} 字" if saved else ""
    return (f"{LABEL[target]}已用 {pct}% ({total}/{limit} 字), 再记新东西就记不下了。"
            f"我准备了 {n} 条整理建议 (改短 / 合并 / 挪进知识库){gain}。"
            f"到{WHERE}看一下, 你点同意才会改。")


def _within(st: dict[str, Any], key: str, now: float, span: float) -> bool:
    """上次 key 那件事离现在还不到 span 秒 (没做过 = 不算)。"""
    at = st.get(key)
    return isinstance(at, (int, float)) and now - at < span


def check_once(now: Optional[float] = None, *, usage: Callable[[str], tuple[int, int]] = usage,
               pending: Callable[[str], int] = pending, propose: Callable[[str], dict[str, Any]] = propose,
               notify: Callable[[str, str], None] = notify) -> list[str]:
    """看一遍两份记忆, 该准备建议就准备, 该提醒就提醒。返回做了什么 (日志 / 测试用)。"""
    now = time.time() if now is None else now
    state = _load()
    done: list[str] = []
    for target in TARGETS:
        st = state.setdefault(target, {})
        try:
            total, limit = usage(target)
        except Exception:  # noqa: BLE001 —— 读不了记忆就下一轮
            logger.warning("记忆自动整理: 读 %s 用量失败", target, exc_info=True)
            continue
        if limit <= 0 or total < AUTO_RATIO * limit:
            continue
        waiting = pending(target)
        if waiting:
            if not _within(st, "notified_at", now, RENOTIFY_AFTER_S):
                notify("小鲶的记忆快满了", message(target, total, limit, waiting, None))
                st["notified_at"] = now
                done.append(f"{target}:renotify")
            continue
        if _within(st, "ran_at", now, RERUN_AFTER_S) or _within(st, "failed_at", now, RETRY_AFTER_FAIL_S):
            continue
        result = propose(target)
        if not result.get("ok"):
            st["failed_at"] = now
            done.append(f"{target}:failed")
            logger.info("记忆自动整理: %s 没准备成 (%s), 两小时后再试", target, result.get("error"))
            continue
        st["ran_at"] = now
        staged = int(result.get("staged") or 0)
        if staged:
            notify("小鲶的记忆快满了", message(target, total, limit, staged, int(result.get("saved_chars") or 0)))
            st["notified_at"] = now
        done.append(f"{target}:staged={staged}")
        logger.info("记忆自动整理: %s %d/%d 字, 准备了 %d 条建议", target, total, limit, staged)
    _save(state)
    return done


def _is_profile() -> bool:
    try:
        from .hermes_paths import hermes_home  # noqa: PLC0415
        return hermes_home().parent.name == "profiles"
    except Exception:  # noqa: BLE001
        return False


async def watch_loop(every: float = CHECK_EVERY_S, start_delay: float = START_DELAY_S) -> None:
    """tool-bridge 启动时起 (server.serve_forever)。永远不抛。"""
    if _is_profile():
        logger.info("记忆自动整理: 专家 profile 里不跑")
        return
    await asyncio.sleep(start_delay)
    logger.info("记忆自动整理: 启动 (每 %.0f 分钟看一次, 过 %d%% 准备整理建议)", every / 60, int(AUTO_RATIO * 100))
    while True:
        try:
            await asyncio.to_thread(check_once)
        except Exception:  # noqa: BLE001
            logger.exception("记忆自动整理: 这一轮出错 (下一轮再试)")
        await asyncio.sleep(every)
