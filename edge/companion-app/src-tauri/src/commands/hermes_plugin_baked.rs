//! catfish-xcatfish-user 插件的 baked 文件表 (8/21 从 hermes_plugin.rs 纯搬迁)。
//!
//! 搬迁原因: 8/21 补 9 个漏掉的 sibling 后 hermes_plugin.rs 越过 800 行红线。
//! 逻辑一行未改; include_str! 相对路径不变 (同在 src/commands/ 目录)。
//! 「拆出新 sibling 必须同时加进 BAKED_FILES」的守护测试仍在
//! hermes_plugin.rs::tests::baked_files_覆盖仓库里所有_py。

// ─────────────────────────────────────────────
//
// include_str!() 编译时把 plugin 的全部 .py + 1 个 .yaml 嵌进 binary. 路径相对本 .rs:
//   edge/companion-app/src-tauri/src/commands/hermes_plugin.rs
//   → ../../../../hermes-plugins/catfish-xcatfish-user/<file>
//
// ⚠⚠ 8/9 P0: **拆出新的 sibling 模块, 必须同时加到下面这张表。**
//
// 事故: plugin.py 按军规拆分协议抽出了 plugin_weixin_zh / plugin_wechat_qr /
// plugin_memory_gate 三个 sibling, 并在 plugin.py **模块级**做
// `_import_sibling("plugin_weixin_zh")` re-export。但这张烘焙表没跟着加。
//
// 后果不是"新功能不生效", 是**整个 plugin 死掉**:
//   1. Companion 启动同步 baked → ~/.hermes/plugins/ (只写表里这几个文件)
//   2. hermes 加载 plugin → plugin.py 模块级 _import_sibling("plugin_weixin_zh")
//   3. 三段 fallback 全落空 → `raise ImportError("plugin_weixin_zh.py 不存在")`
//   4. plugin 加载失败 → **P1-P11 一个都没打上**
//      (X-Catfish-User 多租户注入 / P7 proxy / CORS / picker model override)
//
// 8/9 在林舟本机实测: ~/.hermes/plugins/catfish-xcatfish-user/ 只有 8 个 .py,
// 直接 exec_module 那份已装的 plugin.py → ImportError。也就是说 8/8 19:11
// 那次同步之后, 这个 plugin 一直是死的。
//
// **这条比"漏个文件"严重的地方在于失败方向**: 拆分协议本身是对的 (re-export
// 保 import 兼容), 但这个 plugin 多一条隐藏要求 —— sibling 还得进二进制。
// 拆的人不会想到要来改 Rust。所以下面加了 tests::baked_files_覆盖仓库里所有_py
// 把这条钉死: 仓库里多一个 .py 而表里没有 → cargo test 红。
//
// 编译时若 source 缺 (catfish 仓库不全) → cargo build 报错早发现.
const BAKED_INIT: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/__init__.py");
const BAKED_PLUGIN: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin.py");
const BAKED_PLUGIN_YAML: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin.yaml");
const BAKED_RESOLVER: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/resolver.py");
const BAKED_SESSION_REGISTRY: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/session_registry.py");
const BAKED_SESSION_SEARCH_ROUTER: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/session_search_router.py");
const BAKED_MEMORY_ROUTER: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/memory_router.py");
const BAKED_MEMORY_ENFORCE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/memory_enforce.py");
const BAKED_TODO_COLLISION_GUARD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/todo_collision_guard.py");
/// 11/15 对话卡片只在电脑端对话里能用 (非电脑端会话调 catfish_form card 就拦下)
const BAKED_CARD_CHANNEL_GUARD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/card_channel_guard.py");
// 11/10: 日志 / 长期记忆只许追加 (pre_tool_call 钩子, 拦 execute_code / terminal 的改写)
const BAKED_JOURNAL_GUARD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/journal_guard.py");
// 12/26: 知识库页不许直接写文件, 只能走 catfish_wiki_update / create (有备份)
const BAKED_WIKI_FILE_GUARD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/wiki_file_guard.py");
const BAKED_HOOKS_GUARD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/hooks_guard.py");
// 11/17: 小鲶出图 / 出视频 —— image_generate / video_generate 的「鲶鱼中央」供应商
const BAKED_MEDIA_GEN: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/media_gen.py");
// 11/19: 「固化成技能」带上这次对话里跑通的代码 —— 把会话号塞给 catfish_propose_skill
const BAKED_SKILL_SESSION: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/skill_session.py");
// 11/27: 改技能要过员工定的验证题, 原来答对的改完答错了就撤回
const BAKED_SKILL_EVAL_GATE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/skill_eval_gate.py");
const BAKED_SKILL_EVAL_LEARN: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/skill_eval_learn.py");
// 11/27: 脚本改提醒事项后, 待办开头状态旧的当场提醒
const BAKED_TODO_HEAD_GUARD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/todo_head_guard.py");
const BAKED_WEIXIN_RESEND: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/weixin_resend.py");
// 12/11: 微信推送结尾带一句下一步 + 推送内容进对话记录 (weixin_resend.py 按文件路径装它)
const BAKED_WEIXIN_INVITE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/weixin_invite.py");
/// 12/26: 员工说一句话后微信最多收 10 条, 补发按剩下的条数来
const BAKED_WEIXIN_QUOTA: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/weixin_quota.py");
/// 12/28: 微信里做得久的事, 中途说一声还在做
const BAKED_WEIXIN_PROGRESS: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/weixin_progress.py");
/// 1/2 P72: 没发到微信的回答, 员工下次说话时按剩余条数补
const BAKED_WEIXIN_HELD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/weixin_held.py");
/// 1/2 P73: 微信语音先用腾讯转好的文字, 没有再用随包小模型转
const BAKED_WEIXIN_VOICE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/weixin_voice.py");
const BAKED_WEIXIN_SWITCH: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/weixin_switch.py");
// 10/24 数据外发记录: hermes 出口挂钩, 带内容 / 发第三方的请求记进 outbound_log.db
const BAKED_EGRESS_LOG: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/egress_log.py");
// 11/09 IP + 域名同时用: 连中央的 https 用「系统证书 + 公司内部 CA」(插件 register 时建 ~/.catfish/ca-bundle.pem)
const BAKED_CENTRAL_TLS: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/central_tls.py");
const BAKED_HERMES_TOKEN_RENEWAL: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/hermes_token_renewal.py");
// ── 8/9 补: plugin.py 拆出来的 sibling, 之前漏了 (见上面 P0 说明) ──
const BAKED_PLUGIN_WEIXIN_ZH: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_weixin_zh.py");
const BAKED_PLUGIN_WECHAT_QR: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_wechat_qr.py");
const BAKED_PLUGIN_MEMORY_GATE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_memory_gate.py");
const BAKED_ACTIVITY_PROBE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/activity_probe.py");
const BAKED_MODEL_AUTHORITY: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/model_authority.py");
const BAKED_ROUTE_AUTH: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_route_auth.py");

// ── 8/15 补: 8/13 加进仓库的 4 个 .py, BAKED_FILES 没跟上 ──
//
// 前三个是 plugin.py 顶层 `_import_sibling(...)` 的对象 (180 / 197 / 212 行)。
// 不在这张表里 = Companion 同步时不写它们 = 那三行当场 ImportError = 整个
// plugin 加载失败。**只靠 Companion 同步拿 plugin 的机器 (也就是新装机) 全中**;
// 开发机因为 deploy.sh 软链到仓库目录, 文件一直都在, 所以看不出来。
//
// approvals_bridge.py (P47) 眼下没有任何人 import —— 它的 register_routes()
// 没有调用方。留着烤进去而不是删掉, 是因为它 8/13 那次才刚从"只存在于运行
// 目录、换台机器就没了"的状态被抢救回仓库; 现在删等于把抢救回来的再丢一次。
// 它没被接上这件事另记, 不在这个 commit 里动。
const BAKED_PLUGIN_CORE_TOOLS: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_core_tools.py");
// 12/26: plugin_codex_session.py 故意不进包 —— Codex 只留在开发机上。
const BAKED_PLUGIN_CRON: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_cron.py");
const BAKED_APPROVALS_BRIDGE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/approvals_bridge.py");

// ── 8/21 补: 8/15 大拆分 (plugin.py 拆成 plugin_approval / plugin_cors /
// plugin_ctx / plugin_misc / plugin_runtime / plugin_service_lean /
// plugin_session / plugin_verify) + 8/19 P45 (plugin_deferred_tool_guard),
// 九个文件 BAKED_FILES 都没跟上 ——
// 又一次「开发机软链看不出来, 新装机 ImportError 全中」, 跟上面 8/15 那段
// 是同一种病。这次是员工机 cargo test 守护测试抓红的
// (baked_files_覆盖仓库里所有_py), 不是靠人想起来。
const BAKED_PLUGIN_APPROVAL: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_approval.py");
const BAKED_PLUGIN_CORS: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_cors.py");
const BAKED_PLUGIN_CTX: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_ctx.py");
const BAKED_PLUGIN_DEFERRED_TOOL_GUARD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_deferred_tool_guard.py");
const BAKED_PLUGIN_MISC: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_misc.py");
const BAKED_PLUGIN_RUNTIME: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_runtime.py");
const BAKED_PLUGIN_SERVICE_LEAN: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_service_lean.py");
const BAKED_PLUGIN_API_TURN: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_api_turn.py");
const BAKED_WEIXIN_COMPAT: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/weixin_compat.py");
const BAKED_MEMORY_BUDGET: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/memory_budget.py");
const BAKED_PLUGIN_SESSION: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_session.py");
const BAKED_PLUGIN_VERIFY: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_verify.py");
const BAKED_PRIVATE_AUXILIARY_GUARD: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/private_auxiliary_guard.py");
// 9/10 P49: 横向协同 RoomLink 三个红线补丁 (见 plugin_room_link.py 文件头)
const BAKED_PLUGIN_ROOM_LINK: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_room_link.py");
// 9/26 补: 6eb7e43 新增后漏加 → Windows 每句聊天报「windows_chat_credentials.py 不存在」。
// macOS 开发机的 plugin 是仓库软链, 看不出来; 只有从安装包铺文件的机器会炸。
const BAKED_WINDOWS_CHAT_CREDENTIALS: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/windows_chat_credentials.py");
// 11/01 P63: 等员工批准的步骤列表 (手机端用, 见 plugin_pending_approvals.py)
const BAKED_PLUGIN_PENDING_APPROVALS: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_pending_approvals.py");
// 10/6 P50: 自动续跑 (模型"说了要做没调工具"时替员工按「继续」, 见 plugin_auto_continue.py)
const BAKED_PLUGIN_AUTO_CONTINUE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_auto_continue.py");
// 10/13 P51/P52: 微信审批大白话 + 回 1/2/3, 回复按意思认 (见 plugin_approval_ux.py)
const BAKED_PLUGIN_APPROVAL_UX: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_approval_ux.py");
// 10/14 P57: /new /undo 的确认回 1/2 (见 plugin_slash_confirm_ux.py)
const BAKED_PLUGIN_SLASH_CONFIRM_UX: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_slash_confirm_ux.py");
// 10/14 hermes v0.22: 审批留痕 (见 approval_audit.py)
const BAKED_APPROVAL_AUDIT: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/approval_audit.py");
// 10/14 P58: hermes v0.22 小鲶中文语言包 (见 plugin_locale_zh.py)
const BAKED_PLUGIN_LOCALE_ZH: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_locale_zh.py");
// 12/24 P67: hermes v1.1.0 建定时任务的同意闸 (见 plugin_cron_consent.py)
const BAKED_PLUGIN_CRON_CONSENT: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_cron_consent.py");
// 10/22 P62: 模型重试用尽的聊天提示改中文 (见 plugin_failure_copy_zh.py)
const BAKED_PLUGIN_FAILURE_COPY_ZH: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_failure_copy_zh.py");
// 12/31 P71: 看大图自动切块放大 (见 plugin_vision_tiles.py)
const BAKED_PLUGIN_VISION_TILES: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_vision_tiles.py");
// 10/13 P53: tool_call 转发已提升的 catfish 工具 (见 plugin_bridge_promoted.py)
const BAKED_PLUGIN_BRIDGE_PROMOTED: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_bridge_promoted.py");
// 10/13 P54: 只读 execute_code 免审批的静态分析 (见 readonly_code.py)
const BAKED_READONLY_CODE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/readonly_code.py");
// 10/15 P59: 点过始终允许就放行 execute_code, 删除类每次问 (见 plugin_approval_always.py / destructive_code.py)
const BAKED_PLUGIN_APPROVAL_ALWAYS: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_approval_always.py");
// 10/18 P60: 微信里找专家 (找X / 回小鲶 / 找谁, 见 plugin_wechat_expert.py)
const BAKED_PLUGIN_WECHAT_EXPERT: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_wechat_expert.py");
// 10/19 P61: 空闲后台压缩 (回复完上下文超 80K 就在后台压, 见 plugin_idle_compact.py)
const BAKED_PLUGIN_IDLE_COMPACT: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/plugin_idle_compact.py");
const BAKED_DESTRUCTIVE_CODE: &str =
    include_str!("../../../../hermes-plugins/catfish-xcatfish-user/destructive_code.py");

/// Plugin 的全部文件 (filename, baked content).
///
/// 加新文件到 `edge/hermes-plugins/catfish-xcatfish-user/*.py` 就必须加这里,
/// 由 `tests::baked_files_覆盖仓库里所有_py` 守着。
pub(crate) const BAKED_FILES: &[(&str, &str)] = &[
    ("__init__.py", BAKED_INIT),
    ("plugin.py", BAKED_PLUGIN),
    ("plugin.yaml", BAKED_PLUGIN_YAML),
    ("resolver.py", BAKED_RESOLVER),
    ("session_registry.py", BAKED_SESSION_REGISTRY),
    ("session_search_router.py", BAKED_SESSION_SEARCH_ROUTER),
    ("memory_router.py", BAKED_MEMORY_ROUTER),
    ("memory_enforce.py", BAKED_MEMORY_ENFORCE),
    ("todo_collision_guard.py", BAKED_TODO_COLLISION_GUARD),
    ("card_channel_guard.py", BAKED_CARD_CHANNEL_GUARD),
    ("journal_guard.py", BAKED_JOURNAL_GUARD),
    ("wiki_file_guard.py", BAKED_WIKI_FILE_GUARD),
    ("hooks_guard.py", BAKED_HOOKS_GUARD),
    ("media_gen.py", BAKED_MEDIA_GEN),
    ("skill_session.py", BAKED_SKILL_SESSION),
    ("skill_eval_gate.py", BAKED_SKILL_EVAL_GATE),
    ("skill_eval_learn.py", BAKED_SKILL_EVAL_LEARN),
    ("todo_head_guard.py", BAKED_TODO_HEAD_GUARD),
    ("weixin_resend.py", BAKED_WEIXIN_RESEND),
    ("weixin_invite.py", BAKED_WEIXIN_INVITE),
    ("weixin_quota.py", BAKED_WEIXIN_QUOTA),
    ("weixin_progress.py", BAKED_WEIXIN_PROGRESS),
    ("weixin_switch.py", BAKED_WEIXIN_SWITCH),
    ("weixin_held.py", BAKED_WEIXIN_HELD),
    ("weixin_voice.py", BAKED_WEIXIN_VOICE),
    ("egress_log.py", BAKED_EGRESS_LOG),
    ("central_tls.py", BAKED_CENTRAL_TLS),
    ("hermes_token_renewal.py", BAKED_HERMES_TOKEN_RENEWAL),
    ("plugin_weixin_zh.py", BAKED_PLUGIN_WEIXIN_ZH),
    ("plugin_wechat_qr.py", BAKED_PLUGIN_WECHAT_QR),
    ("plugin_memory_gate.py", BAKED_PLUGIN_MEMORY_GATE),
    ("activity_probe.py", BAKED_ACTIVITY_PROBE),
    ("model_authority.py", BAKED_MODEL_AUTHORITY),
    ("plugin_route_auth.py", BAKED_ROUTE_AUTH),
    ("plugin_core_tools.py", BAKED_PLUGIN_CORE_TOOLS),
    ("plugin_cron.py", BAKED_PLUGIN_CRON),
    ("approvals_bridge.py", BAKED_APPROVALS_BRIDGE),
    // 8/21 补 (8/15 大拆分 + 8/19 P45, 见上面那段注释)
    ("plugin_approval.py", BAKED_PLUGIN_APPROVAL),
    ("plugin_cors.py", BAKED_PLUGIN_CORS),
    ("plugin_ctx.py", BAKED_PLUGIN_CTX),
    ("plugin_deferred_tool_guard.py", BAKED_PLUGIN_DEFERRED_TOOL_GUARD),
    ("plugin_misc.py", BAKED_PLUGIN_MISC),
    ("plugin_runtime.py", BAKED_PLUGIN_RUNTIME),
    ("plugin_service_lean.py", BAKED_PLUGIN_SERVICE_LEAN),
    ("plugin_api_turn.py", BAKED_PLUGIN_API_TURN),
    ("memory_budget.py", BAKED_MEMORY_BUDGET),
    ("plugin_session.py", BAKED_PLUGIN_SESSION),
    ("weixin_compat.py", BAKED_WEIXIN_COMPAT),
    ("plugin_verify.py", BAKED_PLUGIN_VERIFY),
    ("private_auxiliary_guard.py", BAKED_PRIVATE_AUXILIARY_GUARD),
    ("plugin_room_link.py", BAKED_PLUGIN_ROOM_LINK),
    ("windows_chat_credentials.py", BAKED_WINDOWS_CHAT_CREDENTIALS),
    ("plugin_auto_continue.py", BAKED_PLUGIN_AUTO_CONTINUE),
    ("plugin_pending_approvals.py", BAKED_PLUGIN_PENDING_APPROVALS),
    ("plugin_approval_ux.py", BAKED_PLUGIN_APPROVAL_UX),
    ("plugin_bridge_promoted.py", BAKED_PLUGIN_BRIDGE_PROMOTED),
    ("plugin_slash_confirm_ux.py", BAKED_PLUGIN_SLASH_CONFIRM_UX),
    ("plugin_locale_zh.py", BAKED_PLUGIN_LOCALE_ZH),
    ("plugin_failure_copy_zh.py", BAKED_PLUGIN_FAILURE_COPY_ZH),
    ("plugin_cron_consent.py", BAKED_PLUGIN_CRON_CONSENT),
    ("plugin_vision_tiles.py", BAKED_PLUGIN_VISION_TILES),
    ("approval_audit.py", BAKED_APPROVAL_AUDIT),
    ("readonly_code.py", BAKED_READONLY_CODE),
    ("plugin_approval_always.py", BAKED_PLUGIN_APPROVAL_ALWAYS),
    ("destructive_code.py", BAKED_DESTRUCTIVE_CODE),
    ("plugin_wechat_expert.py", BAKED_PLUGIN_WECHAT_EXPERT),
    ("plugin_idle_compact.py", BAKED_PLUGIN_IDLE_COMPACT),
];
