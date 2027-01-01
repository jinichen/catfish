"""P72 (1/2): 微信没收下的回答, 员工下次说话时补给他 —— 跟我们自己的补发分工。

hermes v1.1.3 + 官方微信插件 2.0.8 起, 被微信拒收 (要等员工再说一句) 的文字, 上游会自己留着,
员工一说话就**抢在回答前面**全发出去, 最多 20 条。直接用有三个问题:

1. 定时任务的推送 weixin_resend.py 已经在补 (等回答完再补、按剩余条数分段、内容一样的只补一份),
   两边都留就会发两遍 → 定时任务的不让上游留, 还归我们。
2. 员工说一句话微信只让接着发 10 条 (weixin_quota.py)。上游不数, 旧内容能把额度用光, 新问题的回答
   反而发不出去 (12/26 真机出过) → 剩得不多就先停, 下次他说话再接着补, 内容不丢。
3. 开头那句说明是英文 → 换中文。

老版本 hermes 没有这套, 装的时候看不到对应的名字就什么都不做。
"""
from __future__ import annotations

import functools
import logging
from typing import Any, Callable

logger = logging.getLogger("catfish.xcatfish_user.weixin_held")

MARKER = "（补发：这条之前没能发到微信，现在补给你）"
#: 补旧回答之前至少要剩这么多条: 留给他这句话的回答
MIN_LEFT = 6


def _is_weixin(platform: Any) -> bool:
    return str(getattr(platform, "value", platform) or "").lower() == "weixin"


def marker_for(content: Any) -> str:
    """一行的短回答接在同一行: 微信适配器会把几行短话拆成几条发, 说明单独成一条白占额度。"""
    return MARKER + ("\n\n" if "\n" in str(content or "") else "")


def wrap_claim(orig: Callable[..., list], quota: Callable[[], Any]) -> Callable[..., list]:
    """delivery_ledger.claim_after_peer_wrote: 一次领一条去发, 领空为止。额度不多了就当没有了。"""
    @functools.wraps(orig)
    def claim_after_peer_wrote(platform, chat_id, *args, **kwargs):
        if not _is_weixin(platform):
            return orig(platform, chat_id, *args, **kwargs)
        if quota().left(chat_id) < MIN_LEFT:
            logger.info("微信补回答: 剩余条数不多, 其余的等员工下次说话再补")
            return []
        return [{**row, "marker": marker_for(row.get("content"))} for row in orig(platform, chat_id, *args, **kwargs)]

    claim_after_peer_wrote._catfish_p72 = True  # type: ignore[attr-defined]
    return claim_after_peer_wrote


def wrap_queue(orig: Callable[..., bool], is_peer_wait: Callable[[Any], bool]) -> Callable[..., bool]:
    """cron 的 _queue_for_live_reconnect: 「要等员工说话」的微信推送不进上游的队列 (weixin_resend 来补)。
    断线重连那种照旧归上游。"""
    @functools.wraps(orig)
    def _queue_for_live_reconnect(t, *args, **kwargs):
        if _is_weixin(getattr(t, "platform_name", "")) and (
                is_peer_wait(getattr(t, "standalone_error", None)) or is_peer_wait(getattr(t, "live_error", None))):
            return False
        return orig(t, *args, **kwargs)

    _queue_for_live_reconnect._catfish_p72 = True  # type: ignore[attr-defined]
    return _queue_for_live_reconnect


def wrap_release(orig: Callable[..., Any], quota: Callable[[], Any]) -> Callable[..., Any]:
    """WeixinAdapter._release_held_replies: 员工的话刚到、还没分发。额度这时就已经重新算了,
    要先归零再补, 不然看到的还是上一句话用剩的。"""
    @functools.wraps(orig)
    async def _release_held_replies(self, chat_id, *args, **kwargs):
        quota().inbound(chat_id)
        return await orig(self, chat_id, *args, **kwargs)

    _release_held_replies._catfish_p72 = True  # type: ignore[attr-defined]
    return _release_held_replies


def _apply_adapter(mod: Any, quota: Callable[[], Any]) -> None:
    orig = getattr(mod.WeixinAdapter, "_release_held_replies", None)
    if orig is not None and not getattr(orig, "_catfish_p72", False):
        mod.WeixinAdapter._release_held_replies = wrap_release(orig, quota)


def install(quota: Callable[[], Any], when_adapter_module: Callable[..., Any]) -> bool:
    try:
        from cron import scheduler_delivery, scheduler_delivery_standalone  # noqa: PLC0415
        from gateway import delivery_ledger  # noqa: PLC0415
    except ImportError as e:
        logger.info("P72 跳过: 不在 hermes 网关环境 (%s)", e)
        return False
    claim = getattr(delivery_ledger, "claim_after_peer_wrote", None)
    is_peer_wait = getattr(delivery_ledger, "is_peer_wait", None)
    if claim is None or is_peer_wait is None:
        logger.info("P72 跳过: 这版 hermes 不留没发出去的回答")
        return False
    queue = getattr(scheduler_delivery_standalone, "_queue_for_live_reconnect", None)
    if queue is None:
        # 装一半会发两遍: 不让微信插件留, 回到以前的样子
        logger.warning("P72: cron 的 _queue_for_live_reconnect 不在 (hermes 改了?), 关掉上游的留存, 免得发两遍")
        when_adapter_module(lambda mod: setattr(mod, "PEER_WAIT_ERROR", ""), "P72")
        return False
    if not getattr(claim, "_catfish_p72", False):
        delivery_ledger.claim_after_peer_wrote = wrap_claim(claim, quota)
    if not getattr(queue, "_catfish_p72", False):
        wrapped = wrap_queue(queue, is_peer_wait)
        scheduler_delivery_standalone._queue_for_live_reconnect = wrapped
        if hasattr(scheduler_delivery, "_queue_for_live_reconnect"):  # 它是 from-import 进来的
            scheduler_delivery._queue_for_live_reconnect = wrapped
    when_adapter_module(lambda mod: _apply_adapter(mod, quota), "P72")
    logger.info("P72 ✓ 没发到微信的回答, 员工下次说话时按剩余条数补上")
    return True
