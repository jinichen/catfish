"""定时任务推微信没推出去 → 等员工在微信里说话时补发 (11/10)。

# 为什么

微信 (腾讯 iLink) 只让机器人在员工最近说过话之后主动发消息。员工一阵子没在微信里跟小鲶说话,
定时任务 (日报、周扫描、参会提醒) 推过去就被拒: `iLink sendmessage session not ready`。
hermes 认定这种失败「重试没用」, 不重试也不进它的重投队列 —— 对的, 隔多久重试都一样被拒,
只有员工在微信里发一句话才会好。

之前机器上的补救是小鲶自己建的「股票日报-失败补推watcher」: 每 30 分钟盲推一次, 10 次就放弃。
11/06、11/09、11/10 三天都是 10 次全失败, 白打腾讯接口 (11/10 网关日志 485 条这个错), 而且只管那一份日报。

# 做法

1. 包住 `cron.scheduler._deliver_result` (定时任务所有投递都走它): 返回的错误是 session not ready
   → 把这次要发的内容按任务存进 ~/.catfish/weixin_resend.json (同一个任务只留最新一次)。
   这个任务后来有一次投递成功 → 删掉它的待补发 (有更新的了)。
2. `pre_gateway_dispatch` 钩子: 员工在微信里发来消息 (那一刻 hermes 已经存下新的会话凭证)
   → 后台把发给这个微信号的待补发逐条补上, 开头注明是补发、原定几点。补上了就把任务的
   「没送达」状态清掉, Companion 不再挂「没发到微信」。
3. 过期不补: 一次性任务 (参会提醒之类) 过了 1 小时不补; 周期任务 24 小时内、并且下一次还没跑。
4. 升级前就已经失败的: 存储里没有内容, 从 hermes 存的那次运行记录 (cron/output) 里取回答补发。

5. 不走定时任务的推送 (Windows 提醒同步到微信、工作流的「推送到微信」, 都在 tool-bridge
   wechat_push.py 里直连 iLink): 被拒的由 tool-bridge 追加进 ~/.catfish/weixin_resend_direct.jsonl,
   这里一起补 (提醒 1 小时内, 其余 24 小时)。

6. 12/11: 网络断了、请求根本没出本机 (DNS 解析失败、连不上 ilinkai.weixin.qq.com) 也留着补。
   hermes 不把这种放进重投队列 —— 它分不清「standalone send 是不是已经送到了」, 怕重复;
   但 DNS 失败 / 连接没建立时消息肯定没送到, 补发不会重复。电脑睡醒、有线断了还没切到热点
   这几分钟最常见 (那时整机都没 DNS), 早上的日报正好落在这个窗口。这类不用等员工说话:
   后台每分钟试一次, 网络一恢复就补上 (期限同上)。

7. 12/26: 员工说一句话, 微信最多让小鲶接着发 10 条 (weixin_quota.py)。以前补发抢在回答前面推,
   两份日报就把额度用光, 他这句话的回答反而被拒。现在等这句话回答完再补; 只用剩下的条数, 还留 2 条;
   放不下的分段发, 他下次说话接着发; 内容一样的 (日报和它的「失败补推」) 只补一份。

限流 / 断线重连这类会自己好的失败不归这里, hermes 自己按时间重试 (delivery_ledger)。
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("catfish.xcatfish_user.weixin_resend")

_NOT_READY_RE = re.compile(r"session not ready|must send the bot a message", re.I)
#: 请求没出本机: DNS 失败 (mac / linux / windows 的写法) 或 TCP 连接没建立 (aiohttp ClientConnectorError)。
#: 「Server disconnected」「timed out」不算 —— 那时请求可能已经到了腾讯, 补发会重复。
_NEVER_SENT_RE = re.compile(
    r"nodename nor servname|name or service not known|temporary failure in name resolution|"
    r"getaddrinfo failed|no address associated with hostname|cannot connect to host", re.I)
#: 网络断了的, 后台多久试一次
NET_RETRY_INTERVAL_S = 60
ONCE_MAX_AGE_S = 3600
RECURRING_MAX_AGE_S = 24 * 3600
#: 不是「会话过期」的失败, 同一条最多再试几次
MAX_OTHER_FAILURES = 3

_lock = threading.Lock()
_running = threading.Lock()
_orig_deliver: Optional[Callable[..., Optional[str]]] = None
_tasks: set = set()


_siblings: dict[str, Any] = {}


def _sibling(name: str) -> Any:
    """同目录的模块, 按文件路径装, 跟本模块一样。"""
    if name not in _siblings:
        import importlib.util  # noqa: PLC0415
        spec = importlib.util.spec_from_file_location(
            f"_catfish_xcatfish_user_{name}", Path(__file__).parent / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _siblings[name] = mod
    return _siblings[name]


def _invite() -> Any:
    """推送结尾带一句下一步 + 推送内容进对话记录。"""
    return _sibling("weixin_invite")


def _quota() -> Any:
    """员工说一句话后还能发几条。"""
    return _sibling("weixin_quota")


def _with_session_context(job: dict) -> dict:
    try:
        return _invite().with_session_context(job)
    except Exception:  # noqa: BLE001 —— 记不进对话只是员工回复时小鲶少点上下文, 不能影响投递
        logger.warning("微信推送: 带对话上下文失败", exc_info=True)
        return job


def _home() -> Path:
    return Path(os.environ.get("CATFISH_HOME") or (Path.home() / ".catfish"))


def _store_path() -> Path:
    return _home() / "weixin_resend.json"


def _direct_path() -> Path:
    """tool-bridge wechat_push.py 写的 (文件名两边要一致)。"""
    return _home() / "weixin_resend_direct.jsonl"


DIRECT_MAX_AGE_S = {"reminder": ONCE_MAX_AGE_S}


def is_session_not_ready(err: Any) -> bool:
    return isinstance(err, str) and bool(_NOT_READY_RE.search(err))


#: hermes 自己排进重连后重投队列的 (它的 _queue_for_live_reconnect 会在错误里写这句): 交给它, 不重复补
_HERMES_QUEUED_RE = re.compile(r"for redelivery once the live adapter reconnects", re.I)


def is_never_sent(err: Any) -> bool:
    """网络断了, 请求没出本机 —— 消息肯定没送到, 补发不会重复。"""
    return (isinstance(err, str) and bool(_NEVER_SENT_RE.search(err)) and not is_session_not_ready(err)
            and not _HERMES_QUEUED_RE.search(err))


def _reason(err: Any) -> Optional[str]:
    if is_session_not_ready(err):
        return "not_ready"
    if is_never_sent(err):
        return "network"
    return None


def _load() -> dict:
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"pending": {}, "sent": {}}
    if not isinstance(data, dict):
        return {"pending": {}, "sent": {}}
    data.setdefault("pending", {})
    data.setdefault("sent", {})
    return data


def _save(data: dict) -> None:
    path = _store_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError as e:
        logger.warning("微信补发: 写 %s 失败 (%s)", path, e)


# ── 1. 投递结果 → 记下 / 清掉 ──────────────────────────────────────────

def note_delivery(job: dict, content: str, for_failure: bool, err: Optional[str],
                  rest: Optional[str] = None) -> Optional[str]:
    """记下没送到的一次。返回留下的原因 ("not_ready" / "network"), 没留返回 None。
    rest: 长消息发到一半被拒时没发出去的那部分, 只留它。"""
    job_id = str((job or {}).get("id") or "")
    if not job_id:
        return None
    with _lock:
        data = _load()
        if err is None:
            if data["pending"].pop(job_id, None) is not None:
                _save(data)
            return None
        reason = _reason(err)
        if reason is None or not isinstance(content, str) or not content.strip():
            return None
        # 这次运行的时间 = 现在。不能用 job["last_run_at"]: hermes 先投递、投完才 mark_job_run 写这次的
        # last_run_at, 投递时那里还是**上一次**运行 (日报就是昨天 → 补发时看着过了 24 小时, 被当过期丢掉)
        data["pending"][job_id] = {
            "name": job.get("name") or job_id,
            "run_at": datetime.now().astimezone().isoformat(),
            "saved_at": time.time(),
            "content": rest or content,
            "for_failure": bool(for_failure),
            "failures": 0,
            "reason": reason,
        }
        if rest:
            data["pending"][job_id]["continued"] = True
        _save(data)
    if reason == "network":
        logger.info("微信补发: 「%s」因网络断了没推出去, 网络恢复后自动补发", job.get("name") or job_id)
    else:
        logger.info("微信补发: 「%s」因微信会话过期没推出去, 等员工在微信里说话时补发", job.get("name") or job_id)
    return reason


def wrap_deliver_result(orig: Callable[..., Optional[str]]) -> Callable[..., Optional[str]]:
    @functools.wraps(orig)
    def _patched(job, content, adapters=None, loop=None, *, for_failure=False, **kwargs):
        started = time.time()
        err = orig(_with_session_context(job), content, adapters, loop, for_failure=for_failure, **kwargs)
        try:
            note_delivery(job, content, for_failure, err, _quota().take_partial(started) if err else None)
            # 这次断网的, 以及网关重启前留下的断网待补发: 后台接着试
            start_network_retry(adapters, loop)
        except Exception:  # noqa: BLE001 —— 记不下来只是少补一次, 不能影响投递
            logger.warning("微信补发: 记录投递结果失败", exc_info=True)
        return err

    _patched._catfish_weixin_resend = True
    return _patched


def install() -> bool:
    """把 cron.scheduler._deliver_result 换成包装。scheduler.py 里所有投递都按模块全局名调它
    (调用时才查), 换模块属性能生效; 没有别的模块攥着原函数 (tests 里用真 hermes 钉住)。"""
    global _orig_deliver
    try:
        from cron import scheduler as _sched  # noqa: PLC0415
    except ImportError as e:
        logger.warning("微信补发: hermes cron 模块导不进来, 不装 (%s)", e)
        return False
    cur = getattr(_sched, "_deliver_result", None)
    if cur is None:
        logger.warning("微信补发: cron.scheduler._deliver_result 不在 (hermes 改了?), 不装")
        return False
    if getattr(cur, "_catfish_weixin_resend", False):
        return True
    _orig_deliver = cur
    _sched._deliver_result = wrap_deliver_result(cur)
    logger.info("微信补发: 定时任务投递已包上 (session not ready 的内容会留着等补发) ✓")
    try:
        _sibling("weixin_compat").when_adapter_module(_quota().apply, "P68")
    except Exception:  # noqa: BLE001
        logger.warning("微信补发: 没数上发了几条 (补发照常, 只是可能占掉回答的额度)", exc_info=True)
    try:
        _sibling("weixin_held").install(_quota, _sibling("weixin_compat").when_adapter_module)
    except Exception:  # noqa: BLE001
        logger.warning("微信补回答没装上 (定时任务的补发照常)", exc_info=True)
    try:
        _invite().install()
    except Exception:  # noqa: BLE001
        logger.warning("微信推送: 结尾那一句没装上 (推送和补发照常)", exc_info=True)
    try:
        _sibling("weixin_progress").install(_quota)  # 要用同一份条数统计
    except Exception:  # noqa: BLE001
        logger.warning("微信进度提示没装上 (任务照常, 只是做得久时没有提示)", exc_info=True)
    try:
        _sibling("weixin_switch").install(lambda: _sibling("media_gen"))
    except Exception:  # noqa: BLE001
        logger.warning("微信换模型说明没装上 (回答照常)", exc_info=True)
    try:
        _sibling("weixin_voice").install(_sibling("weixin_compat").when_adapter_module)
    except Exception:  # noqa: BLE001
        logger.warning("微信语音没装上 (文字消息照常)", exc_info=True)
    return True


# ── 2. 员工在微信里说话 → 补发 ───────────────────────────────────────

def _parse_ts(value: Any) -> Optional[float]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return None


def _entry_ts(entry: dict) -> float:
    """待补发那次运行的时间: 失败当时记的 saved_at (1.3.18 之前存的 run_at 可能是上一次运行, 不用它)。"""
    try:
        saved = float(entry.get("saved_at") or 0)
    except (TypeError, ValueError):
        saved = 0.0
    return saved or _parse_ts(entry.get("run_at")) or time.time()


#: hermes 投完才写 last_run_at, 跟失败时间差几秒到几分钟 (长任务的投递在 run 结束时)
SAME_RUN_SLACK_S = 1800


def _same_run(job: Optional[dict], entry: dict) -> bool:
    """job 现在的 last_run_at 还是待补发的那一次 (没有更新的运行)。"""
    ts = _parse_ts((job or {}).get("last_run_at"))
    return ts is not None and abs(ts - _entry_ts(entry)) <= SAME_RUN_SLACK_S


def _expired(job: Optional[dict], run_ts: float, now: float) -> bool:
    once = (((job or {}).get("schedule") or {}).get("kind") == "once")
    if now - run_ts > (ONCE_MAX_AGE_S if once else RECURRING_MAX_AGE_S):
        return True
    next_ts = _parse_ts((job or {}).get("next_run_at"))
    # 下一次已经跑过 (它自己会推最新的) —— 旧的不补
    return next_ts is not None and next_ts <= now and not once


def _archived_answer(job_id: str, run_ts: float) -> Optional[str]:
    """升级前就失败的任务: 存储里没有, 从 hermes 那次运行的记录里取回答。"""
    try:
        from cron.jobs import get_cron_output_dir  # noqa: PLC0415
        from cron.scheduler_prompt import _archive_answer  # noqa: PLC0415
        files = sorted((get_cron_output_dir() / job_id).glob("*.md"))
    except Exception:  # noqa: BLE001
        return None
    if not files:
        return None
    latest = files[-1]
    try:
        if abs(latest.stat().st_mtime - run_ts) > 1800:
            return None  # 不是失败的那一次
        text = latest.read_text(encoding="utf-8")
    except OSError:
        return None
    if "## Response" not in text:
        return None  # 脚本任务的记录是整份文档, 不拿来发
    return _archive_answer(text)


def _candidates(data: dict, jobs: list, now: float) -> list[tuple[str, dict, Optional[dict]]]:
    by_id = {str(j.get("id")): j for j in jobs if isinstance(j, dict)}
    out: list[tuple[str, dict, Optional[dict]]] = []
    for job_id, entry in list(data["pending"].items()):
        job = by_id.get(job_id)
        if job is None or _expired(job, _entry_ts(entry), now):
            data["pending"].pop(job_id, None)
            continue
        out.append((job_id, entry, job))
    for job_id, job in by_id.items():
        if job_id in data["pending"] or _reason(job.get("last_delivery_error")) is None:
            continue
        run_at = job.get("last_run_at")
        run_ts = _parse_ts(run_at)
        if run_ts is None or data["sent"].get(job_id) == run_at or _expired(job, run_ts, now):
            continue
        answer = _archived_answer(job_id, run_ts)
        if answer:
            out.append((job_id, {"name": job.get("name") or job_id, "run_at": run_at, "saved_at": run_ts,
                                 "content": answer, "for_failure": False, "failures": 0,
                                 "reason": _reason(job.get("last_delivery_error"))}, job))
    return out


def _weixin_chat_ids(job: dict) -> set[str]:
    from cron.scheduler_delivery import _resolve_delivery_targets  # noqa: PLC0415
    # 12/16 真机: 网关同时跑专家身份时 (multiplexing), 解析目标要读 WEIXIN_HOME_CHANNEL, 不在本身份的
    # secret scope 里会抛 UnscopedSecretError, 补发整条跳过。跟 hermes 定时任务投递一样先装上本身份的 scope。
    with _own_secret_scope():
        return {str(t.get("chat_id")) for t in _resolve_delivery_targets(job)
                if str(t.get("platform") or "").lower() == "weixin" and not t.get("thread_id")}


@contextlib.contextmanager
def _own_secret_scope():
    try:
        from agent.secret_scope import current_secret_scope, reset_secret_scope, set_secret_scope  # noqa: PLC0415
        from hermes_cli.env_loader import hydrate_profile_secret_sources  # noqa: PLC0415
        from hermes_constants import get_hermes_home  # noqa: PLC0415
        from tui_gateway.launch_profile_policy import owner_secret_scope  # noqa: PLC0415
    except ImportError:  # 老版本 hermes 没有按身份分的 secret, 直接读环境变量
        yield
        return
    if current_secret_scope() is not None:
        yield
        return
    home = Path(get_hermes_home())
    hydrate_profile_secret_sources(home)
    token = set_secret_scope(owner_secret_scope(home), profile_home=str(home))
    try:
        yield
    finally:
        reset_secret_scope(token)


def _banner(entry: dict) -> str:
    ts = _entry_ts(entry)
    when = datetime.fromtimestamp(ts).strftime("%m/%d %H:%M")
    if entry.get("continued"):
        return f"【接着发】「{entry.get('name') or '推送'}」{when} 那份没发完的部分。\n\n"
    why = "电脑断网" if entry.get("reason") == "network" else "微信会话过期"
    return f"【补发】这条原定 {when} 推送，当时{why}没发出去，现在补上。\n\n"


#: 一次发不完时结尾的说明
MORE_NOTE = "\n\n（还没完：微信一次只让我连着发几条。回我一句话，我接着发。）"
#: 剩的条数比这还少、又放不下整份, 就先不开头, 等下一句话 (额度又是满的)
MIN_PART = 3
#: 两份内容有这么多行一样就当同一份 (日报和它的「失败补推」只差开头结尾)
SAME_LINES = 0.8


def _left(chat_id: str) -> int:
    """补发还能用几条。tool-bridge 直连推的不经过网关, 从它留的记录里数。"""
    direct = 0
    try:
        for raw in (_home() / _invite().DIRECT_SENT_FILE).read_text(encoding="utf-8").splitlines():
            direct += str(json.loads(raw).get("chat_id")) == str(chat_id)
    except (OSError, ValueError, AttributeError):
        pass
    return _quota().left_for_resend(chat_id, direct)


def _busy(adapters: Any, chat_id: str) -> bool:
    """小鲶正在处理这个微信号的消息 (还没回答完)。"""
    active = getattr(_weixin_adapter(adapters), "_active_sessions", None) or {}
    return any(str(chat_id) in str(key) for key in list(active))


def _line_marks(text: str) -> list[str]:
    import hashlib  # noqa: PLC0415
    lines = {" ".join(line.split()) for line in text.splitlines()}
    return sorted(hashlib.sha1(line.encode()).hexdigest()[:10] for line in lines if len(line) >= 8)


def _already_sent(data: dict, chat_id: str, text: str, now: float) -> bool:
    """24 小时内给他补过几乎一样的。太短的 (不到 5 行) 不判, 免得把两条相似的提醒当成一条。"""
    marks = _line_marks(text)
    if len(marks) < 5:
        return False
    return any(len(set(marks) & set(r.get("marks") or [])) >= SAME_LINES * len(marks)
               for r in data.get("recent") or []
               if r.get("chat") == str(chat_id) and now - float(r.get("at") or 0) <= RECURRING_MAX_AGE_S)


def _remember_sent(data: dict, chat_id: str, text: str, now: float) -> None:
    keep = [r for r in data.get("recent") or [] if now - float(r.get("at") or 0) <= RECURRING_MAX_AGE_S]
    data["recent"] = [*keep, {"chat": str(chat_id), "at": now, "marks": _line_marks(text)}][-20:]


def _weixin_adapter(adapters: Any) -> Any:
    for key, adapter in dict(adapters or {}).items():
        if str(getattr(key, "value", key)).lower() == "weixin":
            return adapter
    return None


def _resend_direct(chat_id: str, adapters: Any, loop: Any, now: float, only: Optional[str] = None) -> int:
    """tool-bridge 留下的直连推送: 整份取走 (rename, 不跟追加写抢), 补发这个微信号的, 剩下的写回去。"""
    path = _direct_path()
    if not path.exists():
        return 0
    claim = path.with_name(f".{path.name}.{os.getpid()}.claim")
    try:
        os.replace(path, claim)
        lines = claim.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    keep: list[dict] = []
    sent = 0
    adapter = _weixin_adapter(adapters)
    for raw in lines:
        try:
            item = json.loads(raw)
            text, saved = str(item["text"]), float(item["saved_at"])
        except (ValueError, KeyError, TypeError):
            continue
        if now - saved > DIRECT_MAX_AGE_S.get(item.get("kind"), RECURRING_MAX_AGE_S):
            continue
        if str(item.get("chat_id")) != str(chat_id) or adapter is None \
                or (only is not None and item.get("reason", "not_ready") != only) \
                or _left(chat_id) <= 0 or _busy(adapters, chat_id):
            keep.append(item)
            continue
        err: Optional[str]
        try:
            fut = asyncio.run_coroutine_threadsafe(
                adapter.send(chat_id, _banner({"saved_at": saved, "reason": item.get("reason")}) + text), loop)
            res = fut.result(timeout=60)
            err = None if getattr(res, "success", False) else str(getattr(res, "error", None) or "send failed")
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
        if err is None:
            sent += 1
            continue
        if _reason(err) is not None:
            item["reason"] = _reason(err)  # 还断着网 / 会话过期: 接着等, 不算失败次数
        else:
            item["failures"] = int(item.get("failures") or 0) + 1
            if item["failures"] >= MAX_OTHER_FAILURES:
                logger.warning("微信补发: 一条直连推送补发 %d 次都失败 (%s), 不再补", item["failures"], err)
                continue
        keep.append(item)
    try:
        if keep:
            with path.open("a", encoding="utf-8") as f:
                f.write("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in keep))
        claim.unlink()
    except OSError:
        logger.warning("微信补发: 写回没补上的直连推送失败", exc_info=True)
    if sent:
        logger.info("微信补发: 补发了 %d 条提醒 / 工作流推送", sent)
    return sent


def resend_for_chat(chat_id: str, adapters: Any, loop: Any, now: Optional[float] = None,
                    only: Optional[str] = None) -> list[str]:
    """把发给这个微信号的待补发都补上。在后台线程里跑 (投递会阻塞等事件循环)。返回补上的任务 id。
    only="network": 只补断网没发出去的 (后台重试用; 会话过期的发了也是被拒, 不白打腾讯接口)。"""
    if not _running.acquire(blocking=False):
        return []  # 上一条消息触发的补发还在跑
    try:
        try:
            _resend_direct(str(chat_id), adapters, loop, time.time() if now is None else now, only)
        except Exception:  # noqa: BLE001
            logger.warning("微信补发: 直连推送补发失败", exc_info=True)
        from cron.jobs import load_jobs, update_job  # noqa: PLC0415
        deliver = _orig_deliver
        if deliver is None:
            from cron import scheduler as _sched  # noqa: PLC0415
            deliver = _sched._deliver_result
        now = time.time() if now is None else now
        with _lock:
            data = _load()
            todo = _candidates(data, load_jobs(), now)
            _save(data)
        done: list[str] = []
        for job_id, entry, job in todo:
            if only is not None and entry.get("reason", "not_ready") != only:
                continue
            try:
                if str(chat_id) not in _weixin_chat_ids(job):
                    continue
            except Exception:  # noqa: BLE001
                logger.warning("微信补发: 解析「%s」的投递目标失败", entry.get("name"), exc_info=True)
                continue
            # 日报和它的「失败补推」是同一份: 补过一份, 另一份不再占条数
            with _lock:
                data = _load()
                same = not entry.get("continued") and _already_sent(data, chat_id, entry["content"], now)
            text, rest, started = entry["content"], "", time.time()
            if not same:
                if _busy(adapters, chat_id):
                    break  # 他又说话了: 先回答, 答完那次接着补
                left, adapter = _left(chat_id), _weixin_adapter(adapters)
                text, rest = _quota().fit(adapter, _banner(entry), text, MORE_NOTE, left) if left > 0 else ("", text)
                if not text or (rest and left < MIN_PART):
                    logger.info("微信补发: 这次能发的条数不够了, 「%s」等员工下次说话再补", entry.get("name"))
                    break
            one = dict(job, deliver=f"weixin:{chat_id}")
            one.pop("failure_deliver", None)
            err = None if same else deliver(
                _with_session_context(one), _banner(entry) + text + (MORE_NOTE if rest else ""), adapters, loop,
                for_failure=bool(entry.get("for_failure")))
            undelivered = _quota().take_partial(started) if err else None
            with _lock:
                data = _load()
                if not same and (err is None or undelivered):
                    _remember_sent(data, chat_id, entry["content"], now)
                if undelivered:  # 发到一半被拒: 下次从没发出去的地方接着
                    undelivered = undelivered.replace(MORE_NOTE.strip(), "").strip()
                    entry["content"] = "\n\n".join(p for p in (undelivered, rest) if p)
                    entry["continued"] = True
                if err is None and rest:
                    entry.update(content=rest, continued=True)
                    data["pending"][job_id] = entry
                elif err is None:
                    data["pending"].pop(job_id, None)
                    # 记这次运行在 jobs.json 里的 last_run_at (取自运行记录的那条路按它判重)
                    data["sent"][job_id] = job.get("last_run_at") if _same_run(job, entry) else entry.get("run_at")
                    done.append(job_id)
                elif _reason(err) is not None:
                    entry["reason"] = _reason(err)  # 还断着网 / 会话过期: 接着等, 不算失败次数
                    data["pending"][job_id] = entry
                else:
                    entry["failures"] = int(entry.get("failures") or 0) + 1
                    if entry["failures"] >= MAX_OTHER_FAILURES:
                        data["pending"].pop(job_id, None)
                        logger.warning("微信补发: 「%s」补发 %d 次都失败 (%s), 不再补",
                                       entry.get("name"), entry["failures"], err)
                    else:
                        data["pending"][job_id] = entry
                _save(data)
            if err is None and rest:
                logger.info("微信补发: 「%s」先补了一部分, 剩下的等员工下次说话接着发", entry.get("name"))
                break
            if err is None:
                logger.info("微信补发: 「%s」%s", entry.get("name"),
                            "跟刚补过的一样, 不重复发" if same else "已补发到微信")
                if _same_run(job, entry):
                    try:
                        update_job(job_id, {"last_delivery_error": None, "last_status": "ok"})
                    except Exception:  # noqa: BLE001
                        logger.warning("微信补发: 清「%s」的没送达状态失败", entry.get("name"), exc_info=True)
            else:
                logger.warning("微信补发: 「%s」补发失败: %s", entry.get("name"), err)
        return done
    finally:
        _running.release()


# ── 3. 断网没发出去的 → 后台每分钟试一次, 网络恢复就补 ─────────────────────

_retry_thread: Optional[threading.Thread] = None


def network_chat_ids(now: Optional[float] = None) -> set[str]:
    """还在等网络恢复的微信号 (定时任务的 + tool-bridge 直连推送的)。顺手清掉过期的。"""
    from cron.jobs import load_jobs  # noqa: PLC0415
    now = time.time() if now is None else now
    out: set[str] = set()
    with _lock:
        data = _load()
        todo = _candidates(data, load_jobs(), now)
        _save(data)
    for _job_id, entry, job in todo:
        if entry.get("reason") != "network":
            continue
        try:
            out |= _weixin_chat_ids(job)
        except Exception:  # noqa: BLE001
            logger.warning("微信补发: 解析「%s」的投递目标失败", entry.get("name"), exc_info=True)
    try:
        for raw in _direct_path().read_text(encoding="utf-8").splitlines():
            item = json.loads(raw)
            if item.get("reason") == "network" and \
                    now - float(item["saved_at"]) <= DIRECT_MAX_AGE_S.get(item.get("kind"), RECURRING_MAX_AGE_S):
                out.add(str(item["chat_id"]))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return out


def network_retry_loop(adapters: Any, loop: Any, interval: float = NET_RETRY_INTERVAL_S,
                       sleep: Callable[[float], None] = time.sleep) -> None:
    """每 interval 秒把断网没发出去的再试一次; 没有要补的了 / 网关关了就退出。"""
    while True:
        sleep(interval)
        if getattr(loop, "is_closed", lambda: False)():
            return
        try:
            chats = network_chat_ids()
        except Exception:  # noqa: BLE001
            logger.warning("微信补发: 查断网待补发失败", exc_info=True)
            return
        if not chats:
            return
        for chat_id in sorted(chats):
            try:
                resend_for_chat(chat_id, adapters, loop, only="network")
            except Exception:  # noqa: BLE001
                logger.warning("微信补发: 断网补发失败", exc_info=True)


def start_network_retry(adapters: Any, loop: Any) -> bool:
    """有断网待补发、后台还没在试 → 起一个后台线程。返回这次有没有起。"""
    global _retry_thread
    if not adapters or loop is None:
        return False
    if _retry_thread is not None and _retry_thread.is_alive():
        return False
    try:
        if not network_chat_ids():
            return False
    except Exception:  # noqa: BLE001
        logger.warning("微信补发: 查断网待补发失败", exc_info=True)
        return False
    _retry_thread = threading.Thread(target=network_retry_loop, args=(adapters, loop),
                                     name="catfish-weixin-net-resend", daemon=True)
    _retry_thread.start()
    logger.info("微信补发: 有断网没发出去的推送, 后台每 %d 秒试一次", NET_RETRY_INTERVAL_S)
    return True


def _is_weixin(source: Any) -> bool:
    platform = getattr(source, "platform", None)
    return str(getattr(platform, "value", platform) or "").lower() == "weixin"


#: 多久看一次回答完了没有; 最多等多久 (他一直没理审批之类), 过了就等他下一句话
REPLY_POLL_S = 1.0
REPLY_WAIT_MAX_S = 1800


def wait_until_answered(chat_id: str, adapters: Any) -> bool:
    """等小鲶回答完这句话再补发。连着两次看都没在处理才算 (一条接一条说时中间会空一下)。"""
    if getattr(_weixin_adapter(adapters), "_active_sessions", None) is None:
        return True
    end, idle = time.monotonic() + REPLY_WAIT_MAX_S, 0
    while time.monotonic() < end:
        time.sleep(REPLY_POLL_S)
        idle = 0 if _busy(adapters, chat_id) else idle + 1
        if idle >= 2:
            return True
    return False


_waiting: set[str] = set()


def _on_weixin_message(chat_id: str, adapters: Any, loop: Any) -> None:
    with _lock:
        if chat_id in _waiting:
            return  # 上一句话那次还在等回答完, 等到了一起补
        _waiting.add(chat_id)
    try:
        answered = wait_until_answered(chat_id, adapters)
    finally:
        with _lock:
            _waiting.discard(chat_id)
    if not answered:
        return
    resend_for_chat(chat_id, adapters, loop)
    start_network_retry(adapters, loop)  # 员工说话了但别的号还在等网络: 接着试


async def pre_gateway_dispatch_hook(event: Any = None, gateway: Any = None, **_: Any) -> None:
    """员工在微信里发来消息: 后台补发, 不挡这条消息正常处理。永远返回 None (照常分发)。"""
    try:
        source = getattr(event, "source", None)
        if not _is_weixin(source) or not getattr(source, "chat_id", None):
            return None
        adapters = getattr(gateway, "adapters", None)
        if not adapters:
            return None
        loop = asyncio.get_running_loop()
        chat_id = str(source.chat_id)
        _quota().reset(chat_id)
        try:
            # 分发前做完: 记下他说话的时间; tool-bridge 直连推过的提醒补进对话, 这一轮小鲶就看得到
            await asyncio.to_thread(_invite().on_inbound, chat_id)
        except Exception:  # noqa: BLE001
            logger.warning("微信推送: 记录员工说话 / 补对话上下文失败", exc_info=True)
        task = loop.create_task(asyncio.to_thread(_on_weixin_message, chat_id, adapters, loop))
        _tasks.add(task)  # 事件循环只弱引用任务, 不留一份可能半路被回收
        task.add_done_callback(_tasks.discard)
    except Exception:  # noqa: BLE001
        logger.warning("微信补发: 触发失败", exc_info=True)
    return None

