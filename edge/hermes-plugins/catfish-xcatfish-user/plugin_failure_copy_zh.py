"""P62 (10/22): 模型调用重试用尽时, 聊天框里那句话用员工看得懂的中文。

# 病

10/22 Windows 现场: 中央新装, 供应商 API key 填错。员工发消息后聊天框里是 hermes 的英文模板:

    custom didn't answer after 3 attempts — it looks temporarily unavailable. ...
    To avoid this in future, add a backup provider with `hermes fallback add`.
    Provider said: litellm.BadGatewayError: ... Authorization 鏃犳晥

三处都在误导: 不是「暂时不可用」(是配置错了, 等多久都一样); `hermes fallback add` 是开发者
命令; 唯一有用的那句还是乱码。现场翻了 errors.log 才找到原因。

网关那边 (central/llm-gateway errors.py) 已经把上游原话翻成中文、指明哪个模型、去门户哪一页改。
这里只负责外面那层: `agent.turn_failure_copy.exhausted_copy` 是写死的英文 (不走 t(), 语言包盖不到),
display.language 是 zh 时换成中文, 原因原样放最后 —— 原因怎么说由网关决定, 这里不再猜。

# 12/26 加: 「这一轮没做完」那句

失败回复后面还跟着一句英文 (This turn did not complete. Some actions may already have run; …),
员工看不懂, 也就不知道有些操作可能已经做了。微信 / 电话 / Companion 当场收到的都在发送前换成中文;
库里存的那行仍是英文 (hermes 自己按原文认它), Companion 显示时换 (src/lib/failedTurn.ts)。

# 只换 zh

员工机 display.language 是 zh (Companion 写)。开发机切英文看到的还是上游原文。
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger("catfish.xcatfish_user.plugin")

#: 网关的中文说明里有这些词 = 配置问题, 重试 / 等待都没用, 要管理员改
_NEEDS_ADMIN = ("管理员", "控制台", "供应商")


def failure_copy_zh(attempts: int, summary: str, reset_text: Optional[str]) -> str:
    """中文版的重试用尽提示。`reset_text` 是「~2h」这类额度恢复时间 (没有就 None)。"""
    if reset_text:
        nxt = f"额度大约 {reset_text.lstrip('~')} 后恢复, 到时再发一次, 或者换个模型。"
    elif any(w in summary for w in _NEEDS_ADMIN):
        nxt = "这个重试解决不了, 需要管理员处理, 见下面的原因。"
    else:
        nxt = "可以过一会儿再发一次, 或者换个模型。"
    # ⚠ 开头这句是暗号: Companion upstreamErrorGuard.ts 和网关 app.py 靠它认出「hermes 把失败当正文返了」
    #   (拟稿 / 早安卡片不能把它当成模型写的)。改字要三处一起改。
    return f"这次没能从模型拿到回复 (试了 {attempts} 次)。{nxt}\n\n原因: {summary}"


#: hermes 原文开头 → 中文。按开头认, 上游后半句微调也还认得
NOTICES_ZH = (
    ("This turn did not complete.", "这一轮没做完。中断前有些操作可能已经做了：先看看做到哪一步，再决定要不要重发。"),
    ("Your request was not processed.", "这条还没处理，什么都没做。需要的话再发一次。"),
    ("An automated delivery was interrupted", "有一次自动任务中途断了，不会自动重跑。有些操作可能已经做了，请核对一下。"),
    ("An earlier request in this chat was interrupted",
     "前面有一条消息处理到一半断了，不会自动重跑。可能做了一部分：先看看做到哪一步，再决定要不要重发。后面的消息照常处理。"),
)


def notice_zh(notice: str) -> str:
    text = str(notice or "").strip()
    return next((zh for head, zh in NOTICES_ZH if text.startswith(head)), notice)


def _patch_notices_zh() -> None:
    """失败回复末尾那句、以及重启后补发给微信的那句, 发送前换中文。"""
    from agent import i18n
    from gateway import session_unattended_unknown as lost
    from gateway.run_turn_persistence import GatewayTurnPersistenceMixin as mixin

    add, tell = mixin._hmwa_add_failed_turn_notice, lost._tell_chat
    if getattr(add, "_catfish_p62", False):
        return

    def add_zh(self, response, notice):
        return add(self, response, notice_zh(notice) if i18n.get_language() == "zh" else notice)

    async def tell_zh(authority, ref, row, notice):
        return await tell(authority, ref, row, notice_zh(notice) if i18n.get_language() == "zh" else notice)

    add_zh._catfish_p62 = True  # type: ignore[attr-defined]
    mixin._hmwa_add_failed_turn_notice = add_zh
    lost._tell_chat = tell_zh
    logger.info("P62 「这一轮没做完」的提示改成中文")


def _patch_p62_failure_copy_zh() -> None:
    try:
        _patch_notices_zh()
    except (ImportError, AttributeError) as e:
        logger.warning("P62: 「这一轮没做完」的提示没换成中文 (上游改名?): %s", e)
    try:
        from agent import i18n, turn_recovery
        from agent.retry_utils import format_reset_window
    except ImportError as e:
        logger.warning("P62: hermes 里没有 turn_recovery / i18n (版本不对?), skip: %s", e)
        return
    original = getattr(turn_recovery, "exhausted_copy", None)
    if original is None:
        logger.warning("P62: turn_recovery.exhausted_copy 不在 (上游改名?), skip")
        return
    if getattr(original, "_catfish_p62", False):
        return  # 插件重载

    # 11/06 hermes v0.23: 上游多传了 error=…; 不认识的关键字参数原样交回原函数
    def exhausted_copy_zh(reason, *, label, attempts, summary, reset_seconds=None, **kw):
        try:
            if i18n.get_language() != "zh":
                return original(reason, label=label, attempts=attempts, summary=summary, reset_seconds=reset_seconds, **kw)
            reset_text = format_reset_window(reset_seconds) if reset_seconds and reset_seconds >= 120 else None
            return failure_copy_zh(attempts, summary, reset_text)
        except Exception:  # noqa: BLE001 —— 出错退回原文, 绝不让失败提示本身再失败
            logger.exception("P62: 中文失败提示生成出错, 用原文")
            return original(reason, label=label, attempts=attempts, summary=summary, reset_seconds=reset_seconds, **kw)

    exhausted_copy_zh._catfish_p62 = True  # type: ignore[attr-defined]
    turn_recovery.exhausted_copy = exhausted_copy_zh
    logger.info("P62 模型重试用尽的聊天提示改成中文 (原因原样附后)")
