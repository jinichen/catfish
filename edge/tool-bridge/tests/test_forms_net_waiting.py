"""12/29 取邮筒前先问一句「有没有信」: 三处轮询合成一次请求, 没信就不取; 老中央照旧直接取。"""
from __future__ import annotations

import pytest

from catfish_tool_bridge import forms_net, mailbox_crypto

ALL = (forms_net.FORM_KINDS, forms_net.TASK_KINDS, forms_net.ROOM_KINDS)


class Central:
    def __init__(self):
        self.calls: list[str] = []
        self.waiting: set[str] = set()
        self.old = False
        self.down = False

    def call(self, method, path, *, params=None, body=None, source=None):
        if path == forms_net.WAITING_PATH:
            self.calls.append("waiting")
            if self.old:
                return 404, {"detail": "Not Found"}
            if self.down:
                return 503, {"detail": "邮筒暂不可用"}
            return 200, {"kinds": sorted(self.waiting)}
        self.calls.append(params["kinds"].split(",")[0].split("_")[0])
        return 200, {"messages": []}


@pytest.fixture()
def central(monkeypatch):
    c = Central()
    monkeypatch.setattr(forms_net, "_client_call", c.call)
    monkeypatch.setattr(forms_net, "me", lambda: "a@example-corp.cn")
    monkeypatch.setattr(mailbox_crypto, "ensure_registered", lambda: None)
    forms_net._waiting.clear()
    forms_net._waiting_unsupported.clear()
    yield c
    forms_net._waiting.clear()
    forms_net._waiting_unsupported.clear()


def test_没信_三处一共只问一次(central):
    for kinds in ALL:
        assert forms_net.take(kinds) == []
    assert central.calls == ["waiting"]


def test_有群消息_只取群聊那一种(central):
    central.waiting = {"room_msg"}
    for kinds in ALL:
        forms_net.take(kinds)
    assert central.calls == ["waiting", "room"]


def test_取过了_同一次答案不再重复取(central):
    central.waiting = {"room_msg"}
    forms_net.take(forms_net.ROOM_KINDS)
    forms_net.take(forms_net.ROOM_KINDS)
    assert central.calls == ["waiting", "room"]


def test_过了几秒重新问_开着群时每三秒都能收到(central, monkeypatch):
    forms_net.take(forms_net.ROOM_KINDS)
    central.waiting = {"room_msg"}
    key = next(iter(forms_net._waiting))
    asked, have = forms_net._waiting[key]
    forms_net._waiting[key] = (asked - forms_net.WAITING_FRESH_SECONDS, have)
    forms_net.take(forms_net.ROOM_KINDS)
    assert central.calls == ["waiting", "waiting", "room"]


def test_老中央没有这个接口_直接取_不每次都试(central):
    central.old = True
    for kinds in ALL:
        forms_net.take(kinds)
    assert central.calls == ["waiting", "form", "task", "room"]


def test_问不出来就照旧取(central):
    central.down = True
    forms_net.take(forms_net.FORM_KINDS)
    assert central.calls == ["waiting", "form"]


def test_换了人不用上一个人的答案(central, monkeypatch):
    forms_net.take(forms_net.FORM_KINDS)
    monkeypatch.setattr(forms_net, "me", lambda: "b@example-corp.cn")
    forms_net.take(forms_net.FORM_KINDS)
    assert central.calls == ["waiting", "waiting"]
