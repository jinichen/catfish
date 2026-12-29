"""一起填表 · 跟中央邮筒打交道 (docs/FORM-COLLECT-PLAN.md §6)。

中央只当邮筒: 投一封 / 取走自己的。payload 是这里拼的 JSON 字符串, 中央不解析、取走即清空。
填表的 4 种 kind 必须显式要 (`?kinds=`), 老版 Companion 不带 kinds 就拿不到, 不会被它取走丢掉。
11/4 派任务给同事 (colleague_tasks.py) 也走这里, 用自己的 4 种 task_* kind;
11/5 同事群聊 (colleague_rooms.py, docs/GROUP-CHAT-PLAN.md) 用 5 种 room_* kind。
"""
from __future__ import annotations

import base64
import json
import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from . import skill_publish

FORM_KINDS = ("form_invite", "form_response", "form_remind", "form_close")
TASK_KINDS = ("task_invite", "task_reply", "task_remind", "task_cancel")
ROOM_KINDS = ("room_invite", "room_join", "room_msg", "room_member", "room_leave")
MAILBOX_PATH = "/api/room-link/mailbox"
WAITING_PATH = "/api/room-link/mailbox/waiting"
# 填表 / 任务 / 群聊三处各自每 20 秒来取一次, 前后脚到: 这么久以内只问中央一次
WAITING_FRESH_SECONDS = 3.0
# 老中央 (20261229 之前) 没有「有没有信」这个接口: 记住, 过这么久再试 (中途可能升级了)
WAITING_RETRY_SECONDS = 600.0
MAX_TTL_SECONDS = 30 * 24 * 3600
MIN_RESPONSE_TTL_SECONDS = 3 * 24 * 3600   # 回填至少留 3 天: 发起人可能出差关机
AFTER_DEADLINE_DAYS = 7
logger = logging.getLogger("catfish.tool_bridge.forms_net")
MAX_PAYLOAD_BYTES = 128 * 1024   # 11/6 加密后 (base64) 放宽, 跟中央 room_link_db 一致
# 老中央 (20261104 之前) 不认 task_* kind, 投 / 取都回 400
CENTRAL_TOO_OLD = "中央端版本太旧, 还不支持派任务 —— 请管理员把中央端升级到最新版"
# 老中央 (20261105 之前) 不认 room_* kind
CENTRAL_TOO_OLD_ROOM = "中央端版本太旧, 还不支持同事群聊 —— 请管理员把中央端升级到最新版"


def me() -> str:
    """当前登录员工的邮箱 (id_token 里的 email / sub, 只读本机, 不验签 —— 验签是中央的事)。"""
    token = skill_publish._read_id_token()
    if not token:
        raise ValueError("还没登录鲶鱼账号 (Companion 里先登录), 跟同事协同要用你的身份")
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError) as e:
        raise ValueError(f"登录凭据读不出身份: {e}") from None
    who = str(claims.get("email") or claims.get("sub") or "").strip().lower()
    if not who:
        raise ValueError("登录凭据里没有邮箱")
    return who


def ttl_seconds(deadline: str | None, *, minimum: int = 0, now: datetime | None = None) -> int:
    """中央留多久: 截止日后 7 天, 夹在 [minimum, 30 天]; 没截止日就 30 天。"""
    now = now or datetime.now(timezone.utc)
    if not deadline:
        return MAX_TTL_SECONDS
    try:
        d = date.fromisoformat(deadline)
    except ValueError:
        return MAX_TTL_SECONDS
    until = datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + timedelta(days=AFTER_DEADLINE_DAYS + 1)
    secs = int((until - now).total_seconds())
    return max(minimum, 600, min(secs, MAX_TTL_SECONDS))


def _client_call(method: str, path: str, *, params: dict | None = None, body: dict | None = None,
                 source: str | None = None) -> tuple[int, Any]:
    import httpx  # noqa: PLC0415

    token = skill_publish._read_id_token()
    if not token:
        raise ValueError("还没登录鲶鱼账号 (Companion 里先登录), 跟同事协同要用你的身份")
    try:
        with httpx.Client(timeout=20.0) as client:
            r = client.request(method, f"{skill_publish.GATEWAY_URL}{path}", params=params, json=body,
                               headers={"Authorization": f"Bearer {token}",
                                        **({"X-Catfish-Source": source} if source else {})})
    except httpx.RequestError as e:
        raise ValueError(f"连不上中央服务: {e}") from None
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"detail": r.text[:300]}


def post(to: str, kind: str, envelope: dict[str, Any], ttl: int, source: str | None = None) -> int:
    """投一封。11/6 起一律端到端加密 (mailbox_crypto): 收件人还没有公钥就拦住不发 (NoKeyError, 原因写给发件人)。
    加密后超 128KB 直接拒 (中央也会拒, 这里先给句人话)。
    source: 数据外发记录里的用途标签 (X-Catfish-Source), 如群聊自动转发 room-auto-post。"""
    if kind not in FORM_KINDS + TASK_KINDS + ROOM_KINDS:
        raise ValueError(f"不认识的种类 {kind}")
    from . import mailbox_crypto  # noqa: PLC0415
    payload = mailbox_crypto.seal(to, kind, me(), envelope)
    if len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValueError("内容太长 (加密后超过 128KB), 发不出去: 把长文本精简一下, 长材料用邮件发")
    code, data = _client_call("POST", MAILBOX_PATH, body={"to": to, "kind": kind, "payload": payload, "ttl_seconds": ttl}, source=source)
    if code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else data
        if code == 400 and kind in TASK_KINDS and "kind=" in str(detail):
            raise ValueError(f"投递给 {to} 失败: {CENTRAL_TOO_OLD}")
        if code == 400 and kind in ROOM_KINDS and "kind=" in str(detail):
            raise ValueError(f"投递给 {to} 失败: {CENTRAL_TOO_OLD_ROOM}")
        raise ValueError(f"投递给 {to} 失败 ({code}): {detail}")
    return int(data.get("id") or 0)


_waiting_lock = threading.Lock()
_waiting: dict[str, tuple[float, set[str]]] = {}      # 中央地址|我 → (问的时刻, 有信的种类)
_waiting_unsupported: dict[str, float] = {}           # 中央地址 → 什么时候发现它不认这个接口


def _nothing_waiting(kinds: tuple[str, ...]) -> bool:
    """中央说这几种信都没有 → True, 就不用取了。问不出来 (老中央 / 出错) → False, 照老办法直接取。"""
    gw = skill_publish.GATEWAY_URL
    key = f"{gw}|{me()}"
    with _waiting_lock:   # 三处同时来: 后两个等第一个问完, 用同一个答案
        now = time.monotonic()
        if now - _waiting_unsupported.get(gw, -WAITING_RETRY_SECONDS) < WAITING_RETRY_SECONDS:
            return False
        asked, have = _waiting.get(key, (-WAITING_FRESH_SECONDS, set()))
        if now - asked >= WAITING_FRESH_SECONDS:
            code, data = _client_call("GET", WAITING_PATH)
            if code in (404, 405):
                _waiting_unsupported[gw] = now
                return False
            got = data.get("kinds") if isinstance(data, dict) else None
            if code >= 400 or not isinstance(got, list):
                return False
            have = {str(k) for k in got}
            _waiting[key] = (time.monotonic(), have)
        if have.isdisjoint(kinds):
            return True
        have.difference_update(kinds)   # 这就去取了
        return False


def take(kinds: tuple[str, ...] = FORM_KINDS) -> list[dict[str, Any]]:
    """取走发给我的填表 / 任务 / 群聊邮件, 解开加密的 (v2)。解不开 / 发件人公钥对不上的丢掉 (中央已清空, 不会重复来);
    老版本发来的明文 (v1) 照收, 信封里标 `_plain: True` (界面显示「未加密」)。"""
    from . import mailbox_crypto  # noqa: PLC0415
    mailbox_crypto.ensure_registered()   # 升级后第一次取邮筒就把本机公钥登记上, 同事才发得过来
    if _nothing_waiting(kinds):
        return []
    code, data = _client_call("GET", MAILBOX_PATH, params={"kinds": ",".join(kinds)})
    if code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else data
        if code == 400 and kinds == TASK_KINDS and "不认识" in str(detail):
            raise ValueError(CENTRAL_TOO_OLD)
        if code == 400 and kinds == ROOM_KINDS and "不认识" in str(detail):
            raise ValueError(CENTRAL_TOO_OLD_ROOM)
        what = "任务" if kinds == TASK_KINDS else "群聊" if kinds == ROOM_KINDS else "填表"
        raise ValueError(f"取{what}邮件失败 ({code}): {detail}")
    out = []
    myself = me()
    for m in (data.get("messages") or []) if isinstance(data, dict) else []:
        sender = str(m.get("from") or "").lower()
        try:
            env = json.loads(m.get("payload") or "")
        except ValueError:
            continue
        if mailbox_crypto.is_sealed(env):
            try:
                env = mailbox_crypto.open_sealed(env, str(m.get("kind") or ""), sender, myself)
            except ValueError as e:
                logger.warning("丢掉一封解不开的邮件 (%s, %s): %s", sender, m.get("kind"), e)
                continue
        elif isinstance(env, dict):
            env = {**env, "_plain": True}   # 老版本发来的明文
        if isinstance(env, dict):
            out.append({"from": sender, "kind": m.get("kind"), "env": env, "created_at": m.get("created_at")})
    return out


def directory(q: str = "", limit: int = 50) -> dict[str, Any]:
    """同事通讯录 (中央 /api/directory, 只有 邮箱 / 姓名 / 部门)。"""
    code, data = _client_call("GET", "/api/directory", params={"q": q, "limit": limit})
    if code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else data
        raise ValueError(f"查同事名单失败 ({code}): {detail}")
    return data if isinstance(data, dict) else {"people": [], "total": 0}
