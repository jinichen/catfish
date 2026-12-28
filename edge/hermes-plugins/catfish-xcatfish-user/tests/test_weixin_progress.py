"""P69: 微信里做得久的事中途说一声还在做。前面是逻辑 (假时钟), 最后在真 hermes 网关类上走一遍。"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_DIR))

import weixin_progress as wp  # noqa: E402
import weixin_quota  # noqa: E402

CHAT = "user-a@im.wechat"
HERMES_ROOT = Path(os.environ.get("HERMES_ROOT", Path.home() / ".hermes" / "hermes-agent"))
HERMES_PY = HERMES_ROOT / "venv" / "bin" / "python"


class Clock:
    def __init__(self):
        self.t = 0.0
        self.hooks = []

    def now(self):
        return self.t

    async def sleep(self, s):
        self.t += s
        for at, fn in list(self.hooks):
            if self.t >= at:
                self.hooks.remove((at, fn))
                fn()


class Harness:
    def __init__(self, monkeypatch, *, ends_at, tool="web_search", ok=True):
        weixin_quota.reset(CHAT)
        self.clock, self.sent, self.waiting, self.tool = Clock(), [], False, tool
        monkeypatch.setattr(wp, "_waiting_for_user", lambda _k: self.waiting)

        async def send(chat_id, text, metadata=None):
            self.sent.append((self.clock.t, text, metadata))
            if ok:
                weixin_quota.add(chat_id)
            return types.SimpleNamespace(success=ok, error=None if ok else "session not ready")

        adapter = types.SimpleNamespace(send=send)
        self.runner = types.SimpleNamespace(
            _should_emit_long_running_notification=lambda *_a: self.clock.t < ends_at,
            _agent_activity_summary=lambda _a: {"current_tool": self.tool},
            _delivery_adapter_for=lambda _s: adapter)
        self.ctx = types.SimpleNamespace(
            source=types.SimpleNamespace(platform="weixin", chat_type="dm", chat_id=CHAT),
            session_key="k", agent_holder=[object()], _status_thread_metadata=None)

    def run(self):
        asyncio.run(wp.run(self.runner, self.ctx, [None], weixin_quota, clock=self.clock.now, sleep=self.clock.sleep))
        return self.sent


def test_两分钟内做完的不打扰(monkeypatch):
    assert Harness(monkeypatch, ends_at=118).run() == []


def test_十一分半的任务_两分钟说第一句_之后五分钟一句(monkeypatch):
    sent = Harness(monkeypatch, ends_at=693).run()
    assert [round(t / 60) for t, *_ in sent] == [2, 7]
    assert sent[0][1] == "还在做, 已经 2 分钟了, 正在上网查资料。做好马上发你。"
    assert sent[0][2]["_interim_send"] is True  # 不能被当成最后的回答


def test_再久也只说三句_最后一句讲明不再报(monkeypatch):
    sent = Harness(monkeypatch, ends_at=7200).run()
    assert len(sent) == 3
    assert "/stop" in sent[2][1] and "/stop" not in sent[1][1]


def test_等员工点头时不说_他回了重新计时(monkeypatch):
    h = Harness(monkeypatch, ends_at=600)
    h.waiting = True
    h.clock.hooks.append((400, lambda: setattr(h, "waiting", False)))
    sent = h.run()
    assert len(sent) == 1 and sent[0][0] >= 400 + wp.FIRST_S - wp.POLL_S


def test_额度要给回答留够_不够就不说(monkeypatch):
    h = Harness(monkeypatch, ends_at=600)
    weixin_quota.add(CHAT, 4)
    assert h.run() == []


def test_三句都说了_回答还有七条可发(monkeypatch):
    Harness(monkeypatch, ends_at=7200).run()
    assert weixin_quota.left(CHAT) == 7


def test_发不出去就停_不重试(monkeypatch):
    assert len(Harness(monkeypatch, ends_at=7200, ok=False).run()) == 1


def test_模型在想的时候说最近一次在做的事(monkeypatch):
    h = Harness(monkeypatch, ends_at=200, tool="execute_code")
    h.clock.hooks.append((60, lambda: setattr(h, "tool", None)))
    assert "正在处理数据" in h.run()[0][1]


@pytest.mark.parametrize("tool,words", [
    ("mcp__catfish_tools__catfish_browser_goto", "上网查资料"), ("mcp__catfish_tools__catfish_email_search", "处理邮件"),
    ("mcp__catfish_tools__catfish_wiki_read", "查知识库"), ("write_file", "写文件"), ("skill_view", ""), (None, "")])
def test_工具名换成人话_认不出不硬说(tool, words):
    assert wp.doing(tool) == words
    text = wp.notice_text(130, tool, False)
    assert (f"正在{words}" in text) if words else ("正在" not in text)
    assert not tool or tool not in text


def test_别的渠道和群聊走原来的():
    calls = []

    async def orig(self, disp, ctx, holder):
        calls.append(ctx.source.platform)

    f = wp.make_wrapper(orig, lambda: weixin_quota)
    for platform, chat_type in (("telegram", "dm"), ("weixin", "group")):
        ctx = types.SimpleNamespace(source=types.SimpleNamespace(platform=platform, chat_type=chat_type))
        asyncio.run(f(None, None, ctx, [None]))
    assert calls == ["telegram", "weixin"]


def test_提示出错不连累任务():
    async def orig(*_a):
        raise AssertionError("微信单聊不该走原来的")

    ctx = types.SimpleNamespace(source=types.SimpleNamespace(platform="weixin", chat_type="dm"))  # 缺字段, 必出错
    assert asyncio.run(wp.make_wrapper(orig, lambda: weixin_quota)(None, None, ctx, [None])) is None


@pytest.mark.skipif(not HERMES_PY.exists(), reason="没有带 venv 的 hermes 树")
def test_真hermes网关类上走一遍(tmp_path):
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / ".hermes"), "PATH": "/usr/bin:/bin",
           "CATFISH_HOME": str(tmp_path / ".catfish")}
    proc = subprocess.run(
        [str(HERMES_PY), str(Path(__file__).with_name("_real_hermes_weixin_progress_driver.py")),
         str(HERMES_ROOT), str(PLUGIN_DIR)], capture_output=True, text=True, timeout=120, env=env, cwd=str(tmp_path))
    rows = [json.loads(x) for x in proc.stdout.splitlines() if x.startswith("{")]
    bad = [r for r in rows if not r["ok"]]
    assert len(rows) == 7 and not bad and proc.returncode == 0, f"{bad}\n{len(rows)}\n{proc.stderr[-3000:]}"
