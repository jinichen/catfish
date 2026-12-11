"""提醒同步到微信 (10/12): Windows 闹钟到点时, 除了系统通知再推一条到员工绑定的微信。

Windows 的提醒在 Catfish 自己的任务库里 (见 local_pim.py), 手机上看不到; 员工本机的
hermes 已经是他自己的微信机器人 (腾讯 iLink Bot, gateway/platforms/weixin.py), 所以
直接借这条通道: 本机 → iLink → 员工手机微信, 不经过中央端。

- 员工自己开 (~/.catfish/notify_prefs.json 里 wechat_reminders=true), 默认关。
- 只发提醒标题 + 时间, 不发正文 —— 标题会进员工的个人微信 (腾讯服务器)。
- 微信机器人的配置在 hermes 的 .env 里, 只有 hermes 进程会加载; tool-bridge 拿不到
  环境变量, 所以这里自己读 .env 再显式传给 send_weixin_direct。
- iLink 要求每条外发带上该用户最近一条消息里的 context_token; 员工很久没跟机器人说话
  就会被拒 (会话过期)。失败记日志 + 写 notify_status.json 给界面提示, 系统通知照旧。
- 11/10: 因会话过期被拒的, 追加进 ~/.catfish/weixin_resend_direct.jsonl; 员工在微信里给小鲶
  发消息时, hermes 插件 (catfish-xcatfish-user/weixin_resend.py) 用网关的微信通道补发。
  提醒过了 1 小时不补, 其余 24 小时。测试推送不补。
- 12/11: 断网没发出去的 (DNS 失败 / 连不上腾讯, 请求没出本机) 也留着, 带 reason=network;
  网关插件后台每分钟试一次, 网络恢复就补, 不用等员工说话。
- 12/11: 微信只让机器人在员工最近说过话之后推。员工超过 12 小时没在微信里说话时, 提醒结尾带一句
  「现在不方便的话回我一句, 我晚点再提醒你」—— 回了有用, 不是「回 1 表示已读」。推出去的内容记进
  ~/.catfish/weixin_direct_sent.jsonl, 员工回消息时网关插件 (weixin_invite.py) 把它补进对话记录,
  小鲶才知道他说的是哪条提醒。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from .hermes_paths import hermes_home

logger = logging.getLogger(__name__)

PREFS_KEY = "wechat_reminders"


def _catfish_dir() -> Path:
    return Path.home() / ".catfish"


def prefs_path() -> Path:
    return _catfish_dir() / "notify_prefs.json"


def status_path() -> Path:
    return _catfish_dir() / "notify_status.json"


def enabled() -> bool:
    try:
        return bool(json.loads(prefs_path().read_text(encoding="utf-8")).get(PREFS_KEY))
    except (OSError, ValueError, AttributeError):
        return False


def read_hermes_env(env_file: Path | None = None) -> dict[str, str]:
    """hermes .env 里的 WEIXIN_* (KEY=VALUE, 允许引号 / export 前缀 / 注释)。"""
    path = env_file or hermes_home() / ".env"
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key = key.strip()
        if not key.startswith("WEIXIN_"):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def target(env: dict[str, str] | None = None) -> dict[str, str] | None:
    """推送目标: 机器人凭据 + 员工绑定的微信 (home channel)。没绑定返回 None。"""
    e = read_hermes_env() if env is None else env
    token, account, chat = e.get("WEIXIN_TOKEN", ""), e.get("WEIXIN_ACCOUNT_ID", ""), e.get("WEIXIN_HOME_CHANNEL", "")
    if not (token and account and chat):
        return None
    return {"token": token, "account_id": account, "chat_id": chat, "base_url": e.get("WEIXIN_BASE_URL", "")}


def _write_status(ok: bool, error: str | None) -> None:
    try:
        status_path().parent.mkdir(parents=True, exist_ok=True)
        status_path().write_text(
            json.dumps({"last_at": time.time(), "ok": ok, "error": error}, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        logger.debug("写 notify_status.json 失败", exc_info=True)


def last_status() -> dict[str, Any]:
    try:
        return json.loads(status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


RESEND_FILE = "weixin_resend_direct.jsonl"


def session_expired(err: str) -> bool:
    """iLink 会话过期: errcode/ret = -14, 或 -2 "unknown error" (weixin.py _is_stale_session_ret);
    v0.23 起 hermes 报成 "session not ready ... must send the bot a message first"。
    10/12 实测: 员工 7 天没跟机器人说话, 主动推送被 iLink 拒成 ret=-2, 当时 hermes 报成
    "rate limited; cooldown" —— 说一句话就恢复, 所以同样按会话过期算。"""
    low = err.lower()
    return bool(re.search(r"(errcode|ret)\D{0,3}-(14|2)\b", err) or "expired" in low or "rate limited" in low
                or "session not ready" in low or "must send the bot a message" in low)


_NEVER_SENT_RE = re.compile(
    r"nodename nor servname|name or service not known|temporary failure in name resolution|"
    r"getaddrinfo failed|no address associated with hostname|cannot connect to host", re.I)


def never_sent(err: str) -> bool:
    """断网: DNS 失败或 TCP 连接没建立 —— 请求没出本机, 消息肯定没送到, 补发不会重复。
    跟网关插件 weixin_resend._NEVER_SENT_RE 同一组写法。超时 / 对方断开不算 (可能已经送到)。"""
    return bool(_NEVER_SENT_RE.search(err)) and not session_expired(err)


def _friendly(err: str, queued: bool = False) -> str:
    if never_sent(err):
        if queued:
            return "电脑断网了, 这条先留着: 网络恢复后自动补发到微信"
        return "电脑断网了, 没发到微信"
    if session_expired(err):
        if queued:
            return "微信会话过期了, 这条先留着: 在微信里给小鲶发一句话就自动补发"
        return "微信会话过期了: 在微信里给小鲶发一句话, 之后就能推过来"
    return err[:200]


def _queue_resend(text: str, chat_id: str, kind: str, reason: str = "not_ready") -> bool:
    """会话过期被拒 / 断网没发出去的留给网关补发 (见模块说明)。追加写, 网关那边整份取走再处理, 两边不抢。"""
    try:
        path = _catfish_dir() / RESEND_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"text": text, "chat_id": chat_id, "kind": kind, "saved_at": time.time(),
                           "reason": reason}, ensure_ascii=False)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        return True
    except OSError:
        logger.warning("留待补发失败", exc_info=True)
        return False


SENT_FILE = "weixin_direct_sent.jsonl"
INBOUND_FILE = "weixin_last_inbound.json"
#: 跟网关插件 weixin_invite.INVITE_AFTER_S 一样
INVITE_AFTER_S = 12 * 3600
REMINDER_INVITE = "。现在不方便的话回我一句，我晚点再提醒你"


def quiet(chat_id: str) -> bool:
    """这个微信号超过 12 小时没说话 (没记录也算)。时间是网关插件在员工发来消息时记的。"""
    try:
        data = json.loads((_catfish_dir() / INBOUND_FILE).read_text(encoding="utf-8"))
        last = float(data.get(str(chat_id)) or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        last = 0.0
    return time.time() - last > INVITE_AFTER_S


def _note_sent(text: str, chat_id: str) -> None:
    """推出去了: 留给网关插件在员工回消息时补进对话记录。记不下只是小鲶少点上下文。"""
    try:
        path = _catfish_dir() / SENT_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"text": text, "chat_id": chat_id, "saved_at": time.time()},
                               ensure_ascii=False) + "\n")
    except OSError:
        logger.warning("记录推出去的微信消息失败", exc_info=True)


def _weixin_plugin_dirs() -> list[Path]:
    """v0.23.6 起微信是官方插件, Companion 装在 `<hermes home>/plugins/weixin/`。profile 里跑时也看主 home。
    home 用 hermes_paths.hermes_home (Windows 是 %LOCALAPPDATA%\\hermes, 不能写死 ~/.hermes)。"""
    home = hermes_home()
    dirs = [home / "plugins" / "weixin"]
    if home.parent.name == "profiles":
        dirs.append(home.parent.parent / "plugins" / "weixin")
    return dirs


def _load_weixin_plugin_adapter():
    """把装在 hermes home 里的官方微信插件当成一个包导入 (它用相对导入), 取 adapter 模块。"""
    import importlib  # noqa: PLC0415
    import importlib.util  # noqa: PLC0415
    import sys  # noqa: PLC0415
    pkg = "_catfish_weixin_plugin"
    if f"{pkg}.adapter" in sys.modules:
        return sys.modules[f"{pkg}.adapter"]
    for d in _weixin_plugin_dirs():
        init = d / "__init__.py"
        if not (d / "adapter.py").is_file() or not init.is_file():
            continue
        spec = importlib.util.spec_from_file_location(pkg, init, submodule_search_locations=[str(d)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[pkg] = mod
        try:
            spec.loader.exec_module(mod)
            return importlib.import_module(f"{pkg}.adapter")
        except Exception:
            sys.modules.pop(pkg, None)
            sys.modules.pop(f"{pkg}.adapter", None)
            raise
    raise ImportError("hermes 里没有微信适配器, 也没装微信插件 (plugins/weixin)")


async def _send(tgt: dict[str, str], text: str) -> dict[str, Any]:
    # hermes venv 里才有。这里只调函数不打补丁, 哪份模块都行 (打补丁要取网关真正用的那份, 见 hermes 插件 weixin_compat.py)。
    # v0.22: 核心 gateway/platforms/weixin.py; v0.23.0–0.23.5: 内置平台插件 plugins/platforms/weixin/adapter.py;
    # v0.23.6 起: 移出核心, 官方插件由 Companion 装在 <hermes home>/plugins/weixin/。
    try:
        from gateway.platforms.weixin import check_weixin_requirements, send_weixin_direct  # noqa: PLC0415
    except ImportError:
        try:
            from plugins.platforms.weixin.adapter import check_weixin_requirements, send_weixin_direct  # noqa: PLC0415
        except ImportError:
            mod = _load_weixin_plugin_adapter()
            check_weixin_requirements, send_weixin_direct = mod.check_weixin_requirements, mod.send_weixin_direct

    if not check_weixin_requirements():
        return {"error": "缺少微信通道依赖 (aiohttp / cryptography)"}
    extra = {"account_id": tgt["account_id"], "base_url": tgt["base_url"]}
    return await send_weixin_direct(extra=extra, token=tgt["token"], chat_id=tgt["chat_id"], message=text)


def push(text: str, tgt: dict[str, str] | None = None, *, resend_kind: str | None = "message",
         invite: bool = False) -> bool:
    """推一条到员工微信。在 to_thread 里被调 (local_pim.alarm_loop), 所以可以 asyncio.run。
    resend_kind: 会话过期被拒 / 断网没发出去时留着补发 ("reminder" 1 小时内有效, 其余 24 小时); None = 不补 (测试推送)。"""
    tgt = tgt or target()
    if tgt is None:
        _write_status(False, "还没绑定微信 (先在「微信账号绑定」里扫码连上小鲶)")
        return False
    # invite: 员工一阵子没在微信里说话时, 结尾带一句下一步 (只加在这次发出去的, 留待补发的存原文)
    out = text + REMINDER_INVITE if invite and quiet(tgt["chat_id"]) else text
    try:
        result = asyncio.run(_send(tgt, out))
    except ImportError:
        result = {"error": "当前环境里没有 hermes 的微信通道"}
    except Exception as e:  # noqa: BLE001 —— 网络 / 协议异常都只影响这一条推送
        result = {"error": f"{type(e).__name__}: {e}"}
    if result.get("success"):
        _write_status(True, None)
        if resend_kind:  # 测试推送不记
            _note_sent(out, tgt["chat_id"])
        return True
    err = str(result.get("error") or "未知错误")
    logger.warning("提醒推送到微信失败: %s", err)
    reason = "network" if never_sent(err) else "not_ready" if session_expired(err) else None
    queued = bool(resend_kind) and reason is not None and _queue_resend(text, tgt["chat_id"], resend_kind, reason)
    _write_status(False, _friendly(err, queued))
    return False


def push_reminder(title: str, line: str) -> bool:
    """闹钟到点时调: 开了才推。"""
    if not enabled():
        return False
    # 一行发: hermes 的微信适配器会把多行拆成几个气泡 (10/12 真机测试看到的)
    return push(f"{title}: {line}", resend_kind="reminder", invite=True)
