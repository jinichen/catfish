"""微信推送结尾带一句「下一步」, 让员工回得自然 (12/11)。

# 为什么

微信 (腾讯 iLink) 只让机器人在员工最近说过话之后主动发消息 (真机日志: 隔 20 小时还能推, 隔 44 小时被拒)。
员工不回, 第二天的日报就推不过去, 只能等他哪天说话再补发 (weixin_resend.py)。
让员工「回 1 表示已读」是替系统保活, 莫名其妙。要他愿意回, 得是回了有好处:
推送结尾问一句跟这次内容有关、他回一句话小鲶就能接着帮他做的事。

# 做法

1. 记下每个微信号最近一次发来消息的时间 (~/.catfish/weixin_last_inbound.json)。
2. 定时任务要推微信、并且这个微信号超过 12 小时没说话: 在任务提示词末尾加一段, 让模型在正文后
   问一句具体的下一步 (包 `cron.scheduler._build_job_prompt`)。刚说过话的不加, 免得每条都像在追问。
3. 员工回「讲讲」时小鲶得知道他说的是哪条: hermes 默认不把定时任务的推送记进对话
   (cron.mirror_delivery 默认关), 这里给推微信的任务带上 attach_to_session, 推送内容进微信对话的记录。
4. tool-bridge 直连推的提醒 (Windows 提醒同步到微信) 不经过网关: tool-bridge 把推出去的内容记在
   ~/.catfish/weixin_direct_sent.jsonl, 员工回消息时这里先补进对话记录, 再照常处理他的消息。
"""
from __future__ import annotations

import functools
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("catfish.xcatfish_user.weixin_invite")

#: 超过这么久没在微信里说话, 推送才带那一句
INVITE_AFTER_S = 12 * 3600
#: 直连推送的内容留多久等员工回 (过了就不补进对话)
DIRECT_CONTEXT_MAX_AGE_S = 24 * 3600
INBOUND_FILE = "weixin_last_inbound.json"
DIRECT_SENT_FILE = "weixin_direct_sent.jsonl"

PROMPT_HINT = (
    "\n\n## 结尾的一句话\n"
    "这份内容会推到用户的微信。正文写完后另起一段, 用一句自然的口语, 问用户一件跟这次内容直接相关、"
    "他回一句话你就能接着帮他做的事 (比如把最值得关注的那一条展开讲、帮他拟个回复、晚点再提醒他)。"
    "要具体到这次的内容, 只问一句。不要写「回复 1」「回 1 表示已读」这类话, 也不要解释为什么希望他回复。"
    "这次没有值得跟进的, 或者按上面的要求这次不该推送, 就照旧, 不加这一句。"
)

_lock = threading.Lock()


def _home() -> Path:
    return Path(os.environ.get("CATFISH_HOME") or (Path.home() / ".catfish"))


# ── 1. 最近一次说话 ───────────────────────────────────────────────

def _load_inbound() -> dict:
    try:
        data = json.loads((_home() / INBOUND_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def note_inbound(chat_id: Any, now: Optional[float] = None) -> None:
    with _lock:
        data = _load_inbound()
        data[str(chat_id)] = time.time() if now is None else now
        path = _home() / INBOUND_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)


def is_quiet(chat_id: Any, now: Optional[float] = None) -> bool:
    """这个微信号一阵子没说话了 (没记录也算: 升级后第一次、或者从没说过)。"""
    try:
        last = float(_load_inbound().get(str(chat_id)) or 0)
    except (TypeError, ValueError):
        last = 0.0
    return (time.time() if now is None else now) - last > INVITE_AFTER_S


# ── 2. 定时任务提示词加一段 ─────────────────────────────────────────

def _weixin_chat_ids(job: dict) -> set[str]:
    from cron.scheduler_delivery import _resolve_delivery_targets  # noqa: PLC0415
    return {str(t.get("chat_id")) for t in _resolve_delivery_targets(job)
            if str(t.get("platform") or "").lower() == "weixin"}


def wants_invite(job: dict, now: Optional[float] = None) -> bool:
    chats = _weixin_chat_ids(job)
    return bool(chats) and any(is_quiet(c, now) for c in chats)


def wrap_build_job_prompt(orig: Callable[..., Optional[str]]) -> Callable[..., Optional[str]]:
    @functools.wraps(orig)
    def _patched(job, *args, **kwargs):
        prompt = orig(job, *args, **kwargs)
        try:
            if isinstance(prompt, str) and prompt.strip() and wants_invite(job):
                return prompt + PROMPT_HINT
        except Exception:  # noqa: BLE001 —— 加不上只是少问一句, 任务照常跑
            logger.warning("微信推送: 给定时任务加结尾那一句失败", exc_info=True)
        return prompt

    _patched._catfish_weixin_invite = True
    return _patched


def install() -> bool:
    """包 cron.scheduler._build_job_prompt。scheduler.py 按模块全局名调它 (调用时才查), 换模块属性能生效。"""
    try:
        from cron import scheduler as _sched  # noqa: PLC0415
    except ImportError as e:
        logger.warning("微信推送: hermes cron 模块导不进来, 不装 (%s)", e)
        return False
    cur = getattr(_sched, "_build_job_prompt", None)
    if cur is None:
        logger.warning("微信推送: cron.scheduler._build_job_prompt 不在 (hermes 改了?), 结尾那一句不加")
        return False
    if getattr(cur, "_catfish_weixin_invite", False):
        return True
    _sched._build_job_prompt = wrap_build_job_prompt(cur)
    logger.info("微信推送: 员工一阵子没说话时, 定时任务结尾带一句下一步 ✓")
    return True


# ── 3. 推送内容进微信对话的记录 ─────────────────────────────────────

def with_session_context(job: dict) -> dict:
    """推微信的任务带上 attach_to_session (任务自己写了就听它的): 员工回这条推送时小鲶看得到内容。"""
    try:
        if isinstance(job, dict) and not isinstance(job.get("attach_to_session"), bool) and _weixin_chat_ids(job):
            return dict(job, attach_to_session=True)
    except Exception:  # noqa: BLE001
        logger.warning("微信推送: 判断投递目标失败, 这次不记进对话", exc_info=True)
    return job


def mirror_direct_sent(chat_id: Any, now: Optional[float] = None) -> int:
    """tool-bridge 直连推出去的内容: 属于这个微信号的补进对话记录, 别人的留着。返回补了几条。"""
    path = _home() / DIRECT_SENT_FILE
    if not path.exists():
        return 0
    now = time.time() if now is None else now
    claim = path.with_name(f".{path.name}.{os.getpid()}.claim")
    try:
        os.replace(path, claim)
        lines = claim.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    keep: list[dict] = []
    done = 0
    for raw in lines:
        try:
            item = json.loads(raw)
            text, saved = str(item["text"]), float(item["saved_at"])
        except (ValueError, KeyError, TypeError):
            continue
        if now - saved > DIRECT_CONTEXT_MAX_AGE_S:
            continue
        if str(item.get("chat_id")) != str(chat_id):
            keep.append(item)
            continue
        try:
            from gateway.mirror import mirror_to_session  # noqa: PLC0415
            # 不是小鲶在对话里说的话: 按 hermes 记定时任务推送的办法, 记成 user 角色带来源说明
            if mirror_to_session("weixin", str(chat_id), f"[小鲶之前推到微信的消息]\n{text}",
                                 source_label="catfish-push", role="user"):
                done += 1
        except Exception:  # noqa: BLE001
            logger.warning("微信推送: 把推送内容补进对话记录失败", exc_info=True)
    try:
        if keep:
            with path.open("a", encoding="utf-8") as f:
                f.write("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in keep))
        claim.unlink()
    except OSError:
        logger.warning("微信推送: 写回别人的直连推送记录失败", exc_info=True)
    return done


def on_inbound(chat_id: Any) -> None:
    """员工在微信里发来消息 (分发前调): 记时间 + 把直连推送的内容补进对话。"""
    note_inbound(chat_id)
    mirror_direct_sent(chat_id)
