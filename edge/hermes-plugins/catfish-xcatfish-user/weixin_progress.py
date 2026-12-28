"""P69 (12/28): 微信里做得久的事, 中途说一声还在做。

林舟在微信里要一份股票日报, 小鲶做了 11 分半, 中途一个字没有, 他以为卡死了。hermes 自己有「还在处理」的提示
(`_run_agent_notify_long_running`, 每 3 分钟一次), 但微信是「不能改已发消息」的一档 (display_tier="low"),
默认关掉; 打开也不合适: 说的是「第 5/90 轮, execute_code」, 次数不封顶, 会把微信一次 10 条的额度占光。

这里只接管微信单聊:
- 2 分钟没做完说一句, 之后每 5 分钟一句, 一次任务最多 3 句;
- 在等员工确认 / 回答问题时不说, 他回了以后重新计时;
- 额度 (weixin_quota: 员工说一句话后最多 10 条) 要给正式回答留够, 不够就不说;
- 发不出去就算了, 不重试, 不影响干活。
别的渠道原样走 hermes 自己的。
"""
from __future__ import annotations

import asyncio
import functools
import logging
import time
from typing import Any, Callable

logger = logging.getLogger("catfish.xcatfish_user.plugin")

FIRST_S = 120
EVERY_S = 300
MAX_NOTICES = 3
#: 给正式回答 (长的会拆成几条, 可能还带附件) 和审批提示留的条数
KEEP_FOR_ANSWER = 6
POLL_S = 3

#: 工具名里带哪个词 → 说在做什么。按顺序认, 前面的先算; 认不出就不说具体的
_DOING = (
    (("email", "mail"), "处理邮件"),
    (("meeting",), "处理会议资料"),
    (("wiki",), "查知识库"),
    (("web_search", "web_extract", "browser"), "上网查资料"),
    (("image_generate",), "画图"),
    (("video_generate",), "做视频"),
    (("vision",), "看图片"),
    (("write_file", "patch"), "写文件"),
    (("read_file", "search_files", "tool_archive"), "看资料"),
    (("search_sessions", "session_search", "recall"), "翻以前的记录"),
    (("execute_code", "terminal"), "处理数据"),
)


def doing(tool: Any) -> str:
    name = str(tool or "").lower()
    for keys, words in _DOING:
        if any(k in name for k in keys):
            return words
    return ""


def notice_text(elapsed_s: float, tool: Any, last: bool) -> str:
    minutes = max(1, int(elapsed_s // 60))
    now = doing(tool)
    text = f"还在做, 已经 {minutes} 分钟了" + (f", 正在{now}" if now else "") + "。做好马上发你。"
    if last:
        text += "后面不再一句句报了, 想停就发 /stop。"
    return text


def _waiting_for_user(session_key: Any) -> bool:
    """在等员工点头或回答: 这时说「还在做」是错的。"""
    if not session_key:
        return False
    for module, fn in (("approval.gate", "has_blocking_approval"), ("approval.clarify_gateway", "has_pending")):
        try:
            mod = __import__(module, fromlist=[fn])
            if getattr(mod, fn)(session_key):
                return True
        except Exception as e:  # noqa: BLE001
            logger.debug("P69: 查 %s.%s 失败: %s", module, fn, e)
    return False


def is_weixin_dm(source: Any) -> bool:
    platform = getattr(source, "platform", None)
    return (str(getattr(platform, "value", platform) or "").lower() == "weixin"
            and str(getattr(source, "chat_type", "") or "dm") == "dm")


async def run(runner: Any, turn_ctx: Any, task_holder: list, quota: Any, *,
              clock: Callable[[], float] = time.time, sleep: Callable[[float], Any] = asyncio.sleep) -> int:
    """陪着这一轮任务, 到点说一句。返回说了几句。"""
    source, session_key, agent_holder = turn_ctx.source, turn_ctx.session_key, turn_ctx.agent_holder
    chat_id = source.chat_id
    started = quiet_since = clock()
    wait_s, sent, tool = FIRST_S, 0, None

    def alive() -> bool:
        return bool(runner._should_emit_long_running_notification(session_key, agent_holder[0], task_holder[0]))

    while sent < MAX_NOTICES:
        await sleep(POLL_S)
        if agent_holder[0] is None and clock() - started < FIRST_S:
            continue  # 还在准备
        if not alive():
            break
        tool = runner._agent_activity_summary(agent_holder[0]).get("current_tool") or tool
        if _waiting_for_user(session_key):
            quiet_since, wait_s = clock(), FIRST_S
            continue
        if clock() - quiet_since < wait_s:
            continue
        if quota.left(chat_id) - 1 < KEEP_FOR_ANSWER:
            continue  # 剩下的留给回答; 员工再说一句话额度就回来了
        adapter = runner._delivery_adapter_for(source)
        if adapter is None:
            break
        text = notice_text(clock() - started, tool, sent + 1 == MAX_NOTICES)
        result = await adapter.send(chat_id, text, metadata={**(turn_ctx._status_thread_metadata or {}),
                                                             "_interim_send": True})
        if not getattr(result, "success", False):
            logger.info("P69: 进度提示没发出去, 这次任务不再发 (%s)", getattr(result, "error", None))
            break
        sent += 1
        quiet_since, wait_s = clock(), EVERY_S
        logger.info("P69: 微信任务做了 %d 秒, 说了一句还在做 (第 %d 句)", int(clock() - started), sent)
    return sent


def make_wrapper(orig: Callable[..., Any], quota: Callable[[], Any]) -> Callable[..., Any]:
    @functools.wraps(orig)
    async def _run_agent_notify_long_running(self, disp, turn_ctx, _executor_task_holder, *args, **kwargs):
        if not is_weixin_dm(getattr(turn_ctx, "source", None)):
            return await orig(self, disp, turn_ctx, _executor_task_holder, *args, **kwargs)
        try:
            await run(self, turn_ctx, _executor_task_holder, quota())
        except Exception:  # noqa: BLE001 —— 提示坏了不能连累任务
            logger.warning("P69: 微信进度提示出错 (任务照常)", exc_info=True)
        return None

    _run_agent_notify_long_running._catfish_p69 = True
    return _run_agent_notify_long_running


_NEEDED = ("_run_agent_notify_long_running", "_should_emit_long_running_notification",
           "_agent_activity_summary", "_delivery_adapter_for")


def install(quota: Callable[[], Any]) -> None:
    """quota: 取 weixin_quota 模块 —— 必须是微信补发用的那一份, 计数才对得上。"""
    try:
        from gateway.run import GatewayRunner  # noqa: PLC0415
    except ImportError:
        logger.info("P69 跳过: 不在 hermes 网关环境")
        return
    missing = [n for n in _NEEDED if not hasattr(GatewayRunner, n)]
    if missing:
        logger.warning("P69: 网关里少了 %s (hermes 改了?), skip —— 微信里做得久的事中途没有提示", missing)
        return
    if getattr(GatewayRunner._run_agent_notify_long_running, "_catfish_p69", False):
        return
    GatewayRunner._run_agent_notify_long_running = make_wrapper(GatewayRunner._run_agent_notify_long_running, quota)
    logger.info("P69 ✓ 微信里 %d 分钟没做完会说一声还在做 (最多 %d 句)", FIRST_S // 60, MAX_NOTICES)
