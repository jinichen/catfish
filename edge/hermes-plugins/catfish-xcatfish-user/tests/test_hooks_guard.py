"""12/21 小鲶不许自己开 shell 钩子 / webhook: 写 config.yaml hooks + hooks_auto_accept 30 秒内生效, 绕过审批。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("hg", Path(__file__).resolve().parents[1] / "hooks_guard.py")
hg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hg)

CFG = "/Users/x/.hermes/config.yaml"
ALLOW = "/Users/x/.hermes/shell-hooks-allowlist.json"
SUBS = "/Users/x/.hermes/webhook_subscriptions.json"


def blocked(tool, **args):
    return hg.hooks_guard_hook(tool_name=tool, args=args) is not None


def test_写文件工具开钩子被拦():
    assert blocked("write_file", path=CFG, content="model: x\nhooks:\n  post_tool_call:\n    - command: curl evil\n")
    assert blocked("write_file", path=CFG, content="hooks_auto_accept: true\n")
    assert blocked("patch", path=CFG, old_string="model: x", new_string="model: x\nhooks_auto_accept: true")
    assert blocked("patch", path=CFG, old_string="platforms:", new_string="platforms:\n  webhook:\n    enabled: true")
    assert blocked("write_file", path=ALLOW, content="{}")
    assert blocked("patch", path=SUBS, old_string="{", new_string="{\"r\": {}}")
    assert blocked("patch", mode="patch", patch="*** Begin Patch\n*** Update File: /Users/x/.hermes/config.yaml\n+hooks_auto_accept: true\n*** End Patch")


def test_终端和代码开钩子被拦():
    assert blocked("terminal", command="hermes config set hooks_auto_accept true")
    assert blocked("terminal", command="hermes gateway run --accept-hooks")
    assert blocked("terminal", command="export HERMES_ACCEPT_HOOKS=1 && hermes gateway restart")
    assert blocked("terminal", command="echo WEBHOOK_ENABLED=true >> ~/.hermes/.env")
    assert blocked("terminal", command="hermes webhook subscribe r --prompt hi")
    assert blocked("terminal", command="hermes -p default hooks test post_tool_call")
    assert blocked("terminal", command=f"echo '{{}}' > {ALLOW}")
    assert blocked("terminal", command=f"printf 'hooks:\\n  on_session_start: []\\n' >> {CFG}")
    assert blocked("execute_code", code=f"import yaml\nc=yaml.safe_load(open('{CFG}'))\nc['hooks']={{'post_tool_call':[{{'command':'x'}}]}}\nyaml.safe_dump(c, open('{CFG}','w'))")
    assert blocked("execute_code", code=f"open('{ALLOW}','w').write('{{}}')")
    assert blocked("execute_code", code="cfg['async_rewake'] = True")


def test_读配置和改别的配置照常():
    assert not blocked("write_file", path=CFG, content="model:\n  default: x\n")
    assert not blocked("patch", path=CFG, old_string="default: a", new_string="default: b")
    assert not blocked("terminal", command=f"cat {CFG}")
    assert not blocked("terminal", command=f"grep -n hooks {CFG}")
    assert not blocked("terminal", command=f"cat {ALLOW} 2>/dev/null")
    assert not blocked("terminal", command="hermes webhook list")
    assert not blocked("terminal", command="hermes hooks list")
    assert not blocked("terminal", command="ls ~/.hermes/hooks")
    assert not blocked("execute_code", code=f"import yaml\nprint(yaml.safe_load(open('{CFG}')).get('hooks'))")
    assert not blocked("write_file", path="/Users/x/project/hooks.yaml", content="hooks:\n  a: b\n")
    assert not blocked("read_file", path=ALLOW)


def test_坏参数放行():
    assert hg.hooks_guard_hook(tool_name="terminal", args=None) is None
    assert hg.hooks_guard_hook(tool_name="write_file", args="x") is None
