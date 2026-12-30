"""失败切换的原因: 一个上游错误归到**一类** (12/31)。

原来触发条件是一串状态码 + 关键词 (429 / 503 / "rate limit" / "upstream error" …), 门户只画得出状态码那几个
勾, 关键词藏在库里: 管理员取消 429, 上游说 "rate limit" 照样切。现在就这六类, 页面勾哪几类就按哪几类执行。

老配置里的状态码 / 关键词由 normalize() 换算 (迁移 20261231_026 也把库里的换掉), 认不出的丢掉。
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

#: 顺序 = 页面上的顺序
LABELS: dict[str, str] = {
    "rate_limit": "限流",
    "balance": "余额或额度用完",
    "upstream": "上游故障",
    "connection": "连不上",
    "timeout": "超时",
    "content": "内容审核拦截",
}
REASONS = tuple(LABELS)
#: 页面上新配备用模型时默认勾的。余额和内容审核不默认: 一个是账务问题, 自动切会把它藏起来; 一个跟内容有关
DEFAULT_REASONS = ("rate_limit", "upstream", "connection", "timeout")

_LEGACY: dict[str, str] = {
    "429": "rate_limit", "rate limit": "rate_limit",
    "402": "balance", "free tier": "balance", "insufficient balance": "balance",
    "500": "upstream", "502": "upstream", "503": "upstream", "upstream error": "upstream",
    "connection error": "connection", "connection refused": "connection",
    "504": "timeout", "408": "timeout", "timeout": "timeout",
    "content inspection": "content",
}

# 各家的原话 (都是实际见过或文档里的), 小写子串匹配
_CONTENT = ("data_inspection_failed", "datainspectionfailed", "inappropriate content",
            "content_policy_violation", "content management policy", "responsible ai policy")
# DeepSeek: Insufficient Balance (LiteLLM 把 402 报成 400, 只能靠字认) / OpenAI: insufficient_quota /
# 百炼: Arrearage、AllocationQuota.FreeTierOnly
_BALANCE = ("insufficient balance", "insufficient_balance", "insufficient quota", "insufficient_quota",
            "payment required", "arrearage", "余额不足", "欠费", "free tier", "freetieronly")
_RATE = ("rate limit", "ratelimit", "rate_limit", "too many requests", "quota", "resource_exhausted")
_TIMEOUT = ("timeout", "timed out")
_CONNECTION = ("connection error", "connection refused", "cannot connect", "connect call failed",
               "broken pipe", "apiconnectionerror", "server disconnected", "reset by peer")
_UPSTREAM = ("upstream error", "internal server error", "bad gateway", "service unavailable", "overloaded")
_STATUS_IN_TEXT = re.compile(r"(?:error code:?|status(?: code)?:?|http(?:/\d\.\d)?)\s*(\d{3})\b|^\s*(\d{3})\b")


def normalize(values: Iterable[Any] | None) -> list[str]:
    """老的状态码 / 关键词、新的原因名 → 原因名, 去重, 按固定顺序。"""
    found = set()
    for v in values or ():
        key = str(v).strip().lower()
        key = _LEGACY.get(key, key)
        if key in LABELS:
            found.add(key)
    return [r for r in REASONS if r in found]


def status_of(exc: BaseException) -> int | None:
    for attr in ("status_code", "http_status", "code"):
        v = getattr(exc, attr, None)
        if isinstance(v, int):
            return v
    v = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(v, int):
        return v
    m = _STATUS_IN_TEXT.search(str(exc).lower())
    return int(m.group(1) or m.group(2)) if m else None


def classify(exc: BaseException) -> str | None:
    """这个错误是哪一类; None = 请求本身的问题 (参数 / 鉴权), 换模型也没用。"""
    msg, status = str(exc).lower(), status_of(exc)

    def says(words: tuple[str, ...]) -> bool:
        return any(w in msg for w in words)

    if says(_CONTENT):
        return "content"
    if status == 402 or says(_BALANCE):
        return "balance"
    if status == 429 or says(_RATE):
        return "rate_limit"
    if status in (408, 504):
        return "timeout"
    if status is not None and 400 <= status < 500:
        return None   # 参数名里带 timeout 之类的字不算
    # LiteLLM 把连不上报成 InternalServerError(500, "Connection error."), 所以先看字再看 5xx
    if says(_CONNECTION):
        return "connection"
    if says(_TIMEOUT):
        return "timeout"
    if (status is not None and status >= 500) or says(_UPSTREAM):
        return "upstream"
    return None
