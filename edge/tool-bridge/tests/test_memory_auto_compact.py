"""记忆快满了小鲶自己先准备整理建议、再提醒 (12/12, 1.3.22)。不改记忆, 只准备 + 提醒。"""
from __future__ import annotations

import json

import pytest

from catfish_tool_bridge import memory_auto_compact as mac
from catfish_tool_bridge import memory_compact as mc

H = 3600


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    r = {"usage": {"memory": (3853, 4000), "user": (1006, 2000)}, "pending": {"memory": 0, "user": 0},
         "propose": {"ok": True, "staged": 4, "saved_chars": 900}, "proposed": [], "notes": []}

    def run(now):
        def propose(t):
            r["proposed"].append(t)
            return r["propose"]
        return mac.check_once(now, usage=lambda t: r["usage"][t], pending=lambda t: r["pending"][t],
                              propose=propose, notify=lambda title, body: r["notes"].append(body))
    r["run"] = run
    return r


def test_过90准备建议并提醒_没过的不动(rig):
    assert rig["run"](1000.0) == ["memory:staged=4"]
    assert rig["proposed"] == ["memory"]
    body = rig["notes"][0]
    assert "96% (3853/4000 字)" in body and "4 条整理建议" in body and "能省约 900 字" in body
    assert "设置 → 鲶鱼对你的认识 → 我的记忆" in body and "点同意才会改" in body


def test_一天最多跑一次_没批的建议三天后再提醒_不再调模型(rig):
    rig["run"](0.0)
    rig["pending"]["memory"] = 4
    assert rig["run"](2 * H) == []                       # 有待批的, 刚提醒过
    assert rig["run"](3 * 24 * H) == ["memory:renotify"]
    assert rig["proposed"] == ["memory"] and len(rig["notes"]) == 2
    rig["pending"]["memory"] = 0                         # 员工批了一部分 / 放弃了, 还是满
    assert rig["run"](3 * 24 * H + 60) == ["memory:staged=4"]


def test_模型连不上_两小时后再试_不提醒(rig):
    rig["propose"] = {"ok": False, "error": "连不上模型"}
    assert rig["run"](0.0) == ["memory:failed"]
    assert rig["run"](H) == []
    rig["propose"] = {"ok": True, "staged": 0}
    assert rig["run"](2 * H) == ["memory:staged=0"]       # 没有可改的: 不提醒, 一天后再看
    assert rig["notes"] == [] and rig["run"](3 * H) == []


def test_状态记在文件里_重启不会重跑(rig, tmp_path):
    rig["run"](0.0)
    state = json.loads((tmp_path / ".catfish" / mac.STATE_FILE).read_text(encoding="utf-8"))
    assert state["memory"]["ran_at"] == 0.0 and state["memory"]["notified_at"] == 0.0
    assert rig["run"](H) == []


def test_自动那一遍走自己的审计来源(monkeypatch):
    seen = []
    monkeypatch.setattr(mc, "_llm", lambda p, source=mc.SOURCE: seen.append(source) or "")
    pytest.importorskip("tools.write_approval")
    mc.propose({"target": "memory", "source": mc.AUTO_SOURCE})
    mc.propose({"target": "memory"})
    assert seen in ([], [mc.AUTO_SOURCE, mc.SOURCE])     # 记忆里没长条目就不调模型


def test_来源标签各处登记了():
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    for f in ("edge/tool-bridge/src/catfish_tool_bridge/egress_log.py",
              "edge/hermes-plugins/catfish-xcatfish-user/egress_log.py",
              "edge/companion-app/src/lib/egressRule.ts", "central/web/src/lib/auditSource.ts"):
        assert mc.AUTO_SOURCE in (root / f).read_text(encoding="utf-8"), f
