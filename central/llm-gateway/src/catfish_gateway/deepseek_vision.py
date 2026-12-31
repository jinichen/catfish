"""发给 DeepSeek 的图片不能在半路丢掉。

12/31 实测: `deepseek/` 前缀的模型收不到图。litellm (1.103.10) 的 DeepSeek 适配器
先把每条消息的 content 数组压成纯文字 (`_transform_messages` 里的
handle_messages_with_content_list_to_str_conversion), 图片一声不响就没了, 模型照样
编一个答案 —— 红底写着 7391 的图, 它答「绿色, 数字 6」。同一个接口走 `openai/`
就看得见, 说明 DeepSeek 自己的 API 是收图的。

所以**带图的那一次**改走 openai/ (同一个地址、同一把 key), 不带图的照旧。放在代码里而不是
只改出厂配置: 管理员在门户里手填 `deepseek/xxx` 也会中招, 已经装好的客户配置在库里也改不到。

换了适配器, 原来由它代劳的几件事要自己补上: 思考开关 / 纯文字数组压平 / 默认地址。
"""
from __future__ import annotations

from typing import Any

from .multimodal_guard import has_multimodal_content

_PREFIX = "deepseek/"
_DEFAULT_BASE = "https://api.deepseek.com/v1"


def _carry_thinking(params: dict[str, Any]) -> bool:
    """顶层的 thinking / reasoning_effort 挪进 extra_body (openai/ 不认顶层的)。返回思考是否显式打开。"""
    thinking = params.pop("thinking", None)
    effort = params.pop("reasoning_effort", None)
    if thinking is None and effort not in (None, "none"):
        thinking = {"type": "enabled"}
    extra = dict(params.get("extra_body") or {})
    if isinstance(thinking, dict) and thinking.get("type"):
        extra.setdefault("thinking", {"type": thinking["type"]})
    if extra:
        params["extra_body"] = extra
    final = extra.get("thinking")
    return isinstance(final, dict) and final.get("type") == "enabled"


def _message(msg: Any, thinking_on: bool) -> Any:
    if not isinstance(msg, dict):
        return msg
    out = msg
    content = msg.get("content")
    if isinstance(content, list) and all(
        isinstance(p, dict) and p.get("type") == "text" for p in content
    ):
        out = {**out, "content": "".join(p.get("text") or "" for p in content)}
    # 思考打开时 DeepSeek 要求历史里每条 assistant 都带 reasoning_content, 没有就给一个空格
    if thinking_on and out.get("role") == "assistant" and not out.get("reasoning_content"):
        out = {**out, "reasoning_content": " "}
    return out


def apply(params: dict[str, Any]) -> bool:
    """带图且走 deepseek/ 的请求改走 openai/。改了返回 True。"""
    model = params.get("model") or ""
    if not model.lower().startswith(_PREFIX) or not has_multimodal_content(params.get("messages")):
        return False
    params["model"] = "openai/" + model[len(_PREFIX):]
    params.setdefault("api_base", _DEFAULT_BASE)
    thinking_on = _carry_thinking(params)
    params["messages"] = [_message(m, thinking_on) for m in params["messages"]]
    return True


__all__ = ["apply"]
