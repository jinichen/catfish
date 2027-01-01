"""P72 (1/2): 没发到微信的回答, 员工下次说话时补 —— 额度、中文说明、跟定时任务补发的分工。"""
from __future__ import annotations

import asyncio
import importlib.util
import types
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_held_test_{name}", PLUGIN_DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def held():
    return _load("weixin_held")


@pytest.fixture
def quota():
    return _load("weixin_quota")


def test_补旧回答时说明是中文_别的平台不动(held, quota):
    claim = held.wrap_claim(lambda p, c, **_k: [{"content": "旧回答", "marker": "Delayed"}], lambda: quota)
    assert claim("weixin", "u1") == [{"content": "旧回答", "marker": held.MARKER}]
    assert held.marker_for("## 标题\n- 一") == held.MARKER + "\n\n"      # 多行的另起一段, 标题格式才不坏
    assert claim("telegram", "u1")[0]["marker"] == "Delayed"


def test_剩余条数不多就先停_不去领(held, quota):
    asked = []
    claim = held.wrap_claim(lambda p, c, **_k: asked.append(c) or [], lambda: quota)
    quota.add("u1", quota.QUOTA - held.MIN_LEFT + 1)
    assert claim("weixin", "u1") == [] and asked == []
    quota.inbound("u1")
    claim("weixin", "u1")
    assert asked == ["u1"]


def test_员工说话_补之前就归零_补掉的几条算在这句话头上(held, quota):
    quota.add("u1", 10)

    async def orig(self, chat_id, text):
        assert quota.left(chat_id) == quota.QUOTA
        quota.add(chat_id, 3)

    asyncio.run(held.wrap_release(orig, lambda: quota)(None, "u1", "在吗"))
    quota.reset("u1")                      # 分发时的钩子: 不能把补掉的 3 条抹掉
    assert quota.left("u1") == quota.QUOTA - 3
    quota.reset("u1")                      # 下一句话照常归零
    assert quota.left("u1") == quota.QUOTA


def test_定时任务要等员工说话的不进上游队列_断线重连的照旧(held):
    queue = held.wrap_queue(lambda t, *_a: True, lambda e: "peer_must_write_first" in str(e or ""))

    def target(platform, live=None, standalone=None):
        return types.SimpleNamespace(platform_name=platform, live_error=live, standalone_error=standalone)

    assert queue(target("weixin", live="peer_must_write_first: x"), "c", [], []) is False
    assert queue(target("weixin", standalone="peer_must_write_first: x"), "c", [], []) is False
    assert queue(target("weixin", live="send_path_degraded"), "c", [], []) is True
    assert queue(target("qq", live="peer_must_write_first: x"), "c", [], []) is True
