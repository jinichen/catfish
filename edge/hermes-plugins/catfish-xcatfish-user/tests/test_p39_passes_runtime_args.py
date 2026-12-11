"""P39 包着的 `gateway.run._resolve_runtime_agent_kwargs` 要把调用方的参数原样转过去。

hermes v1.0.1 (12/11) 起, 网关在「会话 /model 覆盖没带 provider」或「频道配了模型」时调
`_resolve_runtime_agent_kwargs(target)`; P39 的包装原来是无参函数, 那条路会直接 TypeError
(微信员工一换模型就整轮失败)。全量测试和真网关对照都没走到那条路, 是按函数体 diff 查出来的。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_DIR))

import plugin_codex_session as pcs  # noqa: E402


class _NoPicker:
    @staticmethod
    def read_picker_model() -> str:
        return ""


@pytest.fixture()
def fake_gateway_run(monkeypatch):
    calls: list[tuple[tuple, dict]] = []

    def original(target_model=None):
        calls.append(((target_model,), {}))
        return {"provider": "custom", "model": target_model}

    run = types.ModuleType("gateway.run")
    run._resolve_runtime_agent_kwargs = original
    run._load_gateway_config = lambda: {"model": {"provider": "custom", "default": "catfish-auto"}}
    gateway = types.ModuleType("gateway")
    gateway.run = run
    monkeypatch.setitem(sys.modules, "gateway", gateway)
    monkeypatch.setitem(sys.modules, "gateway.run", run)
    # P39 后半段还包 agent.codex_runtime 的 Codex 回合; CI 没装 Hermes, 给个假的
    codex_runtime = types.ModuleType("agent.codex_runtime")
    codex_runtime.run_codex_app_server_turn = lambda agent, *a, **k: None
    codex_runtime.make_codex_app_server_event_bridge = lambda agent: None
    agent = types.ModuleType("agent")
    agent.codex_runtime = codex_runtime
    monkeypatch.setitem(sys.modules, "agent", agent)
    monkeypatch.setitem(sys.modules, "agent.codex_runtime", codex_runtime)
    monkeypatch.setattr(pcs, "model_authority", _NoPicker())
    pcs._patch_p39_codex_app_server_auth_bypass()
    assert getattr(run._resolve_runtime_agent_kwargs, "_catfish_p39_patched", False)
    return run, calls


def test_无参调用照旧(fake_gateway_run):
    run, calls = fake_gateway_run
    assert run._resolve_runtime_agent_kwargs() == {"provider": "custom", "model": None}
    assert calls == [((None,), {})]


def test_位置传_target_model_原样转给原函数(fake_gateway_run):
    run, calls = fake_gateway_run
    assert run._resolve_runtime_agent_kwargs("qwen-plus")["model"] == "qwen-plus"
    assert calls == [(("qwen-plus",), {})]


def test_关键字传_target_model_原样转给原函数(fake_gateway_run):
    run, calls = fake_gateway_run
    assert run._resolve_runtime_agent_kwargs(target_model="deepseek-v4")["model"] == "deepseek-v4"


def test_读配置失败时也带着参数走原路径(fake_gateway_run, monkeypatch):
    run, calls = fake_gateway_run

    def boom():
        raise OSError("config.yaml 读不了")

    monkeypatch.setattr(run, "_load_gateway_config", boom)
    assert run._resolve_runtime_agent_kwargs("qwen-plus")["model"] == "qwen-plus"
