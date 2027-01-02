//! 内部服务管理 —— 不暴露给前端。
//!
//! 凡是涉及子进程生命周期、跨平台路径解析这类"基础设施"代码都进这里，
//! commands/ 调它，前端不能直接 invoke。

pub mod agent_prefs;
pub mod device_id; // 10/31: 本机设备号 (换机迁移后分清新旧两台的外发记录锚点)
#[cfg(any(windows, test))]
pub mod windows_lifecycle;
// 9/23: mac 也用它判断附加组件是不是本安装包的版本 (hermes_install_steps::addon_current)
pub mod addon_fingerprint;
pub mod gateway_ops; // 11/3: Companion 发起的网关启停排队, 互不打架
pub mod autostart_deps; // 运行时依赖自检 (8/15 从 autostart 切出)
#[cfg(any(target_os = "macos", target_os = "windows"))]
pub mod meeting_recorder; // 10/1: 进程内录音 (cpal), 取代 speech.rs 的 ffmpeg 录音
#[cfg(any(target_os = "macos", target_os = "windows"))]
pub mod meeting_sysaudio; // 11/11: 线上会议录电脑放出来的声音 (macOS catfish-audiotap / Windows WASAPI 回环)
pub mod meeting_asr;   // 10/1: 会议组件包安装 + 调转写脚本 (离线)
pub mod meeting_asr_hq; // 11/17: 高精度转写组件 (Qwen3-ASR, 员工自己选装)
pub mod meeting_live;  // 11/15: 会中实时转写进程 (会中小鲶)
pub mod meeting_store; // 10/1: ~/.catfish/meetings/<id>/ 的 meta / 目录
pub mod meeting_templates; // 10/3: 会议纪要自定义模版 ~/.catfish/meeting-templates/
pub mod meeting_audio; // 10/1: 会议录音纯逻辑 (分片 WAV / 防崩 / 设备挑选), 不依赖 cpal
pub mod components; // 10/1: 可选大组件从中央 /components/ 按需下载 (docs/MEETING-MINUTES-PLAN.md §4)
pub mod autostart_mcp;  // hermes config 自愈 + 其测试 (8/15 切出)
pub mod autostart;
pub mod catfish_paths;
pub mod chrome_runtime;
pub mod browser_paths;
#[cfg(any(windows, test))]
pub mod email_runtime;
#[cfg(debug_assertions)] // 12/26: 正式包没有 Codex, 也就没有这个开关
pub mod codex_gate;       // 8/8: Codex 后端总开关 (旁路能力, 默认关 — 见该文件头)
pub mod curator_config;
pub mod memory_provider_config;
pub mod tool_loop_config; // 9/2: Companion 默认启用 Hermes 每轮工具循环硬停止
pub mod curator_state;
pub mod email_config;     // BL-COMPANION-EMAIL-YAML-CONFIG (5/18)
pub mod email_classify_parse; // 分诊 LLM 输出解析 (8/21, 纯函数独立可测)
pub mod email_llm;    // 评级 LLM 调用 (8/15 从 email_scheduler 切出)
pub mod email_notify; // 前端事件 + 系统通知 (8/15 切出)
pub mod email_own_domains; // 10/31: 员工自己的邮箱域, 钓鱼复审判「本单位 / 外部」
pub mod email_state;  // 评级缓存 / push 历史 / 落盘 (8/15 切出)
pub mod email_types;  // EmailItem + Urgency (8/15 切出, 是其余几层的地基)
pub mod email_scheduler;  // BL-COMPANION-EMAIL-DIGEST-STEP2 (5/18)
pub mod shared_check;     // 11/14: 装的共享内容 (技能 / 专家包 / 知识页) 定时查新版 / 撤回
pub mod email_archive;    // 9/27: IMAP 后台归档 + 保留策略, 每 10 分钟一轮
pub mod embed_socket;     // 10/23: 本机向量通道, 鲶鱼的记忆插件借 Companion 的模型算向量
pub mod embed_cache_meta; // 8/14: 向量缓存的身份记账 (中央换模型 → 自动重建)
pub mod embedding;        // P3.5.4.1 (6/16 林舟): 公共 BGE-M3 ONNX, 给 advisor + wiki 共享同一 model session
pub mod embedding_config; // P3.5.15 (6/16 林舟): embedding provider yaml 配置 (本机/远程切换 + 参数可调)
// 两个 provider 各自一个文件 (8/14: embedding.rs 到 890 行, 越过 800 红线)
#[cfg(local_embedding)] // aarch64 或 Windows x64 (build.rs 发的 cfg, 跟 Cargo.toml 的 ort target 表一致)
pub mod embedding_local;
pub mod embed_model;      // 10/6: 向量模型组件包 (BGE-M3) 从中央下载后的本机安装, 跟 meeting_asr 同链
pub mod embedding_remote;
pub mod desktop_notify;  // 9/23: 系统通知三平台一个入口 (原来只有 macOS)
pub mod dictation_hq; // 1.3.65: 聊天框 🎤 常驻的高精度转写
pub mod speech_pack;  // 1.3.64: 随包的小语音模型 (聊天框语音输入 + 微信语音)
pub mod edge_runtime;  // 9/23: tool-bridge / local-search 从安装包解到 ~/.catfish/edge-runtime
pub mod endpoints;
pub mod phishing_llm; // LLM batch 复审 (8/15 从 phishing_scan 切出)
pub mod phishing_marks; // 11/07: 员工标注「不是钓鱼 / 这是钓鱼」(按发件地址), 改结果 + 给模型当参考
pub mod phishing_rules; // 5 个工具 + 5 个 scan_* 纯函数 (8/15 从 phishing_scan 切出)
pub mod phishing_scan;    // P3.3.58 (6/12 林舟): 钓鱼邮件 deterministic 规则集 + audit chain 留档
pub mod phishing_config;  // P3.3.65 (6/13 林舟): 钓鱼规则可配置 yaml + 政企域名白名单
pub mod political_scan;   // P3.3.53 (6/13 林舟): 政治敏感规则引擎 + audit chain 留档 (默认关)
pub mod political_config; // P3.3.53 (6/13 林舟): 政治敏感规则配置 — yaml 段, 集团信安/党办下发
pub mod hermes_api_config;
pub mod hermes_probe; // 10/29: 服务状态 Hermes 行 —— /health/detailed 就绪检查 + 未运行时给上次失败原因 // BL-COMPANION-HERMES-API-CONFIG (5/19, Phase 2-2A)
pub mod hermes_tools_freshness; // 11/4: 鲶鱼工具代码变了重启一次 hermes, 小鲶才拿得到新工具 / 新参数
pub mod hermes_idle; // 10/27: 重启 hermes 网关前先等手头的回答写完 (Windows 的 restart 是先停再起, 只给 30 秒)
pub mod hermes_compression; // BL-HERMES-CTX-CAP (10/6): 压缩绝对 token 上限, 防 400K 上下文把模型工具调用拖垮
pub mod hermes_language; // 10/13: hermes 界面语言 display.language=zh, 微信里的固定提示变中文
pub mod hermes_gateway_route; // 10/14 hermes v0.22: model 改 provider custom + key_env, 员工令牌另存文件
pub mod hermes_skills_default; // 10/22: 员工机默认停用 hermes 自带的办公无关技能 (每台只停一次, 技能库「高级」里能启用)
pub mod hermes_policy_config; // 10/14 hermes v0.22: 关自动删会话 / 外部登录接管 / 懒安装 / 连接器, 插件授权, 轮数上限, smart 审批规则
pub mod hermes_jwt_sync;   // BL-HERMES-JWT-SYNC (7/19 Task #15): JWT auto-sync hermes 3 处
pub mod hermes_profile_sync; // 命名 Profile 同步 JWT/service token/gateway URL
pub mod oauth_config; // OIDC 配置来源 (8/15 从 oauth 切出)
pub mod oauth_issuer; // 中央地址变更检测 (10/9)
pub mod oauth_store;  // ⚠ 凭证落盘 —— 改这里前先看文件头 (8/15 切出)
pub mod oauth_token;  // 换 token + id_token 解码 (8/15 切出)
pub mod oauth;
pub mod distill_scheduler;
pub mod situation_snapshot; // 10/22 P1: 「此刻」快照 (今天日程 / 未读邮件) 给 catfish-memory prefetch 读
pub mod picker_config;    // P3.5.28 (6/17 林舟): chat picker 选的 model 桥给 background task
pub mod process;
pub(crate) mod tar_pick; // 12/29: 从 tar.gz 里只取几个目录, bsdtar / GNU tar 两种写法在这一处
pub mod upstream_error_guard; // 8/8: 上游把错误当正文返 (HTTP 200 + 错误文本) 的识别 + 冷却
pub mod rooms_db_key;  // 11/6: 同事群聊本机库的 SQLCipher 密钥 (系统钥匙串, 随群聊 / 派任务 RPC 带给 tool-bridge)
pub mod tool_bridge_rpc;  // P3.5.45 (6/20 林舟): tool-bridge sock NDJSON RPC 公共 helper, 会议纪要等 callers 复用
pub mod watchdog;
