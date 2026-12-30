"""P70 (12/31): 微信里这一轮换过模型的, 回答末尾说一句。"""
from __future__ import annotations

import asyncio
import json
import subprocess
import types
from pathlib import Path

import pytest

import weixin_switch as ws
from test_weixin_progress import HERMES_PY, HERMES_ROOT, PLUGIN_DIR

SW = {"from": "甲", "to": "乙", "reason": "限流"}


def _src(platform):
    return types.SimpleNamespace(platform=types.SimpleNamespace(value=platform))


def _turn(monkeypatch, platform, answer):
    asked = []

    def ask(_gw, sessions, within):
        asked.append((sessions, within))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(ws, "ask", ask)

    async def orig(self, message, context_prompt, history, source, session_id, **kw):
        return {"final_response": "答", "session_id": "s2"}

    result = asyncio.run(ws.wrap_run_agent(orig, lambda: None)(None, "m", "", [], _src(platform), session_id="s1"))
    line = ws.wrap_footer(lambda self, r, s, t: "")(None, result, _src(platform), 3)
    return asked, line


def test_换过就在页脚说一句(monkeypatch):
    asked, line = _turn(monkeypatch, "weixin", SW)
    assert asked[0][0] == ["s1", "s2"] and 5 <= asked[0][1] < 10
    assert line == "（「甲」限流，本次由「乙」回答）"


def test_没换过_问不到_别的渠道都不说(monkeypatch):
    assert _turn(monkeypatch, "weixin", None)[1] == ""
    assert _turn(monkeypatch, "weixin", RuntimeError("连不上"))[1] == ""
    asked, line = _turn(monkeypatch, "telegram", SW)
    assert asked == [] and line == ""


def test_不盖掉上游自己的页脚():
    f = ws.wrap_footer(lambda self, r, s, t: "模型 x")
    assert f(None, {ws._KEY: SW}, None, 1).endswith("\n模型 x")
    assert f(None, {}, None, 1) == "模型 x"


@pytest.mark.skipif(not HERMES_PY.exists(), reason="没有带 venv 的 hermes 树")
def test_真hermes网关类上走一遍(tmp_path):
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / ".hermes"), "PATH": "/usr/bin:/bin",
           "CATFISH_HOME": str(tmp_path / ".catfish")}
    proc = subprocess.run(
        [str(HERMES_PY), str(Path(__file__).with_name("_real_hermes_weixin_switch_driver.py")),
         str(HERMES_ROOT), str(PLUGIN_DIR)], capture_output=True, text=True, timeout=120, env=env, cwd=str(tmp_path))
    rows = [json.loads(x) for x in proc.stdout.splitlines() if x.startswith("{")]
    bad = [r for r in rows if not r["ok"]]
    assert len(rows) == 5 and not bad and proc.returncode == 0, f"{bad}\n{len(rows)}\n{proc.stderr[-3000:]}"
