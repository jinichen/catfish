"""对话主链路上的失败切换 (12/31): 把 fallback.with_fallback 跟「这次请求」接起来, 并记一笔。

chat_runtime 的流式 / 非流式两条路都从这里过。规则在 fallback.py, 记录在 model_switches.py。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

from . import model_switches, pg_sync
from .fallback import Needs, Permit, SwitchTrace, is_background_source, with_fallback
from .gemini_guard import harden_for_gemini
from .multimodal_guard import has_multimodal_content


@dataclass(frozen=True)
class SwitchContext:
    #: 哪个会话 (hermes 插件带的 X-Catfish-Session: 会话号 + 压缩续接前的会话号)
    sessions: tuple[str, ...] = ()
    permit: Permit | None = None


def parse_sessions(raw: str) -> tuple[str, ...]:
    return tuple(s for s in (p.strip()[:128] for p in raw.split(",")) if s)[:8]


def make_permit(body: dict, user: Any, email: str, is_internal: bool) -> Permit:
    """员工自己选这个备用模型时要过的两道 (部门权限 / 配额), 自动切过去也一样要过。"""
    from .chat_prepare import enforce_quota  # noqa: PLC0415

    async def permit(model: Any) -> str | None:
        if not user.can_access(model):
            return "这位员工没有它的使用权限"
        try:
            await pg_sync.run(enforce_quota, body, user, model.name, email, is_internal)
        except HTTPException:
            return "这位员工在它上面的额度用完了"
        return None

    return permit


def body_for(body: dict, candidate: Any, primary: Any) -> dict:
    """备用模型要的请求体。handle_chat 只按原模型加过 Gemini 的防退化指令, 换过去时补上 (不改原来那份)。"""
    if candidate is primary:
        return body
    return harden_for_gemini({**body, "messages": copy.deepcopy(body.get("messages") or [])}, candidate)


async def call_with_switch(
    config: Any, model: Any, invoke: Any, *, body: dict, prompt_tokens: int, user_sub: str, source: str,
    switch: SwitchContext, attempts_out: list[str] | None = None,
) -> tuple[Any, Any, list[str]]:
    trace = SwitchTrace()
    needs = Needs(
        images=has_multimodal_content(body.get("messages")),
        tools=bool(body.get("tools")),
        prompt_tokens=prompt_tokens,
    )
    try:
        return await with_fallback(
            config, model, invoke, needs, attempts_out=attempts_out,
            patient_network=is_background_source(source), permit=switch.permit, trace=trace,
        )
    finally:
        if trace.reason:
            pg_sync.run_soon(model_switches.record, user_sub, source, list(switch.sessions), model.name, trace)
