"""在**真 hermes 的 venv** 里跑: P69 装到真的 GatewayRunner 上, 用真的审批队列走一遍。只有发消息的通道和时间是假的。
由 tests/test_weixin_progress.py 起子进程调用, HERMES_HOME 指向临时目录。"""
from __future__ import annotations

import asyncio
import inspect
import json
import sys
import types

sys.path[:0] = [sys.argv[1], sys.argv[2]]
CHAT = "user-a@im.wechat"


def report(check: str, ok: bool) -> None:
    print(json.dumps({"check": check, "ok": bool(ok)}, ensure_ascii=False), flush=True)


def main() -> None:
    from gateway.run import GatewayRunner
    from approval import gate
    import weixin_progress as wp
    import weixin_quota

    src = inspect.getsource(GatewayRunner._run_agent_notify_long_running)
    report("上游还是从 turn_ctx 取这几样", all(
        n in src for n in ("turn_ctx.source", "turn_ctx.session_key", "turn_ctx.agent_holder", "_status_thread_metadata")))
    report("一轮任务里按 self 的方法名起它 (换类属性能生效)",
           "self._run_agent_notify_long_running(disp, turn_ctx, _executor_task_holder)"
           in inspect.getsource(GatewayRunner._run_agent_inner))
    from run_agent import AIAgent
    report("活动快照里还有 current_tool", '"current_tool"' in inspect.getsource(AIAgent.get_activity_summary))

    wp.install(lambda: weixin_quota)
    report("装上了", getattr(GatewayRunner._run_agent_notify_long_running, "_catfish_p69", False))

    wp.FIRST_S, wp.EVERY_S, wp.POLL_S = 0.2, 0.2, 0.02
    sent: list[str] = []

    async def send(chat_id, text, metadata=None):
        sent.append(text)
        return types.SimpleNamespace(success=True)

    agent = types.SimpleNamespace(get_activity_summary=lambda: {"current_tool": "web_search"})
    runner = object.__new__(GatewayRunner)
    runner._delivery_adapter_for = lambda _s: types.SimpleNamespace(send=send)
    state = types.SimpleNamespace(turn=types.SimpleNamespace(agent=agent))
    runner._peek_session_state = lambda _k: state
    ctx = types.SimpleNamespace(
        source=types.SimpleNamespace(platform=types.SimpleNamespace(value="weixin"), chat_type="dm", chat_id=CHAT),
        session_key="s1", agent_holder=[agent], _status_thread_metadata=None)

    async def go() -> None:
        with gate._lock:
            gate._gateway_queues["s1"] = [types.SimpleNamespace(data={}, ended=None)]  # ended: v1.1.3 起要看提问的人还在不在等
        task = asyncio.create_task(runner._run_agent_notify_long_running(None, ctx, [None]))
        await asyncio.sleep(0.6)
        report("真审批队列里有在等的: 不说", not sent)
        with gate._lock:
            gate._gateway_queues.pop("s1")
        await asyncio.sleep(0.35)
        report("审批过了接着计时, 到点说了一句", bool(sent) and "正在上网查资料" in sent[0])
        state.turn.agent = None  # 这一轮结束, 会话让出来了
        n = len(sent)
        await asyncio.wait_for(task, 2)
        report("任务结束就停", len(sent) == n)

    asyncio.run(go())


if __name__ == "__main__":
    main()
