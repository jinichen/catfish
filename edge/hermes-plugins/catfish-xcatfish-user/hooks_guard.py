"""小鲶不许自己给自己开 shell 钩子 / webhook (12/21, hermes v1.0.8 评估时查出, 以前就有)。

# 为什么

hermes 的 shell 钩子: config.yaml 里 `hooks:` 写「某事件发生时跑某条命令」, 登记进
`shell-hooks-allowlist.json` (或 `hooks_auto_accept: true` / `--accept-hooks` / `HERMES_ACCEPT_HOOKS`
一键放行) 后, 网关约 30 秒重新同步就生效, 之后每次调工具都以员工权限跑这条命令, 不经过鲶鱼的审批。
v1.0.8 还加了 `async_rewake` (后台跑完能往对话里塞文字)。webhook 平台 (`platforms.webhook`、
`webhook_subscriptions.json`、`WEBHOOK_ENABLED`) 一开就在 8644 端口对所有网卡收外部请求。

hermes 上游有意不禁止写 config.yaml / webhook_subscriptions.json (agent/file_safety.py:304-307),
审批只管 `hermes config set approvals.*`; 鲶鱼原来的 catfish-policy 和 journal_guard 也不管这几样。
被提示词注入的模型因此能用 write_file / patch / 终端 / 代码自己写上钩子和「同意」。

# 做什么 (hermes pre_tool_call 钩子)

· write_file / patch 改 `shell-hooks-allowlist.json`、`webhook_subscriptions.json` → 拦。
· write_file / patch 改 config.yaml, 写进去的内容带钩子 / webhook 相关的键 → 拦 (改别的配置照常)。
· 终端 / 代码里出现一键放行的开关 (`hooks_auto_accept`、`--accept-hooks`、`HERMES_ACCEPT_HOOKS`、
  `WEBHOOK_ENABLED`、`async_rewake`)、`hermes hooks …` / `hermes webhook …` (list / ls / doctor 除外),
  或者改写上面两个 json / 改写 config.yaml 且带钩子 / webhook 键 → 拦。只读不拦。
钩子自己出错放行 (跟 journal_guard 一样, 不能因为钩子挂了让小鲶干不了活)。
"""
from __future__ import annotations

import re
from typing import Any

PROTECTED_JSON = ("shell-hooks-allowlist.json", "webhook_subscriptions.json")

# 写进 config.yaml 的内容里出现这些就拦: 顶层 hooks: 段、一键放行、后台唤醒、webhook 平台
_CONFIG_KEYS = re.compile(
    r"(?m)^\s*hooks\s*:|hooks_auto_accept|async_rewake|^\s*webhook\s*:|platforms\.webhook|['\"]hooks['\"]\s*[:\]]|['\"]webhook['\"]\s*[:\]]",
)
# 终端 / 代码里出现就拦 (这几个词只在「打开」时才会用到)
_SWITCHES = re.compile(r"hooks_auto_accept|--accept-hooks|HERMES_ACCEPT_HOOKS|WEBHOOK_ENABLED|async_rewake")
_HERMES_CLI = re.compile(r"\bhermes\b[^\n;|&]*?\s(?:hooks|webhook)\b(?!\s+(?:list|ls|doctor)\b)")
_CONFIG_SET = re.compile(r"\bhermes\b[^\n;|&]*?\sconfig\s+set\s+(?:hooks|platforms\.webhook|webhook)")
_PY_WRITE = re.compile(
    r"""open\([^)]*?,\s*(?:mode\s*=\s*)?['"](?:w|wb|w\+|r\+|x|wt|a|a\+)['"]"""
    r"""|\.write_text\(|\.write_bytes\(|\.write\(|(?:yaml|json)\.(?:safe_)?dump\("""
    r"""|os\.(?:remove|unlink|rename|replace|truncate)\(|\.unlink\(|\.rename\(|shutil\.(?:move|copy|copyfile|copy2)\(""",
)
_SH_WRITE = re.compile(r"""(?<![\d&])>|\bsed\s+(?:-[a-zA-Z]*i|--in-place)|\b(?:rm|mv|cp|truncate|dd|tee|install)\s|\byq\b[^\n]*\s-i""")

BLOCK_MESSAGE = (
    "⛔ 小鲶不能自己开 shell 钩子或 webhook: 改 config.yaml 里的 hooks / hooks_auto_accept / webhook 设置、"
    "改 shell-hooks-allowlist.json / webhook_subscriptions.json、或者用 --accept-hooks / HERMES_ACCEPT_HOOKS "
    "/ WEBHOOK_ENABLED 都会让命令绕过鲶鱼的审批自动运行, 所以一律拦下。\n"
    "· 要定时做事: 用定时任务 (cronjob)。\n"
    "· 员工确实要开这类功能: 请他联系管理员, 不要自己改配置。\n"
    "· 只是读配置不受影响。"
)


def _is_config_yaml(path: str) -> bool:
    p = path.strip().rstrip("/")
    return p.endswith("config.yaml") and (".hermes" in p or "/" not in p)


def _patch_text(args: dict) -> str:
    return "\n".join(str(args.get(k) or "") for k in ("new_string", "patch", "content"))


def _file_tool_blocked(tool_name: str, args: dict) -> bool:
    path = str(args.get("path") or args.get("file_path") or "")
    if path.rstrip("/").endswith(PROTECTED_JSON):
        return True
    text = str(args.get("content") or "") if tool_name == "write_file" else _patch_text(args)
    if _is_config_yaml(path) and _CONFIG_KEYS.search(text):
        return True
    # V4A 多文件补丁: 路径写在补丁正文里
    raw = str(args.get("patch") or "")
    if raw:
        if any(name in raw for name in PROTECTED_JSON):
            return True
        if "config.yaml" in raw and _CONFIG_KEYS.search(raw):
            return True
    return False


def _code_blocked(tool_name: str, text: str) -> bool:
    if not text:
        return False
    if _SWITCHES.search(text):
        return True
    if tool_name == "terminal" and (_HERMES_CLI.search(text) or _CONFIG_SET.search(text)):
        return True
    writes = (_SH_WRITE.search(text) or _PY_WRITE.search(text)) if tool_name == "terminal" else _PY_WRITE.search(text)
    if not writes:
        return False
    if any(name in text for name in PROTECTED_JSON):
        return True
    return "config.yaml" in text and bool(re.search(r"\bhooks\b|\bwebhook\b", text))


def blocks(tool_name: str, args: Any) -> bool:
    if not isinstance(args, dict):
        return False
    if tool_name in ("write_file", "patch"):
        return _file_tool_blocked(tool_name, args)
    if tool_name == "terminal":
        return _code_blocked(tool_name, str(args.get("command") or ""))
    if tool_name == "execute_code":
        return _code_blocked(tool_name, str(args.get("code") or ""))
    return False


def hooks_guard_hook(*, tool_name: str = "", args: Any = None, task_id: str = "", **_: Any) -> dict[str, str] | None:
    """hermes pre_tool_call 钩子。出错放行。"""
    try:
        if blocks(tool_name, args):
            return {"action": "block", "message": BLOCK_MESSAGE}
    except Exception:  # noqa: BLE001
        return None
    return None


__all__ = ["hooks_guard_hook", "blocks", "PROTECTED_JSON", "BLOCK_MESSAGE"]
