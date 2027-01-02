//! Catfish Companion App —— Tauri 后端入口。
//!
//! 模块划分：
//!   - `commands/`  —— 暴露给前端的 #[tauri::command] 函数（按服务/职责拆分）
//!   - `services/`  —— 内部进程管理（前端不可直接访问）
//!   - `tray/`      —— menubar 托盘菜单

// Windows 发布包不允许把未使用代码等编译告警继续埋在绿色 MSI 任务里。
// debug/test 保持普通 warning，便于平台条件测试复用 Unix 安装模块。
#![cfg_attr(all(target_os = "windows", not(debug_assertions)), deny(warnings))]

use tauri::Manager;

#[cfg(target_os = "macos")]
mod app_menu;
mod commands;
mod services;
mod tray;
mod util;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    #[cfg(windows)]
    let _instance_guard = match services::windows_lifecycle::initialize() {
        Ok(Some(guard)) => guard,
        Ok(None) => return,
        Err(error) => {
            rfd::MessageDialog::new().set_title("鲶鱼启动检查失败")
                .set_description(format!("{error:#}")).show();
            return;
        }
    };
    // 7/15 BL-COMPANION-LOG-FILE: tauri-plugin-log 替代 env_logger.
    // - env_logger 只写 stdout/stderr, GUI app (从 Applications launch) 拿不到, log::info! 全丢
    // - tauri-plugin-log 在 setup() 里注册, 写 ~/Library/Logs/com.catfish.companion/*.log
    //   同时保留 stderr 输出 (companion.err.log 里也能看到)
    // 具体 plugin 注册在下面 builder.plugin(...) 里, 这里不 env_logger::init().

    // 五一 sprint 5/5: Cmd+Shift+Space 召唤主窗口浮窗.
    // 设计:
    //   - 已显示并聚焦  → 隐藏 (再按一次收起)
    //   - 已显示未聚焦  → 抢焦
    //   - 已隐藏/最小化 → 解最小化 + 显示 + 居中 + 抢焦
    // 配套: dock 单击鲶鱼图标会发 RunEvent::Reopen, 在文件末尾的 .run() 闭包里接.
    // 全局快捷键, 任何 app 都能召唤鲶鱼.
    #[cfg(desktop)]
    let toggle_shortcut = tauri_plugin_global_shortcut::Shortcut::new(
        // 9/23: Windows 上 SUPER = Win 键, 而 Win+Shift+Space 是系统的"切换输入法
        // (反向)" —— 注册要么失败、要么把中文员工切输入法的键抢走。Windows 用 Ctrl。
        Some(
            if cfg!(target_os = "macos") {
                tauri_plugin_global_shortcut::Modifiers::SUPER
            } else {
                tauri_plugin_global_shortcut::Modifiers::CONTROL
            } | tauri_plugin_global_shortcut::Modifiers::SHIFT,
        ),
        tauri_plugin_global_shortcut::Code::Space,
    );

    // 9/12: 专注模式 (BL-E15) 的全局 Cmd+Shift+F 删了 —— 那个组合在 VS Code /
    // JetBrains / Finder 里是"全局搜索", 全局注册会把别的 app 里的按键抢走。

    #[allow(unused_mut)]
    let mut builder = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        // 10/14: catfish://connect 接入链接 (见 commands/connect_link.rs)
        .plugin(tauri_plugin_deep_link::init())
        // 7/15 BL-COMPANION-LOG-FILE: log::info!/warn!/error! → 文件 + stderr
        // 文件路径: macOS = ~/Library/Logs/com.catfish.companion/Catfish Companion.log
        //           Windows = %LOCALAPPDATA%/com.catfish.companion/logs/Catfish Companion.log
        // rotate: 10MB 单文件, 保 5 份历史 (下游 debug 够用, 磁盘可控)
        .plugin(
            tauri_plugin_log::Builder::new()
                .level(log::LevelFilter::Info)
                .max_file_size(10 * 1024 * 1024u128) // 10MB per file
                .rotation_strategy(tauri_plugin_log::RotationStrategy::KeepAll)
                .targets([
                    // macOS: ~/Library/Logs/com.catfish.companion/<bundle-id>.log
                    // Windows: %LOCALAPPDATA%\com.catfish.companion\logs\
                    // 用 identifier 不是 productName, 跟 stdio 重定向 log (Catfish Companion/) 区分
                    tauri_plugin_log::Target::new(tauri_plugin_log::TargetKind::LogDir {
                        file_name: None,
                    }),
                    // stderr 保留 · GUI app 无 stdout, 但 launchd 会把 stderr 转到 companion.err.log
                    tauri_plugin_log::Target::new(tauri_plugin_log::TargetKind::Stderr),
                ])
                .build(),
        );

    #[cfg(desktop)]
    {
        builder = builder.plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(move |app, shortcut, event| {
                    use tauri::Manager;
                    use tauri_plugin_global_shortcut::ShortcutState;
                    // 只在 Pressed 时响应 (Released 也会触发, 不去重就抖)
                    if event.state() != ShortcutState::Pressed {
                        return;
                    }
                    // 召唤快捷键 Cmd+Shift+Space
                    if shortcut == &toggle_shortcut {
                        if let Some(window) = app.get_webview_window("main") {
                            let visible = window.is_visible().unwrap_or(false);
                            let focused = window.is_focused().unwrap_or(false);
                            if visible && focused {
                                // 已经在前台 → 收起 (再按一次召唤 toggle)
                                let _ = window.hide();
                            } else {
                                // 召唤: 解最小化 → 显示 → 居中 → 抢焦
                                // 注意: 不调 set_always_on_top, 否则 macOS 上窗口被提到
                                // NSFloatingWindowLevel, 最小化按钮失效, dock 单击也不响应.
                                let _ = window.unminimize();
                                let _ = window.show();
                                let _ = window.center();
                                let _ = window.set_focus();
                            }
                        }
                        return;
                    }
                })
                .build(),
        );
    }

    builder
        .setup(move |app| {
            #[cfg(windows)]
            services::windows_lifecycle::listen_for_activation(app.handle().clone());
            {
                // 10/14 接入链接: 启动时带进来的 (Windows 在命令行参数里) + 开着时收到的 (macOS)
                use tauri_plugin_deep_link::DeepLinkExt;
                let handle = app.handle().clone();
                app.deep_link().on_open_url(move |event| {
                    for url in event.urls() {
                        commands::connect_link::handle(&handle, url.as_str());
                    }
                });
                let at_start = app.deep_link().get_current().ok().flatten()
                    .and_then(|urls| urls.first().map(|u| u.to_string()))
                    .or_else(|| commands::connect_link::from_args(std::env::args()));
                if let Some(link) = at_start {
                    commands::connect_link::handle(app.handle(), &link);
                }
                // Windows 安装包已在 HKCU 注册 catfish:// (wix/main.wxs deep_link_protocols);
                // 再按当前 exe 路径补一次, 免得绿色版 / 改过安装目录的机器点链接没反应
                #[cfg(windows)]
                if let Err(e) = app.deep_link().register_all() {
                    log::warn!("[connect-link] 注册 catfish:// 失败: {e}");
                }
            }
            // Release QA can launch against an isolated HOME without touching
            // the user's real launch agents, global shortcuts or background
            // services. Hermes bootstrap still runs so first-launch timing and
            // recovery are exercised end to end.
            let qa_mode = std::env::var_os("CATFISH_QA_MODE").is_some();

            // Companion 必须单实例：多个旧进程会各自触发 bootstrap，导致 Windows
            // 安装脚本反复运行。锁句柄由 Tauri state 持有到进程退出；已有实例时
            // 当前进程静默退出，不再创建第二个窗口或第二个安装 worker。
            match services::process::try_acquire_companion_instance_lock() {
                Ok(Some(guard)) => {
                    app.manage(guard);
                }
                Ok(None) => {
                    log::info!("已有 Companion 实例运行，当前重复启动将退出");
                    std::process::exit(0);
                }
                Err(error) => {
                    // 锁目录不可写时不阻塞主界面，但记录原因，便于诊断多实例。
                    log::warn!("无法获取 Companion 单实例锁，将继续启动: {error:#}");
                }
            }

            #[cfg(desktop)]
            tray::install(app.handle())?;

            // 5/18 BL-COMPANION-ABOUT-HIJACK: macOS app menu 自定义,
            // "关于鲶鱼" item 走我们自己的 React 模态而不是原生 panel.
            #[cfg(target_os = "macos")]
            {
                if let Err(e) = app_menu::install(app) {
                    log::warn!("app_menu::install 失败 (不阻塞启动, 默认菜单兜底): {e}");
                }
            }

            // 5/7 BL-CR: 启动时确保 ~/.hermes/config.yaml 有保守 curator 段
            // (hermes 0.12 默认 30/90/2h 太激进, 我们 patch 成 60/180/4h).
            // 已存在 curator 段 → 不动 (尊重员工 tune 过的值).
            match services::curator_config::ensure_default() {
                Ok(true) => log::info!("BL-CR: 写入鲶鱼保守 curator 默认配置 (60d stale / 180d archive / 4h idle)"),
                Ok(false) => log::debug!("BL-CR: ~/.hermes/config.yaml 已有 curator 段, 不动"),
                Err(e) => log::warn!("BL-CR: ensure_curator_default 失败 (不阻塞启动): {e}"),
            }

            // BL-HERMES-CTX-CAP (10/6 林舟「中间有三次任务停下来了」): hermes 压缩
            // 阈值按窗口比例算, 1M 窗口的公网模型跑到 400K 都不压, 模型工具调用
            // 退化到"说了要做不调工具". 补一个绝对上限 120K (hermes 再 clamp 到窗口),
            // 已有 threshold_tokens → 不动. 详见 services/hermes_compression.rs.
            match services::hermes_compression::ensure_default() {
                Ok(true) => log::info!("BL-HERMES-CTX-CAP: 补 compression 默认值 (threshold_tokens={} / proactive_prune_tokens={}, 已有的不动)",
                    services::hermes_compression::DEFAULT_THRESHOLD_TOKENS, services::hermes_compression::DEFAULT_PROACTIVE_PRUNE_TOKENS),
                Ok(false) => log::debug!("BL-HERMES-CTX-CAP: config.yaml 已有 threshold_tokens 或 hermes 未装, 不动"),
                Err(e) => log::warn!("BL-HERMES-CTX-CAP: ensure 失败 (不阻塞启动): {e}"),
            }

            // 10/13 林舟: hermes 自带翻译表的提示 (/status /reset /stop 回复、审批回执 ...) 只认
            // display.language, 不设就是英文, 微信里会冒出来。没配 → 写 zh; 已配 → 不动。
            // 只影响 hermes 给人看的固定提示, 不影响模型。详见 services/hermes_language.rs。
            match services::hermes_language::ensure_default() {
                Ok(true) => log::info!("hermes display.language 写入 {}", services::hermes_language::DEFAULT_LANGUAGE),
                Ok(false) => log::debug!("hermes display.language 已配置或 hermes 未装, 不动"),
                Err(e) => log::warn!("hermes display.language ensure 失败 (不阻塞启动): {e}"),
            }

            // 10/14 hermes v0.22 换了一批默认值 (自动删 90 天前会话、接管别的工具登录、现场装包、
            // 轮数不限 ...), 插件替换内置 memory 工具也要授权。详见 services/hermes_policy_config.rs。
            match services::hermes_policy_config::ensure() {
                Ok(changed) if !changed.is_empty() => log::info!("hermes 规定配置已写入: {}", changed.join(", ")),
                Ok(_) => log::debug!("hermes 规定配置已是最新或 hermes 未装, 不动"),
                Err(e) => log::warn!("hermes 规定配置 ensure 失败 (不阻塞启动): {e}"),
            }
            // 11/11: 专家 Bot 的 profile 也补一遍 (原来只有建的那一刻从主配置克隆)
            for (name, result) in services::hermes_policy_config::ensure_profiles() {
                match result {
                    Ok(changed) if !changed.is_empty() => log::info!("专家 Bot {name} 规定配置已写入: {}", changed.join(", ")),
                    Ok(_) => {}
                    Err(e) => log::warn!("专家 Bot {name} 规定配置 ensure 失败 (不阻塞启动): {e}"),
                }
            }
            // 10/22: hermes 自带的办公无关技能 (机器学习 / GitHub / 写代码 / 智能家居 ...) 默认停用 ——
            // 技能清单每次请求都发, 白占几千字。每台只停一次, 员工 / IT 启用过的不再关。
            match services::hermes_skills_default::apply_once() {
                Ok(added) if !added.is_empty() => log::info!("默认停用 {} 个办公无关的 hermes 技能", added.len()),
                Ok(_) => {}
                Err(e) => log::warn!("默认停用技能失败 (不阻塞启动): {e:#}"),
            }
            // 10/14 hermes v0.22: 专家 Bot 的开关改成停放标记, 白名单被配置迁移删了 —— 启动时对一遍
            match commands::expert_bots::reconcile_parked_on_startup() {
                Ok(true) => log::info!("专家 Bot 停放标记已按注册表校正 (hermes 网关下次启动生效)"),
                Ok(false) => {}
                Err(e) => log::warn!("专家 Bot 停放标记校正失败 (不阻塞启动): {e}"),
            }

            // 8/6 林舟「早安里说的项目进度, 工作台不知道」: catfish-memory 这个
            // memory provider **从来没被激活过** —— 打包只 cp -R 拷文件
            // (build-mac-resources.sh:185), 激活逻辑在 install-catfish-memory.sh:122,
            // 而装机流程一处都没调它。于是每台机器的 config.yaml 里都没有 memory 段,
            // 长期记忆整个功能从未开启, 而 lib/chat.ts 一直假定它在跑。
            //
            // 放启动路径而不是装机路径: 已装好的机器重启一次就自动修好, 不用重装。
            // 已有 memory 段则不动 —— 员工可能自己配了 mem0/honcho, 跟 curator 同原则。
            match services::memory_provider_config::ensure() {
                Ok(true) => log::info!(
                    "[memory-provider] 写入 memory.provider: catfish-memory —— \
                     长期记忆此前从未激活, hermes 下次重启后生效"
                ),
                Ok(false) => log::debug!("[memory-provider] config.yaml 已有 memory 段, 不动"),
                Err(e) => log::warn!("[memory-provider] 激活失败 (不阻塞启动): {e}"),
            }

            // 9/2: Hermes 已有完整的重复失败/无进展检测器，但硬停止默认关闭。
            // Companion 场景里一次浏览器任务曾累计 65 个工具结果才撞中央 409。
            // 这里只开启上游开关，阈值继承当前 Hermes 默认，避免维护第二套数字。
            match services::tool_loop_config::ensure() {
                Ok(true) => log::info!(
                    "[tool-loop] 已启用 Hermes 每轮工具循环硬停止；下次 Hermes 重启生效"
                ),
                Ok(false) => log::debug!(
                    "[tool-loop] 已有 tool_loop_guardrails 配置或 Hermes 尚未初始化，不动"
                ),
                Err(e) => log::warn!("[tool-loop] 配置失败 (不阻塞启动): {e}"),
            }

            // 8/19: 教学凭据的取值通道。tool-bridge 教学时要填密码 → 走
            // ~/.catfish/companion-secrets.sock 问我们, 我们读钥匙串给它。
            //
            // 为什么不让 tool-bridge 自己读: macOS 钥匙串按二进制授权, 条目只信任
            // Companion; tool-bridge exec /usr/bin/security 会弹一个后台进程看不见
            // 的确认框然后超时。把 security 加进信任名单 ≈ 对所有程序开放, 所以改成
            // 谁有权限谁去读。详见 commands/teaching_credentials/socket.rs 文件头。
            //
            // 只有 macOS 需要 —— Windows 凭据管理器同用户下本来就都读得到。
            // 起不来不阻塞启动 (spawn 内部自己 log), 后果只是教学时取不到密码,
            // 而 tool-bridge 那边会明说"连不上 Companion"。
            #[cfg(target_os = "macos")]
            commands::teaching_credentials::socket::spawn();
            // 10/23: 本机向量通道 —— 鲶鱼的长期记忆检索 / 事实核对用 Companion 同一套向量
            // (Apple 芯片 Mac / 装了组件包的 Windows 是本机 BGE-M3), 不再去够内网网关;
            // 在家断内网也能用。三个平台都起 (Intel Mac 上 Companion 自己就是走网关)。
            services::embed_socket::spawn();
            // 10/23: 知识库关系图后台每 2 分钟增量同步 (按文件哈希, 没变的不动) —— 以前只在打开
            // 「全部知识」/ 搜索时同步, 鲶鱼聊天查关系直接读 wiki_graph.db, 插件后台改了条目
            // (示例科技被打回待确认又改回来) 聊天里一直拿旧图
            let _ = std::thread::Builder::new().name("wiki-graph-sync".into()).spawn(|| loop {
                std::thread::sleep(std::time::Duration::from_secs(120));
                if let Err(error) = commands::wiki_graph::sync_graph() {
                    log::debug!("[wiki_graph] 后台同步失败 (下次再试): {error}");
                }
            });

            // 7/17 BL-SESSIONS-INDEX: 后台 build state.db 索引, 员工点侧栏"对话"不卡.
            // 林舟 2761 sessions 时 catch: 无 index 时 sessions_list 子查询 O(N×M)
            // 首启就要 1-3 秒卡. 挪到 startup 后台线程建, 员工首次点侧栏时索引就绪.
            // 幂等 IF NOT EXISTS · 已存在秒过 · 首次 build 1-3 秒不阻塞 UI.
            std::thread::spawn(|| {
                if let Err(e) = commands::sessions::ensure_indexes_background() {
                    log::warn!("BL-SESSIONS-INDEX: 后台建索引失败 (list_blocking 会 lazy 建兜底): {e}");
                } else {
                    log::info!("BL-SESSIONS-INDEX: state.db 索引就绪 (sessions_list < 100ms)");
                }
            });

            // P3.5.55 (6/21 林舟 2 次 catch):
            //   1st: "客户没 catfish 源 → SOUL 软链 dangling → 鲶鱼退化"
            //   2nd: "思路是错的, catfish 应该能修改 hermes soul.md 才对, 保证一致"
            //
            // catfish 是 SOUL **唯一 source of truth**. Companion 启动主动写
            // ~/.hermes/SOUL*.md, 强制跟 catfish 当前版本一致 (overwrite regular file).
            //
            // 唯一不 overwrite 的情况: ~/.hermes/SOUL.md 是**健康软链** (开发者
            // catfish git clone + install.sh 路径) — 那条线让 catfish/edge/identity/
            // SOUL.md 改即生效, 不能被覆盖. dangling 软链 / regular file / 不存在 → 写 baked.
            //
            // Escape hatch: CATFISH_SOUL_NO_BOOTSTRAP=1 跳全部 (调试用).
            commands::identity_bundle::bootstrap_soul_files();

            // P3.5.56 (6/21 林舟 "有坑就要立刻填平"): Companion boot 自动装
            // catfish-xcatfish-user hermes plugin (跟 SOUL P3.5.55 同款机制, 治本"客户
            // 装 Companion 但没装 plugin → 19 个 P-patch 全失效 → 鲶鱼集成裸 hermes").
            //
            // 同步 9 个 plugin 文件 (~189KB include_str! baked) 到 ~/.hermes/plugins/
            // catfish-xcatfish-user/. 同款 4 状态分支: 健康软链不动, 别的全 overwrite.
            //
            // 顺带 ensure ~/.hermes/config.yaml plugins.enabled 含 catfish-xcatfish-user
            // (hermes plugin loader 白名单, 没在里面即使文件就位也不加载).
            //
            // 8/9: plugin 文件**内容真变了**才 launchctl kickstart 重启 hermes。
            // hermes 只在启动时加载 plugin, 老行为 (从不重启) 导致装了新包之后
            // 新端点 404 且完全静默。内容没变不动 —— 不打断在跑的 turn。
            //
            // Escape hatch: CATFISH_HERMES_PLUGIN_NO_BOOTSTRAP=1 跳全部 (调试用).
            commands::hermes_plugin::bootstrap_hermes_plugin();

            // 1.3.64: 语音输入的小模型。不等 hermes 装好 —— 它不依赖 Python。
            {
                use tauri::Manager;
                if let Ok(res) = app.path().resource_dir() {
                    std::thread::spawn(move || services::speech_pack::ensure_extracted(&res));
                }
            }

            // 首次启动后台准备 Hermes。MSI 只负责落盘，Windows 也走同一条 GUI
            // bootstrap，避免安装事务中运行 PowerShell 导致黑窗和长时间卡住。
            // Escape: CATFISH_HERMES_INSTALL_NO_BOOTSTRAP=1 (dev 已装本地 hermes).
            #[cfg(any(
                all(any(target_os = "macos", target_os = "linux"), not(debug_assertions)),
                all(target_os = "windows", not(debug_assertions))
            ))]
            {
                if std::env::var("CATFISH_HERMES_INSTALL_NO_BOOTSTRAP").is_err() {
                    use tauri::Manager;
                    match app.path().resource_dir() {
                        Ok(res_dir) => {
                            // 首启可能要解压/安装 1GB+ Python、Node、Chromium 与 Hermes。
                            // setup hook 必须立即返回，让主窗口先显示；后台通过
                            // `hermes-bootstrap-progress` 发结构化进度。
                            commands::hermes_install::spawn_hermes_bootstrap(
                                app.handle().clone(),
                                res_dir,
                            );
                        }
                        Err(e) => {
                            log::warn!("拿不到 resource_dir, 跳过 hermes install: {e}");
                        }
                    }
                }
            }
            #[cfg(any(
                all(any(target_os = "macos", target_os = "linux"), debug_assertions),
                all(target_os = "windows", debug_assertions)
            ))]
            {
                log::info!("调试构建跳过 packaged Hermes bootstrap，使用本机已安装的 Hermes");
                // 9/28: 跳过 bootstrap 也就跳过了附加组件的更新 —— tauri dev 下邮件组件
                // 一直是上次正式安装的那份, 源码怎么改都装不上。只补这一步, 后台做。
                #[cfg(not(target_os = "windows"))]
                std::thread::spawn(commands::hermes_install::refresh_addons_for_dev);
            }

            if qa_mode {
                log::info!(
                    "CATFISH_QA_MODE: 跳过 JWT、全局快捷键、自动服务和迁移"
                );
                return Ok(());
            }

            // BL-HERMES-JWT-STARTUP-SYNC (7/19 Task #15 林舟): 启动时同步 hermes JWT 3 处.
            //
            // 为啥必要: 达华员工 · 装完 Companion · 关机 · 第二天开机 · Companion 起 ·
            // hermes daemon 也起 (launchd auto-start) · **但 hermes daemon 用的
            // ~/.hermes/.env OPENAI_API_KEY 是老 JWT** (可能过期). WeChat 立刻显英文.
            // 修 · 启动 30 秒后 · 走 ensure_fresh_access_token → 若 exp<5min 自动 refresh ·
            // 然后 sync 3 处. 员工完全无感.
            //
            // 等 30 秒是给 · hermes install 完 (首启 offline install ~10min · 不首启秒过) +
            // OAuth session 从 keyring load 完. 保守 · 免 race.
            // 9/23: 这整块原来是 cfg(macos | linux) —— Windows 上于是没有任何东西
            // 往 hermes 的 .env 写 OPENAI_API_KEY, hermes 连网关都调不了 (见
            // hermes_jwt_sync.rs HERMES_CLI_SECRET 上面那段)。三个平台一套。
            {
                tauri::async_runtime::spawn(async {
                    tokio::time::sleep(std::time::Duration::from_secs(30)).await;
                    if let Some(jwt) = services::oauth::ensure_fresh_access_token().await {
                        if let Err(e) = services::hermes_jwt_sync::sync_all(&jwt) {
                            log::warn!("[startup-jwt-sync] hermes_jwt_sync 挂: {e:#}");
                        } else {
                            log::info!("[startup-jwt-sync] ✓ hermes config.yaml + auth.json 同步完 (启动 +30s)");
                        }
                    } else {
                        log::debug!("[startup-jwt-sync] 未 SSO 登 (access_token 空) · skip");
                    }

                    // P49 (9/10 林舟「那就应该打开, 没有选择」): hermes 8642 改绑 0.0.0.0,
                    // 让同事的 Companion 能直接打这台机器的 /v1/runs (横向协同)。
                    // 纯本地文件操作, 不依赖网络, 放 service token 同步之前 —— identity
                    // 挂了这条也得成立。改的是 .env, 要重启 hermes 才生效, 函数里日志会说。
                    // 安全含义写在 ensure_api_server_reachable 的 doc 里, 别在这里重复。
                    if let Err(e) = services::hermes_jwt_sync::ensure_api_server_reachable() {
                        log::warn!("[room-link] API_SERVER_HOST 同步挂 (不阻塞): {e:#}");
                    }

                    // BL-P26-SERVICE-TOKEN-STARTUP (7/19 Task #26): 启动时 · 拿 30 天
                    // service token 塞 ~/.hermes/.env OPENAI_API_KEY. 老 sync_all 用
                    // access_token 覆盖 env (TTL 1h) · Companion 关闭无 refresh 就
                    // 过期 · hermes 401. 现在 env 独立 · 30 天 service token · 稳.
                    loop {
                        let identity_url = match services::oauth::OidcConfig::load() {
                            Ok(cfg) => cfg.issuer,
                            Err(e) => {
                                log::debug!("[startup-service-token-sync] 配置未就绪，60 秒后重试: {e:#}");
                                tokio::time::sleep(std::time::Duration::from_secs(60)).await;
                                continue;
                            }
                        };
                        if let Err(e) = services::hermes_jwt_sync::sync_service_token_to_env(
                            &identity_url,
                        ).await {
                            log::warn!("[startup-service-token-sync] 同步失败，60 秒后重试: {e:#}");
                        } else {
                            log::info!("[startup-service-token-sync] service token 已写入 Hermes 环境文件");
                            break;
                        }
                        tokio::time::sleep(std::time::Duration::from_secs(60)).await;
                    }
                });

                // BL-HERMES-JWT-PERIODIC-SYNC (7/19 Task #15 林舟): 每 25 min 定时同步.
                //
                // 为啥 25 min: id_token/access_token TTL 1h. 25 min < 1h · 保证在 access
                // 快过期前 · ensure_fresh_access_token 内部会 refresh (< 5 min 剩量触发) ·
                // 然后 sync config.yaml. Companion 关 · env 30 天 service token 兜底.
                tauri::async_runtime::spawn(async {
                    let period = std::time::Duration::from_secs(25 * 60);
                    loop {
                        tokio::time::sleep(period).await;
                        if let Some(jwt) = services::oauth::ensure_fresh_access_token().await {
                            if let Err(e) = services::hermes_jwt_sync::sync_all(&jwt) {
                                log::warn!("[periodic-jwt-sync] hermes_jwt_sync 挂: {e:#}");
                            } else {
                                log::debug!("[periodic-jwt-sync] ✓ hermes config.yaml 同步 (25min tick)");
                            }
                        }
                    }
                });

                // BL-P26-SERVICE-TOKEN-PERIODIC (7/19 Task #26): 每 25 天定时 refresh
                // service token · 提前 5 天覆盖 · 免 30 天 exp 撞. 达华员工连用 3 月
                // 也不撞 401.
                tauri::async_runtime::spawn(async {
                    let period = std::time::Duration::from_secs(25 * 24 * 60 * 60);
                    let mut delay = period;
                    loop {
                        tokio::time::sleep(delay).await;
                        delay = std::time::Duration::from_secs(60);
                        let identity_url = match services::oauth::OidcConfig::load() {
                            Ok(cfg) => cfg.issuer,
                            Err(_) => continue,
                        };
                        if let Err(e) = services::hermes_jwt_sync::sync_service_token_to_env(
                            &identity_url,
                        ).await {
                            log::warn!(
                                "[periodic-service-token-sync] 失败，60 秒后重试: {e:#}"
                            );
                        } else {
                            delay = period;
                            log::info!(
                                "[periodic-service-token-sync] ✓ hermes/.env service token 续 30 天"
                            );
                        }
                    }
                });
            }

            // 注册全局快捷键 Cmd+Shift+Space (浮窗召唤)
            #[cfg(desktop)]
            {
                use tauri_plugin_global_shortcut::GlobalShortcutExt;
                if let Err(e) = app.global_shortcut().register(toggle_shortcut) {
                    log::warn!("注册召唤快捷键 (mac Cmd / Win Ctrl + Shift + Space) 失败 (已被其他 app 占用?): {e}");
                } else {
                    log::info!("已注册全局快捷键 (mac Cmd / Win Ctrl) + Shift + Space → 召唤鲶鱼浮窗");
                }
            }

            // 5/5 林舟拍板: 取消自动 open_devtools.
            // 之前 dev mode 启动自动弹 DevTools, 林舟每次都得手动关.
            // 真要调试: dev mode 下 Cmd+Option+I 手动开.
            // release mode 默认就关 (tauri 2 release feature 默认关 devtools).

            // tool-bridge/watchdog/email 都依赖完整 Hermes venv。首启 bootstrap
            // 已改成后台后，若这里仍立即启动，watchdog 会在安装的几十秒内连续
            // 失败并进入 180 秒 backoff，造成“窗口快了但工具暂时不可用”。
            // 因此正常安装路径等待严格完成标记；开发者显式禁用 bootstrap 时仍
            // 沿用立即启动，兼容自管 Hermes 环境。
            // 11/01 手机通道: 员工在「设置 → 手机」里开了才连中转站 (默认关), 不依赖 Hermes 就绪
            commands::mobile_bridge::start(app.handle().clone());
            // 11/21 误删保护: 每天在本机做一份加密快照 (启动 10 分钟后开始看, 设置里可关)
            commands::device_migration::snapshots::spawn_daily();
            let runtime_services_app = app.handle().clone();
            #[cfg(any(
                target_os = "macos",
                target_os = "linux",
                target_os = "windows"
            ))]
            if !cfg!(debug_assertions)
                && std::env::var("CATFISH_HERMES_INSTALL_NO_BOOTSTRAP").is_err()
            {
                tauri::async_runtime::spawn(async move {
                    let mut waited_secs = 0u64;
                    loop {
                        if commands::hermes_install::hermes_runtime_ready() {
                            log::info!(
                                "Hermes bootstrap 就绪（等待 {waited_secs}s），启动本地服务"
                            );
                            // 9/23: tool-bridge / local-search 源码从安装包解出来,
                            // 必须在 autostart 之前 (autostart 按目录在不在决定起不起)。
                            {
                                use tauri::Manager;
                                if let Ok(res) = runtime_services_app.path().resource_dir() {
                                    services::edge_runtime::ensure_extracted(&res);
                                }
                            }
                            services::autostart::schedule_autostart();
                            services::watchdog::schedule_watchdog();
                            // 9/24: 邮件扫描器单独等邮件组件, 不再跟核心服务绑在一起
                            // (见 hermes_install::hermes_runtime_ready)。探针要起两个进程,
                            // 30 秒看一次就够。
                            let email_app = runtime_services_app.clone();
                            tauri::async_runtime::spawn(async move {
                                let mut email_waited = 0u64;
                                loop {
                                    let ready = tauri::async_runtime::spawn_blocking(
                                        commands::hermes_install::email_components_ready,
                                    )
                                    .await
                                    .unwrap_or(false);
                                    if ready {
                                        services::email_scheduler::schedule_email_scheduler(email_app);
                                        break;
                                    }
                                    if email_waited % 300 == 0 {
                                        log::warn!("邮件组件未就绪, 邮件扫描器暂不启动 ({email_waited}s)");
                                    }
                                    tokio::time::sleep(std::time::Duration::from_secs(30)).await;
                                    email_waited += 30;
                                }
                            });
                            break;
                        }
                        if waited_secs == 0 {
                            log::info!("本地服务等待 Hermes bootstrap 完成");
                        } else if waited_secs % 30 == 0 {
                            log::info!("本地服务仍在等待 Hermes bootstrap（{waited_secs}s）");
                        }
                        tokio::time::sleep(std::time::Duration::from_secs(2)).await;
                        waited_secs += 2;
                    }
                });
            } else {
                services::autostart::schedule_autostart();
                services::watchdog::schedule_watchdog();
                services::email_scheduler::schedule_email_scheduler(runtime_services_app);
            }

            #[cfg(not(any(
                target_os = "macos",
                target_os = "linux",
                target_os = "windows"
            )))]
            {
                services::autostart::schedule_autostart();
                services::watchdog::schedule_watchdog();
                services::email_scheduler::schedule_email_scheduler(runtime_services_app);
            }

            // P3.3.19 C Phase 4 (6/11): jsonl → state.db 一次性 migration. flag
            // ~/.catfish/migration_v1_done 存在跳过. fire-and-forget 后台跑,
            // 不阻塞 UI. 量级估 < 300ms (8 file / 40KB). log 完成报告给员工排错.
            // 用 std::thread (sync rusqlite) 而非 tokio::spawn —
            // setup hook 不在 tokio runtime context, tokio::spawn 当场 panic.
            std::thread::spawn(|| {
                match commands::task_chat_migration::run_migration() {
                    Ok(report) => {
                        if report.already_done {
                            log::info!("[migration v1] 已 done, 跳过 (~/.catfish/migration_v1_done 存在)");
                        } else {
                            log::info!(
                                "[migration v1] 完成: scanned={} sessions={} msgs={} skipped={} failed={} elapsed={}ms",
                                report.jsonl_files_scanned,
                                report.sessions_created,
                                report.messages_imported,
                                report.skipped_already_exists,
                                report.failed_files.len(),
                                report.elapsed_ms,
                            );
                            for f in &report.failed_files {
                                log::warn!("[migration v1] failed: {f}");
                            }
                        }
                    }
                    Err(e) => log::warn!("[migration v1] 跑挂 (不阻塞启动): {e}"),
                }
            });

            // 11/3 数据外发记录: 上次关掉前还在等回复的外发, 以「没收到回应」落账 (transparent_log_pending.rs)
            commands::transparent_log_pending::finalize_from_previous_run();

            // 10/25 数据外发记录: 按本机设的保留期清 (以前从没调过, 攒了 42 万条), 再看有没有要按新打码规则
            // 统一脱敏的旧记录 (transparent_log_redact.rs)。启动一次、10 分钟后一次 (补上 hermes 重启前旧插件
            // 写的), 之后每 6 小时
            std::thread::spawn(|| {
                for round in 0u64.. {
                    match commands::transparent_log_store::gc_blocking() {
                        Ok(n) if n > 0 => log::info!("[transparent_log] 过了保留期, 清掉 {n} 条"),
                        Ok(_) => {}
                        Err(e) => log::warn!("[transparent_log] 清理失败: {e}"),
                    }
                    match commands::transparent_log_redact::redact_existing_blocking() {
                        Ok(Some(msg)) => log::warn!("[transparent_log] {msg}"),
                        Ok(None) => {}
                        Err(e) => log::error!("[transparent_log] 统一脱敏没做: {e}"),
                    }
                    let wait = if round == 0 { 600 } else { 6 * 3600 };
                    std::thread::sleep(std::time::Duration::from_secs(wait));
                }
            });

            // P3.3.52 (6/12 林舟): decisions.jsonl pre-chain 迁移. 一次性, 不阻塞启动.
            // 林舟 6/12 拍板 A 方案: 历史数据不参与 hash chain, 整体 rename .pre-chain.bak.
            // 判定条件: ~/.catfish/decisions.jsonl 存在 + decisions.jsonl.chain.json 不存在.
            std::thread::spawn(|| {
                let Ok(home) = crate::util::paths::home_env() else {
                    log::warn!("[decisions migration] HOME 未设, 跳过");
                    return;
                };
                let dir = std::path::PathBuf::from(home).join(".catfish");
                let jsonl = dir.join("decisions.jsonl");
                let chain = dir.join("decisions.jsonl.chain.json");
                if !jsonl.exists() {
                    log::info!("[decisions migration] decisions.jsonl 不存在, 跳过");
                    return;
                }
                if chain.exists() {
                    log::info!("[decisions migration] chain.json 已存在, 跳过 (已迁移过或 fresh start)");
                    return;
                }
                let nanos = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs())
                    .unwrap_or(0);
                let bak = dir.join(format!("decisions.jsonl.pre-chain.bak.{nanos}"));
                match std::fs::rename(&jsonl, &bak) {
                    Ok(_) => log::info!(
                        "[decisions migration] {} → {} (P3.3.52 A 方案, 历史不参与 chain)",
                        jsonl.display(), bak.display(),
                    ),
                    Err(e) => log::warn!(
                        "[decisions migration] rename 失败 (不阻塞启动): {e}",
                    ),
                }
            });

            // 8/4: 定时蒸馏。以前那句"由 hermes plugin 自动每 24h 跑"是空的 ——
            // catfish-memory 根本没被 hermes 加载 (config.yaml plugins.enabled
            // 里没有它), 蒸馏只在员工点按钮时以 dream_cli.py 子进程形态跑过。
            // 详见 services/distill_scheduler.rs 顶部。
            services::distill_scheduler::schedule_distill(app.handle().clone());
            // 10/22 P1: 今天日程落盘给 hermes 插件 (主聊天的「此刻」块), 见 services/situation_snapshot.rs
            services::situation_snapshot::schedule_calendar_snapshot();
            // 11/14 装的共享内容定时查新版 / 撤回 (撤回的技能 / 专家本机停用), 见 services/shared_check.rs
            services::shared_check::schedule_shared_check();

            Ok(())
        })
        .invoke_handler(commands::invoke_handler::handler())
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            // 五一 sprint 5/5: dock 单击 / 主菜单"激活"鲶鱼时, 把隐藏窗口拉回来.
            //
            // 背景: 浮窗 UX 下 Cmd+Shift+Space 会调 window.hide(), 之后用户
            // 点 dock 上的鲶鱼图标默认不会重开 (Tauri 不暴露默认 reopen 行为).
            // macOS NSApplicationDelegate applicationShouldHandleReopen 会派发
            // tauri::RunEvent::Reopen, 这里接住, has_visible_windows=false 时
            // 把主窗口拽出来 + 抢焦.
            //
            // 注: RunEvent::Reopen 只 macOS 有, Linux/Win 没这个变体, 故 cfg = macos.
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Reopen { has_visible_windows, .. } = event {
                if !has_visible_windows {
                    use tauri::Manager;
                    if let Some(window) = app_handle.get_webview_window("main") {
                        let _ = window.unminimize();
                        let _ = window.show();
                        let _ = window.set_focus();
                    }
                }
            }
            #[cfg(not(target_os = "macos"))]
            {
                let _ = (app_handle, event);
            }
        });
}
