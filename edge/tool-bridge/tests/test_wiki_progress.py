"""12/26 (1.3.52): 对话里说了新进展 → 知识库过时的页准备好改法 → 员工点同意才写。例子都是编的。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from catfish_tool_bridge import wiki_edits, wiki_progress as wp, wiki_write_tools

NOW = datetime(2026, 12, 26, 15, 0).timestamp()
PAGE = """---
type: entity
title: 示例二期采购
entity_type: project
updated: 2026-09-30
tags: []
related: []
ontology_status: active
---
# 示例二期采购

三项认证采购。示例科技 2026-09-04 中标，走签约。

## 当前状态

合同在走签约流程，编号 HT-2026-088。

## 变更历史

- 2026-09-01 立项，走签约。
"""
LOG = """# 日志

## [2026-12-20 10:00] session | s1

### 示例二期采购
员工说示例二期采购 12-17 已提交结算材料，三项都出证了。

## [2026-12-20 10:05] session-raw | s2

[raw/未总结] 示例二期采购作废了

## [2026-12-26 14:58] session | s3

示例二期采购刚说的，还没到十分钟
"""


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("CATFISH_HOME", str(tmp_path))
    page = tmp_path / "wiki" / "entities" / "erqi.md"
    page.parent.mkdir(parents=True)
    page.write_text(PAGE, encoding="utf-8")
    (tmp_path / "employee_journal.md").write_text(LOG, encoding="utf-8")
    r = {"page": page, "home": tmp_path, "asked": [], "notes": [], "triage": {"pages": [{"page": 0, "logs": [0]}]},
         "edits": [{"old": "示例科技 2026-09-04 中标，走签约。", "new": "示例科技 2026-09-04 中标，三项已出证，12-17 已提交结算材料。", "why": "12-20 你说已提交结算材料"}]}

    def llm(prompt):
        edit = "逐句给出改法" in prompt
        r["asked"].append((edit, prompt))
        v = r["edits"] if edit else r["triage"]
        if isinstance(v, Exception):
            raise v
        return v if isinstance(v, str) else json.dumps({"edits": v} if edit else v, ensure_ascii=False)
    r["run"] = lambda now=NOW, **k: wp.check_once(now, llm=llm, search=lambda q: [], notify=lambda t, b: r["notes"].append(b), **k)
    return r


def test_准备好改法但不写_提醒一次(rig):
    assert rig["run"]() == {"ok": True, "entries": 1, "staged": 1, "more": False}
    assert [c for c, _ in rig["asked"]] == [False, True]      # 先找页, 再写改法
    assert "示例二期采购作废了" not in rig["asked"][0][1] and "刚说的" not in rig["asked"][0][1]   # 没总结成的 / 刚说完的不看
    assert rig["page"].read_text(encoding="utf-8") == PAGE
    assert "「示例二期采购」" in rig["notes"][0] and "点同意才会改" in rig["notes"][0]
    assert rig["run"](NOW + 60)["entries"] == 0 and len(rig["notes"]) == 1


def test_同意_旧话换掉_原话进变更历史_有备份(rig):
    rig["run"]()
    [item] = wp.list_pending()["items"]
    r = wp.resolve({"id": item["id"], "accept": {item["edits"][0]["key"]: "示例科技中标，三项已出证。"}})
    assert (r["ok"], r["applied"]) == (True, 1)
    text = rig["page"].read_text(encoding="utf-8")
    top, history = text.split("## 变更历史")
    assert "三项已出证。" in top and "走签约。\n\n## 当前" not in top
    assert "原来写的：示例科技 2026-09-04 中标，走签约。" in history and "2026-09-01 立项" in history
    assert "ontology_status: active" in text
    assert list((rig["home"] / "wiki" / ".history").rglob("*.md"))
    assert wp.list_pending()["items"] == []


def test_不要_不写_同一句以后不再提(rig):
    rig["run"]()
    [item] = wp.list_pending()["items"]
    assert wp.resolve({"id": item["id"], "accept": {}})["declined"] == 1
    assert rig["page"].read_text(encoding="utf-8") == PAGE
    (rig["home"] / "employee_journal.md").write_text(LOG + "\n## [2026-12-26 14:20] session | s4\n\n示例二期采购又说了一遍已出证\n", encoding="utf-8")
    assert rig["run"]()["staged"] == 0


def test_模型不可信的都丢掉(rig):
    rig["edits"] = [
        {"old": "页里没有的话在这里", "new": "x1"},
        {"old": "走签约。", "new": "已签"},                                              # 出现两次
        {"old": "- 2026-09-01 立项，走签约。", "new": "- 2026-09-01 立项。"},               # 变更历史不动
        {"old": "合同在走签约流程，编号 HT-2026-088。", "new": "合同已签，编号 HT-2026-099。"},    # 编号没出处
        {"old": "updated: 2026-09-30", "new": "updated: 2026-12-26"},                     # 文件头不动
        {"old": "合同在走签约流程，编号 HT-2026-088。", "new": "  合同在走签约流程，编号 HT-2026-088。"},
    ]
    assert rig["run"]()["staged"] == 0
    long_old = "待办口径：两张证的年审档期证面没有印，需要跟认证机构确认；英文名两处写得不一样，对外要统一。"
    assert wp.check_edits([{"old": long_old, "new": "结算材料已经提交采购，下周跟踪订单。"}], long_old, [], "2026-12-26", set(), "x") == []


def test_页面被改过_那条自动消失(rig):
    rig["run"]()
    rig["page"].write_text(PAGE.replace("中标，走签约", "中标，已出证"), encoding="utf-8")
    assert wp.list_pending()["items"] == []


def test_限流_这批留着_过半小时再查(rig):
    rig["edits"] = wp.ModelDown("调用频率超限 (429)")
    r = rig["run"]()
    assert not r["ok"] and "429" in r["error"]
    n = len(rig["asked"])
    assert rig["run"](NOW + 60)["entries"] == 0 and len(rig["asked"]) == n
    rig["edits"] = [{"old": "合同在走签约流程", "new": "合同已签", "why": ""}]
    assert rig["run"](NOW + 1900)["staged"] == 1


def test_模型一直不按格式回_跳过不卡住(rig):
    rig["triage"] = "我看了一下，没有"
    r = rig["run"]()
    assert r["ok"] and r["entries"] == 1 and len(rig["asked"]) == 2
    assert rig["run"](NOW + 60)["entries"] == 0


def test_又有新进展_跟没批的合在一起重做(rig):
    rig["run"]()
    (rig["home"] / "employee_journal.md").write_text(LOG + "\n## [2026-12-26 14:20] session | s4\n\n示例二期采购款已付\n", encoding="utf-8")
    rig["run"]()
    assert "款已付" in rig["asked"][-1][1] and "提交结算材料" in rig["asked"][-1][1]
    assert len(wp.list_pending()["items"]) == 1


def test_夜里不提醒_早上补(rig):
    night = datetime(2026, 12, 26, 23, 30).timestamp()
    rig["run"](night)
    assert rig["notes"] == []
    rig["run"](night + 8 * 3600)
    assert len(rig["notes"]) == 1


def test_开关(rig):
    assert wp.auto_on()
    wp.list_pending({"auto": False})
    assert not wp.auto_on()
    wp.list_pending({})
    assert not wp.auto_on()


def test_来源标签各处登记了():
    root = Path(__file__).resolve().parents[3]
    for f in ("edge/tool-bridge/src/catfish_tool_bridge/egress_log.py", "edge/hermes-plugins/catfish-xcatfish-user/egress_log.py",
              "edge/companion-app/src/lib/egressRule.ts", "central/web/src/lib/auditSource.ts"):
        assert wp.SOURCE in (root / f).read_text(encoding="utf-8"), f


# ── catfish_wiki_update 的 edits ────────────────────────────────

def test_小改动不用整篇传_待确认状态不变_有备份(rig):
    rig["page"].write_text(PAGE.replace("ontology_status: active", "ontology_status: pending"), encoding="utf-8")
    r = wiki_write_tools.tool_wiki_update({"rel_path": "wiki/entities/erqi.md", "edits": [{"old": "合同在走签约流程", "new": "合同已签"}]})
    text = rig["page"].read_text(encoding="utf-8")
    assert r["ok"] and "合同已签，编号" in text and "ontology_status: pending" in text
    assert list((rig["home"] / "wiki" / ".history").rglob("*.md"))


@pytest.mark.parametrize("edits,why", [
    ([{"old": "没有这句", "new": "x"}], "找不到"),
    ([{"old": "走签约", "new": "x"}], "出现了"),
    ([{"old": "合同在走签约流程", "new": "x"}, {"old": "签约流程，编号", "new": "y"}], "重叠"),
    ([{"old": "合同在走签约流程", "new": "x"}, {"old": "没有这句", "new": "y"}], "找不到"),
    ("合同", "edits"),
])
def test_有一段对不上_整页不改(rig, edits, why):
    r = wiki_write_tools.tool_wiki_update({"rel_path": "wiki/entities/erqi.md", "edits": edits})
    assert not r["ok"] and why in r["error"]
    assert rig["page"].read_text(encoding="utf-8") == PAGE


def test_没有变更历史的页_在页尾新建(rig):
    out = wiki_edits.add_history("# 页\n\n正文\n", "2026-12-26", ["旧的\n两行"])
    assert out.endswith("## 变更历史\n\n- 2026-12-26 更新，原来写的：旧的 / 两行\n")


def test_两步都用员工选的模型(monkeypatch, tmp_path):
    """1/2 员工问「不是所有的都用用户选择的模型吗」: 找页固定用中央默认的, 换了模型它不跟。"""
    from catfish_tool_bridge import browser_locate, gateway_llm, picker_state, role_resolver
    used = []

    async def call(messages, model=None, **kw):
        used.append(gateway_llm.resolve_model(model))
        return "{}"
    monkeypatch.setattr(browser_locate, "_read_id_token", lambda: "t")
    monkeypatch.setattr(picker_state, "read_picker_model", lambda: "picked")
    monkeypatch.setattr(role_resolver, "resolve", lambda role: "central-default")
    monkeypatch.setattr(gateway_llm, "call_llm", call)
    wp._ask(wp._llm, wp._triage_prompt([{"text": "x"}], [], lambda p: ""))
    wp._ask(wp._llm, wp._edit_prompt("页", "x", [{"text": "x"}], "2027-01-02"))
    assert used and set(used) == {"picked"}


def test_工具服务里没有哪处绕过员工选的模型():
    """问中央默认模型的地方, 前面必须先读员工选的 (picker)。新功能写漏了就在这里红。"""
    src = Path(wp.__file__).parent
    bad = []
    for f in sorted(src.glob("**/*.py")):
        if f.name == "role_resolver.py":
            continue
        lines = f.read_text(encoding="utf-8").splitlines()
        bad += [f"{f.name}:{i + 1}" for i, line in enumerate(lines)
                if 'resolve("chat_default")' in line and "read_picker_model()" not in "\n".join(lines[max(0, i - 2):i + 1])]
    assert bad == []
