"""catfish-xcatfish-user hermes plugin: 注入 X-Catfish-User 多租户 header.

# 加载

hermes 启动时 plugin loader 扫 `$HERMES_HOME/plugins/catfish-xcatfish-user/`,
看到本 __init__.py 的 `register(ctx)` 函数, 调它. register 调
plugin.install() — install() 跑 _verify_patch_targets() (fail loud) 然后应用
11 处 monkey-patch.

跟 catfish-memory 同 pattern. 注意 dash 包名 (catfish-xcatfish-user) 跟 catfish-memory
一样会让 hermes plugin loader 的 spec_from_file_location 装载方式下 relative
import 不稳, 用 3 段 fallback (relative → absolute → spec_from_file_location).

# 跟 catfish-memory 区别

catfish-memory 是 hermes MemoryProvider plugin (走 ctx.register_memory_provider).
本 plugin 没注册任何 hermes API, 纯 monkey-patch — register(ctx) 就是个空壳,
真正工作在 plugin.install().
"""
from __future__ import annotations

import logging

logger = logging.getLogger("catfish.xcatfish_user")


def _load_plugin_module():
    """三段 fallback 加载 plugin.py module (跟 catfish-memory 同套路).

    5/28 catfish-memory 踩的 P0 bug: dash 包名 + spec_from_file_location 加载方式
    导致 relative / absolute import 全失败, __init__.py exec 中断, register
    没被定义. 我们这个 plugin 也踩同坑, 同套路兜底.
    """
    try:
        from . import plugin as _mod
        return _mod
    except (ImportError, SystemError, ValueError):
        pass
    try:
        import plugin as _mod  # type: ignore[no-redef]
        return _mod
    except ImportError:
        pass
    # 兜底: 按文件路径 import
    from pathlib import Path
    import importlib.util
    import sys as _sys
    _plugin_dir = str(Path(__file__).parent)
    _py = Path(__file__).parent / "plugin.py"
    if not _py.exists():
        raise ImportError(f"plugin.py 不存在: {_py}")
    _added = _plugin_dir not in _sys.path
    if _added:
        _sys.path.insert(0, _plugin_dir)
    try:
        _spec = importlib.util.spec_from_file_location("_catfish_xcatfish_user_impl", _py)
        if not _spec or not _spec.loader:
            raise ImportError(f"spec_from_file_location 失败: {_py}")
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod
    finally:
        if _added and _plugin_dir in _sys.path:
            _sys.path.remove(_plugin_dir)


def register(ctx) -> None:
    """hermes plugin loader 入口. 延迟 install + pre_tool_call hook 真 fail-loud.

    # 6/1 BL-PLUGIN-HERMES-015-LAZY-INSTALL (林舟 6/1 必须今晚)
    hermes 0.15.1 tools/skills_tool.py:850 顶部触发 discover_plugins, 主线程
    stack 在 model_tools partial init 中调 register(ctx). 直接 install 撞
    `from model_tools import get_tool_definitions` partial circular ImportError.

    修法:
    1. _verify_patch_targets 静态文件 grep (不 import, 不阻塞主线程)
    2. install 起后台线程, 等主流程 model_tools fully init 再跑
    3. pre_tool_call hook 兜底 — 真 LLM call 时检 _INSTALLED 没装就 raise

    fail-loud 时机变了: 不在 plugin 加载时 fail, 在第一次 tool call 时 fail.
    P0 安全语义不变 — 真用到 plugin 前一定先 check.
    """
    import threading
    import sys
    import time

    _mod = _load_plugin_module()

    # 10/30: 同一进程里这个插件会被加载不止一份 (主目录 + 每个专家机器人 profile)。
    # 钩子 / 工具按 PluginContext 各挂各的, 照常注册; 改 class / 模块的全局补丁
    # (egress 挂钩、P0-P59) 只让第一份打, 后面几份跳过, 免得层层叠加。
    # 见 plugin_ctx.claim_process_patches。
    _owns_patches = _mod.plugin_ctx.claim_process_patches(__name__)
    _weixin_resend_mod: list = []
    if not _owns_patches:
        logger.info(
            "catfish-xcatfish-user: %s 不是本进程第一份, 只注册钩子 / 工具, 全局补丁由第一份负责",
            __name__,
        )

    # 11/08 连中央的 https (域名 + 内部证书时网关走 https): 默认信任库之上加公司内部 CA,
    # 设 SSL_CERT_FILE / REQUESTS_CA_BUNDLE —— 本进程之后建的客户端和子进程 (tool-bridge) 都认。
    # 不能写 verify=server-ca.pem: 那会替换默认信任库, 正式证书和公网服务全验不过。见 central_tls.py。
    if _owns_patches:
        try:
            from pathlib import Path as _PathT
            import importlib.util as _iuT
            _specT = _iuT.spec_from_file_location(
                "_catfish_xcatfish_user_central_tls", _PathT(__file__).parent / "central_tls.py",
            )
            _tls = _iuT.module_from_spec(_specT)
            _specT.loader.exec_module(_tls)
            _tls.ensure_central_ca_env()
        except Exception as _e:  # noqa: BLE001 —— 信任库没合上只影响用内部证书的 https 中央地址
            logger.warning("catfish-xcatfish-user: 合并公司内部 CA 失败 (%s)", _e)

    # 10/24 数据外发记录: hermes 出口挂钩 httpx / requests / aiohttp, 「带内容出本机」「发给第三方」
    # 的请求记进 ~/.catfish/outbound_log.db (见 egress_log.py)。挂不上只是不记, 不影响 hermes 起来。
    if _owns_patches:
        try:
            from pathlib import Path as _PathE
            import importlib.util as _iuE
            _specE = _iuE.spec_from_file_location(
                "_catfish_xcatfish_user_egress_log", _PathE(__file__).parent / "egress_log.py",
            )
            _egress = _iuE.module_from_spec(_specE)
            _specE.loader.exec_module(_egress)
            _egress.install("hermes")
            logger.info("catfish-xcatfish-user: 数据外发记录挂钩 ✓")
        except Exception as e:
            logger.warning("catfish-xcatfish-user 数据外发记录挂钩失败: %s (不影响对话)", e)

    # Step 1: 静态文件检查 patch target 存在 (不 import 真模块, 避开 partial)
    try:
        _mod._verify_patch_targets()
        logger.info("catfish-xcatfish-user: verify ✓ (静态文件)")
    except Exception as e:
        # 静态检查 fail = 真 hermes refactor 致命漂移
        logger.error("catfish-xcatfish-user verify (静态) fail: %s", e)
        raise

    # Step 2: 注册 pre_tool_call hook 真 fail-loud
    if hasattr(ctx, "register_hook"):
        try:
            ctx.register_hook("pre_tool_call", _mod.pre_tool_call_safety_check)
            logger.info("catfish-xcatfish-user: pre_tool_call hook registered ✓")
        except Exception as e:
            logger.warning(
                "catfish-xcatfish-user register_hook fail: %s (fail-loud 降级)", e
            )

        # 11/11: 小鲶派的帮手 (delegate_task) 记成跟父对话同一个员工 / 来源。见 plugin_api_turn.subagent_start_hook。
        try:
            ctx.register_hook("subagent_start", _mod.plugin_api_turn.subagent_start_hook)
            logger.info("catfish-xcatfish-user: subagent_start 钩子 ✓ (帮手记成父对话的员工)")
        except Exception as e:
            logger.warning("catfish-xcatfish-user subagent_start 钩子挂不上: %s (帮手请求退回本机默认用户)", e)

        # 10/14 hermes v0.22 审批默认 smart (AI 先判断): 每次审批结果记到 ~/.catfish/approval_audit.jsonl,
        # 管理员能查"AI 自动批了哪些"。见 approval_audit.py。
        try:
            ctx.register_hook("post_approval_response", _mod.approval_audit.post_approval_response_hook)
            logger.info("catfish-xcatfish-user: approval audit hook registered ✓")
        except Exception as e:
            logger.warning("catfish-xcatfish-user approval audit register fail: %s (不影响审批)", e)

        # P3.5.42 (6/18 林舟 catch '怎么彻底解决 memory 误写' + '所有遵循 picker'):
        # 加 memory_enforce_hook — pre_tool_call 拦 memory(target=memory|user) 误写.
        # 走 LLM 二次校验 (复用 catfish-memory 5 kind router schema), 0 硬编码词表.
        # model 严格走 picker chain (picker_state.json > role_resolver chat_default >
        # 兜底 catfish-private-main 内网, 不走 rate_fast/summarize 因为 yaml 默认公网).
        # 跟 pre_tool_call_safety_check 并行注册 — hermes pre_tool_call 多 callback,
        # 第一个返 {"action": "block"} 的胜出.
        try:
            from pathlib import Path as _Path2
            import importlib.util as _iu2
            _enforce_py = _Path2(__file__).parent / "memory_enforce.py"
            _spec2 = _iu2.spec_from_file_location(
                "_catfish_xcatfish_user_memory_enforce", _enforce_py,
            )
            _enforce = _iu2.module_from_spec(_spec2)
            _spec2.loader.exec_module(_enforce)
            ctx.register_hook("pre_tool_call", _enforce.memory_enforce_hook)
            logger.info(
                "catfish-xcatfish-user: memory_enforce pre_tool_call hook registered ✓"
            )
        except Exception as e:
            logger.warning(
                "catfish-xcatfish-user memory_enforce register fail: %s (fail-silent 降级, "
                "memory 写入回落 prompt 自查模式)", e,
            )

        # 11/19: 「固化成技能」要带上这次对话里跑通的代码 —— 把会话号塞给 catfish_propose_skill。见 skill_session.py。
        try:
            from pathlib import Path as _PathS
            import importlib.util as _iuS
            _specS = _iuS.spec_from_file_location(
                "_catfish_xcatfish_user_skill_session", _PathS(__file__).parent / "skill_session.py",
            )
            _skill_session = _iuS.module_from_spec(_specS)
            _specS.loader.exec_module(_skill_session)
            ctx.register_hook("pre_tool_call", _skill_session.skill_session_hook)
            logger.info("catfish-xcatfish-user: skill_session pre_tool_call hook registered ✓")
        except Exception as e:
            logger.warning("catfish-xcatfish-user skill_session register fail: %s (固化技能不带代码)", e)

        # 11/27: 改技能要过验证题 (员工定的口径), 原来答对的题改完答错了就撤回。见 skill_eval_gate.py。
        # 只挂一份: 每份插件各有一份快照表, 挂几份就会跑几遍题、撤回几遍。
        if _owns_patches:
            try:
                from pathlib import Path as _PathE
                import importlib.util as _iuE
                _specE = _iuE.spec_from_file_location(
                    "_catfish_xcatfish_user_skill_eval_gate", _PathE(__file__).parent / "skill_eval_gate.py",
                )
                _seg = _iuE.module_from_spec(_specE)
                _specE.loader.exec_module(_seg)
                # 中间件, 不用 pre_tool_call / transform_tool_result 钩子: 那两个限时 30 秒, 跑题会超时被丢下
                ctx.register_middleware("tool_execution", _seg.tool_execution_middleware)
                logger.info("catfish-xcatfish-user: 技能验证题门槛 ✓ (tool_execution 中间件)")
            except Exception as e:
                logger.warning("catfish-xcatfish-user 技能验证题门槛注册失败: %s (改技能不验证)", e)

        # 11/27: 脚本直接改提醒事项后, 待办正文开头还是旧状态 → 当场告诉小鲶改开头。见 todo_head_guard.py。只挂一份。
        if _owns_patches:
            try:
                from pathlib import Path as _PathT
                import importlib.util as _iuT
                _specT = _iuT.spec_from_file_location(
                    "_catfish_xcatfish_user_todo_head_guard", _PathT(__file__).parent / "todo_head_guard.py",
                )
                _thg = _iuT.module_from_spec(_specT)
                _specT.loader.exec_module(_thg)
                ctx.register_middleware("tool_execution", _thg.tool_execution_middleware)
                logger.info("catfish-xcatfish-user: 待办开头状态检查 ✓ (tool_execution 中间件)")
            except Exception as e:
                logger.warning("catfish-xcatfish-user 待办开头状态检查注册失败: %s", e)

        # 11/17: 小鲶出图 / 出视频 —— 给 hermes 自带的 image_generate / video_generate 注册「鲶鱼中央」供应商,
        # 转给中央网关 (模型、单价都是中央「模型」页的配置)。见 media_gen.py。每份插件都注册 (按 profile 生效),
        # 同名重复注册 hermes 按替换处理。
        try:
            from pathlib import Path as _PathM
            import importlib.util as _iuM
            _specM = _iuM.spec_from_file_location(
                "_catfish_xcatfish_user_media_gen", _PathM(__file__).parent / "media_gen.py",
            )
            _mg = _iuM.module_from_spec(_specM)
            _specM.loader.exec_module(_mg)
            if _mg.register(ctx):
                logger.info("catfish-xcatfish-user: 出图 / 出视频供应商 catfish ✓")
            else:
                logger.info("catfish-xcatfish-user: 这版 hermes 没有出图 / 出视频供应商接口, 跳过")
        except Exception as e:
            logger.warning("catfish-xcatfish-user 出图 / 出视频供应商注册失败: %s (小鲶不能出图 / 出视频)", e)

        # 11/10: 日志 / 长期记忆文件只许追加 (11/09 一行 open(journal,"w") 把整本日志清空了)。见 journal_guard.py。
        try:
            from pathlib import Path as _PathJ
            import importlib.util as _iuJ
            _specJ = _iuJ.spec_from_file_location(
                "_catfish_xcatfish_user_journal_guard", _PathJ(__file__).parent / "journal_guard.py",
            )
            _jg = _iuJ.module_from_spec(_specJ)
            _specJ.loader.exec_module(_jg)
            ctx.register_hook("pre_tool_call", _jg.journal_guard_hook)
            logger.info("catfish-xcatfish-user: journal guard pre_tool_call hook registered ✓")
        except Exception as e:
            logger.warning("catfish-xcatfish-user journal guard register fail: %s", e)

        # 12/26: 知识库页只能走 catfish_wiki_update / create 改 (直接写文件没有备份)。见 wiki_file_guard.py。
        try:
            _specK = _iuJ.spec_from_file_location(
                "_catfish_xcatfish_user_wiki_file_guard", _PathJ(__file__).parent / "wiki_file_guard.py",
            )
            _wg = _iuJ.module_from_spec(_specK)
            _specK.loader.exec_module(_wg)
            ctx.register_hook("pre_tool_call", _wg.wiki_file_guard_hook)
            logger.info("catfish-xcatfish-user: 知识库页直接写文件守卫 ✓")
        except Exception as e:
            logger.warning("catfish-xcatfish-user 知识库页直接写文件守卫注册失败: %s", e)

        # 12/21: 小鲶不许自己开 shell 钩子 / webhook (写 config.yaml hooks / 一键放行就能绕过审批)。见 hooks_guard.py。
        try:
            _specH = _iuJ.spec_from_file_location(
                "_catfish_xcatfish_user_hooks_guard", _PathJ(__file__).parent / "hooks_guard.py",
            )
            _hg = _iuJ.module_from_spec(_specH)
            _specH.loader.exec_module(_hg)
            ctx.register_hook("pre_tool_call", _hg.hooks_guard_hook)
            logger.info("catfish-xcatfish-user: 钩子 / webhook 自开守卫 ✓")
        except Exception as e:
            logger.warning("catfish-xcatfish-user 钩子 / webhook 自开守卫注册失败: %s", e)

        # 11/10: 定时任务推微信被拒 (session not ready: 员工一阵子没在微信里说话) → 内容留着,
        # 员工在微信里发来消息时补发。包投递函数是改模块的全局补丁, 只让本进程第一份做; 钩子也只挂一份,
        # 免得一条消息触发几遍补发。见 weixin_resend.py。
        if _owns_patches:
            try:
                from pathlib import Path as _PathW
                import importlib.util as _iuW
                _specW = _iuW.spec_from_file_location(
                    "_catfish_xcatfish_user_weixin_resend", _PathW(__file__).parent / "weixin_resend.py",
                )
                _wr = _iuW.module_from_spec(_specW)
                _specW.loader.exec_module(_wr)
                ctx.register_hook("pre_gateway_dispatch", _wr.pre_gateway_dispatch_hook)
                _weixin_resend_mod.append(_wr)  # 包投递函数要 import cron.scheduler, 放到下面后台安装里做
                logger.info("catfish-xcatfish-user: 微信补发钩子已挂 (收到微信消息时补推没推出去的定时任务) ✓")
            except Exception as e:
                logger.warning("catfish-xcatfish-user 微信补发挂载失败: %s (定时任务照常推, 只是不补发)", e)

        # 11/15: 对话卡片 (catfish_form card) 只给声明过能画的客户端 (Companion 主对话的 X-A2UI-Renderer-Capabilities),
        # 微信 / 定时任务 / 旧版 Companion 里调就拦下, 让模型改用文字问 (card_channel_guard.py)
        try:
            ctx.register_hook("pre_tool_call", _mod.plugin_api_turn.card_capability_hook)
            ctx.register_hook("pre_llm_call", _mod.plugin_api_turn.card_hint_hook)
            logger.info("catfish-xcatfish-user: card capability pre_tool_call + hint pre_llm_call hooks registered ✓")
        except Exception as e:
            logger.warning("catfish-xcatfish-user card capability hook register fail: %s (退化为工具说明里的提示)", e)

        # 8/24: Hermes todo 是 Agent 会话规划，不是 macOS Reminders。Qwen 曾把
        # “查询 Reminders 中当前所有待办”连续写进 todo 12 次，工具每次都成功，
        # 但从未读取系统提醒。只拦有明确 Reminders 查询语义的条目，正常计划放行。
        try:
            from pathlib import Path as _Path3
            import importlib.util as _iu3
            _guard_py = _Path3(__file__).parent / "todo_collision_guard.py"
            _spec3 = _iu3.spec_from_file_location(
                "_catfish_xcatfish_user_todo_collision_guard", _guard_py,
            )
            _guard = _iu3.module_from_spec(_spec3)
            _spec3.loader.exec_module(_guard)
            ctx.register_hook("pre_tool_call", _guard.todo_collision_guard_hook)
            logger.info(
                "catfish-xcatfish-user: todo collision pre_tool_call hook registered ✓"
            )
        except Exception as e:
            logger.warning(
                "catfish-xcatfish-user todo collision guard register fail: %s "
                "(退化为 tool schema 路由提示)", e,
            )

    # Step 2.5: BL-MEMORY-ROUTER-A2-V3 (6/2 凌晨林舟拍): 替换 hermes builtin memory tool.
    # browser_navigate 5/6 同 pattern. catfish-memory plugin (5/19 ship) 在 gateway
    # mode 不 load, 真 enforce 位置在这里 (catfish-xcatfish-user plugin 真装载).
    # 5 kind 路由 (identity/project_fact/workflow/journal/todo), LLM 自己填 kind,
    # 0 后端 LLM 调用, 0 性能损失.
    # 10/22: memory 工具只留一份实现 —— catfish-memory 的 (它多 expense 一类, 是现行版本)。
    #
    # 但不能只靠 catfish-memory 自己注册: hermes 建 agent 时**先算工具清单** (agent_init.py
    # ~1117 get_tool_definitions) **后加载 memory provider** (~1348, catfish-memory 的 register
    # 在这时才跑)。hermes 重启后的第一个对话, 工具清单里会是 hermes 自带的 memory 工具 schema。
    # 原来靠这里在启动时注册 memory_router (另一份实现, 已经落后) 垫这一下。
    #
    # 现在启动时就把 catfish-memory 的 provider 拿来注册 (同一个类、同一份 schema / handler);
    # catfish-memory 没配成 provider、或者找不到 / 加载失败, 才退回 memory_router。
    def _register_catfish_memory_tool_early() -> bool:
        try:
            from hermes_cli.config import load_config_readonly
            if ((load_config_readonly().get("memory") or {}).get("provider") or "") != "catfish-memory":
                return False
            from plugins.memory import find_provider_dir  # 纯路径查找, 不加载
            import importlib.util as _iu_cm
            _dir = find_provider_dir("catfish-memory")
            if _dir is None:
                return False
            _spec_cm = _iu_cm.spec_from_file_location(
                "_catfish_xcatfish_user_catfish_memory_early", _dir / "__init__.py",
                submodule_search_locations=[str(_dir)],
            )
            _mod_cm = _iu_cm.module_from_spec(_spec_cm)
            # 先挂进 sys.modules, 包里的相对 import 才找得到父包
            import sys as _sys_cm
            _sys_cm.modules[_spec_cm.name] = _mod_cm
            _spec_cm.loader.exec_module(_mod_cm)
            _provider = _mod_cm._load_provider_class()()
            ctx.register_tool(
                name="memory",
                toolset="memory",
                schema=_provider.get_catfish_memory_schema(),
                handler=lambda args, **kw: _provider.handle_memory_tool(args, **kw),
                check_fn=lambda: _provider.is_available(),
                override=True,
                emoji="🧠",
                description="catfish 智能 memory 路由器 (替换 hermes builtin). 按 kind 路由 5 仓库.",
            )
            return True
        except Exception as _e:  # noqa: BLE001 —— 退回 memory_router, 不能让 memory 工具缺位
            logger.warning("catfish-xcatfish-user: 启动时注册 catfish-memory 的 memory 工具失败, 退回 memory_router: %s", _e)
            return False

    if hasattr(ctx, "register_tool") and _register_catfish_memory_tool_early():
        logger.info("catfish-xcatfish-user: memory 工具 = catfish-memory 那份 (启动时先注册, 覆盖第一个对话)")
    elif hasattr(ctx, "register_tool"):
        try:
            # 懒加载 memory_router (跟 plugin.py / pre_tool_call_safety_check 同 pattern)
            from pathlib import Path as _Path
            import importlib.util as _iu
            _router_py = _Path(__file__).parent / "memory_router.py"
            _spec = _iu.spec_from_file_location(
                "_catfish_xcatfish_user_memory_router", _router_py
            )
            _router = _iu.module_from_spec(_spec)
            _spec.loader.exec_module(_router)

            ctx.register_tool(
                name="memory",
                toolset="memory",
                schema=_router.CATFISH_MEMORY_SCHEMA,
                handler=lambda args, **kw: _router.handle_memory_tool(args, **kw),
                override=True,
                emoji="🧠",
                description=(
                    "catfish 智能 memory 路由器 (替换 hermes builtin). "
                    "按 kind 路由 5 仓库: identity/project_fact/workflow/journal/todo."
                ),
            )
            logger.info(
                "catfish-xcatfish-user: memory tool override ✓ (5 kind 路由)"
            )
        except Exception as e:  # noqa: BLE001
            logger.error(
                "catfish-xcatfish-user: memory tool override 失败 (ignored): %s. "
                "退化到 hermes builtin (70%% 跑偏问题不修).",
                e,
            )

    # Step 2.6 (P3.4.B 6/15 林舟): 撤掉 ctx.register_tool session_search override —
    # 实测无效, hermes builtin 反向覆盖 (memory tool 生效, session_search 不生效,
    # 实测 76-101s 同原生). P3.4.C 改成 plugin.py _patch_p16_session_search hard
    # monkey-patch 函数本体 (跟 P1-P15 同模式, 100% 真生效).

    # Step 2.7: 6/2 晚 BL-CORS-PREV-MODEL-SYNC — **同步**跑 P8/P9 CORS patch.
    #
    # 真生产事故 (林舟 6/2 晚 截图全 chat 挂 "无法连接 hermes API: Load failed"):
    #
    # 真因 audit 完毕: P9 CORS patch 一直在 install() 里, 而 install() 跑在
    # _delayed_install 后台线程, 等 model_tools fully init. 但 hermes gateway 进程
    # (微信/飞书 + api_server 8642) **不 import model_tools** (那是 chat agent 用的) →
    # 30s timeout 后 install 跳过 → **P9 patch 从来没真跑过**.
    #
    # 5/18 BL-GATEWAY-SOFT-HANDOFF 加 X-Catfish-Prev-Model header 之后 16 天没出问题,
    # 是因为之前 Companion 走 gateway 8999 直连绕过 hermes CORS. 6/1 BL-API-PATH-AWARE-AUTH
    # 改走 hermes 8642 后, 真撞到这个一直没生效的 CORS 缺口.
    #
    # P9 patch 只依赖 gateway.platforms.api_server module (hermes 启动早期就 import),
    # **不依赖 model_tools**, 可以同步跑. 提前跑还保证 api_server bind 8642 前
    # _CORS_HEADERS 就是新值, 第一个 OPTIONS preflight 就含完整 allowlist.
    # 6/2 晚 round 2 (林舟 22:00 真生产 400 audit): CORS 修通后 chat 撞 400
    # "service token (sub=client:hermes-cli) requires X-Catfish-User header" —
    # hermes proxy → gateway 转发没真透传 X-Catfish-User. 真因: P1/P7/P10 (X-Catfish-User
    # 透传链) 也在 install() 后台等 model_tools, 跟 P8/P9 同病, 永远没跑.
    #
    # 真扩 Step 2.7: 同步跑所有不依赖 model_tools 的 patch (P0/P1/P3/P4/P7/P8/P9/P10).
    # P5/P6/P11 (依赖 _create_agent → agent_init → model_tools) 仍走 install 后台
    # (那些是 chat agent 路径, gateway 进程不需要).
    # P3.5.50 (6/21 林舟 catch hermes v0.17 升级后 plugin import error):
    # v0.17 run_agent.py:22 顶 `from model_tools import (...)`, model_tools init
    # 触发 plugin discover → catfish register → 这里. 此刻 run_agent module 还
    # 在 partial init (AIAgent class 还没 def 进 namespace). P10 同步段 `from
    # run_agent import AIAgent` → ImportError → try block raise → 后面 P15.2 跳过.
    # P15.2 chat_approval middleware 必须在 Application() init 之前, _delayed_install
    # 30s 后太晚 → 同步 fail 时 P15.2 永远没装上, chat_approval 路径死.
    #
    # 修: P10 移出同步段. P10 wrap AIAgent **instance** method
    # _apply_client_headers_for_base_url, 真生效时机是 AIAgent 实例创建后 (LLM
    # 调用时). LLM first call 通常 > 30s 在 plugin load 后, _delayed_install (跑
    # plugin.install() 全套含 P10) 已完成 → P10 wrap on time. 跟 v0.17 plugin
    # 加载新时序兼容.
    #
    # 顺手把同步段拆 2 个 try (P0-P9 一块 + P15.2 单独) — 即使别处 patch fail
    # 也保证 P15.2 装上, 不再 cascade.
    # 下面全是进程级的: 同步补丁、P15.2 中间件、后台 install (P10-P59)。不是第一份就到此为止。
    if not _owns_patches:
        logger.info("catfish-xcatfish-user: register ✓ (%s 只注册钩子 / 工具)", __name__)
        return

    try:
        _mod._patch_asyncio_executor_for_contextvars()  # P0
        _mod._patch_p1_agent_init()                      # P1
        _mod._patch_p3_auxiliary_client()                # P3
        _mod._patch_p4_auto_title_session()              # P4
        _mod._patch_p7_companion_proxy_route()           # P7 ← X-Catfish-User 透传真关键
        _mod._patch_p8_p9_cors()                         # P8/P9
        logger.info(
            "catfish-xcatfish-user: 同步 patch ✓ (P0/P1/P3/P4/P7/P8/P9) — "
            "X-Catfish-User 透传 + CORS allowlist 真生效. "
            "P10 移到 delayed install (v0.17 circular import 修)."
        )
    except Exception as e:  # noqa: BLE001
        logger.error(
            "catfish-xcatfish-user: 同步 patch 失败 (ignored): %s. "
            "X-Catfish-User 透传或 CORS allowlist 可能没生效, Companion chat 可能撞 400/403",
            e,
            exc_info=True,
        )

    # P15.2 (6/6 林舟 marathon): chat_approval middleware 必须在 Application()
    # init **之前**注册 _chat_approval_middleware 给 _patched_app_init 看. 走
    # delayed install (Step 3) 太晚 — Application() init 在 connect() trigger,
    # 早于 delayed install 完成. 同步跑这条让 module global 立即设上.
    # P3.5.50: 独立 try 防上面 P0-P9 任一 fail 时把 P15.2 也跳过 (cascade).
    try:
        _mod._patch_p15_2_chat_approval_route()
        logger.info("catfish-xcatfish-user: P15.2 chat_approval middleware ✓")
    except Exception as e:  # noqa: BLE001
        logger.error(
            "catfish-xcatfish-user: P15.2 chat_approval middleware fail (ignored): %s. "
            "approval button 路径可能死, 但 chat 主流程不挂", e, exc_info=True,
        )

    # Step 3: 后台线程等主流程 ready 再 install
    # 6/1 修: ready 判定只看 model_tools fully init (主线程过了 partial init 段).
    # run_agent / agent.agent_init 是 lazy import (LLM call 时才 import), 不应作
    # ready 判定. install 内部 import 它们时主线程已不 partial, 不撞 circular.
    # 6/2 晚: P8/P9 同步跑了, install 仍跑全套 (会重复跑 P8/P9 但幂等 — dict update
    # 是 set-based merge, 重跑等于 no-op).
    def _delayed_install():
        # P3.5.53 (6/21 林舟 catch hermes daemon 7 步 audit 后真因):
        #
        # 老逻辑 `while: sys.modules.get("model_tools") + hasattr get_tool_definitions`
        # poll 等 model_tools 被 hermes 主线程 import. **但** hermes v0.17 daemon
        # 进程 (gateway run 模式) 不主动 import run_agent (chat 是 lazy import,
        # 来 chat 时才 trigger). 而 run_agent 顶 imports 才会引 model_tools. 没
        # chat 来 → run_agent 不 import → model_tools 不在 sys.modules → poll
        # 永远超时 → install 跳过 → _INSTALLED=False → safety_check raise → chat
        # tool call block → conversation_loop fail → SSE abort → Companion 看
        # "Could not connect to the server".
        #
        # Chicken-and-egg: 没 chat 不 import model_tools, 但没 install 也接不了
        # chat (safety_check block). 死锁.
        #
        # 修: daemon thread 主动 `import model_tools` trigger import. 不再被动
        # poll. v0.17 model_tools.py 顶 imports 不撞 catfish plugin (没 circular).
        # import 成功后 model_tools fully init, install() 内 P2/P10/P17 拿
        # AIAgent 时也不 partial.
        #
        # 短 wait (0.5s) 让主线程 register 完成跳过 partial init 段. v0.16 时代
        # poll 是怕 partial init 内 import 撞 circular, v0.17 我们 P3.5.50 修过
        # P10 同根问题 — 主线程过了 register 阶段就安全 import.
        try:
            time.sleep(0.5)
            import model_tools  # noqa: F401, PLC0415 — trigger import
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "catfish-xcatfish-user: model_tools import fail (%s), install 跳过. "
                "pre_tool_call hook LLM call 时会 raise. 看 hermes 启动 log + "
                "verify hermes-agent venv 完整.", e,
            )
            return
        try:
            _mod.install()
            logger.info("catfish-xcatfish-user delayed install ✓ (P3.5.53 路径)")
        except Exception as e:  # noqa: BLE001
            logger.error(
                "catfish-xcatfish-user delayed install fail: %s. _INSTALLED 仍 False, "
                "pre_tool_call hook 会 raise. 排查: 看 traceback 哪条 patch fail.",
                e, exc_info=True,
            )
        for _wr in _weixin_resend_mod:
            try:
                _wr.install()
            except Exception as e:  # noqa: BLE001
                logger.warning("catfish-xcatfish-user 微信补发: 包定时任务投递失败: %s (不补发)", e)

    t = threading.Thread(
        target=_delayed_install, daemon=True, name="catfish-xcatfish-installer"
    )
    t.start()
    logger.info(
        "catfish-xcatfish-user: register ✓ (后台等主流程 ready 再 install)"
    )


# 双 import 兼容 — pytest / IDE 用绝对 import 拿 plugin module
try:
    _plugin_mod_at_import_time = _load_plugin_module()
    install = _plugin_mod_at_import_time.install
except Exception as _e:
    logger.warning(
        "顶部 import plugin module 失败 (register 时再 lazy load): %s", _e
    )
    install = None  # type: ignore[assignment]


__all__ = ["register", "install"]
