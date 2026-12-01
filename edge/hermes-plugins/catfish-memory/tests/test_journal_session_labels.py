"""12/01: 日志段落的抬头要用那批对话自己的会话号。

buffer 是全局的, 一批里常混着几个会话。原来整批用「触发那一刻 instance 上的 session_id」当抬头:
员工 20261201_101620 的高新认定对话被记成了 api-167ae… (一个定时任务列表会话),
知识卡「点回原对话」就点错。现在按会话分组, 一个会话一段。fixture 复用 test_sync_turn.py。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

import catfish_memory as _cm  # noqa: E402
from catfish_memory_buffer import _read_buffer_by_session  # noqa: E402
from test_sync_turn import (  # noqa: E402,F401  (pytest 按名字注入这些 fixture)
    env_enable,
    fake_home,
    mock_llm,
    provider,
    sync_thread,
)


def _headings(fake_home: Path) -> list[str]:
    text = (fake_home / "employee_journal.md").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.startswith("## [")]


def test_mixed_batch_is_written_per_session_with_its_own_id(
    env_enable, mock_llm, sync_thread, fake_home,
):
    # 员工的会话 4 轮 + 一个后台会话 1 轮; 触发发生在后台会话那一轮 (instance 的 session 是后台的)
    for i in range(4):
        p = _cm.CatfishMemoryProvider()
        p.initialize(session_id="20261201_101620_d19ff3")
        p.sync_turn(f"高新 {i}", f"答 {i}", session_id="20261201_101620_d19ff3")
    p = _cm.CatfishMemoryProvider()
    p.initialize(session_id="api-167ae06523ab9ea9")
    p.sync_turn("定时任务列表", "有这些", session_id="api-167ae06523ab9ea9")

    assert len(mock_llm["summarize"]) == 2, "两个会话各一段"
    assert mock_llm["summarize"][0]["pairs"][0] == ("user", "高新 0")
    assert len(mock_llm["summarize"][0]["pairs"]) == 8
    assert mock_llm["summarize"][1]["pairs"] == [("user", "定时任务列表"), ("assistant", "有这些")]
    heads = _headings(fake_home)
    assert any("20261201_101620_d19ff3" in h for h in heads), heads
    assert any("api-167ae06523ab9ea9" in h for h in heads), heads


def test_force_flush_labels_leftover_with_its_own_session(
    provider, env_enable, mock_llm, sync_thread, fake_home,
):
    provider.sync_turn("剩下这一轮", "好", session_id="sess-real")
    provider._session_id = "api-other"  # flush 发生在别的会话的 instance 上
    provider._force_flush()
    assert len(mock_llm["summarize"]) == 1
    assert any("sess-real" in h for h in _headings(fake_home))
    assert not any("api-other" in h for h in _headings(fake_home))


def test_entries_without_session_id_fall_back_to_instance(fake_home):
    buf = fake_home / ".catfish_memory_buffer.jsonl"
    buf.write_text('{"role": "user", "content": "老条目"}\n{"role": "assistant", "content": "没记会话"}\n', encoding="utf-8")
    assert _read_buffer_by_session(fake_home) == [("", [("user", "老条目"), ("assistant", "没记会话")])]
