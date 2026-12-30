"""失败切换: 模型出错时按管理员配的顺序换备用模型 (12/31 重做)。

规则 (页面 /admin/models 上写的就是这些, 改这里要跟着改那边):
  · 总开关在门户上, 默认关 (gateway_config_meta.auto_fallback)。关着 = 出错直接告诉员工, 由员工自己换模型。
  · 每个模型勾哪几类原因、按顺序换哪几个备用 (最多 MAX_BACKUPS 个)。原因见 fallback_reasons.py。
  · **内网模型永远不切到公网** —— 写死的, 没有配置能打开: 内网的内容不能因为一次故障就发出公司。
  · 备用模型接不住这次请求的跳过: 没配 key / 不能看图 / 不能用工具 / 装不下 / 这位员工没权限或额度用完。
  · 只在还没开始回答时切。已经吐了字的不切, 免得一段话由两个模型拼起来。
  · 备用的也不行, 报**原来那个模型**的错: 员工选的是它。每一步在切换记录里查得到。

同一个模型断线后新建连接再试一次 (_call_with_transient_retry) 不是换模型, 总开关关着也照做。
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .config import Config, ModelConfig
from .fallback_reasons import classify, normalize

logger = logging.getLogger("catfish.gateway.fallback")

#: 最多试几个备用模型。每多一个, 员工就多等一次; 门户上也只让加这么多
MAX_BACKUPS = 2


@dataclass(frozen=True)
class Needs:
    """这次请求要备用模型具备什么。"""

    images: bool = False
    tools: bool = False
    prompt_tokens: int = 0


@dataclass
class SwitchTrace:
    """一次切换的经过, 给切换记录和员工提示用。reason 为空 = 没走到切换这一步。"""

    reason: str = ""
    used: str = ""                                        # 最后是谁答的; 空 = 都没成
    steps: list[dict[str, str]] = field(default_factory=list)   # [{model, result}]


#: 问「这位员工能不能用这个模型」: 不能就返原因, 能就返 None
Permit = Callable[[ModelConfig], Awaitable[str | None]]


def estimate_prompt_tokens(
    messages: list[dict] | None,
    model: str | None = None,
    tools: list[dict] | None = None,
) -> int:
    """估 prompt tokens, 再乘上按上游真实用量学到的系数 (10/23, token_calibration)。

    通用分词器对内网 Qwen 的中文高估 1.6 倍 —— 不校准的话「装不下」误报、回复额度被砍。
    要回填真实用量的地方 (chat_runtime) 用 estimate_prompt_tokens_raw 拿未校准的数。
    """
    from .token_calibration import apply  # noqa: PLC0415

    return apply(model, estimate_prompt_tokens_raw(messages, model=model, tools=tools))


def estimate_prompt_tokens_raw(
    messages: list[dict] | None,
    model: str | None = None,
    tools: list[dict] | None = None,
) -> int:
    """估 prompt tokens (未校准). 给「装不装得下」+ dynamic max_tokens 用.

    历史演进:
      char/2 (5/14): Llama 中文低估 76% (39K 估 / 69K 真)
      LiteLLM token_counter (5/15 林舟 '硬编码偷懒'): 准估 messages, Llama 39K → 42K
        但仍低估 40%, 因为 LiteLLM `token_counter(messages)` 只算 messages,
        不算 chat completion body 的 `tools` field. 上游 (OpenAI/NVIDIA 等)
        算 prompt 时把 tools schema 也当 input — 这是漏估的根本原因.
      BL-TOOLS-IN-ESTIMATE (5/15 22:00 林舟 'NVIDIA 还撞 ContextWindowExceeded'):
        把 tools schema 也算进 prompt 估算. 50 个 tool * 平均 200 token/tool ≈ 10K.

    Args:
        messages: chat messages 数组 (含 content / tool_calls / multipart)
        model:    LiteLLM 完整 model 名. None → 用 char/2 兜底.
        tools:    OpenAI 风格 tools 数组 (function schemas). 加进 prompt 估算.

    image_url 仍不算 (固定开销, vision 模型 token 由上游真实算).
    """
    if not messages and not tools:
        return 0

    # ── messages 部分 ──
    messages_tokens = 0
    if messages:
        if model:
            try:
                import litellm  # noqa: PLC0415

                count = litellm.token_counter(model=model, messages=messages)
                if isinstance(count, int) and count > 0:
                    messages_tokens = count
            except Exception as e:  # noqa: BLE001
                logger.debug(
                    "estimate_prompt_tokens: LiteLLM token_counter model=%s 失败 (%s), "
                    "fallback char/2 估算",
                    model, e,
                )

        if messages_tokens == 0:
            # Fallback: char/2 粗估
            total_chars = 0
            for m in messages:
                c = m.get("content")
                if isinstance(c, str):
                    total_chars += len(c)
                elif isinstance(c, list):
                    for part in c:
                        if isinstance(part, dict) and part.get("type") == "text":
                            total_chars += len(part.get("text", ""))
                tcs = m.get("tool_calls") or []
                for tc in tcs:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        total_chars += len(args)
            messages_tokens = total_chars // 2

    # ── tools 部分 (BL-TOOLS-IN-ESTIMATE) ──
    # 上游算 prompt 时把 tools schema 也算 input. 50 tools * 200 token ≈ 10K.
    # tools schema 是 JSON, 偏 4 char/token (相对 char/2 中英混更准).
    # 不调 LiteLLM token_counter 因为它不接 tools, 自己算字符数即可.
    tools_tokens = 0
    if tools:
        try:
            import json as _json  # noqa: PLC0415

            tools_json = _json.dumps(tools, ensure_ascii=False)
            tools_tokens = len(tools_json) // 4  # JSON ~4 char/token
        except Exception as e:  # noqa: BLE001
            logger.debug("estimate_prompt_tokens: tools 序列化失败 (%s), 跳过", e)

    return messages_tokens + tools_tokens


def pair_problem(primary: ModelConfig, backup: ModelConfig | None, name: str) -> str | None:
    """这一对能不能配 (跟具体请求无关)。保存时拦、运行时跳过、门户上提示, 都用这一份。"""
    if name == primary.name:
        return "不能选自己"
    if backup is None:
        return "这个模型不存在"
    if backup.mode != primary.mode:
        return "用途不同"
    # 认不出归属的当内网: 宁可不切
    if getattr(primary, "tier", "private") != "public" and getattr(backup, "tier", "private") == "public":
        return "内网模型不能切到公网"
    return None


def cannot_serve(backup: ModelConfig, needs: Needs) -> str | None:
    """备用模型接不接得住这次请求; 接不住返原因。"""
    from .context_preflight import remaining_output_tokens, MIN_USEFUL_OUTPUT  # noqa: PLC0415

    if not backup.upstream.is_available:
        return "没配 API key"
    if needs.images and not getattr(backup, "supports_vision", False):
        return "不支持图片"
    if needs.tools and not getattr(backup, "supports_tool_use", False):
        return "不支持工具"
    if needs.prompt_tokens > 0:
        left = remaining_output_tokens(needs.prompt_tokens, backup)
        if left is not None and left < MIN_USEFUL_OUTPUT:
            return "装不下这次的内容"
        tpm = getattr(getattr(backup, "rate_limits", None), "tpm", None)
        if tpm and needs.prompt_tokens > tpm * 0.9:
            return "超过它每分钟的限额"
    return None


def switch_enabled(config: Config) -> bool:
    return bool(getattr(config, "auto_fallback", False))


# ── 6/2 BL-TRANSIENT-NETWORK-RETRY (林舟 6/2 下午 audit) ────────────────────
#
# 现象 (林舟 log): "每次成功一轮回答, 下一轮就会出错, 再发就正常"
#
# 真 root cause (代码层):
# 1. app.py:1809 `num_retries: 0` — LiteLLM 不重试, 为防业务错被静默吞
# 2. 失败切换默认关 — 业务错直抛
# 3. 私有 LLM 服务器 (10.10.40.102:32730) HTTP keep-alive idle timeout 关连接,
#    aiohttp pool 池里残连下次复用撞 ServerDisconnectedError / Connection reset by peer
#
# 三者叠加 → "残连第一次必撞, 直抛 502, 第二次新建连接好".
#
# 修法: 只对**已知网络层 transient 错**重试 1 次新建连接. 业务错 (4xx/5xx)
# **不动** — 跟 num_retries=0 + 失败切换默认关 的语义解耦 (那俩管业务错
# 暴露, 本 retry 管网络残连).

# 异常类名 — 类型层抓
_TRANSIENT_EXC_NAMES = (
    "ServerDisconnectedError",   # aiohttp keep-alive 残连
    "ConnectionResetError",       # OS 层 errno 54 reset
    "ClientOSError",              # aiohttp [Errno 54]
    "ConnectError",               # httpx 包装
    "ReadError",                  # httpx 读时断
    "APIConnectionError",         # openai 包装
)

# 异常消息子串 — litellm 把网络错包成 InternalServerError("OpenAIException - Connection error.")
# 这种 case 类型层抓不到 (变成 litellm.InternalServerError), 必须看消息
_TRANSIENT_MSG_SUBSTRINGS = (
    "Connection error",
    "Server disconnected",
    "reset by peer",
)


def _is_transient_network_error(exc: BaseException) -> bool:
    """检测 HTTP keep-alive idle 残连这类网络层 transient 错.

    跟上游业务错 (400/429/503) 不同 — 业务错重发同样错, 应该走 fallback chain.
    transient 错 client 重新建连接即恢复, retry 1 次省整个 fallback 链消耗.

    匹配两类:
    1. 异常类名 (含 __cause__ / __context__ 链最多 5 层): aiohttp / httpx / openai
       任一层的网络异常 — litellm 套 openai 套 httpx 套 aiohttp 多层嵌套, 最外层
       可能是 InternalServerError, 内层才是 ServerDisconnectedError.
    2. 异常消息含 "Connection error" / "Server disconnected" / "reset by peer" —
       litellm 把网络层错**字符串化**成 InternalServerError 消息, 类型层完全抓不到.
    """
    # 1. 异常链类名扫描
    cur: BaseException | None = exc
    for _ in range(5):
        if cur is None:
            break
        if type(cur).__name__ in _TRANSIENT_EXC_NAMES:
            return True
        cur = cur.__cause__ or cur.__context__
    # 2. 消息层 fallback (litellm 包装的字符串模式)
    msg = str(exc)
    return any(s in msg for s in _TRANSIENT_MSG_SUBSTRINGS)


# 12/21: 后台调用 (定时任务) 连不上时多等一会儿再试同一个模型 (不是换模型兜底)。
# 本机网关早上常撞 DNS / 网络抖, 立刻重试 1 次还是失败, 定时任务就整个失败了 ——
# hermes 自己的「连不上 5/15/30 分钟后重跑」只认网络类异常, 我们回的是 HTTP 错误, 它不认。
# 合计约 95 秒, 低于 hermes 流式「没字节就判卡住」的 180 秒。员工在对话里等的请求不走这条。
_PATIENT_NETWORK_DELAYS = (5.0, 15.0, 30.0, 45.0)


def is_background_source(source: str | None) -> bool:
    """X-Catfish-Source 是后台调用 (hermes 定时任务)。"""
    return (source or "").strip().startswith("hermes:cron")


async def _call_with_transient_retry(invoke_one, model: ModelConfig, patient: bool = False):
    """对 invoke_one(model) 加 1 次 transient 重试 — 6/2 BL-TRANSIENT-NETWORK-RETRY.

    设计:
    - 只重试**已知网络层 transient** (类名 + 消息双匹配), 业务错原样抛
    - 重试 1 次足够 (残连第二次新建必好), 不指数退避 (transient 错 ~ms 级恢复)
    - 第二次失败说明真上游挂了, 抛给 caller (with_fallback) 决定是否切链
    - aiohttp/httpx connector 看到 ServerDisconnectedError 自动 evict 死连接,
      下次 acquire 新建 — 所以第二次调用必然是 fresh socket
    """
    try:
        return await invoke_one(model)
    except Exception as e:
        if not _is_transient_network_error(e):
            raise
        logger.warning(
            "BL-TRANSIENT-NETWORK-RETRY: model=%s transient %s (%s), 重试 1 次新建连接",
            model.name, type(e).__name__, str(e)[:120],
        )
        # 第 2 次 — 新连接, 残连必好. 仍失败说明真上游挂了, 抛上去让 fallback chain 决定
        try:
            return await invoke_one(model)
        except Exception as e2:
            if not (patient and _is_transient_network_error(e2)):
                raise
            last = e2
        for delay in _PATIENT_NETWORK_DELAYS:
            logger.warning(
                "后台调用连不上: model=%s %s, %.0f 秒后再试同一个模型", model.name, str(last)[:120], delay,
            )
            await asyncio.sleep(delay)
            try:
                return await invoke_one(model)
            except Exception as e3:
                if not _is_transient_network_error(e3):
                    raise
                last = e3
        raise last


async def with_fallback(
    config: Config,
    primary: ModelConfig,
    invoke_one,  # async (model: ModelConfig) -> Any
    needs: Needs = Needs(),
    attempts_out: list[str] | None = None,
    patient_network: bool = False,  # 12/21: 后台调用连不上时多等几次 (见 _PATIENT_NETWORK_DELAYS)
    permit: Permit | None = None,
    trace: SwitchTrace | None = None,
) -> tuple[Any, ModelConfig, list[str]]:
    """跑 primary, 出错按配置换备用。返回 (结果, 实际用的模型, 试过谁)。

    attempts_out / trace 传进来原地填: 失败时是抛异常的, 返回值到不了调用方, 而那时最需要知道试过谁。
    """
    attempts: list[str] = attempts_out if attempts_out is not None else []
    trace = trace if trace is not None else SwitchTrace()
    try:
        result = await _call_with_transient_retry(invoke_one, primary, patient_network)
        attempts.append(f"{primary.name}=ok")
        return result, primary, attempts
    except Exception as e:  # noqa: BLE001
        attempts.append(f"{primary.name}=err:{type(e).__name__}")
        first_error = e

    fb = primary.fallback
    if not switch_enabled(config) or not fb or not fb.chain:
        raise first_error
    reason = classify(first_error)
    if reason is None or reason not in normalize(fb.on_errors):
        logger.info("model=%s err=%s (%s) 不在勾选的原因里, 不切换",
                    primary.name, type(first_error).__name__, reason or "请求本身的问题")
        raise first_error

    trace.reason = reason
    for name in list(fb.chain)[:MAX_BACKUPS]:
        backup = config.get_model(name)
        problem = pair_problem(primary, backup, name) or cannot_serve(backup, needs)
        if problem is None and permit is not None:
            problem = await permit(backup)
        if problem:
            logger.warning("失败切换跳过 %s: %s (原模型 %s)", name, problem, primary.name)
            trace.steps.append({"model": name, "result": f"跳过: {problem}"})
            continue
        try:
            result = await _call_with_transient_retry(invoke_one, backup, patient_network)
        except Exception as e:  # noqa: BLE001
            attempts.append(f"{name}=err:{type(e).__name__}")
            logger.warning("失败切换: 备用 %s 也失败了 (%s)", name, str(e)[:200])
            trace.steps.append({"model": name, "result": f"失败: {str(e)[:200]}"})
            continue
        attempts.append(f"{name}=ok")
        trace.steps.append({"model": name, "result": "ok"})
        trace.used = name
        logger.info("失败切换: %s → %s (原因 %s)", primary.name, name, reason)
        return result, backup, attempts

    logger.error("失败切换没成: %s 的备用都用不上。attempts=%s", primary.name, " -> ".join(attempts))
    raise first_error
