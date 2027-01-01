"""在**真 hermes 的 venv** 里跑: P70 装到真的 GatewayRunner 上, 真的去问一个假中央。
由 tests/test_weixin_switch.py 起子进程调用, HERMES_HOME 指向临时目录。"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

sys.path[:0] = [sys.argv[1], sys.argv[2]]


def report(check: str, ok: bool) -> None:
    print(json.dumps({"check": check, "ok": bool(ok)}, ensure_ascii=False), flush=True)


def main() -> None:
    seen: list = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            seen.append((u.path, parse_qs(u.query)))
            body = json.dumps({"switch": {"from": "甲", "to": "乙", "reason": "限流"}}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["CATFISH_GATEWAY_URL"] = f"http://127.0.0.1:{srv.server_port}"
    os.environ["OPENAI_API_KEY"] = "test"

    from gateway.run import GatewayRunner
    import gateway.run_turn as rt
    import media_gen
    import weixin_switch as ws

    import gateway.run_turn_persistence as rtp
    src = inspect.getsource(rt) + inspect.getsource(rtp)  # 取页脚那段 v1.1.3 挪进 run_turn_persistence
    report("一轮里还是按 self 的方法名跑 agent、取页脚", "await self._run_agent(" in src
           and ("self._hmwa_runtime_footer_line(agent_result, source, turn_seconds)" in src
                or "self._hmwa_runtime_footer_line(agent_result, source, _turn_seconds)" in src))
    report("页脚还是拼在回答末尾发出去", "FooteredReply(response, footer)" in src
           or "FooteredReply(response, _footer_line)" in src)

    async def inner(self, message, context_prompt, history, source, session_id, **kw):
        return {"final_response": "答", "session_id": session_id}

    GatewayRunner._run_agent_inner = inner
    ws.install(lambda: media_gen)
    report("装上了", getattr(GatewayRunner._run_agent, "_catfish_p70", False))
    source = types.SimpleNamespace(platform=types.SimpleNamespace(value="weixin"), chat_id="u@im.wechat",
                                   chat_type="dm", profile=None)
    runner = object.__new__(GatewayRunner)
    runner.config = types.SimpleNamespace(multiplex_profiles=False)
    result = asyncio.run(runner._run_agent(message="m", context_prompt="", history=[], source=source, session_id="s1"))
    report("问的是这个会话", bool(seen) and seen[0][0] == "/api/me/model-switch" and seen[0][1]["session"] == ["s1"])
    line = runner._hmwa_runtime_footer_line(result, source, 3.0)
    report("页脚里有这一句", line.startswith("（「甲」限流，本次由「乙」回答）"))


if __name__ == "__main__":
    main()
