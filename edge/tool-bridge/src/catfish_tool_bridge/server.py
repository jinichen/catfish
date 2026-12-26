"""Unix socket JSON-RPC 2.0 server。

协议:
    newline-delimited JSON。每行一个 JSON-RPC 请求或响应。
    socket 文件 chmod 0600，只员工自己能连。

支持方法:
    tools/list       → 列所有 tool schema
    tools/dispatch   → {name, args} → 执行结果
    health           → 探活 + tool 数

错误响应:
    {"jsonrpc":"2.0","id":<id>,"error":{"code":<int>,"message":<str>}}
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict

from . import adapter, bootstrap, catfish_tools, config_watcher, skill_watcher

logger = logging.getLogger("catfish.tool_bridge.server")

# JSON-RPC error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


def _success(req_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


async def _handle_request(req: Dict[str, Any]) -> Dict[str, Any]:
    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}
    # 11/6: Companion 调群聊 / 派任务时带上本机群聊库的密钥 (系统钥匙串里, 只有 Companion 取得到)。
    # 进门就摘掉: 不往下传、不进任何日志 (colleague_rooms_crypt.py 文件头)。
    if isinstance(params, dict) and "_rooms_key" in params:
        from . import colleague_rooms_crypt  # noqa: PLC0415
        colleague_rooms_crypt.set_key(params.pop("_rooms_key"))

    if method == "tools/list":
        return _success(req_id, adapter.list_tools())

    if method == "tools/dispatch":
        name = params.get("name")
        args = params.get("args") or {}
        # BL-TODO-BRIDGE-STORE (5/16): session_id 可选, 用于 per-session stateful tool
        # 注入 (hermes todo / 未来其它 per-session store). 客户端不传 → 走 __default__
        # 全局 singleton, 行为兼容老客户端.
        session_id = params.get("session_id")
        if not name:
            return _error(req_id, INVALID_PARAMS, "params.name 必填")
        # 11/08: 这条路只有 Companion 界面走 (小鲶走 MCP, 那边把这个键剥掉) —— 发布到部门的敏感内容警告
        # 只认界面上点的确认, 小鲶自己说「员工同意了」不算 (wiki_publish)
        if isinstance(args, dict):
            args = {**args, "_from_ui": True}
        result = await adapter.dispatch_tool(name, args, session_id=session_id)
        return _success(req_id, result)

    if method == "health":
        return _success(req_id, adapter.health())

    # 10/1: 会议纪要 (docs/MEETING-MINUTES-PLAN.md §3), Rust 侧 meeting_rpc 白名单 "meeting/"
    if method == "meeting/summarize":
        from . import meeting_minutes  # noqa: PLC0415
        try:
            return _success(req_id, await meeting_minutes.handle_summarize(params))
        except ValueError as e:
            return _error(req_id, INVALID_PARAMS, str(e))
        except RuntimeError as e:
            return _error(req_id, INTERNAL_ERROR, str(e))
    # 11/12: 纪要改 / 导出 Word / 准备发到群 (meeting_minutes_edit.py) —— 只动本机文件
    if method in ("meeting/minutes_save", "meeting/minutes_docx", "meeting/minutes_stage"):
        from . import meeting_minutes_edit as me  # noqa: PLC0415
        fn = {"meeting/minutes_save": me.handle_save, "meeting/minutes_docx": me.handle_docx,
              "meeting/minutes_stage": me.handle_stage}[method]
        try:
            return _success(req_id, await asyncio.to_thread(fn, params))
        except (ValueError, OSError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
        except RuntimeError as e:
            return _error(req_id, INTERNAL_ERROR, str(e))
    # 11/18 会议纪要「记住这几条」→ 复习卡 (learning_cards.py), 调一次大模型
    if method == "meeting/minutes_cards":
        from . import learning_cards  # noqa: PLC0415
        try:
            return _success(req_id, await learning_cards.meeting_cards(params))
        except (ValueError, OSError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
        except RuntimeError as e:
            return _error(req_id, INTERNAL_ERROR, str(e))
    # 11/18 小鲶学习 (learning.py, docs/LEARNING-PLAN.md): 写入后立即返回, 模型在后台跑, 界面轮询 learn/get
    if method.startswith("learn/"):
        from . import learning  # noqa: PLC0415
        try:
            return _success(req_id, await learning.handle(method, params))
        except (ValueError, OSError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
        except RuntimeError as e:
            return _error(req_id, INTERNAL_ERROR, str(e))
    # 11/17 让小鲶改纪要 (meeting_minutes_revise.py): 调大模型出一版提议, 不写文件; 员工点「采用」再走 minutes_save
    if method == "meeting/minutes_revise":
        from . import meeting_minutes_revise as mr  # noqa: PLC0415
        try:
            return _success(req_id, await mr.handle_revise(params))
        except (ValueError, OSError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
        except RuntimeError as e:
            return _error(req_id, INTERNAL_ERROR, str(e))
    # 11/15 会中小鲶 (meeting_live.py): 问答 / 主动提示要调大模型; 读 / 改那几条只动本机文件
    if method in ("meeting/live_assist", "meeting/live_notes", "meeting/live_note"):
        from . import meeting_live as ml  # noqa: PLC0415
        try:
            if method == "meeting/live_assist":
                return _success(req_id, await ml.handle_assist(params))
            fn = ml.handle_notes if method == "meeting/live_notes" else ml.handle_note
            return _success(req_id, await asyncio.to_thread(fn, params))
        except (ValueError, OSError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
        except RuntimeError as e:
            return _error(req_id, INTERNAL_ERROR, str(e))
    # 10/3: 上传的 Word / Excel 纪要模版认空 (meeting_file_template.py)
    if method == "meeting/template_inspect":
        from . import meeting_minutes  # noqa: PLC0415
        try:
            return _success(req_id, meeting_minutes.handle_template_inspect(params))
        except ValueError as e:
            return _error(req_id, INVALID_PARAMS, str(e))

    # 10/2: Windows 早安页"今日 / 本周日程"里 Catfish 自己记的日历事件 (local_pim.py)。
    # Rust 侧 calendar.rs 调; 不挂 tools/dispatch, 不进模型的工具清单。
    if method == "pim/calendar_events":
        from . import local_pim  # noqa: PLC0415
        rng = str(params.get("range") or "today")
        if rng not in ("today", "natural-week", "upcoming"):
            return _error(req_id, INVALID_PARAMS, "range 只支持 today / natural-week / upcoming")
        return _success(req_id, local_pim.events_for_range(rng))

    # 11/09: 知识页「分享到部门」对话框的预检 (wiki_share.py): 发出去长什么样、来源 / 关系同事能不能看到、
    # 每项的扫描结果。只读, 不进模型工具清单; 真发布还是走 tools/dispatch catfish_wiki_publish (界面确认才算数)。
    if method == "wiki/share_plan":
        from . import wiki_share  # noqa: PLC0415
        return _success(req_id, await asyncio.to_thread(wiki_share.plan, params))

    # 11/4: 「我的记忆」卡片上「待你确认的整理建议」(memory_pending.py), 不进模型工具清单
    if method in ("memory/pending_list", "memory/pending_resolve"):
        from . import memory_pending  # noqa: PLC0415
        if method == "memory/pending_list":
            return _success(req_id, await asyncio.to_thread(memory_pending.list_pending))
        try:
            return _success(req_id, await asyncio.to_thread(memory_pending.resolve, params))
        except ValueError as e:
            return _error(req_id, INVALID_PARAMS, str(e))
    # 11/07: 知识库类型定义 (wiki_types.py): 证书页属性卡片 / 类型上的行动 / 「整理属性」建议 + 写入, 不进模型工具清单
    if method in ("wiki/type_defs", "wiki/type_defs_apply"):  # 11/07 知识体系「类型定义」页 (wiki_type_defs.py)
        from . import wiki_type_defs  # noqa: PLC0415
        if method == "wiki/type_defs":
            return _success(req_id, await asyncio.to_thread(wiki_type_defs.view))
        return _success(req_id, await asyncio.to_thread(wiki_type_defs.apply, params))
    # 11/12: 知识库里的「人 → 邮箱」(wiki_people.py): 写信面板按名字填收件人 / 收件人框给候选。只读本机
    if method == "wiki/people_emails":
        from . import wiki_people  # noqa: PLC0415
        return _success(req_id, await asyncio.to_thread(wiki_people.handle, params))
    if method in ("wiki/constraints_report", "wiki/constraints_fix"):   # 11/26 知识体系「约束检查」(wiki_constraints_report.py)
        from . import wiki_constraints_report  # noqa: PLC0415
        fn = wiki_constraints_report.report if method == "wiki/constraints_report" else wiki_constraints_report.fix
        return _success(req_id, await asyncio.to_thread(fn, params))
    if method == "wiki/guard_check":   # 11/08 界面建页 / 改关系前的校验 (相似名 / 关系类型 / 引用不存在的页)
        from . import wiki_guard  # noqa: PLC0415
        return _success(req_id, await asyncio.to_thread(wiki_guard.check, params))
    if method in ("wiki/progress_list", "wiki/progress_resolve", "wiki/progress_check"):   # 12/26 进度过时的页, 员工点同意才改
        from . import wiki_progress  # noqa: PLC0415
        run = {"wiki/progress_list": wiki_progress.list_pending, "wiki/progress_resolve": wiki_progress.resolve,
               "wiki/progress_check": lambda _p: wiki_progress.check_once(manual=True)}[method]
        try:
            return _success(req_id, await asyncio.to_thread(run, params))
        except ValueError as e:
            return _error(req_id, INVALID_PARAMS, str(e))
    if method in ("wiki/types", "wiki/type_entry", "wiki/props_propose", "wiki/props_apply"):
        from . import wiki_types  # noqa: PLC0415
        if method == "wiki/types":
            return _success(req_id, await asyncio.to_thread(wiki_types.list_types))
        if method == "wiki/type_entry":
            return _success(req_id, await asyncio.to_thread(wiki_types.describe, str(params.get("rel_path") or "")))
        fn = wiki_types.propose if method == "wiki/props_propose" else wiki_types.apply
        return _success(req_id, await asyncio.to_thread(fn, params))
    if method == "memory/compact":  # 11/4: 「整理记忆」让小鲶提精简 / 合并建议, 存成待确认 (memory_compact.py)
        from . import memory_compact  # noqa: PLC0415
        try:
            return _success(req_id, await asyncio.to_thread(memory_compact.propose, params))
        except ValueError as e:
            return _error(req_id, INVALID_PARAMS, str(e))

    # 10/12: 销售跟进 (customers.py / customer_radar.py): 早安「客户跟进」+ 设置「销售模板」, 不进模型工具清单
    if method in ("pim/customer_radar", "pim/sales_template_get", "pim/sales_template_set", "pim/customer_add"):
        from . import customer_radar, customers  # noqa: PLC0415
        if method == "pim/customer_radar":
            return _success(req_id, await asyncio.to_thread(customer_radar.scan))
        if method == "pim/customer_add":  # 11/3: 早安「+ 加客户」
            try:
                return _success(req_id, await asyncio.to_thread(customers.add_customer, params))
            except (ValueError, RuntimeError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
        if method == "pim/sales_template_get":
            return _success(req_id, customers.load_template())
        try:
            return _success(req_id, customers.save_template(params.get("template") or {}))
        except (ValueError, TypeError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
    # 10/12: 销售跟进阶段 2 (sales_pricebook.py): 设置「🤝 销售跟进」里导价格表 / 报价单设置 / 公司模板;
    # 阶段 3 (sales_publish.py): 「发布给主管」—— 员工点了才发, 先看 preview
    if method.startswith(("pim/sales_pricebook_", "pim/sales_quote_", "pim/sales_publish")):
        from . import sales_pricebook as sp  # noqa: PLC0415
        from . import sales_publish  # noqa: PLC0415
        handlers = {
            "pim/sales_publish_preview": sales_publish.preview,
            "pim/sales_publish": sales_publish.publish,
            "pim/sales_publish_withdraw": sales_publish.unpublish,
            "pim/sales_pricebook_import": lambda: sp.import_pricebook(str(params.get("path") or "")),
            "pim/sales_pricebook_get": sp.load_pricebook,
            "pim/sales_quote_settings_get": sp.load_quote_settings,
            "pim/sales_quote_settings_set": lambda: sp.save_quote_settings(params.get("settings") or {}),
            "pim/sales_quote_template_import": lambda: sp.import_quote_template(str(params.get("path") or "")),
            "pim/sales_quote_template_clear": sp.clear_quote_template,
        }
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 10/17: 一起填表 (forms_tool.py, docs/FORM-COLLECT-PLAN.md): 「协同」页的发起 / 填写 / 进度。
    # 界面按钮本身就是员工确认; 提交 / 不填只有这里有, 模型工具里没有。
    if method.startswith("pim/form_"):
        from . import forms_tool  # noqa: PLC0415
        handlers = forms_tool.pim_handlers(params)
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, LookupError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 11/4: 派任务给同事 (colleague_tasks.py, docs/COLLEAGUE-TASK-PLAN.md): 「协同」页的派出 / 接下 / 交回 / 进度。
    # 接下 / 交回 / 不接只有这里有, 模型工具里没有。
    if method.startswith("pim/ctask_"):
        from . import colleague_tasks  # noqa: PLC0415
        handlers = colleague_tasks.pim_handlers(params)
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, LookupError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 11/5: 同事群聊 (colleague_rooms.py, docs/GROUP-CHAT-PLAN.md): 「协同」页的建群 / 加入 / 发消息 / 群主管理。
    # 每一条都是员工在界面上点了才发, 模型工具里没有。
    if method == "ctask/check":   # 11/07 派任务: 小鲶帮发起人核对交回的结果 (要调大模型, 异步; Rust 注入令牌)
        from . import colleague_tasks_check  # noqa: PLC0415
        try:
            return _success(req_id, await colleague_tasks_check.check(params))
        except (ValueError, LookupError, OSError, RuntimeError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
    if method == "room/assist":   # 11/5 群聊第三步: 小鲶总结 / 待办 / 起草回复 (要调大模型, 异步; Rust 注入令牌)
        from . import colleague_rooms_tasks  # noqa: PLC0415
        try:
            return _success(req_id, await colleague_rooms_tasks.assist(params))
        except (ValueError, LookupError, OSError, RuntimeError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
    if method == "room/revise_suggest":   # 11/11 一起改文档: 冲突处小鲶给建议 (调大模型, 异步; Rust 注入令牌)
        from . import colleague_rooms_revise_ai  # noqa: PLC0415
        try:
            return _success(req_id, await colleague_rooms_revise_ai.suggest(params))
        except (ValueError, LookupError, OSError, RuntimeError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
    if method.startswith("style/"):   # 11/12 文书风格: 员工指定的范文 + 写法特点 (style_samples.py)
        from . import style_samples  # noqa: PLC0415
        try:
            if method == "style/summarize":   # 调大模型, 异步; Rust 注入令牌
                return _success(req_id, await style_samples.summarize(params))
            fn = {"style/state": lambda: style_samples.state(), "style/add": lambda: style_samples.add(params),
                  "style/remove": lambda: style_samples.remove(params), "style/set_traits": lambda: style_samples.set_traits(params),
                  "style/clear": lambda: style_samples.clear()}.get(method)
            if fn is not None:
                return _success(req_id, await asyncio.to_thread(fn))
        except (ValueError, LookupError, OSError, RuntimeError) as e:
            return _error(req_id, INVALID_PARAMS, str(e))
    if method.startswith("pim/croom_"):
        from . import colleague_rooms  # noqa: PLC0415
        handlers = colleague_rooms.pim_handlers(params)
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, LookupError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 10/17: 工作流 skill (workflow_tool.py, docs/WORKFLOW-SKILL-PLAN.md): 技能页的编辑 / 试跑 / 运行记录。
    # 确认对外步骤、设「不用每次确认」只有这里有, 模型工具里没有。
    if method.startswith("pim/workflow_"):
        from . import workflow_tool  # noqa: PLC0415
        handlers = workflow_tool.pim_handlers(params)
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, LookupError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 10/19: 技能 / 工作流给人看的中文名 (skill_names.py): 改名、一次性让小鲶给没名字的起名
    if method.startswith("pim/skillname_"):
        from . import skill_names  # noqa: PLC0415
        handlers = skill_names.pim_handlers(params)
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, LookupError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 10/18: 本机专家 (expert_local.py, docs/EXPERT-PACK-PLAN.md 第一阶段): 设置 → 技能 →「专家」的定义 / 编译。
    # 真正建 profile、写 SOUL / config 的是 Companion (Rust commands/experts_local.rs)。
    if method.startswith("pim/expert_"):
        from . import expert_local  # noqa: PLC0415
        handlers = expert_local.pim_handlers(params)
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, LookupError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 11/08: 分享治理 · 审批人「装到我这里试用」(skill_trial.py, docs/SHARE-GOVERNANCE-PLAN.md §2.3): 技能 / 专家包的试用安装、
    # 回传试用结果、刷新时自动卸掉不在待审的。装试用 = 审批人在界面上点的, 模型工具里没有。
    if method.startswith("pim/trial_"):
        from . import skill_trial  # noqa: PLC0415
        handlers = skill_trial.pim_handlers(params)
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, LookupError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 11/14: 装的共享内容 (技能 / 专家包 / 部门知识页) 有没有新版、被撤回了没 (shared_check.py); Companion 后台定时调
    if method.startswith("pim/shared_check"):
        from . import shared_check  # noqa: PLC0415
        handlers = shared_check.pim_handlers(params)
        if method in handlers:
            try:
                return _success(req_id, await asyncio.to_thread(handlers[method]))
            except (ValueError, LookupError, OSError) as e:
                return _error(req_id, INVALID_PARAMS, str(e))
    # 10/12: 「提醒同步到微信」的「发一条测试」(wechat_push.py), Rust 侧 notify_prefs.rs 调; 不进模型工具清单
    if method == "pim/wechat_push_test":
        from . import wechat_push  # noqa: PLC0415
        ok = await asyncio.to_thread(wechat_push.push, "🔔 小鲶提醒测试: 以后 Windows 上的提醒会同步推到这里。", None, resend_kind=None)
        return _success(req_id, {"ok": ok, **wechat_push.last_status()})

    return _error(req_id, METHOD_NOT_FOUND, f"unknown method: {method}")


async def _handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    peer = "unix-client"
    logger.info("client connected: %s", peer)
    try:
        while True:
            line = await reader.readline()
            if not line:
                break
            line_text = line.decode("utf-8", errors="replace").strip()
            if not line_text:
                continue
            try:
                req = json.loads(line_text)
            except json.JSONDecodeError as e:
                resp = _error(None, PARSE_ERROR, f"JSON parse: {e}")
            else:
                if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
                    resp = _error(req.get("id") if isinstance(req, dict) else None,
                                  INVALID_REQUEST, "需要 jsonrpc=2.0")
                else:
                    try:
                        resp = await _handle_request(req)
                    except Exception as e:
                        logger.exception("handler crash")
                        resp = _error(req.get("id"), INTERNAL_ERROR, str(e))

            line_out = json.dumps(resp, ensure_ascii=False) + "\n"
            writer.write(line_out.encode("utf-8"))
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionResetError):
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass
        logger.info("client disconnected: %s", peer)


async def serve_forever(socket_path: Path) -> None:
    """启动 IPC server.

    Unix: socket_path 是 unix domain socket 文件 (chmod 600 owner-only).
    Windows: BL-WIN8 (5/8) — Windows 没 unix socket, 改走 TCP localhost
             随机端口. socket_path 这时不再是 socket, 而是一个**端口号文件** —
             里面存 ASCII 端口号 (e.g. "54321"), Companion Rust 客户端读这
             个文件拿到端口去 connect("127.0.0.1:<port>"). 语义上跟 Unix
             socket path 一样 — '一个文件代表 RPC 端点'. 只是 Windows 上要
             多一步 'open + read line + parse int'.
    """
    # 每次启动先把残留 socket / port 文件清掉(防上次 crash 留下的死文件)
    if socket_path.exists():
        try:
            socket_path.unlink()
        except OSError:
            pass

    socket_path.parent.mkdir(parents=True, exist_ok=True)

    # readline limit 拉到 16MB —— catfish_screenshot 工具返回的 base64 PNG 单行
    # 可能 5-10 MB, 默认 64KB 会让 readline 抛 LimitOverrunError。
    # 上限 12MB raw + base64 1.33x ≈ 16MB, 跟 catfish_tools._MAX_SCREENSHOT_BYTES
    # 配套, 保险起见多留点。
    is_windows = os.name == "nt"
    if is_windows:
        # BL-WIN8: TCP localhost + 随机端口. 用 0 让 OS 分配避免冲突.
        server = await asyncio.start_server(
            _handle_client,
            host="127.0.0.1",
            port=0,
            limit=16 * 1024 * 1024,
        )
        # 拿到 OS 分配的端口
        sockets = server.sockets or ()
        if not sockets:
            raise RuntimeError("BL-WIN8: TCP server start 后拿不到 sockets")
        actual_port = sockets[0].getsockname()[1]
        # 端口号写到 socket_path (这时它是 port 文件不是 socket)
        socket_path.write_text(str(actual_port), encoding="ascii")
        try:
            # ACL: Windows 上 chmod 不完全支持, 但 0o600 至少把 'Users' 组的
            # default ACL 收紧 (依赖 cygwin/git-bash 路径行为). 失败 silent.
            os.chmod(socket_path, 0o600)
        except OSError:
            pass
        endpoint_desc = f"tcp://127.0.0.1:{actual_port} (port file: {socket_path})"
        logger.info(
            "BL-WIN8 listening on TCP localhost port %d, port file %s",
            actual_port, socket_path,
        )
    else:
        server = await asyncio.start_unix_server(
            _handle_client,
            str(socket_path),
            limit=16 * 1024 * 1024,
        )
        os.chmod(socket_path, 0o600)  # 只员工自己能连
        endpoint_desc = str(socket_path)
        logger.info("listening on %s", socket_path)

    # BL-D3 Phase 3 (5/9): MCP server autostart. 启动时 spawn 配置好的 mcp
    # servers (默认 time, 可 env CATFISH_MCP_AUTOSTART 改). 失败不阻塞 daemon
    # 启动 — mcp 不可用时 catfish 原生 + hermes 工具仍正常用.
    from . import mcp_client  # noqa: PLC0415  延迟 import 避免循环
    try:
        await mcp_client.autostart_default_servers()
    except Exception as e:
        logger.warning("mcp autostart 整体失败 (不阻塞 daemon 启动): %s", e)

    hermes_count = len(adapter._r().get_all_tool_names())
    native_count = len(catfish_tools.CATFISH_NATIVE_TOOLS)
    mcp_tool_count = sum(
        len(c.tools) for c in mcp_client._CLIENTS.values()
    )
    mcp_server_count = len(mcp_client._CLIENTS)
    print("─" * 60, flush=True)
    print("🐟 catfish-tool-bridge", flush=True)
    print(f"   endpoint: {endpoint_desc}", flush=True)
    print(
        f"   tools  : {hermes_count + native_count + mcp_tool_count} 个 "
        f"(hermes {hermes_count} + catfish 原生 {native_count}"
        + (f" + mcp {mcp_tool_count} from {mcp_server_count} servers" if mcp_tool_count else "")
        + ")",
        flush=True,
    )
    print("─" * 60, flush=True)

    # 起 watcher daemons: 监控关键文件变化 → graceful 重启
    # (Companion autostart 会 respawn, 新进程重新 import hermes 拿最新状态)
    skill_watcher.start()    # 监 ~/.hermes/skills/  → 加载新 skill
    config_watcher.start()   # 监 ~/.hermes/config.yaml → 拿新 cdp_url / model 配置

    # 10/2: Windows 上提醒存在 Catfish 自己 (local_pim.py), 到点由这里弹通知。
    # mac 上提醒在 Reminders.app 里, 系统自己弹, 不起这个循环。
    alarm_task = None
    if is_windows:
        from . import local_pim  # noqa: PLC0415
        alarm_task = asyncio.create_task(local_pim.alarm_loop())

    # 12/12: 记忆快满了 (过 90%) 小鲶自己先准备整理建议, 再提醒员工去批 (memory_auto_compact.py)。mac / Windows 都跑。
    from . import memory_auto_compact, wiki_progress  # noqa: PLC0415
    memory_task = asyncio.create_task(memory_auto_compact.watch_loop())
    # 12/26: 对话里说了新进展, 知识库对应的页过时了 → 准备好改法等员工点头 (wiki_progress.py)
    progress_task = asyncio.create_task(wiki_progress.watch_loop())

    try:
        async with server:
            await server.serve_forever()
    finally:
        memory_task.cancel()
        progress_task.cancel()
        if alarm_task is not None:
            alarm_task.cancel()
        # 优雅关闭 mcp servers (subprocess 资源)
        try:
            await mcp_client.shutdown_all()
        except Exception:
            logger.exception("mcp shutdown_all 失败 (best-effort)")


def init_and_serve(socket_path: Path) -> None:
    """同步入口 —— bootstrap + 起 server"""
    registry_module = bootstrap.bootstrap()
    adapter.install_registry(registry_module)
    asyncio.run(serve_forever(socket_path))
