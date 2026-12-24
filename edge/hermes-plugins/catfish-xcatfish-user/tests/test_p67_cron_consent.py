"""P67: 聊天里建 / 改定时任务的同意闸 (hermes v1.1.0)。纯逻辑在前, 真 hermes 走全程在后。"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import plugin_cron_consent as p67

HERMES_ROOT = Path(os.environ.get("HERMES_ROOT", Path.home() / ".hermes" / "hermes-agent"))
HERMES_PY = next((p for p in (HERMES_ROOT / d / "bin" / "python" for d in ("venv", ".venv")) if p.exists()), None)
PLUGIN_DIR = Path(__file__).resolve().parent.parent
MUST_RUN = 19


@pytest.mark.parametrize("expr,zh", [
    ("0 8 * * *", "每天 08:00"), ("30 7 * * 1-5", "周一到周五 07:30"), ("0 9 * * 1", "每周一 09:00"),
    ("0 9 * * 0,3", "每周日、三 09:00"), ("0 9,18 * * *", "每天 09:00、18:00"), ("0 10 1 * *", "每月1号 10:00"),
    ("*/5 * * * *", "按计划 */5 * * * *"), ("0 8 1 1 *", "按计划 0 8 1 1 *"), ("乱写", "按计划 乱写"),
])
def test_cron_words(expr, zh):
    assert p67._cron_words(expr) == zh


def test_when_zh_covers_once_interval_and_repeat():
    assert p67.when_zh({"schedule": {"kind": "once", "run_at": "2026-12-25T15:00:00+08:00"}}) == "12月25日 15:00, 只做一次"
    assert p67.when_zh({"schedule": {"kind": "interval", "minutes": 120}, "repeat": {"times": 3}}) == "每 2 小时, 共 3 次"
    assert p67.when_zh({"schedule": {"kind": "interval", "minutes": 45}}) == "每 45 分钟"


def _llm(answer):
    return lambda **_: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])


@pytest.mark.parametrize("answer,ok", [
    ('APPROVE "每天早上8点给我发早报"', True), ("APPROVE “每天早上 8 点”", True), ('approve "发早报"', True),
    ("APPROVE", False), ('APPROVE "每小时发一次"', False), ('DENY "发早报"', False), ("ESCALATE", False), ("", False),
])
def test_review_needs_the_employees_own_words(answer, ok):
    assert p67.review("每天早上8点给我发早报", "名称: 早报", _llm(answer), 5) is ok


def test_review_error_means_ask():
    def boom(**_):
        raise TimeoutError
    assert p67.review("每天早上8点给我发早报", "x", boom, 5) is False


@pytest.mark.skipif(HERMES_PY is None or not (HERMES_ROOT / "cron" / "scheduler.py").exists(),
                    reason=f"没有带 venv 的 hermes 树可对照 ({HERMES_ROOT}) —— CI/沙箱里跳过")
def test_on_real_hermes(tmp_path):
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / ".hermes"), "PATH": "/usr/bin:/bin"}
    proc = subprocess.run([str(HERMES_PY), "-I", str(Path(__file__).with_name("_real_hermes_cron_consent_driver.py")),
                           str(HERMES_ROOT), str(PLUGIN_DIR)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300)
    rows = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    bad = [r for r in rows if "check" in r and not r["ok"]]
    assert rows and not bad and proc.returncode == 0, f"{json.dumps(bad, ensure_ascii=False, indent=1)}\n{proc.stderr[-3000:]}"
    if any("skip" in r for r in rows):
        return
    assert len(rows) == MUST_RUN, f"驱动少报了几条: {len(rows)} / {MUST_RUN}"
