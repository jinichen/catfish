"""有副作用的子命令 —— draft / send / delete / mark-read / check / attachment.

# 跟 cli_read.py 的分界

这 6 个对应 adapters/base.py 的 **6 个可选 method**: 基类默认实现就是
raise NotSupportedError, adapter 想支持才 override。所以每一条命令都必须
写"这个客户端不支持"的降级路径 —— 只有 Apple Mail 六个全实现, Foxmail Mac
只有 mark_read, Outlook Windows 一个都还没有。

共同点也在这里: 这 6 条都要处理 NotSupportedError, 都要按 id 前缀路由到
正确的 adapter, 失败时都要给员工一句"去客户端自己做"。cli_read.py 那 4 条
一条都不需要。

红线保留在原处 (send 只能由 Companion 两步 confirm 触发; delete 只软删到
Trash; draft 落 Drafts 不发送) —— 见各函数 docstring。

函数体从 __main__.py 原样搬过来, 一个字节没改 (含函数内的局部 import ——
刻意不动, 拆分只改位置不改行为)。
"""
from __future__ import annotations

import inspect
import json
import time
import os
import sys

from .adapters.base import (
    DataNotFoundError,
    EmailAdapter,
    EmailAdapterError,
)
from .cli_output import _err


def _adapter_for_account(adapters: list[EmailAdapter], account: str) -> EmailAdapter | None:
    """12/09: 新写的邮件按员工选的发件账号落到**那个账号所在的来源**。

    原来新邮件一律落「第一个能起草的来源」(Apple Mail), 员工的默认账号是 IMAP 直连的
    QQ 邮箱时, Apple Mail 里根本没有这个账号, 起草直接失败 (林舟实撞)。
    列账号失败的来源跳过, 都对不上就返回 None (交给后面的老规则)。
    """
    want = account.strip().lower()
    for a in adapters:
        if not getattr(a, "supports_drafts", False):
            continue
        try:
            owned = a.list_accounts()
        except (EmailAdapterError, OSError):
            continue
        if any(want in ((acc.address or "").lower(), (acc.name or "").lower()) for acc in owned):
            return a
    return None


def _cmd_draft(adapters: list[EmailAdapter], args) -> int:
    """5/18 BL-COMPANION-EMAIL-TAB-STEP2: 起草到 Drafts, 不发送.

    红线: 这是只读+落 Drafts 的语义, 永不调 send. 员工自己去客户端点发送.
    多 adapter 时: 找第一个 supports_drafts=True 的 (Foxmail Mac 不支持).
    """
    from .adapters.base import NotSupportedError  # noqa: PLC0415

    # 拿 body
    if args.body and args.body_file:
        _err("--body 跟 --body-file 二选一, 不能同时给")
        return 2
    if args.body_file:
        try:
            with open(args.body_file, encoding="utf-8") as f:
                body = f.read()
        except OSError as e:
            _err(f"读 {args.body_file} 失败: {e}")
            return 2
    else:
        body = args.body or ""

    # 找一个 supports_drafts=True 的 adapter (Apple Mail 支持, Foxmail Mac 不支持)
    #
    # 9/18: 回复的话**先按原邮件的来源找** —— --in-reply-to 传的是原邮件的
    # 完整 id (带来源前缀), 前端回复场景一定会带上。
    #
    # 为什么这条重要: 多来源并存之后 (Apple Mail + IMAP), "第一个支持草稿的"
    # 就是 Apple Mail。员工在鲶鱼里回一封只有 IMAP 读得到的邮件, 草稿会落进
    # Apple Mail 的草稿箱 —— 那个账号里根本没有这封原邮件, 线程对不上, 而且
    # 员工在服务器那边(网页版/手机)压根看不到这份草稿。回复要落回它来的地方。
    target = None
    replaces = getattr(args, "replace", None) or None
    # 改草稿: 落回旧草稿所在的来源 (跟回复落回原邮件来源同一个道理)
    forward_id = getattr(args, "forward", None) or ""
    reply_to_id = replaces or getattr(args, "in_reply_to", None) or forward_id
    if "|" in reply_to_id:
        prefix = reply_to_id.split("|", 1)[0]
        for a in adapters:
            if (a.name == prefix or a.name.replace("_", "-") == prefix) and getattr(
                a, "supports_drafts", False
            ):
                target = a
                break
    if target is None and args.account:
        target = _adapter_for_account(adapters, args.account)
    if target is None:
        for a in adapters:
            if getattr(a, "supports_drafts", False):
                target = a
                break
    if target is None:
        # 这条文案原来写死成 "Apple Mail.app 支持; Foxmail Mac 不支持" —— 两个
        # 都是 macOS 客户端, 而这条分支在 Windows 上同样会走到 (那边只有
        # outlook_win, 它不支持起草), 员工会看到一句跟自己机器无关的话。
        # 而且它跟 supports_drafts 是同一类东西: 把某个时刻的能力抄进字符串,
        # 能力变了它不会跟着变。所以只说**当下可验证**的事 —— 哪些 adapter
        # 在场、它们都不支持 —— 别去枚举别的平台的能力。
        names = ", ".join(a.name for a in adapters) or "一个都没有"
        _err(
            f"当前可用的邮件客户端都不支持起草到草稿箱 (可用: {names})。"
            f"请在客户端里自己新建邮件, 正文可以从 catfish 复制粘贴。",
        )
        return 1

    to_list = [t.strip() for t in args.to.split(",") if t.strip()]
    cc_list = [t.strip() for t in (args.cc or "").split(",") if t.strip()]
    bcc_list = [t.strip() for t in (args.bcc or "").split(",") if t.strip()]

    if replaces and "replaces" not in inspect.signature(target.create_draft).parameters:
        _err(f"[{target.name}] 不支持在鲶鱼里改草稿, 请在邮件客户端里修改这封草稿")
        return 1
    extra = {"replaces": replaces} if replaces else {}

    # 10/29: 附件 —— 新加的本地文件 + 改草稿时要带过去的旧附件 (先从旧草稿导出到本地再带上;
    # 旧草稿存完新的就去掉了, 不带过去附件就丢了)
    attachments = _draft_attachments(target, args, replaces)
    if attachments is None:
        return 1
    if getattr(args, "drop_forward_attachment", None) and not forward_id:
        _err("--drop-forward-attachment 只在转发 (--forward) 时用")
        return 1
    if forward_id:
        wants_html = "html_body" in inspect.signature(target.create_draft).parameters
        fwd = _forward_parts(adapters, forward_id, note=body, want_html=wants_html,
                             drop=getattr(args, "drop_forward_attachment", None) or [])
        if fwd is None:
            return 1
        text_block, fwd_paths, fwd_html = fwd
        body = body.rstrip() + "\n\n" + text_block
        attachments += fwd_paths
        if fwd_html:
            extra["html_body"] = fwd_html
        if "forward_of" in inspect.signature(target.create_draft).parameters:
            extra["forward_of"] = forward_id  # 草稿落在原邮件所在的账号
        if sum(os.path.getsize(p) for p in attachments) > max_attach_bytes(args):
            _err(f"原邮件的附件加上新附件超过 {max_attach_bytes(args) // 1024 // 1024} MB, 多数邮箱会退信。请在邮件客户端里直接转发。")
            return 1
    if attachments:
        if "attachments" not in inspect.signature(target.create_draft).parameters:
            _err(f"[{target.name}] 起草时不支持带附件, 请在邮件客户端里添加附件")
            return 1
        extra["attachments"] = attachments
    fwd_dirs = {os.path.dirname(p) for p in attachments if os.path.basename(os.path.dirname(p)).startswith("catfish-forward-")}
    try:
        msg_id = target.create_draft(
            **extra,
            to=to_list,
            cc=cc_list,
            bcc=bcc_list,
            subject=args.subject,
            body=body,
            in_reply_to=args.in_reply_to,
            account=args.account,
        )
    except NotSupportedError as e:
        _err(f"该 adapter 不支持起草: {e}")
        return 1
    except EmailAdapterError as e:
        _err(f"起草失败: {e}")
        return 1
    finally:
        import shutil  # noqa: PLC0415

        for d in fwd_dirs:  # 转发时导出的原附件, 草稿存好就不用了
            shutil.rmtree(d, ignore_errors=True)

    # 9/29: 记下这一封 —— Companion 对话结束后据此跳到草稿箱并选中它 (见 last_draft.py)
    if msg_id:
        from . import last_draft  # noqa: PLC0415
        last_draft.record(msg_id, target.name)

    if args.json:
        print(json.dumps(
            {"draft_id": msg_id, "adapter": target.name, "to": to_list, "subject": args.subject},
            ensure_ascii=False, indent=2,
        ))
    else:
        print(f"✓ 草稿已落 {target.name} Drafts (id={msg_id})")
        print(f"  收件人: {', '.join(to_list)}")
        print(f"  主题:   {args.subject}")
        print("  → 去鲶鱼「邮件 → 草稿箱」或邮件客户端里检查后发送")
    return 0


# 多数企业邮箱单封上限 20–50 MB, base64 编码后体积再大三分之一 —— 原始合计超过这个就先拦下
MAX_ATTACHMENTS_BYTES = 25 * 1024 * 1024


def max_attach_bytes(args) -> int:
    """11/12: 员工在 Companion「邮件 → 设置」里设的上限 (--max-attach-mb), 限在 5–200 MB; 没给用 25。"""
    mb = getattr(args, "max_attach_mb", None)
    if not isinstance(mb, int):
        return MAX_ATTACHMENTS_BYTES
    return max(5, min(200, mb)) * 1024 * 1024


def _forward_parts(adapters: list[EmailAdapter], msg_id: str, *, note: str = "",
                   want_html: bool = False, drop: list[str] | tuple[str, ...] = ()) -> tuple[str, list[str], str | None] | None:
    """11/4: 转发 = 原邮件头 + 原文 + 原附件。取不全就不建草稿 (半截转发比没有更糟)。出错已 _err。

    drop: 12/16 员工转发时去掉的原附件 (文件名); 原邮件里没有这个名字就不建草稿, 说清楚有哪些。
    返回 (纯文字转发段, 附件路径, 整份 HTML 或 None)。草稿那边认 HTML、来源能给原邮件完整内容
    (邮件 App) 时出 HTML —— 原排版、表格、内嵌图片都保留 (forward_mime.py); 否则纯文字。
    """
    import tempfile  # noqa: PLC0415

    from .forward_mime import parse_forward  # noqa: PLC0415
    from .html_strip import strip_html  # noqa: PLC0415

    prefix = msg_id.split("|", 1)[0] if "|" in msg_id else ""
    source = next((a for a in adapters if prefix and (a.name == prefix or a.name.replace("_", "-") == prefix)), None)
    if source is None:
        _err(f"转发: 认不出原邮件来自哪个邮箱 (id={msg_id!r}), 用 list / search 返回的完整 id")
        return None
    try:
        m = source.read_message(msg_id)
    except (EmailAdapterError, ValueError) as e:
        _err(f"转发: 原邮件读不出来, 没有建草稿: {e}")
        return None
    if want_html and hasattr(source, "read_raw_source"):
        try:
            full_html, files = parse_forward(source.read_raw_source(msg_id), note)
        except (EmailAdapterError, ValueError) as e:
            _err(f"转发: 原邮件的完整内容取不出来, 没有建草稿: {e}")
            return None
        if not _drop_names_ok(drop, [n for n, _ in files]):
            return None
        files = [(n, d) for n, d in files if n not in drop]
        folder = tempfile.mkdtemp(prefix="catfish-forward-")
        paths = []
        for i, (name, data) in enumerate(files):
            safe = os.path.basename(name.replace("\\", "/")) or f"附件{i + 1}"
            path = os.path.join(folder, f"{i + 1:02d}-{safe}" if safe in {os.path.basename(p) for p in paths} else safe)
            with open(path, "wb") as f:
                f.write(data)
            paths.append(path)
        return "", paths, full_html
    text = (m.body_text or "").strip() or strip_html(m.body_html or "").strip()
    lines = ["---------- 转发的邮件 ----------", f"发件人: {m.sender}", f"时间: {m.date}"]
    if m.recipients:
        lines.append(f"收件人: {', '.join(m.recipients)}")
    if m.cc:
        lines.append(f"抄送: {', '.join(m.cc)}")
    lines += [f"主题: {m.subject}", "", text]
    if not _drop_names_ok(drop, [a.filename for a in m.attachments or ()]):
        return None
    paths: list[str] = []
    for att in m.attachments or ():
        if att.filename in drop:
            continue
        try:
            paths.append(str(source.export_attachment(msg_id, att.filename)))
        except (EmailAdapterError, ValueError, OSError) as e:
            _err(f"转发: 原邮件的附件「{att.filename}」取不出来, 没有建草稿 (以免转发少了附件): {e}")
            return None
    return "\n".join(lines), paths, None


def _drop_names_ok(drop, names: list[str]) -> bool:
    missing = [d for d in dict.fromkeys(drop) if d not in names]
    if missing:
        _err(f"转发: 原邮件里没有这些附件: {'、'.join(missing)}。原邮件的附件: {'、'.join(names) or '没有'}")
        return False
    return True


def _draft_attachments(target: EmailAdapter, args, replaces: str | None) -> list[str] | None:
    """本次草稿要带的附件路径。出错已经 _err 过, 返回 None。"""
    paths: list[str] = []
    for raw in getattr(args, "attach", None) or []:
        p = os.path.abspath(os.path.expanduser(raw))
        if not os.path.isfile(p):
            _err(f"附件不存在或不是文件: {raw}")
            return None
        paths.append(p)
    keep = getattr(args, "keep_attachment", None) or []
    if keep and not replaces:
        _err("--keep-attachment 只能配合 --replace (改草稿) 用")
        return None
    for filename in keep:
        try:
            paths.append(str(target.export_attachment(replaces, filename)))
        except (EmailAdapterError, ValueError, OSError) as e:
            _err(f"原草稿的附件「{filename}」取不出来, 没有存草稿 (以免丢附件): {e}")
            return None
    total = sum(os.path.getsize(p) for p in paths)
    limit = max_attach_bytes(args)
    if total > limit:
        _err(
            f"附件合计 {total / 1024 / 1024:.1f} MB, 超过 {limit // 1024 // 1024} MB —— "
            f"多数邮箱会退信。请压缩, 或放网盘发链接 (上限可在 Companion「邮件 → 设置」里改)。"
        )
        return None
    return paths


def _cmd_send(adapters: list[EmailAdapter], args) -> int:
    """5/18 BL-EMAIL-COMPOSE-SEND: 把 Drafts 里的草稿真发出去.

    红线: AI 永不应该直接调这个 — 必须是 Companion compose panel 里
    员工**人工点 "发送" 按钮 + 两步 confirm** 之后才调.

    跟 _cmd_delete 同 id 路由 + NotSupported 友好兜底.
    """
    from .adapters.base import NotSupportedError  # noqa: PLC0415

    msg_id = args.id

    if not msg_id or msg_id.lower() in {"null", "undefined", "none"}:
        _err(
            f"草稿 id 不能为空 (收到 {msg_id!r}). "
            "用 `catfish-email draft ... --json | jq -r '.draft_id'` 拿真 id."
        )
        return 2

    target_adapter: EmailAdapter | None = None
    if "|" in msg_id:
        prefix = msg_id.split("|", 1)[0]
        for a in adapters:
            if a.name == prefix or a.name.replace("_", "-") == prefix:
                target_adapter = a
                break

    candidates = [target_adapter] if target_adapter is not None else list(adapters)
    last_err: Exception | None = None
    last_value_err: ValueError | None = None
    last_not_supported: NotSupportedError | None = None
    for a in candidates:
        try:
            a.send_message(msg_id)
            if args.json:
                print(json.dumps(
                    {"adapter": a.name, "id": msg_id, "sent": True, "ok": True},
                    ensure_ascii=False,
                ))
            else:
                print(f"✓ [{a.name}] 已发送: {msg_id}")
            return 0
        except DataNotFoundError as e:
            last_err = e
            continue
        except ValueError as e:
            last_value_err = e
            continue
        except NotSupportedError as e:
            last_not_supported = e
            continue
        except EmailAdapterError as e:
            _err(f"[{a.name}] 发送失败: {e}")
            return 1

    if last_value_err is not None and last_err is None and last_not_supported is None:
        _err(
            f"草稿 id 格式不对: {last_value_err}. "
            "用 `catfish-email list --json` 看 Drafts 文件夹拷 id."
        )
        return 2
    if last_not_supported is not None and last_err is None:
        _err(
            f"草稿所在的客户端不支持自动发送: {last_not_supported}. "
            "请去客户端 (Foxmail / 等) 自己发."
        )
        return 4
    if target_adapter is not None:
        _err(f"[{target_adapter.name}] 草稿不存在: {last_err}")
    else:
        _err(f"草稿不存在 (跨 {len(candidates)} 个客户端都没找到): {last_err}")
    return 3


def _cmd_delete(adapters: list[EmailAdapter], args) -> int:
    """5/18 BL-EMAIL-DELETE: 移邮件到客户端 Trash 文件夹 (软删).

    跟 _cmd_mark_read 同 id 路由: 按前缀 → 单 adapter, 无前缀 → 逐 adapter try.
    Foxmail Mac 不支持 → NotSupportedError → 友好提示让用户去客户端删.
    """
    from .adapters.base import NotSupportedError  # noqa: PLC0415

    msg_id = args.id

    # 5/18 BL-EMAIL-ID-EMPTY-SENTINEL: 同 _cmd_read, 防 jq null
    if not msg_id or msg_id.lower() in {"null", "undefined", "none"}:
        _err(
            f"邮件 id 不能为空 (收到 {msg_id!r}). "
            "用 `jq -r '.[0].id // empty'` 防空 list 返 'null' 字面量."
        )
        return 2

    target_adapter: EmailAdapter | None = None
    if "|" in msg_id:
        prefix = msg_id.split("|", 1)[0]
        for a in adapters:
            if a.name == prefix or a.name.replace("_", "-") == prefix:
                target_adapter = a
                break

    candidates = [target_adapter] if target_adapter is not None else list(adapters)
    last_err: Exception | None = None
    last_value_err: ValueError | None = None
    last_not_supported: NotSupportedError | None = None
    for a in candidates:
        try:
            a.delete_message(msg_id)
            if args.json:
                print(json.dumps(
                    {"adapter": a.name, "id": msg_id, "deleted": True, "ok": True},
                    ensure_ascii=False,
                ))
            else:
                print(f"✓ [{a.name}] 已移到 Trash: {msg_id}")
            return 0
        except DataNotFoundError as e:
            last_err = e
            continue
        except ValueError as e:
            last_value_err = e
            continue
        except NotSupportedError as e:
            # 这 adapter 不支持 (e.g. Foxmail Mac) — 记下试下个, 都不支持才报
            last_not_supported = e
            continue
        except EmailAdapterError as e:
            _err(f"[{a.name}] 删邮件失败: {e}")
            return 1

    if last_value_err is not None and last_err is None and last_not_supported is None:
        _err(
            f"邮件 id 格式不对: {last_value_err}. "
            f"用 `catfish-email list --json` 拷完整 id."
        )
        return 2
    if last_not_supported is not None and last_err is None:
        # 路由到的 adapter 全是 NotSupportedError (典型: 用户传 foxmail-mac| id)
        _err(
            f"邮件所在的客户端不支持自动删除: {last_not_supported}. "
            "请去客户端 (Foxmail / Outlook 等) 自己删."
        )
        return 4  # 区分: 4=不支持, 跟 1/2/3 都不同
    if target_adapter is not None:
        _err(f"[{target_adapter.name}] 邮件不存在: {last_err}")
    else:
        _err(f"邮件不存在 (跨 {len(candidates)} 个客户端都没找到): {last_err}")
    return 3


def _cmd_mark_read(adapters: list[EmailAdapter], args) -> int:
    """5/18 BL-EMAIL-MARK-READ: 独立 subcommand. 不读正文只改状态.

    跟 _cmd_read 同 id 路由 (按 client 前缀): foxmail_mac|... → foxmail adapter.
    无前缀 → 逐个 try (兼容老 id).
    """
    msg_id = args.id
    read = not args.unread

    # 5/18 BL-EMAIL-ID-EMPTY-SENTINEL: 同 _cmd_read, 防 jq null
    if not msg_id or msg_id.lower() in {"null", "undefined", "none"}:
        _err(
            f"邮件 id 不能为空 (收到 {msg_id!r}). "
            "用 `jq -r '.[0].id // empty'` 防空 list 返 'null' 字面量."
        )
        return 2

    target_adapter: EmailAdapter | None = None
    if "|" in msg_id:
        prefix = msg_id.split("|", 1)[0]
        for a in adapters:
            if a.name == prefix or a.name.replace("_", "-") == prefix:
                target_adapter = a
                break

    if target_adapter is not None:
        candidates = [target_adapter]
    else:
        candidates = list(adapters)

    last_err: Exception | None = None
    last_value_err: ValueError | None = None
    for a in candidates:
        try:
            a.mark_read(msg_id, read=read)
            if args.json:
                print(json.dumps(
                    {"adapter": a.name, "id": msg_id, "read": read, "ok": True},
                    ensure_ascii=False,
                ))
            else:
                print(f"✓ [{a.name}] 标{'已读' if read else '未读'}: {msg_id}")
            return 0
        except DataNotFoundError as e:
            last_err = e
            continue  # 试下个 adapter
        except ValueError as e:
            # 5/18 BL-EMAIL-ID-FORMAT-UX: id 格式错 (员工手抠 id / 用 "..." 占位符)
            last_value_err = e
            continue
        except EmailAdapterError as e:
            _err(f"[{a.name}] mark_read 失败: {e}")
            return 1

    # 5/18 BL-EMAIL-MARK-READ-MSG: 文案区分按前缀路由 vs 跨所有 adapter 搜.
    # 按前缀精确路由时只在那一个客户端里找, 报错应该明说"在 X 客户端里没找到",
    # 不是误导性的"跨 1 个客户端" (听着像广撒网失败实际是单点查无).
    if last_err is None and last_value_err is not None:
        _err(
            f"邮件 id 格式不对: {last_value_err}. "
            f"用 `catfish-email list --json` 拷完整 id."
        )
        return 2
    if target_adapter is not None:
        _err(f"[{target_adapter.name}] 邮件不存在: {last_err}")
    else:
        _err(f"邮件不存在 (跨 {len(candidates)} 个客户端都没找到): {last_err}")
    return 3


def _cmd_check(adapters: list[EmailAdapter], args) -> int:
    """P3.5.204.c (7/9 林舟 catch "客户端还没同步的邮件, 在鲶鱼里无法激活客户端去同步"):
    触发客户端立即从服务器 fetch 新邮件.

    account=None → 全部账号一起同步; 指定 → 只同步该账号.
    每个 adapter try, 支持的执行, 不支持的 NotSupportedError 收集. 只要有一个成功
    就返 0 (员工能理解: 至少一个客户端拉了一遍); 全失败返非 0.
    """
    from .adapters.base import NotSupportedError, ClientNotRunningError  # noqa: PLC0415

    ok_names: list[str] = []
    unsupported_names: list[str] = []
    errs: list[tuple[str, str]] = []
    for a in adapters:
        try:
            a.check_new_mail(account=args.account)
            ok_names.append(a.name)
        except NotSupportedError:
            unsupported_names.append(a.name)
        except ClientNotRunningError as e:
            errs.append((a.name, f"客户端没在跑: {e}"))
        except Exception as e:  # noqa: BLE001
            errs.append((a.name, str(e)))

    if args.json:
        print(json.dumps(
            {
                "ok": len(ok_names) > 0,
                "triggered": ok_names,
                "unsupported": unsupported_names,
                "errors": [{"adapter": n, "msg": m} for n, m in errs],
                "account": args.account or "(all)",
            },
            ensure_ascii=False,
        ))
    else:
        if ok_names:
            print(f"✓ 已触发同步 ({', '.join(ok_names)}). 等 3-10 秒等客户端拉完.")
        if unsupported_names:
            print(f"⚠ {', '.join(unsupported_names)} 不支持触发同步 (需手动 refresh)")
        for name, msg in errs:
            print(f"✗ [{name}] {msg}")

    return 0 if ok_names else 4


def _cmd_attachment(adapters: list[EmailAdapter], args) -> int:
    """P3.5.103 (6/24 林舟 catch '附件不能点'): 导出附件到本地 tmp 文件.

    跟 _cmd_read 同 id 路由 + 友好兜底. JSON 输出 {"path": "/tmp/.../报告.pdf"}.
    Companion 拿到 path 调 open_file Tauri command 系统默认 app 打开.
    """
    from .adapters.base import NotSupportedError  # noqa: PLC0415

    msg_id = args.id

    if not msg_id or msg_id.lower() in {"null", "undefined", "none"}:
        _err(f"邮件 id 不能为空 (收到 {msg_id!r})")
        return 2

    target_adapter: EmailAdapter | None = None
    if "|" in msg_id:
        prefix = msg_id.split("|", 1)[0]
        for a in adapters:
            if a.name == prefix or a.name.replace("_", "-") == prefix:
                target_adapter = a
                break

    candidates = [target_adapter] if target_adapter is not None else list(adapters)
    last_err: Exception | None = None
    last_value_err: ValueError | None = None
    last_not_supported: NotSupportedError | None = None
    for a in candidates:
        try:
            path = a.export_attachment(msg_id, args.filename)
            print(json.dumps(
                {"adapter": a.name, "id": msg_id, "filename": args.filename,
                 "path": str(path), "ok": True},
                ensure_ascii=False,
            ))
            return 0
        except DataNotFoundError as e:
            last_err = e
            continue
        except ValueError as e:
            last_value_err = e
            continue
        except NotSupportedError as e:
            last_not_supported = e
            continue
        except EmailAdapterError as e:
            _err(f"[{a.name}] 导出附件失败: {e}")
            return 1

    if last_value_err is not None and last_err is None and last_not_supported is None:
        _err(f"邮件 id 格式不对: {last_value_err}")
        return 2
    if last_not_supported is not None and last_err is None:
        _err(
            f"邮件所在的客户端不支持导出附件: {last_not_supported}. "
            "请去客户端 (Foxmail / Outlook / 等) 自己下载."
        )
        return 4
    if target_adapter is not None:
        _err(f"[{target_adapter.name}] 邮件 / 附件不存在: {last_err}")
    else:
        _err(f"邮件 / 附件不存在 (跨 {len(candidates)} 客户端都没找到): {last_err}")
    return 3


def _cmd_archive(adapters: list[EmailAdapter], args) -> int:
    """后台归档一轮 (9/27): 有本地索引的来源 (IMAP) 同步 + 归档一批 + 保留期满的清理。

    Companion 每 10 分钟调一次。以前归档只挂在「收信」(check) 上 —— 员工不点
    收信, 归档就一直不动, 保留策略也就无从谈起。

    不直接复用 check: check 还会让 Apple Mail 去服务器收一次信。后台定时的
    动作只该碰 IMAP 这一条, 不在员工不知情时惊动别的客户端。
    """
    ran: list[str] = []
    errs: list[tuple[str, str]] = []
    for adapter in adapters:
        sync_all = getattr(adapter, "sync_all", None)
        if sync_all is None:
            continue
        try:
            sync_all()
            ran.append(adapter.name)
        except Exception as e:  # noqa: BLE001 — 一轮失败, 下一轮再来
            errs.append((adapter.name, str(e)))
    print(json.dumps(
        {"ok": not errs, "ran": ran, "errors": [{"adapter": n, "msg": m} for n, m in errs]},
        ensure_ascii=False,
    ))
    return 1 if errs and not ran else 0


def _cmd_recent_draft(adapters: list[EmailAdapter], args) -> int:
    """草稿箱里最近 --max-age 秒内存的那封 (11/11), 输出跟 email-last-draft.json 同样的三个字段, 没有就 null。

    给 Companion 兜底: 小鲶绕开 `draft` 命令自己往邮件客户端里建草稿时, 没有 last_draft 那一笔。
    只有能回答这个问题的来源 (目前是 macOS「邮件」App) 参与。
    """
    best: dict | None = None
    for adapter in adapters:
        probe = getattr(adapter, "recent_draft", None)
        if probe is None:
            continue
        try:
            found = probe(args.max_age)
        except EmailAdapterError as e:
            _err(f"[{adapter.name}] 查最近的草稿失败: {e}")
            continue
        if found and (best is None or found[1] < best["age"]):
            best = {"id": found[0], "adapter": adapter.name, "created_at": time.time() - found[1], "age": found[1]}
    if best:
        best.pop("age")
    print(json.dumps(best, ensure_ascii=False))
    return 0


def _cmd_mail_accounts(adapters: list[EmailAdapter], args) -> int:
    """本机邮件客户端里各账号的收信服务器设置 (9/28), 给 IMAP 直连表单带入。

    只有能读到设置的来源 (目前是 macOS「邮件」App) 才出现; 永远不含密码。
    """
    found: list[dict] = []
    for adapter in adapters:
        read = getattr(adapter, "account_settings", None)
        if read is None:
            continue
        try:
            for item in read():
                found.append({**item, "client": adapter.name})
        except Exception as e:  # noqa: BLE001 — 带入是锦上添花, 读不到就不带
            print(f"⚠ [{adapter.name}] 读账号设置失败: {e}", file=sys.stderr)
    print(json.dumps(found, ensure_ascii=False))
    return 0
