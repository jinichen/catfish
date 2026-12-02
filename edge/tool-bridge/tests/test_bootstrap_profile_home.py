"""专家机器人 profile 里起 tool-bridge: HERMES_HOME = <主 home>/profiles/<id>, hermes-agent 只在主 home 下。

12/02 前这种情况每次都「找不到 hermes-agent」退出, 专家机器人一直没有鲶鱼工具。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from catfish_tool_bridge import bootstrap


def _agent(root: Path) -> Path:
    root.mkdir(parents=True)
    (root / "model_tools.py").write_text("", encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.delenv("HERMES_AGENT_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "unrelated-venv"))


def test_主_home_直接找到(monkeypatch, tmp_path):
    agent = _agent(tmp_path / "hermes" / "hermes-agent")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    assert bootstrap.find_hermes_agent_path() == agent


def test_profile_里找主_home_的_hermes_agent(monkeypatch, tmp_path):
    agent = _agent(tmp_path / "hermes" / "hermes-agent")
    (tmp_path / "hermes" / "profiles" / "expert-abc").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes" / "profiles" / "expert-abc"))
    assert bootstrap.find_hermes_agent_path() == agent


def test_按起我们的_venv_找(monkeypatch, tmp_path):
    agent = _agent(tmp_path / "elsewhere" / "hermes-agent")
    monkeypatch.setattr(sys, "prefix", str(agent / "venv"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "empty-home"))
    assert bootstrap.find_hermes_agent_path() == agent


def test_哪都没有照样报清楚(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "empty-home"))
    with pytest.raises(RuntimeError, match="找不到 hermes-agent"):
        bootstrap.find_hermes_agent_path()
