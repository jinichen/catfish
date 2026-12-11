"""微信推送结尾带一句下一步 (weixin_invite.py): 一阵子没说话才加、推送内容进对话记录。

hermes 的模块用桩代替; 装到真 hermes 上的检查在 test_weixin_resend_on_real_hermes.py。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import time
import types
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
CHAT = "wx-user-1"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CATFISH_HOME", str(tmp_path / "catfish"))
    mirrored: list[tuple] = []

    def resolve_targets(job):
        out = []
        for part in str(job.get("deliver") or "").split(","):
            part = part.strip()
            if part == "weixin":
                out.append({"platform": "weixin", "chat_id": CHAT})
            elif part.startswith("weixin:"):
                out.append({"platform": "weixin", "chat_id": part.split(":", 1)[1]})
            elif part:
                out.append({"platform": part, "chat_id": "x"})
        return out

    cron = types.ModuleType("cron")
    sched = types.ModuleType("cron.scheduler")
    sched._build_job_prompt = lambda job, prerun_script=None, extra_prompt=None, runtime_data_prompt=None: (
        job.get("prompt") if job.get("prompt") is None else str(job.get("prompt")) + (extra_prompt or ""))
    sd = types.ModuleType("cron.scheduler_delivery")
    sd._resolve_delivery_targets = resolve_targets
    cron.scheduler, cron.scheduler_delivery = sched, sd
    gw = types.ModuleType("gateway")
    gm = types.ModuleType("gateway.mirror")

    def mirror_to_session(platform, chat_id, text, source_label="cli", role="assistant", **kw):
        mirrored.append((platform, chat_id, text, role))
        return True

    gm.mirror_to_session = mirror_to_session
    gw.mirror = gm
    for name, mod in {"cron": cron, "cron.scheduler": sched, "cron.scheduler_delivery": sd,
                      "gateway": gw, "gateway.mirror": gm}.items():
        monkeypatch.setitem(sys.modules, name, mod)
    spec = importlib.util.spec_from_file_location("_wi_under_test", PLUGIN_DIR / "weixin_invite.py")
    wi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wi)
    return types.SimpleNamespace(wi=wi, sched=sched, mirrored=mirrored, home=tmp_path / "catfish")


def test_一阵子没说话才算安静_没记录也算(env):
    assert env.wi.is_quiet(CHAT)
    env.wi.note_inbound(CHAT)
    assert not env.wi.is_quiet(CHAT)
    assert env.wi.is_quiet("别的号")
    env.wi.note_inbound(CHAT, now=time.time() - 13 * 3600)
    assert env.wi.is_quiet(CHAT)
    env.wi.note_inbound(CHAT, now=time.time() - 11 * 3600)
    assert not env.wi.is_quiet(CHAT)


def test_推微信且一阵子没说话_提示词末尾加一段_参数原样传(env):
    assert env.wi.install() and env.wi.install()   # 只包一次
    job = {"id": "j", "prompt": "写今天的 AI 日报", "deliver": "weixin"}
    out = env.sched._build_job_prompt(job, extra_prompt="[附]")
    assert out.startswith("写今天的 AI 日报[附]") and out.endswith(env.wi.PROMPT_HINT)
    # 提示里不许教模型说「回 1」那种话 (只出现在「不要写」后面)
    hint = env.wi.PROMPT_HINT
    assert "只问一句" in hint and hint.index("不要写") < hint.index("回复 1")


def test_刚说过话_不推微信_没有提示词_都不加(env):
    env.wi.install()
    assert env.sched._build_job_prompt({"prompt": "p", "deliver": "telegram"}) == "p"
    assert env.sched._build_job_prompt({"prompt": None, "deliver": "weixin"}) is None
    env.wi.note_inbound(CHAT)
    assert env.sched._build_job_prompt({"prompt": "p", "deliver": "weixin"}) == "p"
    # 多个微信号: 有一个安静就加
    assert env.sched._build_job_prompt({"prompt": "p", "deliver": "weixin,weixin:other"}).endswith(env.wi.PROMPT_HINT)


def test_判断出错不影响任务(env, monkeypatch):
    env.wi.install()
    monkeypatch.setattr(sys.modules["cron.scheduler_delivery"], "_resolve_delivery_targets",
                        lambda job: (_ for _ in ()).throw(RuntimeError("boom")))
    assert env.sched._build_job_prompt({"prompt": "p", "deliver": "weixin"}) == "p"
    job = {"deliver": "weixin"}
    assert env.wi.with_session_context(job) is job


def test_推微信的任务带上对话上下文_任务自己写了听它的(env):
    job = {"id": "j", "deliver": "weixin"}
    assert env.wi.with_session_context(job) == {"id": "j", "deliver": "weixin", "attach_to_session": True}
    assert "attach_to_session" not in job                      # 不改原来的
    off = {"id": "j", "deliver": "weixin", "attach_to_session": False}
    assert env.wi.with_session_context(off) is off
    tg = {"id": "j", "deliver": "telegram"}
    assert env.wi.with_session_context(tg) is tg


def test_直连推过的提醒_员工回消息时补进对话_别人的留着_过期的丢(env):
    now = time.time()
    p = env.home / "weixin_direct_sent.jsonl"
    p.parent.mkdir(parents=True)
    p.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in [
        {"text": "⏰ 小鲶提醒: 交月报。现在不方便的话回我一句，我晚点再提醒你", "chat_id": CHAT, "saved_at": now - 60},
        {"text": "太久以前的", "chat_id": CHAT, "saved_at": now - 25 * 3600},
        {"text": "别人的", "chat_id": "other", "saved_at": now - 60},
    ]) + "坏行\n", encoding="utf-8")
    env.wi.on_inbound(CHAT)
    assert len(env.mirrored) == 1
    platform, chat, text, role = env.mirrored[0]
    assert (platform, chat, role) == ("weixin", CHAT, "user") and "交月报" in text
    assert [json.loads(x)["text"] for x in p.read_text(encoding="utf-8").splitlines()] == ["别人的"]
    assert not env.wi.is_quiet(CHAT)                           # 顺手记了他说话的时间
    env.wi.on_inbound(CHAT)
    assert len(env.mirrored) == 1                              # 不重复补
