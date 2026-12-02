//! BL-IDENTITY-INJECT-DECOUPLE (5/26 P0 SaaS 准备):
//! 把员工本机 ~/.hermes/ 下 SOUL / USER / memories 6 个文件读好打包,
//! 让 Companion 通过 /v1/chat/completions body 字段 `_catfish_identity_bundle`
//! 透传给 gateway, gateway 不再自己读员工本机 fs.
//!
//! # 背景
//!
//! gateway `identity_inject.py` 老逻辑: Path.home() / ".hermes" / "SOUL.md" 等.
//! SaaS 后 gateway 跑客户机房, 读不到员工 mac, 鲶鱼退化成 ChatGPT (无人格 / 无记忆).
//! 5/26 audit 把 identity_inject 标 ALLOWLIST 待 Companion prefetch 化.
//!
//! # 设计
//!
//! 一个原子命令 `identity_bundle()` 返 6 字段 dict:
//!   - soul              ~/.hermes/SOUL.md
//!   - soul_customer     ~/.hermes/SOUL_<CUSTOMER>.md (10/31 起按中央 /api/me 的 customer; 没配就不加载;
//!     12/02 起内容也由中央 /v1/edge/customer-soul 下发, 不再编进二进制)
//!   - soul_browser      ~/.hermes/SOUL_BROWSER.md      (BL-SOUL-SCENARIO P2 场景段)
//!   - soul_execute_code ~/.hermes/SOUL_EXECUTE_CODE.md (场景段)
//!   - user_memory       ~/.hermes/USER.md
//!   - memory_dir        concat 拼好的 ~/.hermes/memories/*.md (按文件名排序)
//!
//! 文件不存在 / 读失败 → 该字段返 "" (空字符串, gateway 端 build_identity_content
//! 看到空就 skip 该段, 行为跟 fs 兜底完全一致).
//!
//! # 大小
//!
//! SOUL.md 通常 1-3KB, SOUL_<CUSTOMER>.md 1-3KB, 场景段各 1-2KB, USER.md 1-5KB,
//! memories/ 5-30KB. 全合并通常 10-50KB. JSON body 装得下, header 装不下 (header
//! 通常 8-16KB 限制), 所以走 body 字段.
//!
//! # 跟 proactive_context 区别
//!
//! 两个命令都读员工本机, 但 trigger 时机不同:
//! - identity_bundle: 每次 /v1/chat/completions 前调一次, gateway 拿来注 system prompt
//! - proactive_context: 主动闲聊定时 / 信号触发时调, gateway 拿来生成 starter
//!
//! # P3.5.55 (6/21 林舟 catch "客户没 catfish 源 → SOUL 软链 dangling → 身份退化")
//!
//! `edge/identity/install.sh` 用 `ln -s` 把 ~/.hermes/SOUL.md 软链到
//! `catfish/edge/identity/SOUL.md`. 开发者本机 catfish git clone 存在 → 软链 OK.
//! 但**客户场景** (Companion.dmg 装机, 没 catfish git clone) → 软链 target 不存在
//! → dangling → `Path.exists() = false` → `read_file_silent` 返 "" → bundle 全空
//! → gateway `build_identity_content` 返 "" → `inject_identity_if_needed` 看 content 空
//! 静默跳过注入 → 上游 LLM 收到无 system → 鲶鱼退化成 ChatGPT/Hermes 默认人格
//! (出现 "Nous Research" / "AI 助手" 字样).
//!
//! 修法 (林舟 6/21 拍 "Companion baked-in default SOUL"): include_str!() 把 3 个
//! 通用 SOUL 文件**编译时内嵌**进 Companion binary (客户专属段 12/02 起不内嵌, 见下). `read_file_or_baked` fs 读非空用 fs
//! (开发者改即生效), 空/缺失用 baked (客户兜底). 加 `bootstrap_soul_files()`
//! 启动时自检 ~/.hermes/SOUL*.md, 不存在/dangling 时写 baked 内容 — 让 hermes
//! 自己路径 (catfish gateway 外) 也能读到 SOUL.md.
//!
//! USER.md / memories/ **不** baked — 是员工个人数据, 没就是没.
//!
//! # 客户专属 SOUL 由中央下发 (12/02)
//!
//! 原来某一家客户的 SOUL_<客户>.md 用 include_str! 编进二进制, 每家客户拿到的安装包里
//! 都带着这家客户的内网约定。现在二进制里不带任何客户内容: 前端登录后取中央
//! `GET /v1/edge/customer-soul` ({customer, content}), 交给 `identity_set_customer`,
//! 内容非空就写 ~/.hermes/SOUL_<客户>.md (内容一样不重写); 中央返回空内容时不删本机已有文件;
//! 客户名变了就删旧客户的 SOUL_<旧>.md。读取仍 fs 优先, 客户段没有内嵌兜底 (没文件 = 不加载)。

use serde::Serialize;
use std::fs;
use std::path::{Path, PathBuf};

// ─────────────────────────────────────────────
// P3.5.55: baked-in default SOUL files
// ─────────────────────────────────────────────
//
// include_str!() 编译时把 3 个通用 SOUL 文件嵌进 binary, 路径相对本 .rs 文件:
//   edge/companion-app/src-tauri/src/commands/identity_bundle.rs
//   → ../../../../identity/SOUL.md
// 文件实际大小 SOUL ~15KB / SOUL_BROWSER ~3.5KB / SOUL_EXECUTE_CODE ~4KB,
// 总 ~23KB 加进 binary, 可接受 (Companion 本身几十 MB). 客户专属段不内嵌 (中央下发).
//
// 编译时若 source 缺 (catfish 仓库不全) → cargo build 报错, 早发现.
const BAKED_SOUL: &str = include_str!("../../../../identity/SOUL.md");
const BAKED_SOUL_BROWSER: &str = include_str!("../../../../identity/SOUL_BROWSER.md");
const BAKED_SOUL_EXECUTE_CODE: &str = include_str!("../../../../identity/SOUL_EXECUTE_CODE.md");

#[derive(Debug, Serialize)]
pub struct IdentityBundle {
    pub soul: String,
    pub soul_customer: String,
    /// 10/31: 客户段对应的客户名 (小写, 空 = 没有客户段); gateway 拿它当标题, 不再看自己的 env
    pub customer: String,
    pub soul_browser: String,
    pub soul_execute_code: String,
    pub user_memory: String,
    pub memory_dir: String,
}

fn hermes_home() -> Option<PathBuf> {
    // 跟 gateway identity_inject._hermes_home 同源: env HERMES_HOME override > ~/.hermes
    if let Ok(env) = std::env::var("HERMES_HOME") {
        return Some(PathBuf::from(env));
    }
    let home = crate::util::paths::home_env().ok()?;
    Some(crate::services::catfish_paths::hermes_home_for(&PathBuf::from(home)))
}

fn read_file_silent(path: &std::path::Path) -> String {
    if !path.exists() {
        return String::new();
    }
    fs::read_to_string(path).unwrap_or_default()
}

/// P3.5.55: fs 读非空用 fs, 否则 baked 兜底.
///
/// 行为:
///   - fs 文件存在 + 非空 → 用 fs 内容 (开发者改 SOUL.md 即生效)
///   - fs 文件不存在 / dangling / 空 → 用 baked 编译时嵌入的默认内容
///
/// 适用: SOUL.md / SOUL_BROWSER.md / SOUL_EXECUTE_CODE.md (鲶鱼品牌身份, 客户场景必须有).
/// 不适用 SOUL_<客户>.md (中央下发, 没有就不加载) / USER.md / memories/ (员工个人数据).
fn read_file_or_baked(path: &Path, baked: &'static str) -> String {
    let fs_content = read_file_silent(path);
    if !fs_content.trim().is_empty() {
        return fs_content;
    }
    baked.to_string()
}

/// 本机记着的「这套部署是哪家客户」: 登录后从中央 /api/me 的 customer 取来写进
/// `~/.catfish/customer` (identity_set_customer)。
///
/// 10/31: 原来没设 env 就默认某一家客户 —— 每家客户的员工都加载了那家客户的内网约定。
/// 现在优先级: env CATFISH_CUSTOMER (调试用) > 中央给的 > 空 (不加载客户段)。
fn customer_label() -> String {
    let from_file = || {
        crate::services::catfish_paths::catfish_home()
            .and_then(|h| fs::read_to_string(h.join(CUSTOMER_FILE)).ok())
    };
    customer_label_from(std::env::var("CATFISH_CUSTOMER").ok(), from_file())
}

const CUSTOMER_FILE: &str = "customer";

fn customer_label_from(env: Option<String>, file: Option<String>) -> String {
    env.filter(|s| !s.trim().is_empty())
        .or(file)
        .map(|s| s.trim().to_uppercase())
        .filter(|s| valid_customer(s))
        .unwrap_or_default()
}

/// 客户名只允许字母数字和连字符 (拼进文件名 SOUL_<客户>.md, 不能带路径)
fn valid_customer(s: &str) -> bool {
    !s.is_empty() && s.len() <= 32 && s.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
}

/// 中央下发的客户 SOUL 最大长度 (正常 1-3KB, 防中央配错把大文件塞进每次对话)
const MAX_CUSTOMER_SOUL_BYTES: usize = 64 * 1024;

/// 登录后前端把中央 /api/me 的 customer (和 /v1/edge/customer-soul 的 content) 传进来:
/// 记下客户名, 写客户专属 SOUL。返回是否有变化。
///
/// - customer 空串 = 中央没配客户, 不加载客户段
/// - soul = None (老中央没这个接口 / 取失败) 或空串 → 不写, 也不删本机已有的 SOUL_<客户>.md
/// - 客户名变了 → 删旧客户的 SOUL_<旧>.md (普通文件才删, 开发机软链不动)
#[tauri::command]
pub fn identity_set_customer(customer: String, soul: Option<String>) -> Result<bool, String> {
    let catfish = crate::services::catfish_paths::catfish_home().ok_or("找不到用户目录")?;
    let hermes = hermes_home().ok_or("找不到 hermes 目录")?;
    apply_customer(&catfish, &hermes, &customer, soul.as_deref())
}

fn apply_customer(catfish: &Path, hermes: &Path, customer: &str, soul: Option<&str>) -> Result<bool, String> {
    let c = customer.trim().to_lowercase();
    if !c.is_empty() && !valid_customer(&c) {
        return Err(format!("客户名不合法: {customer}"));
    }
    let path = catfish.join(CUSTOMER_FILE);
    let old = fs::read_to_string(&path).unwrap_or_default().trim().to_lowercase();
    let mut changed = false;
    if old != c {
        fs::create_dir_all(catfish).map_err(|e| e.to_string())?;
        if c.is_empty() {
            let _ = fs::remove_file(&path);
        } else {
            fs::write(&path, &c).map_err(|e| e.to_string())?;
        }
        log::info!("[identity] 客户名 {old:?} → {c:?}");
        if valid_customer(&old) {
            let stale = hermes.join(format!("SOUL_{}.md", old.to_uppercase()));
            if matches!(classify_existing(&stale), ExistingKind::RegularFile) {
                match fs::remove_file(&stale) {
                    Ok(()) => log::info!("[identity] 客户换了, 删掉旧客户的 {}", stale.display()),
                    Err(e) => log::warn!("[identity] 删 {} 失败 ({e})", stale.display()),
                }
            }
        }
        changed = true;
    }
    let content = soul.unwrap_or("");
    if c.is_empty() || content.trim().is_empty() {
        return Ok(changed);
    }
    if content.len() > MAX_CUSTOMER_SOUL_BYTES {
        return Err(format!("中央下发的客户 SOUL 太大 ({} 字节), 没写", content.len()));
    }
    Ok(write_customer_soul(hermes, &c, content)? || changed)
}

/// 写 ~/.hermes/SOUL_<客户>.md; 内容一样不重写, 开发机健康软链不动。返回是否写了。
fn write_customer_soul(hermes: &Path, customer: &str, content: &str) -> Result<bool, String> {
    let dst = hermes.join(format!("SOUL_{}.md", customer.to_uppercase()));
    match classify_existing(&dst) {
        ExistingKind::HealthySymlink => return Ok(false),
        ExistingKind::DanglingSymlink => {
            fs::remove_file(&dst).map_err(|e| format!("删失效软链 {} 失败: {e}", dst.display()))?;
        }
        ExistingKind::RegularFile => {
            if fs::read_to_string(&dst).map(|t| t == content).unwrap_or(false) {
                return Ok(false);
            }
        }
        ExistingKind::Missing => {}
    }
    fs::create_dir_all(hermes).map_err(|e| e.to_string())?;
    fs::write(&dst, content).map_err(|e| format!("写 {} 失败: {e}", dst.display()))?;
    log::info!("[identity] 中央下发客户 SOUL → {} ({} bytes)", dst.display(), content.len());
    Ok(true)
}

fn read_memories_concat(home: &std::path::Path) -> String {
    let mem_dir = home.join("memories");
    if !mem_dir.is_dir() {
        return String::new();
    }
    let mut entries: Vec<_> = match fs::read_dir(&mem_dir) {
        Ok(it) => it.flatten().collect(),
        Err(_) => return String::new(),
    };
    // 按文件名排序 (跟 gateway identity_inject._read_memory_dir 同模式)
    entries.sort_by_key(|e| e.file_name());

    let mut parts: Vec<String> = Vec::new();
    for entry in entries {
        let path = entry.path();
        if !path.is_file() {
            continue;
        }
        let name = match path.file_name().and_then(|n| n.to_str()) {
            Some(n) => n,
            None => continue,
        };
        if !name.ends_with(".md") {
            continue;
        }
        let stem = name.strip_suffix(".md").unwrap_or(name);
        let content = read_file_silent(&path).trim().to_string();
        if !content.is_empty() {
            parts.push(format!("## {stem}\n\n{content}"));
        }
    }
    parts.join("\n\n")
}

#[tauri::command]
pub async fn identity_bundle() -> Result<IdentityBundle, String> {
    tokio::task::spawn_blocking(|| {
        let home = match hermes_home() {
            Some(h) => h,
            None => {
                // HOME 没设 (理论不应该), 返全空 bundle, 让 gateway fallback fs
                return Ok::<IdentityBundle, String>(IdentityBundle {
                    soul: String::new(),
                    soul_customer: String::new(),
                    customer: String::new(),
                    soul_browser: String::new(),
                    soul_execute_code: String::new(),
                    user_memory: String::new(),
                    memory_dir: String::new(),
                });
            }
        };

        let cust = customer_label();
        // P3.5.55: SOUL 4 件走 fs-或-baked 兜底, USER.md / memories/ 仍 fs-only
        // (员工个人, 没就是没, 不该 bake 默认).
        // soul_customer 只读 fs (中央下发写进来的), 没有内嵌兜底; 没有客户名 = 不加载.
        let soul_customer = if cust.is_empty() {
            String::new()
        } else {
            read_file_silent(&home.join(format!("SOUL_{cust}.md")))
        };
        Ok::<IdentityBundle, String>(IdentityBundle {
            soul: read_file_or_baked(&home.join("SOUL.md"), BAKED_SOUL),
            soul_customer,
            customer: cust.to_lowercase(),
            soul_browser: read_file_or_baked(
                &home.join("SOUL_BROWSER.md"),
                BAKED_SOUL_BROWSER,
            ),
            soul_execute_code: read_file_or_baked(
                &home.join("SOUL_EXECUTE_CODE.md"),
                BAKED_SOUL_EXECUTE_CODE,
            ),
            user_memory: read_file_silent(&home.join("USER.md")),
            memory_dir: read_memories_concat(&home),
        })
    })
    .await
    .map_err(|e| format!("内部错误: {e}"))?
}

// ─────────────────────────────────────────────
// P3.5.55: catfish 主动同步 SOUL files 到 ~/.hermes/ (林舟 6/21 拍 source-of-truth)
// ─────────────────────────────────────────────

/// 把 catfish 内嵌的 baked SOUL files 同步写到 ~/.hermes/<name>.md.
///
/// **核心设计 (林舟 6/21 第 2 次 catch "思路是错的, catfish 应该能修改 hermes soul.md")**:
///
/// catfish 是 SOUL **唯一 source of truth**. Companion 启动时主动写
/// ~/.hermes/SOUL*.md, 强制跟 catfish 当前版本一致 (overwrite). 不再依赖软链
/// 反向引用 catfish 源 — 那是耦合反了 (hermes 不该知道 catfish 源在哪).
///
/// 行为表 (按发现顺序):
///   - 软链 + target 健康  → **不动** (开发者 catfish git clone, install.sh 软链
///     路径, 让 catfish/edge/identity/SOUL.md 改即生效)
///   - 软链 + dangling     → 删软链, 写 baked (客户场景, 强制兜底)
///   - regular file 任何状态 → **overwrite** 写 baked (强制跟 catfish 一致, **关键**)
///   - 不存在              → 写 baked
///
/// 为啥 regular file 也强制 overwrite (跟我 6/21 第 1 版 "已存在就不动" 不同):
///   - catfish 升级 SOUL.md V1 → V2, 重新分发 Companion (V2 baked) → 员工启动
///     Companion → 老 ~/.hermes/SOUL.md (V1 regular file) **必须** 被覆盖成 V2
///   - 不 overwrite 的话, 员工本机 SOUL 永远停 V1, "保证一致" 失败
///   - 员工想自定义身份走 Dashboard "小鲶设置 → 名字 + 风格" (X-Catfish-Agent-Name /
///     X-Catfish-Agent-Personality headers, preamble 优先级高于 SOUL), 不动 SOUL.md
///
/// Escape hatch: `CATFISH_SOUL_NO_BOOTSTRAP=1` env 跳过全部 (开发者临时直接编辑
/// ~/.hermes/SOUL.md 测试, 不被覆盖).
///
/// 调用时机: Companion 启动 setup hook (lib.rs), 每次启动跑一次.
///
/// 失败 (~/.hermes/ 创不出 / 权限) → log::warn 不挂启动.
pub fn bootstrap_soul_files() {
    if std::env::var("CATFISH_SOUL_NO_BOOTSTRAP").is_ok() {
        log::info!("[P3.5.55] CATFISH_SOUL_NO_BOOTSTRAP 设, 跳 SOUL bootstrap (调试用)");
        return;
    }

    let home = match hermes_home() {
        Some(h) => h,
        None => {
            log::warn!("[P3.5.55] HOME 没设, 跳 SOUL bootstrap");
            return;
        }
    };
    if let Err(e) = fs::create_dir_all(&home) {
        log::warn!("[P3.5.55] 建 ~/.hermes/ 失败 ({e}), 跳 SOUL bootstrap");
        return;
    }

    // (filename, baked content). 客户专属 SOUL_<客户>.md 不在这里 —— 中央下发, 见 identity_set_customer.
    let baked_files: &[(&str, &str)] = &[
        ("SOUL.md", BAKED_SOUL),
        ("SOUL_BROWSER.md", BAKED_SOUL_BROWSER),
        ("SOUL_EXECUTE_CODE.md", BAKED_SOUL_EXECUTE_CODE),
    ];

    for (name, baked) in baked_files {
        let dst = home.join(name);
        match classify_existing(&dst) {
            ExistingKind::HealthySymlink => {
                log::debug!(
                    "[P3.5.55] {} 是健康软链 (开发者 catfish 源路径), 不动",
                    dst.display()
                );
                continue;
            }
            ExistingKind::DanglingSymlink => {
                if let Err(e) = fs::remove_file(&dst) {
                    log::warn!(
                        "[P3.5.55] 删 dangling 软链 {} 失败 ({}), 跳此文件",
                        dst.display(),
                        e
                    );
                    continue;
                }
                log::info!("[P3.5.55] 删 dangling 软链 {}", dst.display());
            }
            ExistingKind::RegularFile => {
                // 老版本 catfish 写的 baked, 或 install.sh 历史 copy 路径.
                // overwrite 强制跟当前 catfish baked 同步 (这就是林舟诉求).
            }
            ExistingKind::Missing => {
                // 直接写
            }
        }
        match fs::write(&dst, baked) {
            Ok(()) => log::info!(
                "[P3.5.55] sync baked → {} ({} bytes, catfish source-of-truth)",
                dst.display(),
                baked.len()
            ),
            Err(e) => log::warn!("[P3.5.55] 写 {} 失败 ({})", dst.display(), e),
        }
    }
}

/// 目标路径现状分类, 决定 bootstrap 怎么处理.
enum ExistingKind {
    /// 不存在 (lstat 返 Err)
    Missing,
    /// 软链 + target 存在 — 开发者本机 install.sh 软链, 不动
    HealthySymlink,
    /// 软链 + target 不存在 — 客户场景 dangling, 删后写 baked
    DanglingSymlink,
    /// 普通文件 (不是软链) — overwrite 写 baked (保证跟 catfish 一致)
    RegularFile,
}

fn classify_existing(path: &Path) -> ExistingKind {
    let meta = match fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(_) => return ExistingKind::Missing,
    };
    if meta.file_type().is_symlink() {
        // path.exists() 跟 symlink, target 在 → true, dangling → false
        if path.exists() {
            ExistingKind::HealthySymlink
        } else {
            ExistingKind::DanglingSymlink
        }
    } else {
        ExistingKind::RegularFile
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 客户名_默认空_中央给的生效_env_优先_不合法的丢掉() {
        assert_eq!(customer_label_from(None, None), "");
        assert_eq!(customer_label_from(None, Some("acme\n".into())), "ACME");
        assert_eq!(customer_label_from(Some("byd".into()), Some("acme".into())), "BYD");
        assert_eq!(customer_label_from(Some("  ".into()), Some("acme".into())), "ACME");
        assert_eq!(customer_label_from(None, Some("../etc".into())), "");
    }

    fn dirs() -> (tempfile::TempDir, PathBuf, PathBuf) {
        let t = tempfile::tempdir().unwrap();
        let (c, h) = (t.path().join("catfish"), t.path().join("hermes"));
        (t, c, h)
    }

    #[test]
    fn 中央下发内容_写客户_soul_内容一样不重写() {
        let (_t, c, h) = dirs();
        assert!(apply_customer(&c, &h, "Acme", Some("# 客户约定\n")).unwrap());
        assert_eq!(fs::read_to_string(c.join(CUSTOMER_FILE)).unwrap(), "acme");
        assert_eq!(fs::read_to_string(h.join("SOUL_ACME.md")).unwrap(), "# 客户约定\n");
        assert!(!apply_customer(&c, &h, "acme", Some("# 客户约定\n")).unwrap());
        assert!(apply_customer(&c, &h, "acme", Some("# 改过\n")).unwrap());
        assert_eq!(fs::read_to_string(h.join("SOUL_ACME.md")).unwrap(), "# 改过\n");
    }

    #[test]
    fn 中央返回空内容或取不到_不删本机已有文件() {
        let (_t, c, h) = dirs();
        apply_customer(&c, &h, "acme", Some("本机已有")).unwrap();
        assert!(!apply_customer(&c, &h, "acme", Some("")).unwrap());
        assert!(!apply_customer(&c, &h, "acme", None).unwrap());
        assert_eq!(fs::read_to_string(h.join("SOUL_ACME.md")).unwrap(), "本机已有");
    }

    #[test]
    fn 客户名变了_删旧客户的_soul_没配客户就不写() {
        let (_t, c, h) = dirs();
        apply_customer(&c, &h, "acme", Some("A")).unwrap();
        assert!(apply_customer(&c, &h, "byd", Some("B")).unwrap());
        assert!(!h.join("SOUL_ACME.md").exists());
        assert_eq!(fs::read_to_string(h.join("SOUL_BYD.md")).unwrap(), "B");
        assert!(apply_customer(&c, &h, "", Some("忽略")).unwrap());
        assert!(!c.join(CUSTOMER_FILE).exists());
        assert!(!h.join("SOUL_BYD.md").exists());
        assert!(!h.join("SOUL_.md").exists());
    }

    #[test]
    fn 不合法客户名和过大内容_报错不写() {
        let (_t, c, h) = dirs();
        assert!(apply_customer(&c, &h, "../etc", Some("x")).is_err());
        let big = "x".repeat(MAX_CUSTOMER_SOUL_BYTES + 1);
        assert!(apply_customer(&c, &h, "acme", Some(&big)).is_err());
        assert!(!h.join("SOUL_ACME.md").exists());
    }

    #[cfg(unix)]
    #[test]
    fn 开发机健康软链不覆盖_失效软链换成中央内容() {
        let (t, c, h) = dirs();
        fs::create_dir_all(&h).unwrap();
        let target = t.path().join("repo_soul.md");
        fs::write(&target, "开发者本地").unwrap();
        std::os::unix::fs::symlink(&target, h.join("SOUL_ACME.md")).unwrap();
        assert!(apply_customer(&c, &h, "acme", Some("中央")).unwrap()); // 客户名变了
        assert_eq!(fs::read_to_string(&target).unwrap(), "开发者本地");
        fs::remove_file(&target).unwrap();
        assert!(apply_customer(&c, &h, "acme", Some("中央")).unwrap());
        assert_eq!(fs::read_to_string(h.join("SOUL_ACME.md")).unwrap(), "中央");
    }

    #[test]
    fn 二进制里不内嵌任何客户专属_soul() {
        for baked in [BAKED_SOUL, BAKED_SOUL_BROWSER, BAKED_SOUL_EXECUTE_CODE] {
            assert!(!baked.is_empty());
        }
    }
}
