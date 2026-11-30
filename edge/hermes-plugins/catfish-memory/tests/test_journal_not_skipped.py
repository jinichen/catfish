"""11/30: 日志被写过 (插件自己慢写 / 别的会话) 也不能丢这批对话。

原来摘要触发时「日志 mtime 比上次触发晚 5 秒以上 → 当成 5 月双写期的 gateway 写的, 跳过」,
而 buffer 已清 → 这批永久丢失 (11/23–30 一周跳过 76 批)。fixture 复用 test_sync_turn.py。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from test_sync_turn import (  # noqa: E402,F401  (pytest 按名字注入这些 fixture)
    env_enable,
    fake_home,
    mock_llm,
    provider,
    sync_thread,
)




def _journal_touched_later(fake_home: Path) -> None:
    """模拟「上一批摘要 6 秒后才写进日志」/「别的会话刚写过」: 日志 mtime 比上次触发晚得多。"""
    j = fake_home / "employee_journal.md"
    j.write_text("## [2026-11-30 16:54] session | other\n\n别的会话\n", encoding="utf-8")
    later = time.time() + 60
    os.utime(j, (later, later))


def test_sync_turn_still_summarizes_after_journal_written_since_last_trigger(
    provider, env_enable, mock_llm, sync_thread, fake_home,
):
    for i in range(5):
        provider.sync_turn(f"u{i}", f"a{i}", session_id="s1")
    assert len(mock_llm["summarize"]) == 1
    _journal_touched_later(fake_home)
    for i in range(5, 10):
        provider.sync_turn(f"u{i}", f"a{i}", session_id="s2")
    assert len(mock_llm["summarize"]) == 2, "原来这批被当成「别人写过」跳过, buffer 又已清空 → 永久丢失"
    assert mock_llm["summarize"][1]["pairs"][0] == ("user", "u5")


def test_force_flush_still_summarizes_after_journal_written_since_last_trigger(
    provider, env_enable, mock_llm, sync_thread, fake_home,
):
    for i in range(5):
        provider.sync_turn(f"u{i}", f"a{i}", session_id="s1")
    provider.sync_turn("u5", "a5", session_id="s1")  # 剩 1 轮在 buffer 里
    _journal_touched_later(fake_home)
    provider._force_flush()
    assert len(mock_llm["summarize"]) == 2
    assert mock_llm["summarize"][1]["pairs"] == [("user", "u5"), ("assistant", "a5")]
