"""微信补发 (weixin_resend.py): 推送被拒时留内容, 员工在微信里说话时补发。

hermes 的 cron 模块用桩代替; 装到真 hermes 上真调一遍的在 test_weixin_resend_on_real_hermes.py。
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import time
import types
from datetime import datetime, timedelta
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
NOT_READY = ("live adapter send failed: iLink sendmessage session not ready: ret=-2 errcode=None errmsg= "
             "— the user must send the bot a message first (or re-pair)")
CHAT = "wx-user-1"


def _iso(dt: datetime) -> str:
    return dt.astimezone().isoformat()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CATFISH_HOME", str(tmp_path / "catfish"))
    jobs: list[dict] = []
    sent: list[tuple[dict, str, bool]] = []
    replies: list = []  # 依次返回的投递结果; 空了就成功
    updates: list[tuple[str, dict]] = []
    out_dir = tmp_path / "output"

    def deliver(job, content, adapters=None, loop=None, *, for_failure=False):
        sent.append((job, content, for_failure))
        return replies.pop(0) if replies else None

    def resolve_targets(job):
        d = str(job.get("deliver") or "")
        out = []
        for part in d.split(","):
            part = part.strip()
            if part == "weixin" or part == "origin":
                out.append({"platform": "weixin", "chat_id": CHAT})
            elif part.startswith("weixin:"):
                out.append({"platform": "weixin", "chat_id": part.split(":", 1)[1]})
            elif part.startswith("telegram"):
                out.append({"platform": "telegram", "chat_id": "tg"})
        return out

    def archive_answer(text):
        return text.rpartition("## Response")[2].strip() or None

    def update_job(job_id, upd):
        updates.append((job_id, upd))
        for j in jobs:
            if j["id"] == job_id:
                j.update(upd)

    cron = types.ModuleType("cron")
    sched = types.ModuleType("cron.scheduler")
    sched._deliver_result = deliver
    cj = types.ModuleType("cron.jobs")
    cj.load_jobs = lambda: [dict(j) for j in jobs]
    cj.update_job = update_job
    cj.get_cron_output_dir = lambda: out_dir
    sd = types.ModuleType("cron.scheduler_delivery")
    sd._resolve_delivery_targets = resolve_targets
    sp = types.ModuleType("cron.scheduler_prompt")
    sp._archive_answer = archive_answer
    cron.scheduler, cron.jobs, cron.scheduler_delivery, cron.scheduler_prompt = sched, cj, sd, sp
    for name, mod in {"cron": cron, "cron.scheduler": sched, "cron.jobs": cj,
                      "cron.scheduler_delivery": sd, "cron.scheduler_prompt": sp}.items():
        monkeypatch.setitem(sys.modules, name, mod)

    spec = importlib.util.spec_from_file_location("_wr_under_test", PLUGIN_DIR / "weixin_resend.py")
    wr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wr)
    assert wr.install()
    return types.SimpleNamespace(wr=wr, sched=sched, jobs=jobs, sent=sent, replies=replies,
                                 updates=updates, out_dir=out_dir, store=tmp_path / "catfish" / "weixin_resend.json")


def _job(job_id="j1", name="AI六巨头日报", deliver="weixin", kind="cron", ran=None, next_run=None, err=NOT_READY):
    ran = ran or datetime.now()
    return {"id": job_id, "name": name, "deliver": deliver, "schedule": {"kind": kind},
            "last_run_at": _iso(ran), "next_run_at": _iso(next_run or ran + timedelta(days=1)),
            "last_status": "delivery_failed" if err else "ok", "last_delivery_error": err}


def _fail_once(env, job, content="今日日报正文"):
    env.jobs.append(job)
    env.replies.append(NOT_READY)
    assert env.sched._deliver_result(job, content, None, None) == NOT_READY
    env.sent.clear()


def test_会话过期的投递内容被留下_别的失败不留(env):
    _fail_once(env, _job())
    pending = json.loads(env.store.read_text())["pending"]
    assert pending["j1"]["content"] == "今日日报正文"

    env.replies.append("telegram: rate limited")
    env.sched._deliver_result(_job("j2", err="x"), "别的", None, None)
    assert "j2" not in json.loads(env.store.read_text())["pending"]


def test_同一任务之后投递成功_旧的待补发作废(env):
    _fail_once(env, _job())
    env.sched._deliver_result(_job(), "新一期", None, None)
    assert json.loads(env.store.read_text())["pending"] == {}


def test_员工在微信里说话_补发到这个微信号_带补发说明_清掉没送达状态(env):
    _fail_once(env, _job())
    done = env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None)
    assert done == ["j1"]
    job, content, _ = env.sent[0]
    assert job["deliver"] == f"weixin:{CHAT}"
    assert content.startswith("【补发】这条原定 ") and content.endswith("今日日报正文")
    assert env.updates == [("j1", {"last_delivery_error": None, "last_status": "ok"})]
    data = json.loads(env.store.read_text())
    assert data["pending"] == {}
    # 再说一句话不会再补一遍
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == []
    assert len(env.sent) == 1


def test_别人的微信号说话不补(env):
    _fail_once(env, _job())
    assert env.wr.resend_for_chat("someone-else", adapters={"x": 1}, loop=None) == []
    assert env.sent == []
    assert "j1" in json.loads(env.store.read_text())["pending"]


def test_多平台任务只补微信那一路(env):
    _fail_once(env, _job(deliver="telegram,weixin"))
    env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None)
    job, _, _ = env.sent[0]
    assert job["deliver"] == f"weixin:{CHAT}" and "failure_deliver" not in job


def test_补发又被拒_留着等下一句话(env):
    _fail_once(env, _job())
    env.replies.append(NOT_READY)
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == []
    assert "j1" in json.loads(env.store.read_text())["pending"]
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == ["j1"]


def test_别的失败补三次就放弃(env):
    _fail_once(env, _job())
    for _ in range(3):
        env.replies.append("network down")
        env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None)
    assert json.loads(env.store.read_text())["pending"] == {}
    assert len(env.sent) == 3


def _age(env, job_id, hours):
    """待补发是 hours 小时前失败的 (改 saved_at, 并把 jobs.json 的 last_run_at 写成那次)。"""
    data = json.loads(env.store.read_text())
    ts = time.time() - hours * 3600
    data["pending"][job_id]["saved_at"] = ts
    env.store.write_text(json.dumps(data))
    for j in env.jobs:
        if j["id"] == job_id:
            j["last_run_at"] = _iso(datetime.fromtimestamp(ts))


def test_过期不补_一次性任务1小时_周期任务24小时或下一次已经跑过(env):
    now = datetime.now()
    _fail_once(env, _job("once", kind="once"))
    _age(env, "once", 2)
    _fail_once(env, _job("day", next_run=now + timedelta(hours=1)))
    _age(env, "day", 25)
    _fail_once(env, _job("superseded", next_run=now - timedelta(minutes=5)))
    _age(env, "superseded", 3)
    _fail_once(env, _job("fresh"))
    _age(env, "fresh", 3)
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == ["fresh"]
    assert set(json.loads(env.store.read_text())["pending"]) == set()


def test_按hermes真实顺序_投递时last_run_at还是上一次_照样补_说明写这次的时间_清掉状态(env):
    """12/11 真机: hermes 先投递、投完才 mark_job_run 写这次的 last_run_at。投递那一刻 job 里是**昨天**
    的运行时间; 以前拿它当这次的时间, 补发时看着过了 24 小时被当过期丢掉, 日报一直没补上。"""
    now = datetime.now()
    job = _job("daily", ran=now - timedelta(days=1, minutes=2), next_run=now - timedelta(minutes=1))
    env.jobs.append(dict(job))
    env.replies.append(NOT_READY)
    env.sched._deliver_result(job, "今天的日报", None, None)
    # 投完 hermes 才写这次的运行 + 算出明天的下一次
    env.jobs[0].update(last_run_at=_iso(now), next_run_at=_iso(now + timedelta(days=1)),
                       last_status="delivery_failed", last_delivery_error=NOT_READY)
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == ["daily"]
    assert f"原定 {now:%m/%d} " in env.sent[-1][1] and env.sent[-1][1].endswith("今天的日报")
    assert env.updates == [("daily", {"last_delivery_error": None, "last_status": "ok"})]
    # 状态清不掉的情况下也不从运行记录再补一遍
    env.jobs[0]["last_delivery_error"] = NOT_READY
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == []


def test_升级前存的_run_at是上一次的_按失败时间算(env):
    now = datetime.now()
    env.jobs.append(_job("daily", ran=now - timedelta(hours=10), next_run=now + timedelta(hours=14)))
    env.store.parent.mkdir(parents=True, exist_ok=True)
    env.store.write_text(json.dumps({"pending": {"daily": {
        "name": "AI六巨头日报", "run_at": _iso(now - timedelta(days=1, hours=10)),
        "saved_at": time.time() - 10 * 3600, "content": "日报", "for_failure": False, "failures": 0}}, "sent": {}}))
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == ["daily"]
    assert env.updates and env.updates[0][0] == "daily"


def test_任务删了不补(env):
    _fail_once(env, _job())
    env.jobs.clear()
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == []


def test_升级前就失败的_从运行记录取回答补发_只补一次(env):
    job = _job("old")
    env.jobs.append(job)  # 没经过包装: 存储里没有它
    d = env.out_dir / "old"
    d.mkdir(parents=True)
    f = d / "2026-11-10_09-36-45.md"
    f.write_text("# Cron Job: x\n\n## Prompt\n\n问题\n\n## Response\n\n存档里的日报\n", encoding="utf-8")
    ts = datetime.fromisoformat(job["last_run_at"]).timestamp()
    import os
    os.utime(f, (ts, ts))
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == ["old"]
    assert env.sent[0][1].endswith("存档里的日报")
    # update_job 写失败的情况下 (状态还挂着) 也不会重复补: sent 里记着这次运行
    for j in env.jobs:
        j["last_delivery_error"] = NOT_READY
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == []


def test_脚本任务的记录不拿来补(env):
    job = _job("script")
    env.jobs.append(job)
    d = env.out_dir / "script"
    d.mkdir(parents=True)
    f = d / "a.md"
    f.write_text("# Cron Job: x\n\n**Mode:** no_agent\n\n输出\n", encoding="utf-8")
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == []


def test_钩子_微信消息才触发_后台补发_照常分发(env):
    _fail_once(env, _job())
    Platform = types.SimpleNamespace

    async def run(platform):
        ev = types.SimpleNamespace(source=types.SimpleNamespace(platform=Platform(value=platform), chat_id=CHAT))
        gw = types.SimpleNamespace(adapters={"weixin": object()})
        r = await env.wr.pre_gateway_dispatch_hook(event=ev, gateway=gw, session_store=None)
        assert r is None
        for _ in range(50):
            if not env.wr._tasks:
                break
            await asyncio.sleep(0.02)

    asyncio.run(run("telegram"))
    assert env.sent == []
    asyncio.run(run("weixin"))
    assert len(env.sent) == 1


def test_包装只装一次(env):
    first = env.sched._deliver_result
    assert env.wr.install()
    assert env.sched._deliver_result is first


# ── tool-bridge 直连推送 (Windows 提醒 / 工作流推送) ─────────────────────

class _FakeAdapter:
    def __init__(self, results):
        self.results, self.got = list(results), []

    async def send(self, chat_id, content, reply_to=None, metadata=None):
        self.got.append((chat_id, content))
        r = self.results.pop(0) if self.results else "ok"
        return types.SimpleNamespace(success=r == "ok", error=None if r == "ok" else r)


def _direct(env, items):
    p = env.store.parent / "weixin_resend_direct.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")
    return p


def _run_with_loop(fn):
    import threading
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    try:
        return fn(loop)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        t.join(2)


def test_直连推送_补发这个微信号的_过期的丢_别人的留着(env):
    now = time.time()
    p = _direct(env, [
        {"text": "⏰ 小鲶提醒: 交月报", "chat_id": CHAT, "kind": "reminder", "saved_at": now - 600},
        {"text": "⏰ 小鲶提醒: 早过了", "chat_id": CHAT, "kind": "reminder", "saved_at": now - 7200},
        {"text": "工作流结果", "chat_id": CHAT, "kind": "message", "saved_at": now - 7200},
        {"text": "别人的", "chat_id": "other", "kind": "message", "saved_at": now - 60},
        "坏行",
    ])
    ad = _FakeAdapter([])
    _run_with_loop(lambda loop: env.wr.resend_for_chat(CHAT, {"weixin": ad}, loop))
    assert [c for _, c in ad.got] and all(c.startswith("【补发】") for _, c in ad.got)
    assert sorted(c.split("\n\n", 1)[1] for _, c in ad.got) == ["⏰ 小鲶提醒: 交月报", "工作流结果"]
    left = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    assert [i["text"] for i in left] == ["别人的"]
    assert not list(p.parent.glob(".*.claim"))


def test_直连推送_又被拒留着_别的错三次放弃(env):
    p = _direct(env, [{"text": "a", "chat_id": CHAT, "kind": "message", "saved_at": time.time()}])
    ad = _FakeAdapter([NOT_READY, "boom", "boom", "boom"])
    for _ in range(4):
        _run_with_loop(lambda loop: env.wr.resend_for_chat(CHAT, {"weixin": ad}, loop))
    assert len(ad.got) == 4
    assert not p.exists() or p.read_text(encoding="utf-8").strip() == ""


# ── 12/11 断网没发出去的: 网络恢复就补, 不用等员工说话 ─────────────────────

# 12/11 真机网关日志里的原样错误 (电脑睡醒 / 有线断了还没切到热点, 整机没 DNS)
DNS_FAIL = ("Weixin send failed: Cannot connect to host ilinkai.weixin.qq.com:443 ssl:default "
            "[nodename nor servname provided, or not known] (target weixin:wx-user-1)")


@pytest.mark.parametrize("err", [
    DNS_FAIL,
    "Cannot connect to host ilinkai.weixin.qq.com:443 ssl:default [None]",
    "Cannot connect to host 127.0.0.1:7897 ssl:default [Connect call failed ('127.0.0.1', 7897)]",
    "ClientConnectorDNSError: [Errno -2] Name or service not known",
    "Temporary failure in name resolution",
    "[Errno 11001] getaddrinfo failed",
])
def test_断网的错误认得出(env, err):
    assert env.wr.is_never_sent(err)
    assert env.wr._reason(err) == "network"


@pytest.mark.parametrize("err", [
    NOT_READY,
    "TimeoutError: standalone send timed out after 60s",   # 可能已经送到, 补了会重复
    "Server disconnected",
    "telegram: rate limited",
    None,
    DNS_FAIL + "; queued text for weixin:wx-user-1 for redelivery once the live adapter reconnects",
])
def test_可能已送到的_会话过期的_hermes自己排队的_都不算断网(env, err):
    assert not env.wr.is_never_sent(err)


def test_断网的投递内容被留下_标明原因(env):
    env.jobs.append(_job(err=DNS_FAIL))
    env.replies.append(DNS_FAIL)
    env.sched._deliver_result(_job(err=DNS_FAIL), "今日日报正文", None, None)
    entry = json.loads(env.store.read_text())["pending"]["j1"]
    assert entry["reason"] == "network" and entry["content"] == "今日日报正文"


def test_后台重试只补断网的_说明写断网_会话过期的不白打接口(env):
    env.jobs.append(_job("j1", err=DNS_FAIL))
    env.replies.append(DNS_FAIL)
    env.sched._deliver_result(_job("j1", err=DNS_FAIL), "日报A", None, None)
    _fail_once(env, _job("j2", name="周扫描"), "周扫描B")
    assert env.wr.network_chat_ids() == {CHAT}

    done = env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None, only="network")
    assert done == ["j1"]
    assert len(env.sent) == 1
    content = env.sent[0][1]
    assert "当时电脑断网没发出去" in content and content.endswith("日报A")
    pending = json.loads(env.store.read_text())["pending"]
    assert list(pending) == ["j2"]   # 会话过期的还留着, 等员工说话
    assert env.wr.network_chat_ids() == set()


def test_补发时还断着网_接着等_不算失败次数(env):
    env.jobs.append(_job(err=DNS_FAIL))
    env.replies.append(DNS_FAIL)
    env.sched._deliver_result(_job(err=DNS_FAIL), "日报", None, None)
    for _ in range(5):
        env.replies.append(DNS_FAIL)
        assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None, only="network") == []
    entry = json.loads(env.store.read_text())["pending"]["j1"]
    assert entry["failures"] == 0 and entry["reason"] == "network"
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None, only="network") == ["j1"]


def test_员工说话时断网的也一起补(env):
    env.jobs.append(_job(err=DNS_FAIL))
    env.replies.append(DNS_FAIL)
    env.sched._deliver_result(_job(err=DNS_FAIL), "日报", None, None)
    assert env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None) == ["j1"]


def test_重试循环_有就补_补完退出_网关关了退出(env):
    env.jobs.append(_job(err=DNS_FAIL))
    env.replies.append(DNS_FAIL)
    env.sched._deliver_result(_job(err=DNS_FAIL), "日报", None, None)
    env.replies.append(DNS_FAIL)   # 第一轮还断着
    naps: list[float] = []
    loop = types.SimpleNamespace(is_closed=lambda: False)
    env.wr.network_retry_loop({"x": 1}, loop, interval=7, sleep=naps.append)
    assert naps == [7, 7, 7]       # 断着 → 补上 → 没有了, 退出
    assert [c for _, c, _ in env.sent][-1].endswith("日报")
    assert json.loads(env.store.read_text())["pending"] == {}

    env.jobs[0]["last_delivery_error"] = None
    env.replies.append(DNS_FAIL)
    env.sched._deliver_result(_job(err=DNS_FAIL), "日报2", None, None)
    closed = types.SimpleNamespace(is_closed=lambda: True)
    n = len(env.sent)
    env.wr.network_retry_loop({"x": 1}, closed, interval=0, sleep=lambda s: None)
    assert len(env.sent) == n


def test_起后台重试_只起一个_没有断网待补发不起(env, monkeypatch):
    started = []

    class FakeThread:
        def __init__(self, target, args, name, daemon):
            self.args = args

        def start(self):
            started.append(self.args)

        def is_alive(self):
            return True

    monkeypatch.setattr(env.wr.threading, "Thread", FakeThread)
    loop = object()
    assert env.wr.start_network_retry({"x": 1}, loop) is False   # 没有待补发
    env.jobs.append(_job(err=DNS_FAIL))
    env.replies.append(DNS_FAIL)
    env.sched._deliver_result(_job(err=DNS_FAIL), "日报", {"x": 1}, loop)   # 投递失败当场起
    assert len(started) == 1
    assert env.wr.start_network_retry({"x": 1}, loop) is False   # 已经在试
    assert env.wr.start_network_retry(None, loop) is False


def test_直连推送_断网的后台补_会话过期的不补(env):
    now = time.time()
    p = _direct(env, [
        {"text": "⏰ 小鲶提醒: 交月报", "chat_id": CHAT, "kind": "reminder", "saved_at": now - 60, "reason": "network"},
        {"text": "工作流结果", "chat_id": CHAT, "kind": "message", "saved_at": now - 60},
    ])
    assert env.wr.network_chat_ids() == {CHAT}
    ad = _FakeAdapter([DNS_FAIL])
    _run_with_loop(lambda loop: env.wr.resend_for_chat(CHAT, {"weixin": ad}, loop, only="network"))
    _run_with_loop(lambda loop: env.wr.resend_for_chat(CHAT, {"weixin": ad}, loop, only="network"))
    assert len(ad.got) == 2 and "当时电脑断网没发出去" in ad.got[1][1]
    left = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    assert [i["text"] for i in left] == ["工作流结果"]
    assert env.wr.network_chat_ids() == set()


# ── 12/11 推送结尾带一句下一步 (weixin_invite.py) 的接线 ───────────────────

def test_推微信的投递和补发都带对话上下文_员工回复时小鲶看得到内容(env):
    _fail_once(env, _job())
    env.sched._deliver_result(_job("j9"), "新一期", None, None)
    assert env.sent[-1][0].get("attach_to_session") is True
    env.sched._deliver_result(_job("tg", deliver="telegram"), "别的平台", None, None)
    assert "attach_to_session" not in env.sent[-1][0]
    env.wr.resend_for_chat(CHAT, adapters={"x": 1}, loop=None)
    resent = [j for j, c, _ in env.sent if c.startswith("【补发】")]
    assert resent and resent[0].get("attach_to_session") is True


def test_钩子_分发前记下员工说话的时间(env):
    async def run():
        ev = types.SimpleNamespace(source=types.SimpleNamespace(platform=types.SimpleNamespace(value="weixin"), chat_id=CHAT))
        await env.wr.pre_gateway_dispatch_hook(event=ev, gateway=types.SimpleNamespace(adapters={"weixin": object()}))
        # 返回时已经记好 (不是丢给后台): 这一轮小鲶就该看到
        assert CHAT in json.loads((env.store.parent / "weixin_last_inbound.json").read_text())
        for _ in range(50):
            if not env.wr._tasks:
                break
            await asyncio.sleep(0.02)

    asyncio.run(run())


# ── 12/26 员工说一句话, 微信最多让连着发 10 条: 先回答, 再用剩下的条数补 ─────────────

class _QuotaAdapter:
    """按 100 字一条拆; _active_sessions 有这个微信号 = 还在回答。"""

    def __init__(self):
        self._active_sessions = {}

    def format_message(self, text):
        return text

    def _split_text(self, text):
        return [text[i:i + 100] for i in range(0, len(text), 100)]


def _report(n=30, head="# 日报"):
    return "\n\n".join([head, *(f"第 {i} 条要闻的正文内容写在这里" for i in range(n))])


def _pending(env):
    return json.loads(env.store.read_text())["pending"]


def test_先回答再补发_回答完之前一条都不发(env, monkeypatch):
    _fail_once(env, _job())
    monkeypatch.setattr(env.wr, "REPLY_POLL_S", 0.01)
    ad = _QuotaAdapter()
    ad._active_sessions[f"agent:main:weixin:dm:{CHAT}"] = object()

    async def run():
        ev = types.SimpleNamespace(source=types.SimpleNamespace(platform=types.SimpleNamespace(value="weixin"), chat_id=CHAT))
        await env.wr.pre_gateway_dispatch_hook(event=ev, gateway=types.SimpleNamespace(adapters={"weixin": ad}))
        await asyncio.sleep(0.15)
        assert env.sent == []
        ad._active_sessions.clear()
        for _ in range(100):
            if not env.wr._tasks:
                break
            await asyncio.sleep(0.02)

    asyncio.run(run())
    assert len(env.sent) == 1


def test_剩下的条数不够_这次不补_内容还在(env):
    _fail_once(env, _job())
    env.wr._quota().reset(CHAT)
    env.wr._quota().add(CHAT, 8)   # 只剩留给审批和提醒的 2 条
    assert env.wr.resend_for_chat(CHAT, {"weixin": _QuotaAdapter()}, None) == []
    assert env.sent == [] and "j1" in _pending(env)
    env.wr._quota().reset(CHAT)    # 他又说了一句
    assert env.wr.resend_for_chat(CHAT, {"weixin": _QuotaAdapter()}, None) == ["j1"]


def test_放不下的分段发_下次说话接着_拼起来一字不少(env):
    body = _report(90)
    _fail_once(env, _job(), body)
    ad, got = _QuotaAdapter(), []
    for _ in range(10):
        env.wr._quota().reset(CHAT)
        done = env.wr.resend_for_chat(CHAT, {"weixin": ad}, None)
        text = env.sent[-1][1]
        assert len(ad._split_text(text)) <= 8
        got.append(text.split("\n\n", 1)[1].replace(env.wr.MORE_NOTE, ""))
        if done:
            break
        assert text.endswith(env.wr.MORE_NOTE)
    assert len(got) > 2 and "\n\n".join(got) == body
    assert env.sent[0][1].startswith("【补发】") and env.sent[1][1].startswith("【接着发】「AI六巨头日报」")
    assert env.wr.MORE_NOTE not in env.sent[-1][1] and _pending(env) == {}


def test_日报和它的失败补推内容一样_只补一份_两边状态都清掉(env):
    body = _report(20)
    _fail_once(env, _job("daily"), body + "\n\n要不要我把存储那几家单独展开算一版？")
    _fail_once(env, _job("watcher", name="日报-失败补推"), body)
    assert env.wr.resend_for_chat(CHAT, {"weixin": _QuotaAdapter()}, None) == ["daily", "watcher"]
    assert len(env.sent) == 1
    assert {j for j, _ in env.updates} == {"daily", "watcher"} and _pending(env) == {}


def test_内容不一样的不会被当成重复(env):
    _fail_once(env, _job("a"), "\n".join(f"甲项目第 {i} 项进展正常推进" for i in range(8)))
    _fail_once(env, _job("b", name="周扫描"), "\n".join(f"乙项目第 {i} 项等对方回复中" for i in range(8)))
    _fail_once(env, _job("c", name="短的"), "没有新邮件")
    _fail_once(env, _job("d", name="短的2"), "没有新邮件")
    assert env.wr.resend_for_chat(CHAT, {"weixin": _QuotaAdapter()}, None) == ["a", "b", "c", "d"]
    assert len(env.sent) == 4


def test_补到一半员工又说话_停下先回答(env):
    ad = _QuotaAdapter()
    _fail_once(env, _job("a"), "甲")
    _fail_once(env, _job("b", name="乙"), "乙")
    env.wr._orig_deliver, orig = (lambda *a, **k: (ad._active_sessions.update({CHAT: 1}), orig(*a, **k))[1]), env.wr._orig_deliver
    assert env.wr.resend_for_chat(CHAT, {"weixin": ad}, None) == ["a"]
    assert list(_pending(env)) == ["b"]


def test_正常推送发到一半被拒_只留没发出去的那段(env):
    env.jobs.append(_job())

    def half(job, content, *a, **k):
        env.wr._quota()._partial = (time.time(), "后半段\n\nTo stop or manage this job, send me a new message (e.g. \"stop reminder x\").")
        return "live adapter send to weixin:x delivered 3 of 7 chunks, then failed: " + NOT_READY

    env.wr.wrap_deliver_result(half)(_job(), "前半段\n\n后半段", None, None)
    assert _pending(env)["j1"]["content"] == "后半段" and _pending(env)["j1"]["continued"] is True


def test_直连提醒也只用剩下的条数(env):
    p = _direct(env, [{"text": f"提醒{i}", "chat_id": CHAT, "kind": "message", "saved_at": time.time()} for i in range(3)])
    env.wr._quota().reset(CHAT)
    env.wr._quota().add(CHAT, 8)
    ad = _FakeAdapter([])
    _run_with_loop(lambda loop: env.wr.resend_for_chat(CHAT, {"weixin": ad}, loop))
    assert ad.got == [] and len(p.read_text(encoding="utf-8").splitlines()) == 3
