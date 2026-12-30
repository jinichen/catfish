"""失败切换 (12/31 重做): 原因归类 / 哪些备用能用 / 换的顺序 / 断线重试。"""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from catfish_gateway.fallback import Needs, SwitchTrace, with_fallback
from catfish_gateway.fallback_reasons import DEFAULT_REASONS, REASONS, classify, normalize


class Err(Exception):
    def __init__(self, msg="", status=None):
        super().__init__(msg)
        if status is not None:
            self.status_code = status


def _model(name, *, mode="chat", tier="public", key=True, fallback=None, vision=True, tools=True,
           window=None, tpm=None):
    return SimpleNamespace(
        name=name, mode=mode, tier=tier, fallback=fallback, supports_vision=vision, supports_tool_use=tools,
        context_window=window, max_output_tokens=None,
        rate_limits=SimpleNamespace(tpm=tpm) if tpm else None,
        upstream=SimpleNamespace(api_key_env=f"{name}_KEY", is_available=key, model=f"openai/{name}"),
    )


def _fb(chain, on_errors=REASONS):
    return SimpleNamespace(chain=chain, on_errors=list(on_errors))


def _config(*models, auto_fallback=True):
    by_name = {m.name: m for m in models}
    return SimpleNamespace(models=list(models), get_model=by_name.get, auto_fallback=auto_fallback)


def _run(models, *, fail, needs=Needs(), on=True, permit=None):
    """第一个是原模型; fail = {模型名: 异常}。返 (答的人 或 异常, 真问过谁, trace)。"""
    asked, trace = [], SwitchTrace()

    async def invoke(m):
        asked.append(m.name)
        if m.name in fail:
            raise fail[m.name]
        return f"ok-{m.name}"

    try:
        result, used, _ = asyncio.run(with_fallback(
            _config(*models, auto_fallback=on), models[0], invoke, needs, permit=permit, trace=trace))
        assert result == f"ok-{used.name}"
        return used.name, asked, trace
    except Exception as e:  # noqa: BLE001
        return e, asked, trace


# ── 原因归类: 用的都是真实见过的报文 ────────────────────────────────────────


@pytest.mark.parametrize("exc, want", [
    (Err("Error code: 429 - quota exhausted"), "rate_limit"),
    (Err("litellm.RateLimitError: RateLimitError: DashScope - 您的账户已达到速率限制", 429), "rate_limit"),
    (Err("Error code: 429 - You exceeded your current quota", 429), "rate_limit"),
    # LiteLLM 把 DeepSeek 的 402 报成 400
    (Err('litellm.BadRequestError: DeepseekException - {"error":{"message":"Insufficient Balance"}}', 400), "balance"),
    (Err("insufficient_quota", 429), "balance"),
    (Err("402 Payment Required"), "balance"),
    (Err("Arrearage: account in debt", 400), "balance"),
    (Err("账户余额不足, 请充值", 400), "balance"),
    (Err("当前账号已欠费", 400), "balance"),
    (Err("AllocationQuota.FreeTierOnly", 403), "balance"),
    (Err("litellm.InternalServerError: OpenAIException - Internal Server Error", 500), "upstream"),
    (Err("bad gateway", 502), "upstream"),
    (Err("Service Unavailable", 503), "upstream"),
    # LiteLLM 把连不上报成 500, 不能归到上游故障
    (Err("litellm.InternalServerError: InternalServerError: OpenAIException - Connection error.", 500), "connection"),
    (Err("Cannot connect to host x:443 ssl:default"), "connection"),
    (Err("Server disconnected"), "connection"),
    (Err("litellm.Timeout: Request timed out.", 408), "timeout"),
    (Err("gateway", 504), "timeout"),
    (Err('{"error":{"code":"data_inspection_failed","message":"Input text data may contain inappropriate content."}}',
         400), "content"),
    # 请求本身的问题: 换模型也没用
    (Err("Invalid parameter: timeout must be positive", 400), None),
    (Err("Incorrect API key provided", 401), None),
    (Err("model not found", 404), None),
    (Err("max_tokens 5000 is too large"), None),
    (ValueError("list index out of range"), None),
])
def test_归类(exc, want):
    assert classify(exc) == want


def test_状态码在_response_上也认得():
    e = Exception("x")
    e.response = SimpleNamespace(status_code=429)
    assert classify(e) == "rate_limit"


def test_老配置换算成原因名():
    old = [429, 500, 502, 503, 504, "timeout", "connection error", "connection refused", "rate limit",
           "free tier", "upstream error", "content inspection", "乱写的"]
    assert normalize(old) == ["rate_limit", "balance", "upstream", "connection", "timeout", "content"]
    assert normalize(["upstream", "rate_limit", "upstream"]) == ["rate_limit", "upstream"]
    assert normalize(None) == []


def test_默认不替人勾余额和内容审核():
    assert "balance" not in DEFAULT_REASONS and "content" not in DEFAULT_REASONS


# ── 切不切 ────────────────────────────────────────────────────────────────


RATE = Err("rate limit", 429)


def test_总开关关着就不切():
    got, asked, trace = _run([_model("a", fallback=_fb(["b"])), _model("b")], fail={"a": RATE}, on=False)
    assert got is RATE and asked == ["a"] and trace.reason == ""


def test_环境变量不再能打开它(monkeypatch):
    monkeypatch.setenv("CATFISH_AUTO_FALLBACK", "1")
    got, asked, _ = _run([_model("a", fallback=_fb(["b"])), _model("b")], fail={"a": RATE}, on=False)
    assert got is RATE and asked == ["a"]


def test_勾了的原因才切():
    a = _model("a", fallback=_fb(["b"], ["timeout"]))
    assert _run([a, _model("b")], fail={"a": RATE})[0] is RATE
    assert _run([a, _model("b")], fail={"a": Err("x", 504)})[0] == "b"


def test_换成功了记下谁答的():
    got, asked, trace = _run([_model("a", fallback=_fb(["b", "c"])), _model("b"), _model("c")],
                             fail={"a": RATE, "b": Err("x", 503)})
    assert got == "c" and asked == ["a", "b", "c"]
    assert (trace.reason, trace.used) == ("rate_limit", "c")
    assert [s["model"] for s in trace.steps] == ["b", "c"]


def test_备用报参数错也接着试下一个():
    got, *_ = _run([_model("a", fallback=_fb(["b", "c"])), _model("b"), _model("c")],
                   fail={"a": RATE, "b": Err("schema bad", 400)})
    assert got == "c"


def test_最多试两个():
    ms = [_model("a", fallback=_fb(["b", "c", "d"])), _model("b"), _model("c"), _model("d")]
    got, asked, _ = _run(ms, fail={"a": RATE, "b": RATE, "c": RATE})
    assert got is RATE and asked == ["a", "b", "c"]


def test_都不行报原来那个模型的错():
    other = Err("b 的错", 503)
    got, _, trace = _run([_model("a", fallback=_fb(["b"])), _model("b")], fail={"a": RATE, "b": other})
    assert got is RATE
    assert trace.used == "" and trace.steps[0]["result"].startswith("失败")


# ── 哪些备用不能用 ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("backup, needs, why", [
    (dict(tier="public"), Needs(), "公网"),
    (dict(tier="private", key=False), Needs(), "API key"),
    (dict(tier="private", mode="embedding"), Needs(), "用途"),
    (dict(tier="private", vision=False), Needs(images=True), "图片"),
    (dict(tier="private", tools=False), Needs(tools=True), "工具"),
    (dict(tier="private", window=8000), Needs(prompt_tokens=20000), "装不下"),
    (dict(tier="private", tpm=8000), Needs(prompt_tokens=20000), "限额"),
])
def test_接不住的跳过_轮到下一个(backup, needs, why):
    a = _model("a", tier="private", fallback=_fb(["b", "c"]))
    got, asked, trace = _run([a, _model("b", **backup), _model("c", tier="private")], fail={"a": RATE}, needs=needs)
    assert got == "c" and asked == ["a", "c"]
    assert why in trace.steps[0]["result"]


def test_内网绝不切到公网():
    a = _model("a", tier="private", fallback=_fb(["b"]))
    for exc in (RATE, Err("x", 500), Err("Connection error.", 500), Err("x", 504)):
        got, asked, _ = _run([a, _model("b", tier="public")], fail={"a": exc})
        assert got is exc and "b" not in asked


def test_归属不明的当内网():
    a = _model("a", fallback=_fb(["b"]))
    del a.tier
    assert _run([a, _model("b", tier="public")], fail={"a": RATE})[0] is RATE


def test_公网可以切到内网():
    a = _model("a", tier="public", fallback=_fb(["b"]))
    assert _run([a, _model("b", tier="private")], fail={"a": RATE})[0] == "b"


def test_没权限或额度用完的跳过():
    async def permit(m):
        return "这位员工没有它的使用权限" if m.name == "b" else None

    ms = [_model("a", fallback=_fb(["b", "c"])), _model("b"), _model("c")]
    got, asked, trace = _run(ms, fail={"a": RATE}, permit=permit)
    assert got == "c" and asked == ["a", "c"] and "权限" in trace.steps[0]["result"]


def test_不存在的和选了自己的跳过():
    got, asked, _ = _run([_model("a", fallback=_fb(["a", "没有这个"]))], fail={"a": RATE})
    assert got is RATE and asked == ["a"]


def test_失败时调用方拿得到试过谁(caplog):
    """失败是抛异常的, 返回值到不了 —— 只能靠 attempts_out 原地填。"""
    a, b, got = _model("a", fallback=_fb(["b"])), _model("b"), []

    async def boom(_m):
        raise RATE

    with caplog.at_level(logging.ERROR), pytest.raises(Err):
        asyncio.run(with_fallback(_config(a, b), a, boom, attempts_out=got))
    assert got == ["a=err:Err", "b=err:Err"]
    assert "失败切换没成" in caplog.text


# ── 6/2 BL-TRANSIENT-NETWORK-RETRY (林舟 6/2 下午 audit) ────────────────────


from catfish_gateway.fallback import (
    _call_with_transient_retry,
    _is_transient_network_error,
)


class FakeServerDisconnected(Exception):
    """模拟 aiohttp.client_exceptions.ServerDisconnectedError (类名匹配)."""
    pass
FakeServerDisconnected.__name__ = "ServerDisconnectedError"


class FakeConnectionReset(Exception):
    pass
FakeConnectionReset.__name__ = "ConnectionResetError"


class FakeLitellmInternal(Exception):
    """模拟 litellm.InternalServerError, 消息含 'Connection error' (林舟 6/2 log 真错).

    litellm 把网络层错包装成 InternalServerError + 字符串, 类型层抓不到, 必须看消息.
    """
    pass


class FakeUnrelated400(Exception):
    """模拟业务错 (e.g. schema 错 400), 不该被 transient retry."""
    status_code = 400


def test_transient_detect_class_name() -> None:
    """类名匹配: ServerDisconnectedError / ConnectionResetError 真识别."""
    assert _is_transient_network_error(FakeServerDisconnected("idle gone")) is True
    assert _is_transient_network_error(FakeConnectionReset("[Errno 54]")) is True


def test_transient_detect_message_substring() -> None:
    """消息层 fallback — litellm 包装的 'Connection error' 字符串 (6/2 林舟 log 真错)."""
    e = FakeLitellmInternal(
        "litellm.InternalServerError: InternalServerError: OpenAIException - Connection error."
    )
    assert _is_transient_network_error(e) is True

    e2 = Exception("Server disconnected while reading")
    assert _is_transient_network_error(e2) is True

    e3 = Exception("[Errno 54] Connection reset by peer")
    assert _is_transient_network_error(e3) is True


def test_transient_detect_cause_chain() -> None:
    """嵌套异常链 — litellm 套 openai 套 httpx 套 aiohttp, 最内层才是 transient."""
    inner = FakeServerDisconnected("aiohttp keep-alive idle")
    middle = Exception("httpx ReadError wrap")
    outer = Exception("litellm wrap")
    try:
        try:
            try:
                raise inner
            except Exception as e1:
                raise middle from e1
        except Exception as e2:
            raise outer from e2
    except Exception as final_exc:
        assert _is_transient_network_error(final_exc) is True


def test_transient_does_not_match_business_errors() -> None:
    """业务错 (4xx/429/500) 不该被识别为 transient."""
    assert _is_transient_network_error(FakeUnrelated400("schema bad")) is False
    assert _is_transient_network_error(Err("rate limited", 429)) is False
    assert _is_transient_network_error(Exception("API error 503")) is False
    assert _is_transient_network_error(Exception("Bad request - missing field")) is False


def test_call_with_transient_retry_succeeds_on_second_attempt() -> None:
    """模拟林舟 6/2 真场景: 第一次 transient, 第二次新连接好."""
    m = _model("private-main")
    attempts = []

    async def invoke(model):
        attempts.append(model.name)
        if len(attempts) == 1:
            raise FakeServerDisconnected("keep-alive idle gone")
        return "ok"

    result = asyncio.run(_call_with_transient_retry(invoke, m))
    assert result == "ok"
    assert len(attempts) == 2  # 重试了 1 次


def test_call_with_transient_retry_does_not_retry_business_error() -> None:
    """业务错 (e.g. 400 schema 错) 不该 retry, 第一次抛立即上去."""
    m = _model("private-main")
    attempts = []

    async def invoke(model):
        attempts.append(model.name)
        raise FakeUnrelated400("schema bad")

    with pytest.raises(FakeUnrelated400):
        asyncio.run(_call_with_transient_retry(invoke, m))
    assert len(attempts) == 1  # 没重试


def test_call_with_transient_retry_second_failure_propagates() -> None:
    """第二次仍 transient → 抛上去 (说明真上游挂了, 不只是残连)."""
    m = _model("private-main")
    attempts = []

    async def invoke(model):
        attempts.append(model.name)
        raise FakeServerDisconnected("really down")

    with pytest.raises(FakeServerDisconnected):
        asyncio.run(_call_with_transient_retry(invoke, m))
    assert len(attempts) == 2  # 重试了 1 次, 仍失败


def test_with_fallback_transient_retry_saves_primary() -> None:
    """end-to-end: with_fallback 看到 primary transient retry 成功 → 不走 chain.

    林舟 6/2 真场景: catfish-private-main 第一次 ServerDisconnectedError, 第二次 OK
    → 不该切到公网 fallback (虽然 chain 配了但不需要).
    """
    a = _model("a", fallback=_fb(["b"]))
    b = _model("b")
    cfg = _config(a, b, auto_fallback=True)
    attempts = []

    async def invoke(m):
        attempts.append(m.name)
        if m.name == "a" and len(attempts) == 1:
            raise FakeServerDisconnected("idle")
        return f"served by {m.name}"

    result, used, _hops = asyncio.run(with_fallback(cfg, a, invoke))
    assert used.name == "a"   # primary 成功 (第二次), 没切到 b
    assert result == "served by a"
    assert attempts == ["a", "a"]  # transient retry 真发生


def test_断线重试还不行才换模型():
    a = _model("a", fallback=_fb(["b"]))
    got, asked, _ = _run([a, _model("b")], fail={"a": FakeServerDisconnected("Server disconnected")})
    assert got == "b" and asked == ["a", "a", "b"]
