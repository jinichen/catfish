"""dream_cli 终态行要带 Rust describe() 读的原名字段 (12/02: 之前只带 chunks/bytes,
日志永远「已重蒸 0 段 → 0 字节」, 段失败也不显示)。"""
import importlib.util
import pathlib

_P = pathlib.Path(__file__).resolve().parent.parent / "dream_cli.py"
_spec = importlib.util.spec_from_file_location("dream_cli_under_test", _P)
dream_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dream_cli)

# Rust edge/companion-app/src-tauri/src/commands/dream.rs describe() 读的键
RUST_KEYS = {"ok", "reason", "chunks_total", "bytes_written", "chunks_failed",
             "incremental_from", "model"}


def test_done_event_carries_rust_keys_and_ui_keys():
    result = {"ok": True, "reason": "", "chunks_total": 3, "chunks_failed": 1,
              "bytes_written": 289898, "incremental_from": 1174301,
              "reconciled": False, "model": "m", "took_seconds": 15.2}
    ev = dream_cli._done_event(result, "m")
    assert RUST_KEYS <= ev.keys()
    assert ev["chunks_total"] == ev["chunks"] == 3
    assert ev["bytes_written"] == ev["bytes"] == 289898
    assert ev["chunks_failed"] == 1
    assert ev["incremental_from"] == 1174301
    assert ev["reconciled"] is False


def test_done_event_cooldown_has_no_reconciled_flag():
    ev = dream_cli._done_event({"ok": False, "reason": "cooldown", "chunks_total": 0,
                                "bytes_written": 0, "model": "m"}, "m")
    assert ev["reason"] == "cooldown" and ev["chunks_failed"] == 0
    assert "reconciled" not in ev
