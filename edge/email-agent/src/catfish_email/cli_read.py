"""只读查询类子命令 —— accounts / list / read / search.

# 为什么按这条线拆

这 4 个正好对应 adapters/base.py 里的 **4 个 abstract method**
(list_accounts / list_messages / read_message / search) —— 每个 adapter 都
必须实现, 所以这 4 条命令在任何客户端上都能用, 谁也不会抛 NotSupportedError。

另外 6 条 (draft / send / delete / mark-read / check / attachment) 对应 6 个
**可选 method**, 随时可能 NotSupportedError, 每一条都得写降级路径 —— 那是
另一类活, 放 cli_action.py。

这不是我新定的分类: adapters/base.py 和 outlook_win.py 的注释本来就按
"4 个必须 / 6 个可选" 在说话, 这里只是让文件结构跟上。

函数体从 __main__.py 原样搬过来, 一个字节没改。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from dataclasses import asdict
from typing import Any

from .adapters import apple_mail_probe
from .adapters.base import (
    ClientNotRunningError,
    DataNotFoundError,
    EmailAdapter,
    EmailAdapterError,
    ListFilter,
)
from .cli_output import _err, _msg_to_dict


def _message_dedupe_key(adapter_name: str, message: Any) -> tuple[str, ...]:
    """Return the safest identity available for one aggregated message.

    ``Message.id`` is only stable inside an adapter.  Apple Mail can expose
    the same RFC message once through AppleScript and once through its EMLX
    index, so the adapter id is deliberately not the primary key here.
    Subject/date are not safe identities: different messages can share both.
    """
    message_id = (message.message_id or "").strip()
    if message_id:
        return ("rfc822", message.folder, message_id.casefold())
    return ("adapter", adapter_name, message.folder, message.id)


def _source_priority(
    adapter_name: str, message: Any, read_only_adapters: frozenset[str] = frozenset()
) -> int:
    """同一封邮件被多个来源读到时, 留哪个来源的 id。

    判据是**这个 id 还能不能用来做事**, 不是哪个来源"更新"或"更快":

        2  能执行动作的客户端 id (Apple Mail 的 AppleScript id / Outlook)
        1  只读来源 (IMAP) —— 能看, 删除 / 标已读一律 NotSupportedError
        0  本地缓存 id (EMLX) —— 只是个文件, 动作路由不回客户端

    Prefer a live-client id over a local-cache id when records collide.
    The EMLX record is still a valid fallback and remains usable when it is
    the only record.  When both representations exist, the AppleScript id
    keeps the normal account label and the existing Mail.app action route.

    9/18 加只读这一档: 配了 IMAP 之后同一个邮箱会同时被本地客户端和 IMAP
    读到。两边都有 Message-ID, 去重能合上, 但**留下谁的 id 决定了删除按钮
    还能不能用**。没有这一档的话两者都是 1, 先到先得 —— 而 IMAP 当时排在
    候选第一位, 于是它赢, 员工点删除才发现废了。列表上一点征兆都没有。
    """
    if "|emlx:" in message.id:
        return 0
    return 1 if adapter_name in read_only_adapters else 2


def _dedupe_messages(
    messages: list[tuple[str, Any]],
    read_only_adapters: frozenset[str] = frozenset(),
) -> list[tuple[str, Any]]:
    """Deduplicate messages after all adapters/accounts have been queried.

    Keep input order for unique messages and replace a duplicate only when a
    higher-quality source is available.  This makes the result deterministic
    while preserving the adapter/id pair needed by ``read`` and actions.

    read_only_adapters 由调用方从**真实的 adapter 对象**算出来 (adapter.read_only),
    不在这里按名字写死 —— 写死的话加一个只读来源就得记得回来改这里, 而漏改
    的症状是"删除按钮偶尔失灵", 没人会往这儿查。
    """
    result: list[tuple[str, Any]] = []
    positions: dict[tuple[str, ...], int] = {}
    for adapter_name, message in messages:
        key = _message_dedupe_key(adapter_name, message)
        existing_position = positions.get(key)
        if existing_position is None:
            positions[key] = len(result)
            result.append((adapter_name, message))
            continue
        current_adapter, current_message = result[existing_position]
        if _source_priority(adapter_name, message, read_only_adapters) > _source_priority(
            current_adapter, current_message, read_only_adapters
        ):
            result[existing_position] = (adapter_name, message)
    return result


def _cmd_accounts(adapters: list[EmailAdapter], args) -> int:
    """5/18 BL-EMAIL-MULTI-CLIENT: 跨所有 adapter (Mail.app + Foxmail) 列账号."""
    all_accs = []
    errors: list[str] = []
    for adapter in adapters:
        try:
            accs = adapter.list_accounts()
        except (EmailAdapterError, OSError) as e:
            # 11/07: OSError 也只算这一个客户端失败 —— macOS 不让读 Foxmail 的目录 (PermissionError)
            # 时原来整条命令崩掉, Mail 的账号也一起拿不到, 鲶鱼那一轮「本单位邮箱域名」就是空的。
            errors.append(f"[{adapter.name}] 列账号失败: {e}")
            continue
        refresh = getattr(adapter, "refresh_account_map", None)   # 11/07 Apple Mail: 记下账号编号表
        if refresh is not None:
            refresh()
        # 每个 account dict 加 client 字段标识从哪来
        for a in accs:
            d = asdict(a)
            d["client"] = adapter.name
            # 12/09: 能不能从这个账号写新邮件 (写信页「发件人」只列能用的)
            d["can_draft"] = bool(getattr(adapter, "supports_drafts", False))
            all_accs.append(d)

    for error in errors:
        print(f"⚠ {error}", file=sys.stderr)

    if args.json:
        print(json.dumps(all_accs, ensure_ascii=False, indent=2))
    else:
        print(f"共 {len(all_accs)} 个账号 (跨 {len(adapters)} 个客户端):")
        for d in all_accs:
            mark = "★" if d.get("is_default") else " "
            print(f"  {mark} [{d['client']}] {d['address']}")
    # 空账号是正常状态，只有所有客户端都失败时才返回错误。此前这里始终
    # 返回 0，Companion 会把 Outlook/Foxmail 适配器失败伪装成“0 个账号”。
    return 1 if errors and not all_accs else 0


def _cmd_list(adapters: list[EmailAdapter], args) -> int:
    """5/18 BL-EMAIL-MULTI-CLIENT: 跨所有 adapter (Mail.app + Foxmail) + 所有账号合并查.

    BL-EMAIL-MULTI-ACCOUNT (同日): --account 没传 → 遍历每个 adapter 的所有账号;
    显式传 --account 还是单账号 (员工只看某个账号时用).
    """
    # 5/18 BL-EMAIL-LIST-ADAPTER-FIELD: 跟踪每条 msg 来自哪个 adapter,
    # 输出 JSON 时注入 adapter 字段, 方便 jq group_by(.adapter) / debug.
    msgs: list[tuple[str, Any]] = []  # (adapter_name, Message)
    errors: list[str] = []
    successful_adapters = 0
    for adapter in adapters:
        adapter_succeeded = False
        # 这个 adapter 里要查哪些账号
        if args.account:
            accounts_to_query: list[str | None] = [args.account]
        else:
            try:
                accs = adapter.list_accounts()
                accounts_to_query = [a.address for a in accs] or [None]
            except (EmailAdapterError, OSError) as e:
                # 12/26: 读不到 Foxmail 的目录 (PermissionError) 时整条命令崩掉, 「邮件」App 的信也列不出来
                errors.append(f"[{adapter.name}] 列账号失败: {e}")
                continue

        for acc_addr in accounts_to_query:
            filt = ListFilter(
                folder=args.folder,
                account=acc_addr,
                since=args.since,
                until=args.until,
                sender_contains=args.sender,
                subject_contains=args.subject,
                body_contains=args.body,
                unread_only=args.unread,
                # 每账号取 limit, 最后再 trim. 防某账号占满 limit 把其他账号挤掉.
                limit=args.limit,
            )
            try:
                msgs.extend((adapter.name, m) for m in adapter.list_messages(filt))
                adapter_succeeded = True
            except EmailAdapterError as e:
                # 单账号失败不阻塞 (Gmail INBOX 名兼容性 / Foxmail 没数据等), 记下继续
                errors.append(f"[{adapter.name}] {acc_addr}: {e}")
                continue
            except (FileNotFoundError, OSError, sqlite3.Error) as e:  # noqa: PERF203
                # 5/18 BL-EMAIL-ACCOUNT-CROSS-ADAPTER-CRASH: 兜底防御 — adapter
                # 没把底层 IO/DB 异常包成 EmailAdapterError 就直接漏到 _cmd_list.
                # 单 adapter 漏的应该改 adapter (raise DataNotFoundError), 这里
                # 兜一层保跨 adapter 流不挂. 真正想看哪挂用 --debug 看 traceback.
                errors.append(f"[{adapter.name}] {acc_addr}: {type(e).__name__}: {e}")
                continue
        if adapter_succeeded:
            successful_adapters += 1

    # 同一 RFC 邮件可能同时来自 AppleScript 和 EMLX 索引；先去重，再排序
    # 和 trim，否则同一封邮件会占用两个列表位置。
    #
    # 9/18: 只读来源 (IMAP) 从真实 adapter 对象上取, 不按名字写死 —— 决定
    # 留谁的 id 就是决定删除按钮还能不能用, 见 _source_priority。
    msgs = _dedupe_messages(
        msgs, frozenset(a.name for a in adapters if getattr(a, "read_only", False))
    )

    # 跨账号按 date 降序合并, 再 trim 到 limit
    msgs.sort(key=lambda am: am[1].date or "", reverse=True)
    msgs = msgs[: args.limit]

    # 错误进 stderr, stdout 留 JSON / markdown (跨 adapter / 跨账号场景, 部分挂不阻塞)
    for err in errors:
        print(f"⚠ {err}", file=sys.stderr)

    if args.json:
        print(json.dumps(
            [_msg_to_dict(m, adapter_name=a) for (a, m) in msgs],
            ensure_ascii=False, indent=2,
        ))
    else:
        if not msgs:
            print("(没邮件)")
            return 0
        print(f"# {args.folder}, {len(msgs)} 封 (跨 {len(adapters)} 个客户端)")
        print()
        print("| 客户端 | 状态 | 时间 | 主题 | 发件人 |")
        print("|--------|------|------|------|--------|")
        for (a, m) in msgs:
            state = "○" if m.is_read else "●"
            star = "⭐" if False else ""  # star 字段在 list snippet 里没暴露, 暂留
            date = (m.date or "")[:16]
            subj = m.subject[:40].replace("|", "\\|")
            sender = m.sender[:30].replace("|", "\\|")
            print(f"| {a} | {state}{star} | {date} | {subj} | {sender} |")
    # “没有邮件”只有在至少一个适配器成功完成查询时才是正常结果。
    # 所有适配器失败必须用非零退出码交给 Companion，不能显示空收件箱。
    return 1 if errors and successful_adapters == 0 and not msgs else 0


def _cmd_read(adapters: list[EmailAdapter], args) -> int:
    """5/18 BL-EMAIL-MULTI-CLIENT + 5/18 BL-EMAIL-READ-ROUTING-BY-PREFIX:
    id 含 client 前缀 (`foxmail-mac|...|...` / `apple_mail|...`) → 直接路由对应 adapter.
    无前缀 → 兼容老 2 段格式, 逐个 try.

    背景实盘 5/18: 老逻辑"逐个 try" 把 `foxmail-mac|...` id 先丢 Apple Mail,
    Apple Mail _unpack_id 用 `|` 切, account_name 错成 'foxmail-mac', AS 找不到这
    账号挂 -1719. 改成按 id 前缀显式路由就不会跨 adapter 试错.
    """
    msg_id = args.id
    # 5/18 BL-EMAIL-ID-EMPTY-SENTINEL: 防 shell 里 `$(... | jq -r '.[0].id')` 在空
    # list 时给"null" 字符串 → 直接报无效 id 友好提示, 不浪费一次 adapter loop.
    if not msg_id or msg_id.lower() in {"null", "undefined", "none"}:
        _err(
            f"邮件 id 不能为空 (收到 {msg_id!r}). "
            "如果你跑的是 `$(catfish-email list ... | jq -r '.[0].id')` 而 jq 返了 null, "
            "意味着 list 返了空数组 (没未读邮件). 用 `jq -r '.[0].id // empty'` "
            "防 shell 拿到 'null' 字面量."
        )
        return 2
    # 探测前缀路由: 第一段匹配某 adapter.name → 该 adapter.
    # 注: id 保持完整传给 adapter — 各 adapter 的 _unpack_id 验证整段格式,
    # 不能剥前缀 (Foxmail 的 _unpack_id 要 3 段含前缀才认).
    target_adapter: EmailAdapter | None = None
    if "|" in msg_id:
        prefix = msg_id.split("|", 1)[0]
        for a in adapters:
            # adapter.name 是 'apple_mail' / 'foxmail_mac' (下划线),
            # 前缀也可能写 'apple-mail' / 'foxmail-mac' (横线), 都认.
            if a.name == prefix or a.name.replace("_", "-") == prefix:
                target_adapter = a
                break

    adapter_used: str | None = None  # 5/18 BL-EMAIL-LIST-ADAPTER-FIELD
    if target_adapter is not None:
        try:
            m = target_adapter.read_message(msg_id)
            adapter_used = target_adapter.name
        except DataNotFoundError as e:
            _err(f"邮件不存在 [{target_adapter.name}]: {e}")
            return 3
        except ValueError as e:
            # 5/18 BL-EMAIL-ID-FORMAT-UX: adapter 的 _unpack_id 漏 ValueError
            # (员工手工拼 id 拼错 / 用了 list 文档里的占位符 "...")
            _err(
                f"邮件 id 格式不对: {e}. "
                f"用 `catfish-email list --json` 拷完整 id, 不要手工拼."
            )
            return 2
        except EmailAdapterError as e:
            _err(f"[{target_adapter.name}] 读邮件失败: {e}")
            return 1
    else:
        # 无前缀 / 不认识的前缀 → 兼容老 2 段格式, 逐 adapter try
        last_err: Exception | None = None
        last_value_err: ValueError | None = None
        adapter_errors: list[str] = []
        m = None
        for adapter in adapters:
            try:
                m = adapter.read_message(msg_id)
                adapter_used = adapter.name
                break
            except DataNotFoundError as e:
                last_err = e
                continue
            except ValueError as e:
                # 同上 UX 修
                last_value_err = e
                continue
            except EmailAdapterError as e:
                # 9/26: 以前第一个出错的客户端就直接退出 1。Windows 上候选顺序是
                # outlook-win → eml-dir → imap, Outlook 装了但没配账号时 COM 报错,
                # 真正存着这封信的 IMAP 根本没被问到。记下来, 接着试下一个。
                adapter_errors.append(f"[{adapter.name}] {e}")
                continue
        if m is None and adapter_errors:
            _err("读邮件失败: " + "; ".join(adapter_errors))
            return 1
        if m is None:
            # 所有 adapter 都因 id 格式不认 → 友好提示而不是 "不存在"
            if last_err is None and last_value_err is not None:
                _err(
                    f"邮件 id 格式不对 (所有客户端都不认): {last_value_err}. "
                    f"用 `catfish-email list --json` 拷完整 id."
                )
                return 2
            _err(f"邮件不存在 (跨 {len(adapters)} 个客户端都没找到): {last_err}")
            return 3

    # 5/18 BL-EMAIL-MARK-READ: 读完默认自动标已读 (跟普通邮件客户端体验一致),
    # --no-mark-read 关. 失败不阻塞输出 — 已经把正文拉回来了, 标已读挂 stderr 警告
    # 不让 read 命令返非零. (Apple Mail EMLX fallback 模式不支持时 NotSupportedError
    # 也走这条 stderr 路径.)
    if getattr(args, "mark_read", False) and not m.is_read and adapter_used is not None:
        owner_adapter = next((a for a in adapters if a.name == adapter_used), None)
        if owner_adapter is not None:
            try:
                owner_adapter.mark_read(args.id, read=True)
                m = m.__class__(**{**asdict(m), "is_read": True})  # 让 JSON 输出反映新状态
            except EmailAdapterError as e:
                print(f"⚠ [{adapter_used}] 标已读失败 (正文已读取): {e}", file=sys.stderr)

    if args.json:
        print(json.dumps(_msg_to_dict(m, adapter_name=adapter_used), ensure_ascii=False, indent=2))
    else:
        print(f"# {m.subject}")
        print()
        print(f"- 发件人: {m.sender}")
        print(f"- 收件人: {', '.join(m.recipients)}")
        if m.cc:
            print(f"- 抄送: {', '.join(m.cc)}")
        print(f"- 时间: {m.date}")
        print(f"- 文件夹: {m.folder}")
        print(f"- 状态: {'已读' if m.is_read else '未读'}")
        if m.has_attachments:
            print(f"- 附件 ({len(m.attachments)}):")
            for att in m.attachments:
                print(f"   - {att.filename} ({att.size_bytes} bytes, {att.content_type})")
        print()
        print("---")
        print()
        print(m.body_text)
    return 0


_CLIENT_LABEL = {"apple_mail": "「邮件」App", "foxmail_mac": "Foxmail", "outlook_win": "Outlook", "imap": "IMAP 邮箱"}


def _search_error(adapter_name: str, error: Exception) -> str:
    """没查成的原因, 直接给员工看。"""
    if adapter_name == "apple_mail" and isinstance(error, ClientNotRunningError):
        return apple_mail_probe.not_searched_reason()
    label = _CLIENT_LABEL.get(adapter_name, adapter_name)
    if isinstance(error, PermissionError):
        return f"{label} 的邮件没查成: 系统没给鲶鱼读它的权限"
    return f"{label} 的邮件没查成: {error}"


def _cmd_search(adapters: list[EmailAdapter], args) -> int:
    """5/18 BL-EMAIL-MULTI-CLIENT: 跨所有 adapter 搜, 合并 + 按 date 排.

    12/26: 「没查成」和「没有」分开。没查成的客户端一行一条 `⚠ 原因` 进 stderr; 一封都没搜到、
    而且该查的没查成时退出码 1 —— 原来固定返 0 + 空列表, 「邮件」App 没开被小鲶说成「没找到邮件」。
    """
    hits: list[tuple[str, Any]] = []  # 5/18 BL-EMAIL-LIST-ADAPTER-FIELD: 同 _cmd_list
    # 「邮件」App 没开时它可能根本不在 adapters 里 (inbox 悄悄跳过了), 这里补上。--client 指定了别的就不管。
    skipped = getattr(args, "mail_skipped", None)
    errors: list[str] = [skipped] if skipped else []
    mail_missed = bool(skipped)
    succeeded: list[EmailAdapter] = []
    for adapter in adapters:
        try:
            hits.extend((adapter.name, m) for m in adapter.search(
                args.query,
                account=args.account,
                folder=args.folder,
                limit=args.limit,
            ))
        except (EmailAdapterError, OSError, sqlite3.Error) as e:  # noqa: PERF203
            # 5/18 BL-EMAIL-ACCOUNT-CROSS-ADAPTER-CRASH 同 _cmd_list 兜底
            errors.append(_search_error(adapter.name, e))
            mail_missed = mail_missed or adapter.name == "apple_mail"
            continue
        succeeded.append(adapter)
        if getattr(adapter, "_use_emlx_fallback", False):
            errors.append("「邮件」App 没开或没给权限, 只查了电脑上已存的邮件, 最新的可能没有")

    hits = _dedupe_messages(hits)
    hits.sort(key=lambda am: am[1].date or "", reverse=True)
    hits = hits[: args.limit]

    for err in errors:
        print(f"⚠ {' '.join(err.split())}", file=sys.stderr)

    # IMAP 直连查成了, 「邮件」App 没查成不算失败 (多半是同一个邮箱), 只提示。
    imap_ok = any(getattr(a, "read_only", False) for a in succeeded)
    not_searched = not hits and bool(errors) and (not succeeded or (mail_missed and not imap_ok))

    if args.json:
        print(json.dumps(
            [_msg_to_dict(m, adapter_name=a) for (a, m) in hits],
            ensure_ascii=False, indent=2,
        ))
    else:
        if not hits:
            print("(没查成)" if not_searched else f"(没找到 '{args.query}')")
            return 1 if not_searched else 0
        print(f"# 搜索 '{args.query}', 找到 {len(hits)} 封 (跨 {len(adapters)} 个客户端)")
        print()
        for (a, m) in hits:
            state = "○" if m.is_read else "●"
            print(f"- {state} [{a}] [{m.date[:16]}] {m.subject}  ← {m.sender}")
    return 1 if not_searched else 0
