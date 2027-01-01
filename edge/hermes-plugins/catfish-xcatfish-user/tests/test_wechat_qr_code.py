"""P30 (1/2): 扫码后手机上显示数字, 要在电脑上输进来 (腾讯 need_verifycode)。"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

pytest.importorskip("aiohttp")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import plugin_wechat_qr as qr  # noqa: E402


@pytest.fixture
def poll(monkeypatch):
    asked: list[str] = []
    answers: list[dict] = []
    saved: list[dict] = []

    async def api_get(_s, *, base_url, endpoint, timeout_ms):
        asked.append(endpoint)
        return answers.pop(0)

    fns = {"EP_GET_QR_STATUS": "status", "QR_TIMEOUT_MS": 1, "_api_get": api_get,
           "_make_ssl_connector": lambda: None, "save_weixin_account": lambda *_a, **k: saved.append(k)}
    monkeypatch.setattr(qr, "_weixin_compat", lambda: types.SimpleNamespace(function=fns.__getitem__))
    hc = types.ModuleType("hermes_constants")
    hc.get_hermes_home = lambda: "/nonexistent"
    monkeypatch.setitem(sys.modules, "hermes_constants", hc)
    import aiohttp
    monkeypatch.setattr(aiohttp, "ClientSession", lambda **_k: _Ctx())
    qr._wechat_qr_sessions["q1"] = {"base_url": "https://x", "created_at": 0}
    adapter = types.SimpleNamespace(_check_auth=lambda _r: None)

    def run(answer: dict, **query):
        answers[:] = [answer]
        resp = asyncio.run(qr._handle_wechat_qr_poll(adapter, types.SimpleNamespace(query={"qrcode": "q1", **query})))
        return resp.status, json.loads(resp.body)

    yield types.SimpleNamespace(run=run, asked=asked, saved=saved)
    qr._wechat_qr_sessions.pop("q1", None)


class _Ctx:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_a):
        return False


def test_要数字_输对了接着走(poll):
    assert poll.run({"status": "need_verifycode"}) == (200, {"status": "need_code", "code_rejected": False})
    assert poll.run({"status": "wait"}, verify_code="12 34") == (200, {"status": "wait"})
    assert poll.asked[-1] == "status?qrcode=q1&verify_code=1234"
    assert poll.run({"status": "scaned"}) == (200, {"status": "scaned"})     # 之后的轮询自己带着
    assert poll.asked[-1].endswith("&verify_code=1234")
    poll.run({"status": "scaned"})
    assert "verify_code" not in poll.asked[-1]                               # 认了就不再带


def test_输错了说被拒_不再带错的数字(poll):
    assert poll.run({"status": "need_verifycode"}, verify_code="9")[1] == {"status": "need_code", "code_rejected": True}
    poll.run({"status": "need_verifycode"})
    assert "verify_code" not in poll.asked[-1]


def test_数字没认之前有凭证也不算绑上(poll):
    _, body = poll.run({"status": "confirmed_but_need_verifycode", "bot_token": "t", "ilink_bot_id": "b"})
    assert body["status"] == "need_code" and poll.saved == []


@pytest.mark.parametrize(("raw", "shown"), [("binded_redirect", "already_bound"), ("verify_code_blocked", "expired")])
def test_已经绑过_错太多次(poll, raw, shown):
    assert poll.run({"status": raw})[1] == {"status": shown}
    assert "q1" not in qr._wechat_qr_sessions


def test_不是数字的不往外发(poll):
    assert poll.run({"status": "wait"}, verify_code="1&a=b")[0] == 400
    assert poll.asked == []
