"""meeting_context 单测 (11/3): 纪要的背景材料 —— 知识库里会上提到的条目 + 同系列上一次会议。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from catfish_tool_bridge import gateway_llm
from catfish_tool_bridge import meeting_context as mc
from catfish_tool_bridge import meeting_minutes as mm


def _wiki(home: Path, sub: str, name: str, title: str, body: str, aliases: str = "", status: str = "") -> None:
    d = home / "wiki" / sub
    d.mkdir(parents=True, exist_ok=True)
    fm = [f"title: {title}"] + ([f"aliases: [{aliases}]"] if aliases else []) + ([f"ontology_status: {status}"] if status else [])
    (d / f"{name}.md").write_text("---\n" + "\n".join(fm) + "\n---\n" + body, encoding="utf-8")


def _meeting(home: Path, mid: str, title: str, created: str, text: str, minutes: dict | None = None) -> Path:
    d = home / "meetings" / mid
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"id": mid, "title": title, "created_at": created, "attendees": 3,
                                              "hotwords": []}, ensure_ascii=False), encoding="utf-8")
    (d / "transcript.json").write_text(json.dumps({"segments": [{"spk": 0, "start": 0, "end": 2, "text": text}]},
                                                  ensure_ascii=False), encoding="utf-8")
    if minutes is not None:
        (d / "minutes.json").write_text(json.dumps(minutes, ensure_ascii=False), encoding="utf-8")
    return d


def test_series_key_drops_dates_and_counts():
    assert mc.series_key("资质集采周会 10.27") == mc.series_key("资质集采周会（第3次）") == "资质集采周会"
    assert mc.series_key("2026-11-03 项目例会") == mc.series_key("项目例会 第 12 期")
    assert mc.series_key("") == "" and mc.series_key("11.3") == ""


def test_wiki_context_picks_mentioned_entries_only(tmp_path):
    _wiki(tmp_path, "entities", "laoli", "李建国", "示例集团福建公司政企部总监, 负责资质集采。", aliases="老李")
    _wiki(tmp_path, "concepts", "csmm", "CSMM", "软件过程能力成熟度评估。")
    _wiki(tmp_path, "entities", "other", "王五", "没被提到的人。")
    _wiki(tmp_path, "entities", "pend", "待确认人", "还没确认。", status="pending")
    ctx = mc.wiki_context(tmp_path, "老李说 CSMM 二级周五交, 待确认人也在")
    assert [w["title"] for w in ctx] == ["CSMM", "李建国"]
    assert ctx[1]["excerpt"].startswith("示例集团福建公司政企部总监")
    assert ctx[1]["rel_path"] == "wiki/entities/laoli.md"


def test_previous_meeting_same_series_earlier_with_minutes(tmp_path):
    prev = {"open_questions": ["二期报价没定"], "action_items": [{"owner": "张三", "task": "交二期材料", "due": "2026-10-31"}]}
    _meeting(tmp_path, "mtg_a", "资质集采周会 10.20", "2026-10-20T10:00:00+08:00", "x", {"open_questions": ["旧"]})
    _meeting(tmp_path, "mtg_b", "资质集采周会 10.27", "2026-10-27T10:00:00+08:00", "x", prev)
    _meeting(tmp_path, "mtg_c", "别的会", "2026-10-30T10:00:00+08:00", "x", {"open_questions": ["无关"]})
    _meeting(tmp_path, "mtg_later", "资质集采周会 11.10", "2026-11-10T10:00:00+08:00", "x", {"open_questions": ["以后"]})
    me = _meeting(tmp_path, "mtg_now", "资质集采周会 11.3", "2026-11-03T10:00:00+08:00", "y")
    meta = json.loads((me / "meta.json").read_text(encoding="utf-8"))
    p = mc.previous_meeting(me, meta)
    assert p["meeting_id"] == "mtg_b" and p["open_questions"] == ["二期报价没定"]
    assert p["action_items"][0]["task"] == "交二期材料"


def test_summarize_passes_background_and_notes_references(tmp_path, monkeypatch):
    _wiki(tmp_path, "entities", "laoli", "李建国", "政企部总监。", aliases="老李")
    _meeting(tmp_path, "mtg_b", "资质集采周会 10.27", "2026-10-27T10:00:00+08:00", "x",
             {"open_questions": ["二期报价没定"], "action_items": []})
    me = _meeting(tmp_path, "mtg_now", "资质集采周会 11.3", "2026-11-03T10:00:00+08:00", "老李说二期报价定了")
    calls: list[list[dict]] = []

    async def fake(messages, **kw):
        calls.append(messages)
        return json.dumps({"summary": "s", "decisions": [], "action_items": [], "open_questions": [],
                           "carried_over": ["二期报价已定"]}, ensure_ascii=False)

    monkeypatch.setattr(gateway_llm, "call_llm", fake)
    doc = asyncio.run(mm.summarize(me, gateway_url="http://gw.test", auth_token="t"))
    prompt = calls[0][1]["content"]
    assert "背景材料" in prompt and "李建国: 政企部总监。" in prompt and "二期报价没定" in prompt
    assert doc["carried_over"] == ["二期报价已定"]
    assert doc["references"]["wiki"] == [{"title": "李建国", "rel_path": "wiki/entities/laoli.md"}]
    assert doc["references"]["previous_meeting"]["meeting_id"] == "mtg_b"
    md = (me / "minutes.md").read_text(encoding="utf-8")
    assert "## 上次遗留事项进展" in md and "参考的背景材料: 知识库 「李建国」; 上次会议「资质集采周会 10.27」(2026-10-27)" in md


def test_no_background_keeps_prompt_unchanged(tmp_path):
    me = _meeting(tmp_path, "mtg_now", "", "2026-11-03T10:00:00+08:00", "随便聊聊")
    meta = json.loads((me / "meta.json").read_text(encoding="utf-8"))
    ctx = mc.gather(me, meta, "随便聊聊", {})
    assert ctx == {"wiki": [], "previous": None}
    assert mc.prompt_block(ctx) == "" and mc.references_note(ctx) == ""


def test_wiki_context_long_entry_picks_sections_about_what_was_said(tmp_path):
    """11/15: 长条目不再从头截 600 字 —— 会上说到答辩档期, 就带上「当前状态」和最新通知那节。"""
    filler = "基本信息。" * 300
    body = (f"运维一级, 公司升级申报。\n## 基本信息\n{filler}\n## 当前状态（10-30）\n答辩预计 11/18、11/19。\n"
            f"## 变更历史\n{filler}\n## 正式评审会通知（11-11）\n评审会 11/19 8:45, 示例集团大厦 303。")
    _wiki(tmp_path, "entities", "itss1", "ITSS一级", body)
    ctx = mc.wiki_context(tmp_path, "关于 ITSS一级 的答辩, 听说改到 18 号了。另外别的事。")
    ex = ctx[0]["excerpt"]
    assert ex.startswith("运维一级, 公司升级申报") and "答辩预计 11/18、11/19" in ex and "11/19 8:45" in ex
    assert len(ex) <= mc.MAX_ENTRY_CHARS + 20


def test_wiki_context_finds_entries_by_search_when_name_not_said(tmp_path, monkeypatch):
    """会上说「一级答辩」不说全称: 名字对不上, 靠知识库检索 (关键字 + 语义) 补进来; 语义命中的那段放最前。"""
    from catfish_tool_bridge import wiki_search

    body = "运维一级, 升级申报。\n## 基本信息\n" + "表。" * 600 + "\n## 当前状态\n答辩 11/19。"
    _wiki(tmp_path, "entities", "itss1", "ITSS运维服务能力成熟度一级", body)
    _wiki(tmp_path, "entities", "laoli", "李建国", "政企部总监。")
    seen = []

    def fake_search(q, top_k=5):
        seen.append(q)
        return {"matches": [{"rel_path": "wiki/entities/itss1.md", "matched_in": ["semantic"], "head": "## 当前状态\n答辩 11/19。"},
                            {"rel_path": "wiki/entities/laoli.md", "matched_in": ["lexical"], "head": ""},
                            {"rel_path": "notes/x.md", "matched_in": ["lexical"], "head": ""}]}

    monkeypatch.setattr(wiki_search, "_catfish_home", lambda: tmp_path)
    monkeypatch.setattr(wiki_search, "search_wiki", fake_search)
    ctx = mc.wiki_context(tmp_path, "李建国说: 咱们一级答辩改到 18 号了。")
    assert [w["title"] for w in ctx] == ["李建国", "ITSS运维服务能力成熟度一级"]     # 名字对上的在前, 检索补的在后, 不重复
    assert "答辩 11/19" in ctx[1]["excerpt"] and seen == ["李建国说: 咱们一级答辩改到 18 号了。"]
    # 不是员工本机的知识库 (catfish_home 对不上): 不查
    monkeypatch.setattr(wiki_search, "_catfish_home", lambda: tmp_path / "elsewhere")
    assert [w["title"] for w in mc.wiki_context(tmp_path, "咱们一级答辩改到 18 号了。")] == []
