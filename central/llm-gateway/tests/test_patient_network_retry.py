"""12/21 后台调用连不上时多等几次再试同一个模型; 连不上不再被说成「上游内部错误 (500)」。

现场 (本机网关 12/18 09:20): 定时任务 source=hermes:cron, DNS 解析失败被 litellm 包成
`litellm.InternalServerError: OpenAIException - Connection error.`, 立刻重试 1 次也失败,
员工看到「上游服务自己挂了」, 定时任务整个失败。
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from catfish_gateway import fallback
from catfish_gateway.errors import friendly_upstream_error
from catfish_gateway.fallback import _call_with_transient_retry, is_background_source, with_fallback

DNS_RAW = "litellm.InternalServerError: InternalServerError: OpenAIException - Connection error."


class FakeLitellm500(Exception):
    """litellm 把网络层错字符串化成 InternalServerError (类名抓不到, 靠消息)。"""


FakeLitellm500.__name__ = "InternalServerError"


class FakeBadRequest(Exception):
    status_code = 400


def _model(name="catfish-public-qwen-flash"):
    return SimpleNamespace(name=name, mode="chat", fallback=None, tier="public",
                           upstream=SimpleNamespace(api_key_env="K", is_available=True))


@pytest.fixture
def no_sleep(monkeypatch):
    slept: list[float] = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(fallback.asyncio, "sleep", fake_sleep)
    return slept


def _flaky(fail_times: int, exc_factory):
    calls: list[str] = []

    async def invoke(model):
        calls.append(model.name)
        if len(calls) <= fail_times:
            raise exc_factory()
        return "ok"

    return invoke, calls


def test_只有定时任务算后台():
    assert is_background_source("hermes:cron")
    assert is_background_source("hermes:cron:885516b0c193")
    assert not is_background_source("hermes:api_server")
    assert not is_background_source("companion")
    assert not is_background_source(None)


def test_后台调用连不上_等几次后成功(no_sleep):
    invoke, calls = _flaky(4, lambda: FakeLitellm500(DNS_RAW))
    assert asyncio.run(_call_with_transient_retry(invoke, _model(), patient=True)) == "ok"
    assert len(calls) == 5
    assert no_sleep == [5.0, 15.0, 30.0]


def test_后台调用一直连不上_最后抛出去(no_sleep):
    invoke, calls = _flaky(99, lambda: FakeLitellm500(DNS_RAW))
    with pytest.raises(FakeLitellm500):
        asyncio.run(_call_with_transient_retry(invoke, _model(), patient=True))
    assert len(calls) == 2 + len(fallback._PATIENT_NETWORK_DELAYS)
    assert sum(no_sleep) < 180  # 低于 hermes 流式没字节判卡住的 180 秒


def test_对话请求还是只重试一次(no_sleep):
    invoke, calls = _flaky(99, lambda: FakeLitellm500(DNS_RAW))
    with pytest.raises(FakeLitellm500):
        asyncio.run(_call_with_transient_retry(invoke, _model()))
    assert len(calls) == 2 and no_sleep == []


def test_业务错不等(no_sleep):
    invoke, calls = _flaky(99, lambda: FakeBadRequest("schema bad"))
    with pytest.raises(FakeBadRequest):
        asyncio.run(_call_with_transient_retry(invoke, _model(), patient=True))
    assert len(calls) == 1 and no_sleep == []


def test_等的中途变成业务错_立刻抛(no_sleep):
    seq = [FakeLitellm500(DNS_RAW), FakeLitellm500(DNS_RAW), FakeBadRequest("bad")]
    calls: list[int] = []

    async def invoke(model):
        calls.append(1)
        raise seq[min(len(calls), len(seq)) - 1]

    with pytest.raises(FakeBadRequest):
        asyncio.run(_call_with_transient_retry(invoke, _model(), patient=True))
    assert len(calls) == 3 and no_sleep == [5.0]


def test_with_fallback_透传后台标记(no_sleep):
    invoke, calls = _flaky(3, lambda: FakeLitellm500(DNS_RAW))
    config = SimpleNamespace(auto_fallback=False, max_fallback_hops=0, max_fallback_prompt_tokens=0, models={})
    result, used, attempts = asyncio.run(with_fallback(config, _model(), invoke, patient_network=True))
    assert result == "ok" and attempts == ["catfish-public-qwen-flash=ok"]


def test_连不上不再说成上游500():
    for raw in (
        DNS_RAW,
        "openai.InternalServerError: Connection error.",
        "litellm.InternalServerError: ... Cannot connect to host api.x:443 ssl:default [nodename nor servname provided, or not known]",
    ):
        msg = friendly_upstream_error(raw)
        assert "500" not in msg and "上游服务自己挂了" not in msg, msg
        assert "网络" in msg, msg
    assert "域名解析" in friendly_upstream_error("ClientConnectorDNSError: nodename nor servname provided")


def test_真的500和504不受影响():
    assert "500" in friendly_upstream_error("litellm.InternalServerError: 500 Internal Server Error from upstream")
    assert "504" in friendly_upstream_error("504 Gateway Timeout")
    assert "超时" in friendly_upstream_error("asyncio.TimeoutError: connection timed out")
