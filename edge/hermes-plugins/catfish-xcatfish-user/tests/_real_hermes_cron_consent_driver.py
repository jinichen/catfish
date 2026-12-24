"""在**真 hermes 的 venv** 里跑: 微信 / Companion 里建、改定时任务, 走真的 cronjob_manage + 真的审批队列 + 真的文案。

由 tests/test_p67_cron_consent.py 起子进程调用, HERMES_HOME 指向临时目录。只有判断用的 AI 是假的。
结果按行打 JSON: {"check", "ok", "detail"}; hermes < v1.1.0 (没有同意闸) 打一行 {"skip": ...}。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import types
from pathlib import Path

HERMES_ROOT, PLUGIN_DIR = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
sys.path[:0] = [str(HERMES_ROOT), str(PLUGIN_DIR)]
READ_ONLY = {"web", "search", "x_search", "vision", "session_search", "no_mcp"}


def report(check: str, ok: bool, detail: object = "") -> None:
    print(json.dumps({"check": check, "ok": bool(ok), "detail": str(detail)[:600]}, ensure_ascii=False), flush=True)


def main() -> None:
    home = Path(os.environ["HERMES_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        "model:\n  default: fake\nmcp_servers:\n  catfish:\n    command: /bin/true\n    enabled: true\n", encoding="utf-8")
    (home / "scripts").mkdir(exist_ok=True)
    (home / "scripts" / "check.py").write_text("print(1)\n", encoding="utf-8")

    import plugin_approval_ux as ux
    import plugin_cron_consent as p67
    ux._patch_p51_approval_prompt()
    from gateway.platforms import base_exec_approval as bea
    from gateway.run_turn_runner_approval_text import approval_text_prompt

    adapter = types.SimpleNamespace(splits_long_messages=True)
    text = approval_text_prompt(adapter, "c1", "k", "r", "rm -rf ~/x", "recursive delete", "/",
                                allow_permanent=True, allow_session=True, smart_denied=False)
    report("P51 危险命令的中文审批发得出去 (真调用方)", "回复 1 执行" in text and "成批删除" in text, text)

    try:
        from tools import cronjob_consent as consent
    except ImportError:
        print(json.dumps({"skip": "hermes < v1.1.0, 没有同意闸"}, ensure_ascii=False))
        return
    from approval import gate, schedule_card
    from cron.jobs import get_job, load_jobs
    from cron.scheduler import _resolve_cron_enabled_toolsets
    from gateway.run_turn_runner_approval_text import kind_and_body
    from gateway.session_context import set_session_vars
    from hermes_cli.config import load_config
    import agent.auxiliary_client as aux
    import tools.cronjob_tools  # noqa: F401
    from tools import registry

    import plugin_misc
    import tools.approval as ta
    plugin_misc._patch_p20_block_execute_code_permanent()
    saved = ta.save_permanent_allowlist({"execute_code"}, require_written=True)
    report("P20 始终允许能存盘 (上游多传 require_written, 还要返回写没写进去)",
           saved is True and "execute_code" in ta.load_permanent_allowlist(), saved)

    p67._patch_p67_cron_consent()
    report("装上了", getattr(consent.NewJobConsent.__call__, "_catfish_p67", False)
           and getattr(consent.approve_job_edit, "_catfish_p67", False))
    handler = registry.registry.get_entry("cronjob_manage").handler
    entry = registry.registry.get_entry("cronjob_manage")
    desc = entry.schema["parameters"]["properties"]["enabled_toolsets"]["description"]
    report("工具说明也改了 (模型看到的那份)", "no MCP servers" not in desc and "every toolset" in desc, desc)

    said = {"text": None, "steered": False, "answer": "ESCALATE", "calls": 0}
    consent.get_active_subagent_parent = lambda: types.SimpleNamespace(
        _turn_user_request=said["text"], _turn_user_steered=said["steered"], platform="weixin", session_id="s")

    def fake_llm(**kw):
        said["calls"] += 1
        assert kw["task"] == "approval"
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=said["answer"]))])
    aux.call_llm = fake_llm
    cards: list = []

    def run(platform: str, args: dict, reply: str = "once"):
        """跑一次工具; 弹了卡就按 reply 回答。返回 (结果 dict, 卡片文案或 None)。"""
        key = f"agent:main:{platform}:dm:c1"
        shown: list = []

        def notify(data):
            kind, body = kind_and_body(data, data.get("command", ""), data.get("description", ""))
            with bea.approval_kind_scope(kind):
                shown.append(approval_text_prompt(adapter, "c1", key, data.get("request_id"), body,
                                                  data.get("description", ""), "/", allow_permanent=data.get("allow_permanent", True),
                                                  allow_session=data.get("allow_session", True), smart_denied=False))
            required = schedule_card.has_required_approval(key)
            targets = schedule_card.typed_answer_targets(key, target=None, resolve_all=False)
            cards.append((required, targets == [data.get("request_id")]))
            threading.Timer(0.05, gate.resolve_gateway_approval, (key, reply),
                            {"request_id": data.get("request_id")}).start()

        set_session_vars(platform=platform, chat_id="c1", session_key=key)
        gate.register_gateway_notify(key, notify)
        try:
            return json.loads(handler(args)), (shown[0] if shown else None)
        finally:
            gate.unregister_gateway_notify(key)

    def make(name: str, **kw) -> dict:
        return {"action": "create", "schedule": "0 8 * * *", "name": name, "prompt": "读我今天的邮件和日程，写一份早报", **kw}

    def runs_with(job_id: str) -> set:
        return set(_resolve_cron_enabled_toolsets(get_job(job_id), load_config()))

    # Companion: 不弹卡, 工具齐全
    r, card = run("api_server", make("companion早报"))
    tools = runs_with(r["job_id"])
    report("Companion 里建: 不弹卡直接存", r.get("success") and card is None, r)
    report("Companion 里建的任务到点用得了鲶鱼的工具", "catfish" in tools and not tools <= READ_ONLY, sorted(tools))

    # 微信: 亲口要的 → 直接建
    said.update(text="每天早上8点给我发一份早报", answer='APPROVE "每天早上8点给我发一份早报"', calls=0)
    r, card = run("weixin", make("微信早报"))
    report("微信里亲口要的: 不弹卡直接建", r.get("success") and card is None and said["calls"] == 1, r)
    report("回给员工的一句话是中文, 没有命令", "已建好定时任务「微信早报」(每天 08:00" in r.get("tell_user", "")
           and "/cron" not in r.get("tell_user", ""), r.get("tell_user"))
    report("微信里建的任务到点用得了鲶鱼的工具", "catfish" in runs_with(r["job_id"]), sorted(runs_with(r["job_id"])))
    jid = r["job_id"]

    # AI 说 APPROVE 但抄的不是员工原话 → 弹卡
    said.update(answer='APPROVE "每小时给我发一次"')
    r, card = run("weixin", make("抄错的"), reply="deny")
    report("AI 编了一句员工没说过的话: 弹卡", card is not None, card)
    report("回 2 不要: 没存", not r.get("success") and not any(j["name"] == "抄错的" for j in load_jobs()), r)

    # 没人要的 (小鲶自己建议 / 别的任务结果触发) → 中文卡, 回 1 存
    said.update(text=None, calls=0)
    r, card = run("weixin", make("小鲶建议的"))
    report("员工没要的: 弹中文卡, 不问 AI", card is not None and said["calls"] == 0 and "小鲶要建一个定时任务" in card
           and "时间: 每天 08:00" in card and "回复 1 同意 · 2 不要" in card and "Schedule" not in card and "Why" not in card, card)
    report("回 1 同意: 存了, 工具齐全", r.get("success") and "catfish" in runs_with(r["job_id"]), r)
    report("这种卡微信里回「1」上游认 (必须答的那一类)", bool(cards) and all(a and b for a, b in cards), cards)

    # 跑脚本 / 发到别处 → 就算亲口要的也弹
    said.update(text="每天早上8点跑一下 check 脚本", answer='APPROVE "每天早上8点跑一下 check 脚本"', calls=0)
    r, card = run("weixin", make("跑脚本", script="check.py"))
    report("要跑脚本的: 亲口要的也弹卡, 说清楚跑哪个", card is not None and "运行脚本 check.py" in card and "print(1)" not in card, card)

    # 改任务
    said.update(text="把早报改成每天7点半", answer='APPROVE "把早报改成每天7点半"')
    r, card = run("weixin", {"action": "update", "job_id": jid, "schedule": "30 7 * * *"})
    report("亲口要改时间: 不弹卡直接改", r.get("success") and card is None and get_job(jid)["schedule"]["expr"] == "30 7 * * *", r)
    said.update(text=None)
    r, card = run("weixin", {"action": "update", "job_id": jid, "schedule": "0 9 * * 1-5"})
    report("没人要的修改: 弹中文卡", card is not None and "小鲶要改一个定时任务" in card and "每天 07:30" in card
           and "周一到周五 09:00" in card and "Change" not in card, card)
    report("回 1 同意: 改了", r.get("success") and get_job(jid)["schedule"]["expr"] == "0 9 * * 1-5", r)

    # AI 核对挂了 → 弹卡, 不悄悄存
    def boom(**_):
        raise TimeoutError("x")
    aux.call_llm = boom
    said.update(text="每天早上8点给我发一份早报")
    r, card = run("weixin", make("核对挂了"), reply="deny")
    report("AI 核对超时: 弹卡", card is not None, card)


main()
