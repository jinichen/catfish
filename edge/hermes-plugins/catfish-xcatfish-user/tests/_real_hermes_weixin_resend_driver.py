"""在**真 hermes 的 venv** 里跑: 把微信补发装到真 hermes 上, 走一遍「推送被拒 → 员工说话 → 补发」。

由 tests/test_weixin_resend_on_real_hermes.py 用 `$HERMES_ROOT/venv/bin/python` 起子进程调用,
HERMES_HOME 指向临时目录。微信适配器用假的 (第一次按 iLink 的原话拒绝, 之后收下), 其余都是真 hermes:
真的 cron.jobs 建任务、真的 _deliver_result 投递 (live 通道 → standalone 兜底)、真的 update_job。
结果按行打 JSON: {"check", "ok", "detail"}。
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
import os
import sys
import threading
import types
from pathlib import Path

HERMES_ROOT = Path(sys.argv[1]).resolve()
PLUGIN_DIR = Path(sys.argv[2]).resolve()
sys.path[:0] = [str(HERMES_ROOT)]
CHAT = "o9cq80_fake_user@im.wechat"


def report(check: str, ok: bool, detail: str = "") -> None:
    print(json.dumps({"check": check, "ok": bool(ok), "detail": detail}, ensure_ascii=False), flush=True)


def _ensure_weixin_platform():
    """v0.23.6 起微信离开 hermes 核心: 像 Companion 那样把自带的官方微信插件装进 HERMES_HOME/plugins/weixin 并启用。"""
    from gateway.config import Platform
    if hasattr(Platform, "WEIXIN"):
        return Platform.WEIXIN
    import shutil
    home = Path(os.environ["HERMES_HOME"])
    dest = home / "plugins" / "weixin"
    if not dest.exists():
        shutil.copytree(PLUGIN_DIR.parent / "hermes-weixin", dest,
                        ignore=shutil.ignore_patterns("ORIGIN.md", "__pycache__"))
    cfg = home / "config.yaml"
    if not cfg.exists():
        cfg.write_text("plugins:\n  enabled:\n  - weixin\n", encoding="utf-8")
    from hermes_cli.plugins import discover_plugins
    discover_plugins(force=True)
    return Platform("weixin")


def main() -> None:
    os.environ["CATFISH_HOME"] = str(Path(os.environ["HERMES_HOME"]).parent / ".catfish")
    from gateway.config import Platform
    WEIXIN = _ensure_weixin_platform()
    report("微信平台可用 (核心自带或装了自带的官方微信插件)", WEIXIN is not None and WEIXIN.value == "weixin")
    from gateway.platforms.base import SendResult
    from cron import scheduler as sched
    from cron import jobs as cj

    original = sched._deliver_result
    spec = importlib.util.spec_from_file_location("_wr_real", PLUGIN_DIR / "weixin_resend.py")
    wr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wr)
    report("装上了: cron.scheduler._deliver_result 换成了包装", wr.install()
           and getattr(sched._deliver_result, "_catfish_weixin_resend", False))

    # 还有谁在模块层攥着原函数? 有 = 那条投递路径绕过了包装 (P27 那种死法)
    for pkg in ("cron", "gateway"):
        root = importlib.import_module(pkg)
        import pkgutil
        for info in pkgutil.walk_packages(root.__path__, prefix=pkg + "."):
            if ".tests" in info.name or info.name.endswith("__main__"):
                continue
            try:
                importlib.import_module(info.name)
            except Exception:  # noqa: BLE001
                pass
    holders = [f"{n}.{a}" for n, m in list(sys.modules.items()) if isinstance(m, types.ModuleType)
               and not n.startswith("_wr") for a, v in list(vars(m).items()) if v is original
               and not (n == "cron.scheduler_delivery" and a == "_deliver_result")]
    report("没有模块攥着原 _deliver_result (投递都经过包装)", not holders, ", ".join(holders))

    calls: list[str] = []

    class FakeWeixin:
        platform = WEIXIN
        name = "weixin"
        is_connected = True

        async def send(self, chat_id, content, reply_to=None, metadata=None):
            calls.append(content)
            if len(calls) == 1:
                return SendResult(success=False, error=(
                    "iLink sendmessage session not ready: ret=-2 errcode=None errmsg=unknown error"
                    " — the user must send the bot a message first (or re-pair)"))
            return SendResult(success=True, message_id=f"m{len(calls)}")

        def __getattr__(self, item):  # 其余 hermes 可能探的属性: 没有
            raise AttributeError(item)

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    adapters = {WEIXIN: FakeWeixin()}

    job = cj.create_job(prompt="写日报", schedule="30 9 * * 1-5", name="测试日报", deliver=f"weixin:{CHAT}")
    # hermes 的真实顺序: 先投递 (那时 last_run_at 还是**上一次**运行, 日报就是昨天), 投完才写这次的
    import datetime as _dt
    _now = _dt.datetime.now().astimezone()
    cj.update_job(job["id"], {"last_run_at": (_now - _dt.timedelta(days=1)).isoformat(),
                              "last_status": "ok"})
    job = cj.get_job(job["id"])
    err = sched._deliver_result(job, "日报正文 ABC", adapters, loop)
    report("真投递: 假微信按 iLink 原话拒绝, 返回的错误认得出是会话过期",
           wr.is_session_not_ready(err), str(err)[:300])
    cj.update_job(job["id"], {"last_run_at": _now.isoformat(), "last_status": "delivery_failed",
                              "last_delivery_error": err})
    store = json.loads(Path(os.environ["CATFISH_HOME"], "weixin_resend.json").read_text())
    report("内容留下了", store["pending"].get(job["id"], {}).get("content") == "日报正文 ABC", json.dumps(store)[:300])

    done = wr.resend_for_chat(CHAT, adapters, loop)
    report("员工说话后补发成功", done == [job["id"]], f"done={done} calls={len(calls)}")
    report("补发内容带补发说明和原文", len(calls) == 2 and calls[1].count("【补发】") == 1 and "日报正文 ABC" in calls[1],
           (calls[1][:200] if len(calls) > 1 else ""))
    after = cj.get_job(job["id"])
    report("真 update_job 清掉了没送达状态", after.get("last_delivery_error") is None and after.get("last_status") == "ok",
           f"{after.get('last_status')} {after.get('last_delivery_error')}")
    again = wr.resend_for_chat(CHAT, adapters, loop)
    report("再说一句话不重复补发", again == [] and len(calls) == 2, f"{again} {len(calls)}")

    # tool-bridge 直连推送 (Windows 提醒) 被拒后留下的, 走网关的微信通道补发
    import time as _t
    qf = Path(os.environ["CATFISH_HOME"], "weixin_resend_direct.jsonl")
    qf.write_text(json.dumps({"text": "⏰ 小鲶提醒: 交月报", "chat_id": CHAT, "kind": "reminder",
                              "saved_at": _t.time() - 60}, ensure_ascii=False) + "\n", encoding="utf-8")
    n = len(calls)
    wr.resend_for_chat(CHAT, adapters, loop)
    report("提醒推送补发: 经网关微信通道发出, 文件清空",
           len(calls) == n + 1 and calls[-1].endswith("⏰ 小鲶提醒: 交月报") and "【补发】" in calls[-1]
           and (not qf.exists() or qf.read_text(encoding="utf-8").strip() == ""),
           calls[-1][:120])

    # 12/11 断网: 请求没出本机 (DNS 失败)。真 hermes 投递返回的错误要认得出是断网, 并且 hermes
    # 自己不排队重投 (排了就交给它); 网络恢复后后台重试只补这一类, 说明写断网
    dns = ("Cannot connect to host ilinkai.weixin.qq.com:443 ssl:default "
           "[nodename nor servname provided, or not known]")
    offline = {"on": True}

    class OfflineWeixin(FakeWeixin):
        async def send(self, chat_id, content, reply_to=None, metadata=None):
            if offline["on"]:
                return SendResult(success=False, error=dns)
            return await FakeWeixin.send(self, chat_id, content, reply_to, metadata)

    adapters2 = {WEIXIN: OfflineWeixin()}
    job2 = cj.create_job(prompt="写日报", schedule="30 9 * * 1-5", name="断网日报", deliver=f"weixin:{CHAT}")
    cj.update_job(job2["id"], {"last_run_at": __import__("datetime").datetime.now().astimezone().isoformat(),
                               "last_status": "delivery_failed"})
    job2 = cj.get_job(job2["id"])
    err2 = sched._deliver_result(job2, "断网时的日报 XYZ", adapters2, loop)
    report("真投递: 断网时返回的错误认得出是断网 (hermes 没自己排队)", wr.is_never_sent(err2), str(err2)[:300])
    cj.update_job(job2["id"], {"last_delivery_error": err2})
    store = json.loads(Path(os.environ["CATFISH_HOME"], "weixin_resend.json").read_text())
    report("断网的内容留下了, 标了 network",
           store["pending"].get(job2["id"], {}).get("reason") == "network", json.dumps(store)[:300])
    offline["on"] = False
    n = len(calls)
    done = wr.resend_for_chat(CHAT, adapters2, loop, only="network")
    report("网络恢复后后台补发成功, 说明写断网",
           done == [job2["id"]] and len(calls) == n + 1 and "电脑断网" in calls[-1] and "断网时的日报 XYZ" in calls[-1],
           f"done={done} {calls[-1][:120] if calls else ''}")

    # 12/11 推送结尾带一句下一步 (weixin_invite.py): 真 hermes 上提示词包装生效、对话上下文的开关 hermes 认
    wi = wr._invite()
    report("结尾那一句: cron.scheduler._build_job_prompt 换成了包装",
           getattr(sched._build_job_prompt, "_catfish_weixin_invite", False))
    import inspect
    src = inspect.getsource(sched)
    report("真 hermes 按模块全局名调 _build_job_prompt (换属性能生效)",
           "prompt = _build_job_prompt(" in src and "scheduler_prompt._build_job_prompt(" not in src)
    job3 = cj.create_job(prompt="写今天的日报", schedule="30 9 * * 1-5", name="邀请日报", deliver=f"weixin:{CHAT}")
    Path(os.environ["CATFISH_HOME"], wi.INBOUND_FILE).unlink(missing_ok=True)
    quiet_prompt = sched._build_job_prompt(cj.get_job(job3["id"]))
    report("一阵子没说话: 真提示词末尾带那一段", isinstance(quiet_prompt, str) and quiet_prompt.endswith(wi.PROMPT_HINT)
           and "写今天的日报" in quiet_prompt, str(quiet_prompt)[-200:])
    wi.note_inbound(CHAT)
    fresh_prompt = sched._build_job_prompt(cj.get_job(job3["id"]))
    report("刚说过话: 真提示词不加", isinstance(fresh_prompt, str) and wi.PROMPT_HINT not in fresh_prompt
           and "写今天的日报" in fresh_prompt, str(fresh_prompt)[-200:])
    from cron import scheduler_delivery as sdel
    ctx_job = wi.with_session_context(cj.get_job(job3["id"]))
    targets = sdel._resolve_delivery_targets(ctx_job)
    report("带上 attach_to_session 后 hermes 认: 推送会记进这个微信号的对话",
           sdel._cron_mirror_delivery_enabled(ctx_job, {}) is True and bool(targets)
           and all(sdel._target_mirror_eligible(ctx_job, t, global_mirror=True) for t in targets),
           json.dumps(targets, ensure_ascii=False, default=str)[:200])
    from gateway.mirror import mirror_to_session
    params = inspect.signature(mirror_to_session).parameters
    report("gateway.mirror.mirror_to_session 还是这组参数", all(k in params for k in ("source_label", "role"))
           and list(params)[:3] == ["platform", "chat_id", "message_text"], str(list(params)))

    # 12/16 真机: 网关同时跑专家身份 (multiplexing) 时, 「deliver=weixin」走主页频道要读 WEIXIN_HOME_CHANNEL,
    # 不在本身份的 secret scope 里会抛 UnscopedSecretError, 补发整条跳过
    try:
        from agent.secret_scope import reset_multiplex_context, set_multiplex_context
    except ImportError:
        set_multiplex_context = None
    if set_multiplex_context is not None:
        env = Path(os.environ["HERMES_HOME"]) / ".env"
        env.write_text(env.read_text(encoding="utf-8") if env.exists() else "", encoding="utf-8")
        with env.open("a", encoding="utf-8") as f:
            f.write(f"\nWEIXIN_HOME_CHANNEL={CHAT}\n")
        tok = set_multiplex_context(True)
        try:
            ids = wr._weixin_chat_ids({"id": "mx", "name": "多身份", "deliver": "weixin"})
            report("多身份网关下解析主页频道不报错, 认得出微信会话", ids == {CHAT}, str(ids))
        except Exception as e:  # noqa: BLE001
            report("多身份网关下解析主页频道不报错, 认得出微信会话", False, repr(e)[:300])
        finally:
            reset_multiplex_context(tok)

    # 12/26 真机: 员工说一句话后微信只收 10 条, 补发两份日报把额度用光, 他这句话的回答被拒。
    # 用网关真正用的微信适配器, 只把最底下的 HTTP 换成「第 11 条起拒绝」的假接口
    mod = wr._sibling("weixin_compat").current_module()
    report("条数统计装在网关真正用的微信模块上", getattr(mod._send_items, "_catfish_quota", False), mod.__name__)
    from gateway.config import PlatformConfig
    real = mod.WeixinAdapter(PlatformConfig(enabled=True, token="t", extra={"account_id": "a", "send_chunk_delay_seconds": "0"}))
    real._send_session = object()
    real._token = "t"
    wire: list[str] = []
    room = {"n": 10}

    async def fake_post(session, **kw):
        if kw.get("endpoint") != mod.EP_SEND_MESSAGE:
            return {"ret": 0}
        if room["n"] <= 0:
            return {"ret": -2, "errmsg": "prepare failed"}
        room["n"] -= 1
        wire.append(kw["payload"]["msg"]["item_list"][0]["text_item"]["text"])
        return {"ret": 0}

    mod._api_post = fake_post
    adapters3 = {WEIXIN: real}
    paras = [f"## 第 {i} 节\n\n" + "\n".join(f"- 第 {i} 节第 {k} 条要闻, 数字 {i * 100 + k}, 后面是解释说明的文字" for k in range(30))
             for i in range(9)]
    body = "\n\n".join(paras)
    room["n"] = 0
    ids = []
    for nm, txt in (("额度日报", body + "\n\n要不要我展开讲一条？"), ("额度日报-失败补推", body)):
        j = cj.create_job(prompt="x", schedule="30 9 * * 1-5", name=nm, deliver=f"weixin:{CHAT}")
        cj.update_job(j["id"], {"last_run_at": _dt.datetime.now().astimezone().isoformat()})
        e = sched._deliver_result(cj.get_job(j["id"]), txt, adapters3, loop)
        cj.update_job(j["id"], {"last_delivery_error": e, "last_status": "delivery_failed"})
        ids.append(j["id"])
    # v1.1.3 + 微信插件 2.0.8 起上游也会留「要等员工说话」的推送; 定时任务的归我们补, 两边都留就发两遍
    from gateway import delivery_ledger as dl
    if hasattr(dl, "claim_after_peer_wrote"):
        rows = dl.claim_after_peer_wrote.__wrapped__("weixin", CHAT, still_wanted=lambda *_: True)
        report("定时任务的推送没有同时留在上游 (不会发两遍)", rows == [], str(rows)[:300])
    else:
        report("定时任务的推送没有同时留在上游 (不会发两遍)", True, "这版 hermes 不留")
    wr.REPLY_POLL_S = 0.05

    def say_something() -> bool:
        """员工发一句话, 小鲶答一句, 答完再补发。返回回答有没有送到。"""
        room["n"] = 10
        real._active_sessions[f"agent:main:weixin:dm:{CHAT}"] = asyncio.Event()
        ev = types.SimpleNamespace(source=types.SimpleNamespace(platform=WEIXIN, chat_id=CHAT))
        asyncio.run_coroutine_threadsafe(
            wr.pre_gateway_dispatch_hook(event=ev, gateway=types.SimpleNamespace(adapters=adapters3)), loop).result(10)
        _t.sleep(0.5)
        before = len(wire)
        ok = asyncio.run_coroutine_threadsafe(real.send(CHAT, "这是对员工这句话的回答"), loop).result(30).success
        first = len(wire) == before + 1 and "回答" in wire[-1]
        real._active_sessions.clear()
        for _ in range(400):
            if not wr._tasks:
                break
            _t.sleep(0.05)
        return ok and first

    rounds = []
    for _ in range(4):
        start = len(wire)
        rounds.append((say_something(), len(wire) - start, room["n"]))
        if not any(i in json.loads(Path(os.environ["CATFISH_HOME"], "weixin_resend.json").read_text())["pending"] for i in ids):
            break
    got = "\n".join(wire)
    lines = [ln for ln in body.splitlines() if ln.startswith("- ")]
    report("员工的回答每次都先送到, 补发后还剩 2 条以上", len(rounds) > 1 and all(a and left >= 2 for a, _, left in rounds), str(rounds))
    missing = [ln for ln in lines if got.count(ln[2:]) != 1]
    report("日报分几次补完, 每行正好一次, 失败补推那份不重复发", not missing and "接着发" in got, f"{rounds} {len(missing)} {missing[:2]}")
    report("两个任务的没送达状态都清掉了", all(cj.get_job(i).get("last_delivery_error") is None for i in ids))
    # 正常推送碰上额度用光: 只留没发出去的那几段
    room["n"] = 3
    j = cj.create_job(prompt="x", schedule="30 9 * * 1-5", name="半截日报", deliver=f"weixin:{CHAT}")
    at = len(wire)
    sched._deliver_result(cj.get_job(j["id"]), body, adapters3, loop)
    kept = json.loads(Path(os.environ["CATFISH_HOME"], "weixin_resend.json").read_text())["pending"].get(j["id"], {}).get("content", "")
    sent_part = "\n".join(wire[at:])
    report("推到一半被拒: 只留没发出去的部分", len(wire) == at + 3 and bool(kept) and "To stop or manage" not in kept
           and all((ln[2:] in sent_part) != (ln[2:] in kept) for ln in lines), f"{len(wire) - at} {len(kept)}")

    # 12/26 真机: 员工给新审批回的「1」、原样再发一遍的话都被适配器的内容去重悄悄丢掉
    sys.path.insert(0, str(PLUGIN_DIR))
    import plugin_approval_ux as ux
    ux._apply_p56(mod)
    seen_texts: list[str] = []
    real._enqueue_text_event = lambda event: seen_texts.append(event.text)
    real._is_dm_intake_allowed = lambda sender: True
    real._is_dm_sender_approved = lambda sender, chat: True
    real._poll_session = object()
    real._typing_cache.set(CHAT, "ticket")
    n_msg = [0]

    def inbound(text, created, client=None):
        n_msg[0] += 1
        asyncio.run_coroutine_threadsafe(real._process_message({
            "from_user_id": CHAT, "message_id": f"in{n_msg[0]}", "client_id": client or f"c{n_msg[0]}",
            "create_time_ms": int(created * 1000), "context_token": "ct",
            "item_list": [{"type": mod.ITEM_TEXT, "text_item": {"text": text}}]}), loop).result(10)

    t0 = _t.time()
    inbound("1", t0 - 30)
    ux.format_approval_prompt("rm -r x", "recursive delete")
    inbound("1", t0 - 30, "c1")
    held = list(seen_texts)
    inbound("1", _t.time() + 5)
    report("真适配器: 新审批后再回的「1」收得到, 旧「1」重投不能替员工批准", held == ["1"] and seen_texts == ["1", "1"],
           f"{held} {seen_texts}")
    seen_texts.clear()
    inbound("把测试文件删掉", t0, "s1")
    inbound("把测试文件删掉", t0, "s1")
    once = list(seen_texts)
    inbound("把测试文件删掉", t0 + 12, "s2")
    report("真适配器: 一样的话再发一次收得到, 通道重投照旧丢", len(once) == 1 and len(seen_texts) == 2, f"{once} {seen_texts}")

    # 钩子名在 hermes 的合法清单里, 并且 hermes 会 await async 回调
    from hermes_cli.plugins import VALID_HOOKS
    report("pre_gateway_dispatch 是 hermes 认的钩子", "pre_gateway_dispatch" in VALID_HOOKS)
    loop.call_soon_threadsafe(loop.stop)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        import traceback
        report("驱动跑完", False, traceback.format_exc()[-1500:])
    else:
        report("驱动跑完", True)
