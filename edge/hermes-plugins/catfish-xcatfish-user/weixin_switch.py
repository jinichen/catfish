"""P70 (12/31): 微信里, 这一轮中途换过模型的, 回答末尾说一句。

中央的管理员可以打开「失败切换」(模型出错时换备用模型来答)。桌面端在回答下面显示; 微信只有文字, 就用 hermes
自带的回答页脚 (runtime_footer): 它只在发出去时拼在末尾, 不写进对话历史 —— 写进历史的话模型会学着自己编一句。

一轮跑完问中央一次 `/api/me/model-switch` (只带会话号)。问不到 (老中央 / 连不上) 就不说, 不耽误回答。
"""
from __future__ import annotations

import asyncio
import functools
import logging
import time
from typing import Any, Callable, Optional

logger = logging.getLogger("catfish.xcatfish_user.plugin")

ASK_TIMEOUT_S = 2.0
_KEY = "_catfish_model_switch"


def sentence(switch: Any) -> str:
    """跟 Companion lib/modelSwitch.ts 说的是同一句。"""
    if not isinstance(switch, dict) or not (switch.get("from") and switch.get("to") and switch.get("reason")):
        return ""
    return f"「{switch['from']}」{switch['reason']}，本次由「{switch['to']}」回答"


def ask(gateway: Any, sessions: list[str], within_s: float) -> Optional[dict]:
    """gateway = media_gen 模块: 地址 / 钥匙 / 员工用它那一套。"""
    with gateway._client(ASK_TIMEOUT_S) as c:
        resp = c.get(f"{gateway.gateway_base()}/api/me/model-switch",
                     params={"session": ",".join(sessions), "within_s": f"{within_s:.0f}"},
                     headers=gateway._headers("weixin-switch-notice"))
    return resp.json().get("switch") if resp.status_code == 200 else None


def _is_weixin(source: Any) -> bool:
    platform = getattr(source, "platform", None)
    return str(getattr(platform, "value", platform) or "").lower() == "weixin"


def wrap_run_agent(orig: Callable[..., Any], gateway: Callable[[], Any]) -> Callable[..., Any]:
    @functools.wraps(orig)
    async def _run_agent(self, message, context_prompt, history, source, session_id, **kwargs):
        started = time.monotonic()
        result = await orig(self, message, context_prompt, history, source, session_id, **kwargs)
        if _is_weixin(source) and isinstance(result, dict):
            try:
                sessions = list(dict.fromkeys(s for s in (session_id, result.get("session_id")) if s))
                result[_KEY] = await asyncio.to_thread(
                    ask, gateway(), sessions, time.monotonic() - started + 5)
            except Exception as e:  # noqa: BLE001 —— 只是少一句说明
                logger.debug("P70: 没问到有没有换模型: %s", e)
        return result

    _run_agent._catfish_p70 = True
    return _run_agent


def wrap_footer(orig: Callable[..., str]) -> Callable[..., str]:
    @functools.wraps(orig)
    def _hmwa_runtime_footer_line(self, agent_result, source, *args, **kwargs):
        line = orig(self, agent_result, source, *args, **kwargs)
        said = sentence(agent_result.get(_KEY)) if isinstance(agent_result, dict) else ""
        return "\n".join(x for x in (f"（{said}）" if said else "", line) if x)

    return _hmwa_runtime_footer_line


def install(gateway: Callable[[], Any]) -> None:
    try:
        from gateway.run import GatewayRunner  # noqa: PLC0415
    except ImportError:
        logger.info("P70 跳过: 不在 hermes 网关环境")
        return
    missing = [n for n in ("_run_agent", "_hmwa_runtime_footer_line") if not hasattr(GatewayRunner, n)]
    if missing:
        logger.warning("P70: 网关里少了 %s (hermes 改了?), skip —— 微信里换了模型不会说明", missing)
        return
    if getattr(GatewayRunner._run_agent, "_catfish_p70", False):
        return
    GatewayRunner._run_agent = wrap_run_agent(GatewayRunner._run_agent, gateway)
    GatewayRunner._hmwa_runtime_footer_line = wrap_footer(GatewayRunner._hmwa_runtime_footer_line)
    logger.info("P70 ✓ 微信里这一轮换过模型的, 回答末尾会说明")
