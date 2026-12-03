"""P3.5.42 (6/18 林舟) — memory_enforce pre_tool_call hook 单测.

跑法: cd edge/hermes-plugins/catfish-xcatfish-user && python3 -m pytest tests/test_memory_enforce.py -q

覆盖:
- picker chain — picker_state.json > role_resolver chat_default (P3.5.79+: 都空 → None, 不兜底)
- hook 早 return (非 memory tool / 非 add/replace / target 非 memory/user / content 空)
- **军规 fail-closed**: get_verifier_model 返 None → hook block memory write + 明确 error
- classify LLM 返不同 route 的 expected 行为 (route == target 放行 / 不匹配 block)
- classify fail-silent (LLM 调挂 → 放行)
- audit log 写入正确
- 林舟截图 4 条 content 端到端 (mock LLM 返 expected route)
"""
from __future__ import annotations

import json
import sys
import os
from pathlib import Path
from unittest import mock

import pytest

# 让 memory_enforce.py 直接可 import (跟 hermes plugin loader 同 pattern)
PLUGIN_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_DIR))

import memory_enforce  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_hermes_home(tmp_path: Path, monkeypatch):
    """12/03: 不隔离时读的是本机真的 ~/.hermes/memories/MEMORY.md —— 本机记忆写到 78% 就先被「快满了」拦下,
    test_hook_blocks_business_fact_and_points_to_wiki 在开发机上红、在 CI 上绿。"""
    home = tmp_path / ".hermes-test"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))


@pytest.fixture
def tmp_catfish(tmp_path: Path, monkeypatch):
    """临时 ~/.catfish/. env CATFISH_HOME 重定向."""
    catfish = tmp_path / ".catfish"
    catfish.mkdir()
    monkeypatch.setenv("CATFISH_HOME", str(catfish))
    return catfish


# ── picker chain 测试 ───────────────────────────────────────────


def test_picker_state_highest_priority(tmp_catfish):
    """picker_state.json 存在 → 走它."""
    (tmp_catfish / "picker_state.json").write_text(
        json.dumps({"chat_model": "catfish-private-main"}), encoding="utf-8",
    )
    assert memory_enforce.get_verifier_model() == "catfish-private-main"


def test_picker_state_empty_falls_through_p2_hit(tmp_catfish, monkeypatch):
    """picker_state.json 没 chat_model 字段 → fallback P2 role_resolver (有值 → 走)."""
    (tmp_catfish / "picker_state.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(memory_enforce, "_resolve_role_via_gateway",
                        lambda role: "catfish-role-model")
    assert memory_enforce.get_verifier_model() == "catfish-role-model"


def test_picker_state_missing_falls_through_p2_hit(tmp_catfish, monkeypatch):
    """picker_state.json 不存在 → P2 role_resolver 命中."""
    monkeypatch.setattr(memory_enforce, "_resolve_role_via_gateway",
                        lambda role: "catfish-role-model")
    assert memory_enforce.get_verifier_model() == "catfish-role-model"


# 军规 P3.5.79+ (7/22 林舟): P1 + P2 都空 → **fail-loud 返 None**, 不再硬编
# catfish-private-main 兜底. 硬编让员工无感, 掩盖真错.


def test_picker_and_role_both_empty_returns_none(tmp_catfish, monkeypatch):
    """P1 空 + P2 空 → 返 None (军规 fail-loud, 不硬编兜底)."""
    (tmp_catfish / "picker_state.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(memory_enforce, "_resolve_role_via_gateway", lambda role: "")
    assert memory_enforce.get_verifier_model() is None


def test_picker_missing_and_role_empty_returns_none(tmp_catfish, monkeypatch):
    """P1 文件不存在 + P2 空 → 返 None."""
    monkeypatch.setattr(memory_enforce, "_resolve_role_via_gateway", lambda role: "")
    assert memory_enforce.get_verifier_model() is None


def test_picker_corrupted_and_role_empty_returns_none(tmp_catfish, monkeypatch):
    """P1 损坏 + P2 空 → 返 None."""
    (tmp_catfish / "picker_state.json").write_text("not json", encoding="utf-8")
    monkeypatch.setattr(memory_enforce, "_resolve_role_via_gateway", lambda role: "")
    assert memory_enforce.get_verifier_model() is None


def test_hook_blocks_when_no_model(tmp_catfish, monkeypatch):
    """model 未解出 → hook 返 block action + 明确 error msg (fail-closed 军规)."""
    monkeypatch.setattr(memory_enforce, "get_verifier_model", lambda: None)
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory", "content": "some memory content"},
        task_id="t-nomodel",
    )
    assert result is not None
    assert result.get("action") == "block"
    msg = result.get("message", "")
    assert "verify model 未设" in msg
    assert "picker" in msg
    assert "chat_default" in msg


# ── hook 早 return 测试 (非 memory 调) ────────────────────────────


def test_hook_skip_non_memory_tool(tmp_catfish):
    assert memory_enforce.memory_enforce_hook(
        tool_name="read_file", args={"path": "/tmp/x"}, task_id="t1",
    ) is None


def test_hook_skip_non_add_replace_action(tmp_catfish):
    assert memory_enforce.memory_enforce_hook(
        tool_name="memory", args={"action": "remove", "old_text": "x"}, task_id="t1",
    ) is None


def test_hook_skip_invalid_target(tmp_catfish):
    assert memory_enforce.memory_enforce_hook(
        tool_name="memory", args={"action": "add", "target": "foo", "content": "x"},
        task_id="t1",
    ) is None


def test_hook_skip_empty_content(tmp_catfish):
    assert memory_enforce.memory_enforce_hook(
        tool_name="memory", args={"action": "add", "target": "memory", "content": ""},
        task_id="t1",
    ) is None


def test_hook_skip_non_dict_args(tmp_catfish):
    assert memory_enforce.memory_enforce_hook(
        tool_name="memory", args=None, task_id="t1",
    ) is None


# ── classify mock — 端到端行为 ───────────────────────────────────


def _mock_classify(route: str, reason: str = "test reason", confidence: float = 0.9):
    """返一个 mock 给 _classify_memory_route."""
    return lambda content, model: {
        "route": route, "reason": reason, "confidence": confidence,
    }


def test_hook_allow_when_route_matches_target(tmp_catfish, monkeypatch):
    """LLM 判定 route=memory + target=memory → 放行."""
    monkeypatch.setattr(memory_enforce, "_classify_memory_route",
                        _mock_classify("memory"))
    monkeypatch.setattr(memory_enforce, "get_verifier_model", lambda: "test-model")
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory",
              "content": "ISO 27001 申报流程: 1. 准备材料 2. 提交 3. 复核"},
        task_id="t1",
    )
    assert result is None
    # audit log 写了 allow
    audit_path = tmp_catfish / "memory_audit.jsonl"
    assert audit_path.exists()
    entry = json.loads(audit_path.read_text().strip().splitlines()[-1])
    assert entry["decision"] == "allow"
    assert entry["llm_route"] == "memory"


def test_hook_block_when_route_journal(tmp_catfish, monkeypatch):
    """林舟截图实景: 'X 6/19 飞抵福州' LLM 判定 journal 但 target=memory → block."""
    monkeypatch.setattr(memory_enforce, "_classify_memory_route",
                        _mock_classify("journal", reason="含日期 + 单次事件 (飞抵)"))
    monkeypatch.setattr(memory_enforce, "get_verifier_model", lambda: "test-model")
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory",
              "content": "李四 6/19 飞抵福州长乐, MF878"},
        task_id="t1",
    )
    # 11/10: 判成 journal → 插件代写进日志 (只追加), 告诉模型已记下, 不再让它自己写文件
    assert result is not None and result["action"] == "block"
    assert "已经记进日志" in result["message"] and "不要" in result["message"]
    journal = (tmp_catfish / "employee_journal.md").read_text(encoding="utf-8")
    assert "journal | 李四 6/19 飞抵福州长乐, MF878" in journal
    audit_path = tmp_catfish / "memory_audit.jsonl"
    entry = json.loads(audit_path.read_text().strip().splitlines()[-1])
    assert entry["decision"] == "journal_appended"


def test_kind_journal_直接代写_不调模型_只追加(tmp_catfish, monkeypatch):
    """11/10: 11/09 小鲶自己写代码改日志把整本清空了; 带 kind='journal' 的由插件追加, 旧内容一个字不动。"""
    called = []
    monkeypatch.setattr(memory_enforce, "_classify_memory_route", lambda *a: called.append(1))
    old = "## [2026-11-08 10:00] journal | 旧的一条\n\n旧正文\n"
    (tmp_catfish / "employee_journal.md").write_text(old, encoding="utf-8")
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory", "kind": "journal",
              "content": "更正: 擎标一期框架协议号是 924\n923 是启明科技的, 擎标原稿抄错了。"},
    )
    assert result["action"] == "block" and "已经记进日志" in result["message"]
    assert not called
    text = (tmp_catfish / "employee_journal.md").read_text(encoding="utf-8")
    assert text.startswith(old)
    assert "journal | 更正: 擎标一期框架协议号是 924" in text and "923 是启明科技的" in text


def test_target_journal_也代写_不让hermes报无效target(tmp_catfish, monkeypatch):
    """11/08、11/09 小鲶传过 target='journal', hermes 回「Invalid memory target」, 它就转头自己写文件。"""
    monkeypatch.setattr(memory_enforce, "_classify_memory_route", lambda *a: pytest.fail("不该调模型"))
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory", args={"action": "add", "target": "journal", "content": "周会改到周四\n跟张三确认过"},
    )
    assert result["action"] == "block" and "已经记进日志" in result["message"]
    assert "journal | 周会改到周四" in (tmp_catfish / "employee_journal.md").read_text(encoding="utf-8")
    # 其它没见过的 target 照旧交给 hermes 自己报错
    assert memory_enforce.memory_enforce_hook(tool_name="memory", args={"action": "add", "target": "x", "content": "y"}) is None


def test_hook_block_when_target_mismatch(tmp_catfish, monkeypatch):
    """target=memory 但 LLM 判定 user → block + 建议改 target=user."""
    monkeypatch.setattr(memory_enforce, "_classify_memory_route",
                        _mock_classify("user", reason="是员工偏好"))
    monkeypatch.setattr(memory_enforce, "get_verifier_model", lambda: "test-model")
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory",
              "content": "林舟喜欢直接输出, 不要确认"},
        task_id="t1",
    )
    assert result is not None
    assert result["action"] == "block"
    assert "USER.md" in result["message"]
    assert "target=user" in result["message"]


def test_hook_block_when_route_todo(tmp_catfish, monkeypatch):
    """带 deadline 任务 → todo, block + 建议 catfish_create_task."""
    monkeypatch.setattr(memory_enforce, "_classify_memory_route",
                        _mock_classify("todo"))
    monkeypatch.setattr(memory_enforce, "get_verifier_model", lambda: "test-model")
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory",
              "content": "9 月底前提交 ISO 27001 复审报告"},
        task_id="t1",
    )
    assert "catfish_create_task" in result["message"]


def test_hook_block_when_route_skill(tmp_catfish, monkeypatch):
    """多步流程 → skill, block + 建议 catfish_propose_skill."""
    monkeypatch.setattr(memory_enforce, "_classify_memory_route",
                        _mock_classify("skill"))
    monkeypatch.setattr(memory_enforce, "get_verifier_model", lambda: "test-model")
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory",
              "content": "如何申报资质: 步骤 1 / 2 / 3 / 4 / 5"},
        task_id="t1",
    )
    assert "catfish_propose_skill" in result["message"]


# ── fail-silent 测试 ────────────────────────────────────────────


def test_hook_fail_silent_when_classify_fails(tmp_catfish, monkeypatch):
    """classify 返 None (LLM 调挂) → 放行 + audit log allow_fallback."""
    monkeypatch.setattr(memory_enforce, "_classify_memory_route",
                        lambda content, model: None)
    monkeypatch.setattr(memory_enforce, "get_verifier_model", lambda: "test-model")
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory", "content": "测试内容"},
        task_id="t1",
    )
    assert result is None  # 放行
    audit_path = tmp_catfish / "memory_audit.jsonl"
    entry = json.loads(audit_path.read_text().strip().splitlines()[-1])
    assert entry["decision"] == "allow_fallback"


def test_hook_fail_silent_when_classify_raises(tmp_catfish, monkeypatch):
    """classify 抛异常 → hook 抓住 + 放行 (不阻 LLM)."""
    def _raise(content, model):
        raise RuntimeError("boom")
    monkeypatch.setattr(memory_enforce, "_classify_memory_route", _raise)
    monkeypatch.setattr(memory_enforce, "get_verifier_model", lambda: "test-model")
    # hook 内有 try/except 兜底
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory", "content": "x"},
        task_id="t1",
    )
    assert result is None  # 放行兜底


# ── 9/24: 业务事实进知识库 ──────────────────────────────────────


def test_prompt_separates_rules_from_business_facts():
    prompt = memory_enforce._CLASSIFY_SYSTEM_PROMPT
    assert '"wiki"' in prompt
    assert "工作口径" in prompt and "证书编号" in prompt
    # 以前的 memory 例子里有「资质评估流程」这类业务内容, 正是 MEMORY.md 塞满的原因
    assert "资质评估流程" not in prompt


def test_hook_blocks_business_fact_and_points_to_wiki(tmp_catfish, monkeypatch):
    (tmp_catfish / "picker_state.json").write_text(
        json.dumps({"chat_model": "catfish-private-main"}), encoding="utf-8",
    )
    monkeypatch.setattr(memory_enforce, "_classify_memory_route", _mock_classify("wiki"))
    result = memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory",
              "content": "ISO45001 已出证, 编号 05326S00235R201, 有效至 2029-09-07"},
    )
    assert result is not None and result["action"] == "block"
    assert "catfish_wiki_search" in result["message"]
    record = json.loads((tmp_catfish / "memory_audit.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert record["decision"] == "block_wrong_kind" and record["llm_route"] == "wiki"


def test_classifier_accepts_wiki_route(monkeypatch):
    """LLM 返 route=wiki 不能被当成无效字段 (否则 fail-silent 放行, 又写进 MEMORY.md)。"""
    class _Resp:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content":
                '{"route": "wiki", "reason": "证书事实", "confidence": 0.9}'}}]}
    class _Client:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, *a, **k): return _Resp()
    import types
    fake_httpx = types.SimpleNamespace(Client=_Client, Timeout=lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)
    monkeypatch.setattr(memory_enforce, "_gateway_auth_token", lambda: "t")
    result, error = memory_enforce._classify_memory_route_diag("证书编号 X", "m")
    assert error == "" or result is not None, error
    assert result and result["route"] == "wiki"


def test_字面反斜杠n_当换行_标题正文分开(tmp_catfish, monkeypatch):
    """12/03: 模型把换行写成字面 `\\n`, 8 条日志的标题和正文挤成一行。整条没有真换行时把它当换行。"""
    monkeypatch.setattr(memory_enforce, "_classify_memory_route", lambda *a: pytest.fail("不该调模型"))
    memory_enforce.memory_enforce_hook(
        tool_name="memory",
        args={"action": "add", "target": "memory", "kind": "journal",
              "content": "周报三期行下周计划只留现场审核\\n2026-12-03 员工定：三期行 D 列只写现场审核。"},
    )
    text = (tmp_catfish / "employee_journal.md").read_text(encoding="utf-8")
    assert "journal | 周报三期行下周计划只留现场审核\n" in text
    assert "\\n" not in text
    assert "\n2026-12-03 员工定：三期行 D 列只写现场审核。" in text


def test_本来就多行的内容里的字面反斜杠n_原样保留():
    content = '改了正则\nre.split("\\n", s) 才对'
    assert memory_enforce._unescape_newlines(content) == content
