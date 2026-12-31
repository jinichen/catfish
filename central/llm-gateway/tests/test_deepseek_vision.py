"""发给 DeepSeek 的图必须真的出现在发出去的请求里 (12/31: litellm 适配器会悄悄丢掉)。"""
import asyncio
import copy
import json
from types import SimpleNamespace

import httpx
import litellm
import pytest

from catfish_gateway.llm_params import _build_litellm_params

PNG = "data:image/png;base64,iVBORw0KGgo="
IMG = {"role": "user", "content": [
    {"type": "text", "text": "图里是什么"}, {"type": "image_url", "image_url": {"url": PNG}}]}


def _model(name="deepseek/deepseek-v4-flash-vision-exp", api_base="https://api.deepseek.com/v1", **up):
    return SimpleNamespace(
        name="m", context_window=100000, max_output_tokens=8000,
        upstream=SimpleNamespace(**{
            "model": name, "api_key": "k", "api_base": api_base, "timeout": 5, "provider": None,
            "param_overrides": {"extra_body": {"thinking": {"type": "disabled"}}},
            "param_overrides_scope": "all", **up}))


def _build(messages, model=None, **body):
    return _build_litellm_params({"model": "m", "messages": messages, **body}, model or _model())


@pytest.mark.parametrize("stream", [False, True])
def test_image_is_in_the_request_that_leaves(monkeypatch, stream):
    """不看 params, 看真正发出去的 HTTP 请求体 —— 丢图就丢在 params 之后。"""
    sent = {}

    async def fake_send(self, request, **kw):
        sent["url"], sent["body"] = str(request.url), json.loads(request.content)
        return httpx.Response(400, json={"error": {"message": "stop here"}}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", fake_send)
    with pytest.raises(Exception):  # noqa: B017, PT011
        asyncio.run(litellm.acompletion(**_build([IMG], stream=stream)))
    assert sent["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert PNG in json.dumps(sent["body"])
    assert sent["body"]["model"] == "deepseek-v4-flash-vision-exp"
    assert sent["body"]["thinking"] == {"type": "disabled"}


def test_text_only_request_is_untouched():
    p = _build([{"role": "user", "content": [{"type": "text", "text": "hi"}]}])
    assert p["model"].startswith("deepseek/")
    assert p["messages"][0]["content"] == [{"type": "text", "text": "hi"}]


def test_other_providers_are_untouched():
    p = _build([IMG], _model("openai/qwen3.8-flash", "https://dashscope.aliyuncs.com/v1", param_overrides=None))
    assert p["model"] == "openai/qwen3.8-flash"
    assert p["messages"] == [IMG]


def test_missing_api_base_goes_to_deepseek_not_openai():
    assert _build([IMG], _model(api_base=None))["api_base"] == "https://api.deepseek.com/v1"


def test_text_lists_flattened_and_caller_messages_not_mutated():
    msgs = [{"role": "system", "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}, IMG]
    before = copy.deepcopy(msgs)
    p = _build(msgs)
    assert p["messages"][0]["content"] == "ab"
    assert p["messages"][1] == IMG
    assert msgs == before


def test_thinking_switch_survives():
    history = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}, IMG]
    p = _build(history, _model(param_overrides=None), reasoning_effort="high")
    assert "reasoning_effort" not in p
    assert p["extra_body"]["thinking"] == {"type": "enabled"}
    assert p["messages"][1]["reasoning_content"] == " "
    # 管理员关了思考, 以管理员的为准
    p = _build(history, reasoning_effort="high")
    assert p["extra_body"]["thinking"] == {"type": "disabled"}
    assert "reasoning_content" not in p["messages"][1]
