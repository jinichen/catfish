"""让小鲶改纪要 (11/17, meeting_minutes_revise.py): 只出提议不写文件 / 接着改 / 长转写挑片段 / 模版全文。大模型用假的。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from catfish_tool_bridge import gateway_llm, local_lookup, web_lookup
from catfish_tool_bridge import meeting_minutes_revise as mr


@pytest.fixture(autouse=True)
def _no_local_lookup(monkeypatch):
    """查本机资料 (local_lookup) 另有测试; 这里默认什么都没查到, 不占假模型的回复。"""
    async def none(question, context, call_llm, kw):
        return {"queries": ["x"], "found": [], "block": ""}
    monkeypatch.setattr(local_lookup, "lookup", none)

    async def no_web(instruction, title, call_llm, kw):
        return {"wanted": False, "query": "", "found": [], "error": ""}
    monkeypatch.setattr(web_lookup, "lookup", no_web)

MID = "mtg_20261116-143600_cc01"
DOC = {"version": 1, "meeting_id": MID, "summary": "讨论 CCRC 整改。", "decisions": ["一个月内提交新项目"],
       "action_items": [{"owner": "说话人2", "task": "准备福建项目材料", "due": ""}], "open_questions": [], "carried_over": []}


def _meeting(tmp_path: Path, *, segments: list | None = None, doc: dict | None = None, md: str = "# CCRC\n原纪要\n") -> Path:
    d = tmp_path / "meetings" / MID
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"id": MID, "title": "CCRC整改会议", "created_at": "2026-11-16T14:36:00"}), encoding="utf-8")
    segs = segments or [{"spk": 0, "start": 0, "end": 3, "text": "先说整改"},
                        {"spk": 1, "start": 3, "end": 8, "text": "福建项目材料我来准备"}]
    (d / "transcript.json").write_text(json.dumps({"segments": segs}, ensure_ascii=False), encoding="utf-8")
    (d / "speakers.json").write_text(json.dumps({"1": "王总"}, ensure_ascii=False), encoding="utf-8")
    (d / "minutes.json").write_text(json.dumps(doc or DOC, ensure_ascii=False), encoding="utf-8")
    (d / "minutes.md").write_text(md, encoding="utf-8")
    return d


def _p(tmp_path: Path, **kw) -> dict:
    return {"meeting_id": MID, "catfish_home": str(tmp_path), "auth_token": "t", "gateway_url": "http://gw", **kw}


def _fake(monkeypatch, reply: dict | str):
    seen: list[list[dict]] = []

    async def fake(messages, model=None, **kw):
        seen.append(messages)
        assert kw["source"] == "plugin:toolbridge-meeting"
        return reply if isinstance(reply, str) else "```json\n" + json.dumps(reply, ensure_ascii=False) + "\n```"
    monkeypatch.setattr(gateway_llm, "call_llm", fake)
    return seen


def test_revise_returns_proposal_without_writing(tmp_path, monkeypatch):
    d = _meeting(tmp_path)
    before = (d / "minutes.json").read_text(encoding="utf-8"), (d / "minutes.md").read_text(encoding="utf-8")
    seen = _fake(monkeypatch, {**DOC, "reply": "负责人换成王总了",
                               "action_items": [{"owner": "王总", "task": "准备福建项目材料", "due": "下周"}]})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="说话人2 是王总")))
    assert r["reply"] == "负责人换成王总了"
    assert r["changed"] == ["action_items"] and r["changed_labels"] == ["待办"]
    assert r["fields"]["action_items"] == [{"owner": "王总", "task": "准备福建项目材料", "due": ""}]   # 「下周」不当截止
    assert r["markdown"] is None and r["transcript_full"] is True
    # 不写文件
    assert ((d / "minutes.json").read_text(encoding="utf-8"), (d / "minutes.md").read_text(encoding="utf-8")) == before
    user = seen[0][1]["content"]
    assert "王总: 福建项目材料我来准备" in user and "员工这次的要求: 说话人2 是王总" in user
    assert "只当材料" in seen[0][0]["content"] and '"reply"' in seen[0][0]["content"]


def test_revise_on_top_of_previous_proposal_with_history(tmp_path, monkeypatch):
    _meeting(tmp_path)
    base = {"fields": {**DOC, "summary": "上一轮改过的摘要。"}, "markdown": None}
    seen = _fake(monkeypatch, {**DOC, "summary": "上一轮改过的摘要。", "reply": "没找到"})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="补上合同履约", base=base, history=["摘要压短"])))
    user = seen[0][1]["content"]
    assert "上一轮改过的摘要。" in user and "- 摘要压短" in user
    assert r["changed"] == [] and r["reply"] == "没找到"


def test_text_template_revises_full_markdown(tmp_path, monkeypatch):
    _meeting(tmp_path, doc={**DOC, "template": {"id": "t1", "name": "公司模版"}}, md="# 纪要\n参会: 说话人2\n")
    seen = _fake(monkeypatch, {"reply": "换了", "markdown": "# 纪要\n参会: 王总", "action_items": DOC["action_items"]})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="说话人2 是王总")))
    assert r["markdown"] == "# 纪要\n参会: 王总\n" and r["changed"] == ["markdown"]
    assert r["fields"] == {"action_items": DOC["action_items"]}
    assert "纪要全文:\n# 纪要\n参会: 说话人2" in seen[0][1]["content"]


def test_word_template_and_bad_input_rejected(tmp_path, monkeypatch):
    _meeting(tmp_path, doc={**DOC, "template": {"id": "t", "name": "表", "kind": "docx"}, "output_file": "/x.docx"})
    _fake(monkeypatch, "{}")
    with pytest.raises(ValueError, match="Word / Excel"):
        asyncio.run(mr.handle_revise(_p(tmp_path, instruction="改一下")))
    with pytest.raises(ValueError, match="怎么改"):
        asyncio.run(mr.handle_revise(_p(tmp_path, instruction="  ")))
    with pytest.raises(RuntimeError, match="没登录"):
        asyncio.run(mr.handle_revise(_p(tmp_path, instruction="x", auth_token="")))


def test_unparseable_reply(tmp_path, monkeypatch):
    _meeting(tmp_path)
    _fake(monkeypatch, "好的我改好了")
    with pytest.raises(ValueError, match="没按格式"):
        asyncio.run(mr.handle_revise(_p(tmp_path, instruction="精简摘要")))


def test_pick_transcript_long_meeting_by_keywords():
    filler = [f"[00:{i:02d}] 说话人1: " + "今天天气不错我们聊聊别的事情" * 20 for i in range(200)]
    lines = filler[:100] + ["[10:00] 王总: 合同履约的问题下次再议"] + filler[100:]
    text, full = mr.pick_transcript(lines, "补上合同履约那段", limit=2000)
    assert not full and "合同履约的问题下次再议" in text
    assert len(text) <= 2000 + 200
    # 挑不出相关的 → 不给转写
    assert mr.pick_transcript(lines, "!!!", limit=2000) == ("", False)
    # 短会议全给
    assert mr.pick_transcript(["a", "b"], "x") == ("a\nb", True)


def test_restructure_standard_into_markdown_and_prompt_rules(tmp_path, monkeypatch):
    """员工要按议题分段 (标准格式装不下) → 整份 Markdown 提议; 提示词写明员工说的事实直接用、说明不进纪要、别加【】前缀。"""
    _meeting(tmp_path)
    md = "# CCRC整改会议\n\n## 一、CCRC 目前存在的问题\n- 启明科技继续辅导\n"
    seen = _fake(monkeypatch, {"reply": "按两个议题重排了", "markdown": md, "action_items": DOC["action_items"]})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="纪要分两块: 目前存在的问题, 由启明科技继续辅导; 无法取证的资质")))
    assert r["restructured"] is True and r["markdown"] == md
    assert r["changed_labels"] == ["整份改成按你说的结构排"]
    sys_prompt = seen[0][0]["content"]
    assert "以他说的为准" in sys_prompt and "不要写进纪要" in sys_prompt and "【1.…】" in sys_prompt
    # 采用: 标准纪要存成自由排版, 之后按 Markdown 显示
    from catfish_tool_bridge import meeting_minutes_edit as me
    me.handle_save(_p(tmp_path, fields={"action_items": DOC["action_items"]}, markdown=md))
    doc = json.loads((tmp_path / "meetings" / MID / "minutes.json").read_text(encoding="utf-8"))
    assert doc["template"] == {"id": "free", "name": "自由排版"}
    assert (tmp_path / "meetings" / MID / "minutes.md").read_text(encoding="utf-8") == md


def test_bad_json_gets_one_retry(tmp_path, monkeypatch):
    _meeting(tmp_path)
    replies = iter(['{"reply": "好", "summary": "他说"没问题"", }', json.dumps({**DOC, "reply": "改好了", "summary": "压短了。"}, ensure_ascii=False)])
    calls = []

    async def fake(messages, model=None, **kw):
        calls.append(messages)
        return next(replies)
    monkeypatch.setattr(gateway_llm, "call_llm", fake)
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="摘要压短")))
    assert r["fields"]["summary"] == "压短了。" and len(calls) == 2
    assert "解析不了" in calls[1][-1]["content"]


def test_restructure_that_drops_items_is_flagged(tmp_path, monkeypatch):
    """重排后条目少了一大截 (flash 实测 38 → 5) → shrink 提示, 不靠模型自己说。"""
    doc = {**DOC, "decisions": [f"决议{i}" for i in range(8)], "open_questions": [f"问题{i}" for i in range(4)]}
    _meeting(tmp_path, doc=doc)
    _fake(monkeypatch, {"reply": "都保留了", "markdown": "# 会\n## 一\n- 决议0\n- 问题0\n", "action_items": []})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="分两块")))
    assert r["shrink"] == {"before": 13, "after": 2}
    _fake(monkeypatch, {"reply": "好", "markdown": "# 会\n" + "".join(f"- 条目{i}\n" for i in range(12)), "action_items": []})
    assert asyncio.run(mr.handle_revise(_p(tmp_path, instruction="分两块")))["shrink"] is None


def test_revise_looks_up_local_material_first(tmp_path, monkeypatch):
    """11/18「这里的小鲶无法调用工具?」: 先查知识库 / 文件 / 邮件, 查到的进提示词, 出处给界面。"""
    _meeting(tmp_path)

    async def found(question, context, call_llm, kw):
        assert "启明科技" in question
        return {"queries": ["启明科技"], "block": "【知识库】启明科技: 福建启明科技信息技术有限公司, CCRC 辅导机构",
                "found": [{"kind": "wiki", "title": "启明科技", "where": "wiki/entities/启明科技.md", "text": "…"}]}
    monkeypatch.setattr(local_lookup, "lookup", found)
    seen = _fake(monkeypatch, {**DOC, "reply": "写成了全称"})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="辅导方是启明科技, 写全称")))
    assert "福建启明科技信息技术有限公司" in seen[0][1]["content"]
    assert "只当材料" in seen[0][0]["content"]
    assert r["sources"] == [{"kind": "wiki", "title": "启明科技", "where": "wiki/entities/启明科技.md"}]


def test_lookup_failure_does_not_block_revise(tmp_path, monkeypatch):
    _meeting(tmp_path)

    async def boom(*a, **k):
        raise RuntimeError("搜索挂了")
    monkeypatch.setattr(local_lookup, "lookup", boom)
    _fake(monkeypatch, {**DOC, "reply": "没改"})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="精简摘要")))
    assert r["reply"] == "没改" and r["sources"] == []


def test_revise_uses_web_material_when_asked(tmp_path, monkeypatch):
    """11/18「为什么不能联网检索」: 要官方要求时上网查, 查到的进提示词 (只当材料、注明出处), 网页排在出处最前面。"""
    _meeting(tmp_path)

    async def web(instruction, title, call_llm, kw):
        assert title == "CCRC整改会议" and kw["auth_token"] == "t"
        return {"wanted": True, "query": "CCRC 信息安全服务资质 整改要求", "error": "",
                "found": [{"kind": "网页", "title": "信息安全服务资质认证实施规则", "where": "https://www.isccc.gov.cn/a.pdf",
                           "text": "7.5 监督审核 …"}]}
    monkeypatch.setattr(web_lookup, "lookup", web)
    seen = _fake(monkeypatch, {**DOC, "reply": "补了官方要求"})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="去权威网站看下 CCRC 的整改要求")))
    prompt = seen[0][1]["content"]
    assert "上网查到的公开资料" in prompt and "7.5 监督审核" in prompt and "注明出处" in prompt
    assert "不要说自己不能联网" in seen[0][0]["content"]
    assert r["sources"][0] == {"kind": "网页", "title": "信息安全服务资质认证实施规则", "where": "https://www.isccc.gov.cn/a.pdf"}
    assert r["web"] == {"query": "CCRC 信息安全服务资质 整改要求", "error": ""}


def test_revise_web_not_allowed_is_told_not_invented(tmp_path, monkeypatch):
    _meeting(tmp_path)

    async def web(*a, **k):
        return {"wanted": True, "query": "CCRC 整改要求", "found": [], "error": "你的账号没开「网页搜索」"}
    monkeypatch.setattr(web_lookup, "lookup", web)
    seen = _fake(monkeypatch, {**DOC, "reply": "没法查"})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="上网查下 CCRC 整改要求")))
    assert "你的账号没开「网页搜索」" in seen[0][1]["content"] and "不要凭印象编" in seen[0][1]["content"]
    assert r["web"]["error"].startswith("你的账号没开")


def test_revise_web_crash_does_not_block(tmp_path, monkeypatch):
    _meeting(tmp_path)

    async def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(web_lookup, "lookup", boom)
    _fake(monkeypatch, {**DOC, "reply": "没改"})
    r = asyncio.run(mr.handle_revise(_p(tmp_path, instruction="精简摘要")))
    assert r["reply"] == "没改" and r["web"] is None
