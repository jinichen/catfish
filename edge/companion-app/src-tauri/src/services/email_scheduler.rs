//! 邮件定时扫描器 — BL-COMPANION-EMAIL-DIGEST-STEP2/3 (5/18).
//!
//! # 设计
//!
//! Tauri background tokio task, 每 N 分钟跑一次 `catfish-email list --unread --json`,
//! 跟上次结果的 message id 集合 diff.
//!
//! ## step2 (已 ship): 任何新未读 → macOS 系统通知
//!
//! ## step3 (本轮): LLM 评级 → 只"急"通知, "中/低"静默
//!
//! 新未读 → 喂给 gateway 快速 model 评 急/中/低 → 只"急"发系统通知 (Glass 声音 +
//! 主动闲聊, BL-E13 hook), "中/低" 静默进 log 不打扰员工. 防通知疲劳.
//!
//! ## 不做的事
//!
//! - 不缓存邮件元数据到 Tauri state 给前端用 — 卡片仍然自己 shell out 拉.
//! - 主动闲聊 hook 留 step4 (跟 BL-E13 集成).
//! - 评级失败 → fallback 当"中" (不通知) — 不 fail 闭路径上不重要的事
//!
//! ## 配置
//!
//! - env `CATFISH_EMAIL_POLL_SECS`: 轮询间隔秒数, 默认 600 (10 min). 设 0 关.
//! - env `CATFISH_EMAIL_RATE_MODEL`: 评级用 model 显式 override (可选).
//!   8/9 林舟: 评级 model **只来自 picker**. 原来还有 roles.yaml rate_fast /
//!   yaml rate_model 两级兜底, 已砍 —— 后台悄悄换模型来源, 界面上毫无痕迹,
//!   而 rate_fast 默认还可能是内网 model (P3.5.27 数据零出端红线), 公网
//!   override 走 .env / yaml 显式启用 (要承担飞公网 LLM 的合规风险).
//!   P3.5.139 (6/29 林舟"都要去除硬编码"): 删 DEFAULT_RATE_MODEL 常量.
//! - env `CATFISH_EMAIL_RATE`: 1=开 (默认) / 0=关 (回 step2 任何新邮件都通知).
//!
//! ## 红线
//!
//! - 通知 / 评级里**只送主题 + 发件人**, 不送正文 (隐私 + token 省).
//! - 失败静默 — Mail.app 没开 / 没权限 / CLI 没装 / 评级 LLM 挂, log debug 不 spam 通知.

use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

use tauri::AppHandle;
use tokio::time;
use tokio::time::MissedTickBehavior;

use crate::commands::email::email_command;
use crate::services::{
    catfish_paths, email_config, hermes_api_config, picker_config, upstream_error_guard,
};
// P3.3.58 (6/12 林舟): 段 2A 集成 phishing_scan
// 8/15: LLM 复审那层切到了 phishing_llm.rs (它在 phishing_scan.rs 里没有调用者,
// 唯一的调用者就是本文件), 所以这里分成两个 import。
use crate::services::phishing_llm::{self, LlmReviewInput};
use crate::services::phishing_scan::{self, PhishingScanResult, Severity};

use super::email_llm::call_rate_llm;
use super::email_notify::{emit_urgent_event, send_notification};
use super::email_state::{
    action_cache, apply_id_migration, ACTION_RULES_REV, load_persisted_action_cache, load_persisted_phishing_store,
    load_persisted_state, now_epoch_secs, persist_action_cache, persist_phishing_store,
    persist_push_history, persist_urgency_cache, phishing_store, push_history, trim_cache, urgency_cache,
    ActionEntry, APP_HANDLE, DEDUP_WINDOW_SECS,
};
use super::email_own_domains::is_own_sender;
use super::email_types::{EmailItem, Urgency};

// BL-COMPANION-BRIEFING-V2 sub-task 2 (5/20): 通知去重 + 评级持久化.
//
// 1. urgency_cache 现在不只 in-memory, 启动时从 ~/.catfish/email_urgency.json
//    加载, 评完一封后异步写回 disk. Companion 重启不重评 (省 LLM token).
// 2. 急邮件 push history 持久化到 ~/.catfish/email_push_history.json,
//    24h 内同 id 不重复 push macOS 通知. 防"同一急邮件每次 scheduler tick 都叫醒".

/// 过滤掉 24h 内已 push 过的 id, 返还能 push 的 items (顺手把现 push 的 id 记进 history).
/// 同时 persist push_history 到 disk.
fn dedup_for_push<'a>(urgent: &[&'a EmailItem]) -> Vec<&'a EmailItem> {
    let now = now_epoch_secs();
    let cutoff = now.saturating_sub(DEDUP_WINDOW_SECS);
    let mut hist = match push_history().lock() {
        Ok(g) => g,
        Err(_) => return urgent.to_vec(),  // lock 坏不该 silent skip notification
    };
    // GC 老 entry
    hist.retain(|_, ts| *ts >= cutoff);
    // 过滤未 push 过的
    let allowed: Vec<&EmailItem> = urgent
        .iter()
        .copied()
        .filter(|it| !hist.contains_key(&it.id))
        .collect();
    // 记录这次 push 的 id
    for it in &allowed {
        hist.insert(it.id.clone(), now);
    }
    drop(hist);  // 释放锁再写 disk
    persist_push_history();
    allowed
}

/// Tauri command 用 — 前端 EmailTab 读评级 badge.
/// 返 id → "急" | "中" | "低" map, 卡 cache 上限 200, 重启 Companion 清空.
#[tauri::command]
pub fn email_urgency_map() -> HashMap<String, String> {
    apply_id_migration();
    urgency_cache().lock()
        .map(|c| c.clone())
        .unwrap_or_default()
}

/// 5/18 BL-EMAIL-URGENCY-BADGE: 前端主动 batch 评级一批邮件 (按 id 给 subject/sender).
///
/// 老路径只评 scheduler diff 出的新邮件, 启动时已有的 99 封历史邮件永远无评级,
/// EmailTab badge 空白. 这命令让前端打开 tab 时主动调一次, 把所有可见的未评 id
/// 一次性评完. 已 cache 的 id 跳过 (省 token), 只评新 id.
///
/// Args:
///     items: 跟 fetch_unread 同 shape (id/subject/sender/account/date/is_read),
///            前端从 list_fetch 返的数据里挑没 cache 的传过来
///
/// Returns: 评完后的完整 cache map (含老的 + 新的). 调用方一次拿全, 不用再调 urgency_map.
///
/// 性能: LLM 调 1 次评 batch (跟 scheduler rate_emails 同函数 call_rate_llm).
/// 前端应该自己 batch 上限 (e.g. 30 一批), 不要一次塞 99 个 prompt 太长.
#[tauri::command]
pub async fn email_classify_now(
    items: Vec<EmailItemInput>,
) -> Result<ClassifyNowResult, String> {
    // 过滤已 cache 的 (省 LLM 调用)。8/21 起 EmailItem 带 snippet (分诊要看正文
    // 才提得出截止日); input 的 account/date/is_read 仍仅作前端自描述, 丢掉。
    //
    // 跳过判据 (8/21 二修): **urgency 和 action 都有**才跳过。
    // 第一版只查 urgency —— 336 封存量全在 urgency 缓存里, 于是永远轮不到
    // 新的 action 分诊, 员工看到的效果是「升级了但啥也看不到」。
    // 判据用"评过 urgency"代表"分诊完整", 比真事窄了一个维度。
    //
    // 防永动机 (8/15 教训): action 侧有**哨兵** —— rate_emails 评过但模型
    // 没给 action 的 id 也写一条 action:"" 进缓存 (见 rate_emails), 所以
    // "补评"每封最多发生一次, 不会因为模型永远不给 action 而每次挂载重评。
    // 9/27: 先照改名表改缓存键 —— 否则 id 迁移后整批邮件都成了"没评过", 重新调模型
    apply_id_migration();
    let to_rate: Vec<EmailItem> = {
        let ucache = urgency_cache().lock().map_err(|e| e.to_string())?;
        let acache = action_cache().lock().map_err(|e| e.to_string())?;
        items
            .iter()
            .filter(|it| !(ucache.contains_key(&it.id) && acache.contains_key(&it.id)))
            .map(|it| EmailItem {
                id: it.id.clone(),
                subject: it.subject.clone(),
                sender: it.sender.clone(),
                snippet: it.body_text.clone().unwrap_or_default(),
                account: it.account.clone().unwrap_or_default(),
                recipients: it.recipients.clone().unwrap_or_default(),
                cc: it.cc.clone().unwrap_or_default(),
            })
            .collect()
    };

    if to_rate.is_empty() {
        // 全已 cache, 直接返
        return Ok(classify_snapshot());
    }

    log::info!(
        "email_classify_now: 评级 {} 封 (跳过 {} 已 cache)",
        to_rate.len(),
        items.len() - to_rate.len(),
    );

    let rated = rate_emails(&to_rate).await;
    if let Ok(mut cache) = urgency_cache().lock() {
        for (it, u) in to_rate.iter().zip(rated.iter()) {
            cache.insert(it.id.clone(), u.as_label().to_string());
        }
        // 8/15: 上限必须高于列表上限 500 (永动机燃料), 10/30: 超了不再随机丢 —— 见 trim_cache
        let keep: Vec<&str> = to_rate.iter().map(|it| it.id.as_str()).collect();
        trim_cache(&mut cache, URGENCY_CACHE_MAX, &keep);
    }
    // BL-COMPANION-BRIEFING-V2 sub-task 2 (5/20): 持久化, 重启不重评
    persist_urgency_cache();

    Ok(classify_snapshot())
}

/// 8/21: classify_now 的返回 —— urgency 老 map + action 新 map, 一次拿全。
/// urgency 的形状 (id → "急"/"中"/"低") 一个字没动: 8/15 永动机三处修复
/// (ratedRef / 上限 600 / store merge) 全围着它, 破坏形状 = 全链重来。
#[derive(serde::Serialize)]
pub struct ClassifyNowResult {
    pub urgency: HashMap<String, String>,
    pub actions: HashMap<String, ActionEntry>,
}

fn classify_snapshot() -> ClassifyNowResult {
    ClassifyNowResult {
        urgency: urgency_cache().lock().map(|c| c.clone()).unwrap_or_default(),
        actions: action_cache().lock().map(|c| c.clone()).unwrap_or_default(),
    }
}

/// P3.3.58 段 2B (6/12 林舟): 前端打开邮件 tab 时主动 trigger 钓鱼扫描.
/// 跟 email_classify_now 同 pattern — 跳过已 scan 的 id 省 LLM call, 新 id 走
/// scan_phishing_for_new (light scan + LLM batch + store + audit).
///
/// Returns: PHISHING_STORE 完整 snapshot (id → result), 调用方一次拿全.
#[tauri::command]
pub async fn email_phishing_scan_now(
    items: Vec<EmailItemInput>,
) -> Result<HashMap<String, PhishingScanResult>, String> {
    // 11/07: 本单位邮箱域变了 (比如那一轮没取到、后来取到了 / 中央下发了), 当时按「冒充本单位」报的要重判
    let own = super::email_own_domains::own_mail_domains().await;
    // 跳过已 scan 的
    let to_scan: Vec<EmailItem> = {
        let store = phishing_store().lock().map_err(|e| e.to_string())?;
        items
            .iter()
            // 10/31: 只跳过「模型按当前规则看过」的; 复审失败的 (只有规则结果) 再送一次
            .filter(|it| {
                !store.get(&it.id).is_some_and(|r| {
                    r.review_rev >= phishing_scan::PHISHING_REVIEW_REV && !spoof_flags_stale(r, it, &own)
                })
            })
            .map(|it| EmailItem {
                id: it.id.clone(),
                subject: it.subject.clone(),
                sender: it.sender.clone(),
                // 钓鱼扫描不用 snippet (light scan 有自己的取正文路径), 空串即可
                ..Default::default()
            })
            .collect()
    };

    if !to_scan.is_empty() {
        log::info!(
            "email_phishing_scan_now: 钓鱼扫描 {} 封 (跳过 {} 已扫)",
            to_scan.len(),
            items.len() - to_scan.len(),
        );
        scan_phishing_for_new(&to_scan).await;
    }

    Ok(phishing_store().lock().map(|s| s.clone()).unwrap_or_default())
}

/// 前端传给 email_classify_now 用的 input shape (比 EmailItem 多 Option, 兼容 list_fetch
/// JSON 字段缺失场景). 多余字段 (account/date/is_read) 仅作 future-proof 接收, 不读.
#[derive(serde::Deserialize)]
#[allow(dead_code)]
pub struct EmailItemInput {
    pub id: String,
    pub subject: String,
    pub sender: String,
    pub account: Option<String>,
    pub date: Option<String>,
    pub is_read: Option<bool>,
    /// 8/21 分诊升级: 正文摘要 (列表场景的 body_text 就是 snippet)。
    /// Option + 缺省 None: 老调用方不传也能编译/反序列化, 只是提不出截止日。
    pub body_text: Option<String>,
    /// 10/31: 收件人 / 抄送, 分诊判「直接发给我 / 抄送我 / 群发」(见 EmailItem::delivery_hint)。
    pub recipients: Option<Vec<String>>,
    pub cc: Option<Vec<String>>,
}

/// app 启动时调一次. poll_secs=0 (yaml 或 env) 则不起.
///
/// `app` 参数: 给 background task 存进 OnceLock, 用来 emit `catfish:email-urgent`
/// 事件 → 前端 App.tsx 监听 → 调起主动闲聊 (BL-E13 路径, 工作台 assistant 消息 + 系统通知).
pub fn schedule_email_scheduler(app: AppHandle) {
    let _ = APP_HANDLE.set(app);
    let cfg = email_config::email_config();
    let poll_secs = cfg.poll_secs;

    // BL-COMPANION-BRIEFING-V2 sub-task 2 (5/20): load 持久化的 urgency cache +
    // push history. Companion 重启不重评 / 不再叫醒同一急邮件 24h.
    load_persisted_state();
    // 8/21 分诊升级: action 缓存 (知/回/办+截止日) 同样重启不重评。
    load_persisted_action_cache();
    // 10/30: 钓鱼扫描结果同样重启不重扫 (原来只在内存, 每次重启打开邮件页整表重扫)。
    load_persisted_phishing_store();
    // 9/27: IMAP 归档不跟着评级的开关走 —— poll_secs=0 也要归档
    super::email_archive::schedule_email_archive();

    if poll_secs == 0 {
        log::info!("email_scheduler: poll_secs=0 (yaml/env 关掉), 不起调度");
        return;
    }

    // P3.5.139 (6/29 林舟"都要去除硬编码"): rate_model 现在 Option, None 表示
    // "跟随 chain (picker > role > Err)". log 显示 Some 用具体值, None 用语义文案.
    let rate_model_display = cfg
        .rate_model
        .as_deref()
        .unwrap_or("跟随 picker (8/9 起唯一来源)");
    log::info!(
        "email_scheduler: 启动, 每 {}s 扫一次未读邮件 (评级 {}, model {})",
        poll_secs,
        if cfg.rate_enabled { "开" } else { "关 - 任何新邮件都通知" },
        rate_model_display,
    );

    tauri::async_runtime::spawn(async move {
        let mut interval = time::interval(Duration::from_secs(poll_secs));
        // 8/15: tokio 的 interval 默认是 MissedTickBehavior::Burst —— 循环体
        // 耗时超过周期时, 漏掉的 tick 会**一次性连着补打**。
        //
        // 这个循环体里有三个长 await: fetch_unread (子进程)、rate_emails
        // (LLM, 实测 5–10s)、scan_phishing_for_new (LLM)。上游一慢 (8/15 是
        // 配额耗尽 → fallback → 更慢), 单轮就轻松超过 30s, 于是补打的 tick
        // 让循环以"体耗"而不是"周期"的节奏空转 —— **越慢烧得越凶**, 自我放大。
        //
        // Skip: 漏掉的 tick 直接丢, 下一次对齐到未来的周期点。对"定期扫未读"
        // 这种幂等轮询, 漏掉一轮没有任何损失 —— 下一轮拿到的是同一份未读列表。
        interval.set_missed_tick_behavior(MissedTickBehavior::Skip);
        // 第一 tick 立即返, 用来建 baseline
        interval.tick().await;
        let mut seen: HashSet<String> = HashSet::new();
        let mut is_baseline = true;

        loop {
            match fetch_unread().await {
                Ok(items) => {
                    // 9/27: 这次取列表可能刚触发了 id 迁移, 先改缓存键再比对/评级
                    apply_id_migration();
                    let snapshot_items = items.clone();
                    let current_ids: HashSet<String> =
                        items.iter().map(|i| i.id.clone()).collect();

                    if is_baseline {
                        // 第一次: 不发通知, 把当前所有未读 ID 记为 baseline.
                        seen = current_ids;
                        is_baseline = false;
                        log::info!(
                            "email_scheduler: baseline 建立 ({} 封未读)",
                            seen.len()
                        );
                    } else {
                        // 后续 tick: diff 出新 ID
                        let new_items: Vec<EmailItem> = items
                            .iter()
                            .filter(|i| !seen.contains(&i.id))
                            .cloned()
                            .collect();

                        if !new_items.is_empty() {
                            log::info!(
                                "email_scheduler: 检测到 {} 封新邮件",
                                new_items.len()
                            );
                            // step3: 评级 → 只"急"通知
                            let rated = rate_emails(&new_items).await;

                            // P3.3.58 (6/12 林舟): 钓鱼 light scan + LLM 复审, 失败静默
                            scan_phishing_for_new(&new_items).await;

                            // step2 (BL-COMPANION-EMAIL-TAB-STEP2): 写 urgency 缓存
                            // 给前端 EmailTab badge 用. 老 id 已读 → baseline 自然
                            // remove, 这里不主动清; LRU 上限 200 防内存涨.
                            if let Ok(mut cache) = urgency_cache().lock() {
                                for (it, u) in new_items.iter().zip(rated.iter()) {
                                    cache.insert(it.id.clone(), u.as_label().to_string());
                                }
                                let keep: Vec<&str> = new_items.iter().map(|it| it.id.as_str()).collect();
                                trim_cache(&mut cache, URGENCY_CACHE_MAX, &keep);
                            }
                            // BL-COMPANION-BRIEFING-V2 sub-task 2 (5/20): 评完一批
                            // 异步写 urgency_cache 到 disk. 失败静默, 不阻塞 scheduler.
                            persist_urgency_cache();

                            let urgent: Vec<&EmailItem> = rated
                                .iter()
                                .zip(new_items.iter())
                                .filter_map(|(u, it)| if u.is_urgent() { Some(it) } else { None })
                                .collect();
                            log::info!(
                                "email_scheduler: 评级 {} 急 / {} 中 / {} 低",
                                rated.iter().filter(|u| u.is_urgent()).count(),
                                rated.iter().filter(|u| **u == Urgency::Medium).count(),
                                rated.iter().filter(|u| **u == Urgency::Low).count(),
                            );
                            if !urgent.is_empty() {
                                // BL-COMPANION-BRIEFING-V2 sub-task 2 (5/20): 24h dedup
                                // 同一急邮件不重复 push macOS 通知. 第一次 push 之后,
                                // 24h 内 scheduler tick 检测到这封仍 unread 不再叫醒.
                                // 仍 emit Tauri 事件给前端 — 前端主动闲聊 path
                                // (BL-E13 step4) 自己有 dedup, 这里不替它做主.
                                let to_push = dedup_for_push(&urgent);
                                if !to_push.is_empty() {
                                    send_notification(&to_push);
                                } else {
                                    log::info!(
                                        "email_scheduler: {} 急邮件 24h 内已 push 过, 跳过通知",
                                        urgent.len()
                                    );
                                }
                                emit_urgent_event(&urgent);
                            }
                        }
                        // 更新 baseline (含已读消除 + 新增)
                        seen = current_ids;
                    }
                    // 10/22 P1: 未读 (主题 + 发件人 + 急/中/低) 落盘给主聊天的「此刻」块。放在评级之后,
                    // 新邮件的急/中/低这一轮就带上。
                    crate::services::situation_snapshot::write_unread(&snapshot_items);
                }
                Err(e) => {
                    log::debug!("email_scheduler: 拉未读失败 (不通知): {e}");
                }
            }
            interval.tick().await;
        }
    });
}

/// shell out catfish-email list --unread --json. 失败返 Err.
async fn fetch_unread() -> Result<Vec<EmailItem>, String> {
    let bin = catfish_paths::catfish_email_bin()
        .ok_or_else(|| "catfish-email CLI 没装".to_string())?;

    // tokio spawn_blocking 让阻塞 subprocess 不卡 runtime
    let output = tokio::task::spawn_blocking(move || {
        email_command(&bin)
            .args(["list", "--unread", "--json", "--limit", "20"])
            .output()
    })
    .await
    .map_err(|e| format!("spawn_blocking 失败: {e}"))?
    .map_err(|e| format!("catfish-email 调用失败: {e}"))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
        return Err(format!(
            "catfish-email 退出非 0: {}",
            if stderr.is_empty() { "no stderr".into() } else { stderr }
        ));
    }

    let stdout = String::from_utf8_lossy(&output.stdout).to_string();
    if stdout.trim().is_empty() {
        return Ok(Vec::new());
    }

    serde_json::from_str::<Vec<EmailItem>>(&stdout)
        .map_err(|e| format!("JSON 解析失败: {e}"))
}

// ─── P3.3.58 phishing scan 集成 (段 2A) ──────────────────────
//
// store 在 email_state.rs (10/30 起落盘, 重启不重扫)。给前端通过
// phishing_for_message 查.

/// 前端查单封邮件的 phishing 结果. 没扫过 → None.
pub fn phishing_for_message(id: &str) -> Option<PhishingScanResult> {
    phishing_store().lock().ok().and_then(|m| m.get(id).cloned())
}

// ─── P3.3.53 political scan 集成 ──────────────────────────────
//
// 跟 phishing 同 in-memory store pattern, 但 list 阶段不扫 (主题信息少, 真敏感词
// 通常在 body 里). 仅 detail pane 打开时调 email_political_scan_now 拿 body
// 后扫. 默认 enabled=false 不会触发任何 scan / audit.
use super::political_scan::PoliticalScanResult;
static POLITICAL_STORE: OnceLock<Mutex<HashMap<String, PoliticalScanResult>>> = OnceLock::new();
fn political_store() -> &'static Mutex<HashMap<String, PoliticalScanResult>> {
    POLITICAL_STORE.get_or_init(|| Mutex::new(HashMap::new()))
}

/// 前端查单封邮件的 political 结果. 没扫过 → None.
pub fn political_for_message(id: &str) -> Option<PoliticalScanResult> {
    political_store().lock().ok().and_then(|m| m.get(id).cloned())
}

/// 写入 POLITICAL_STORE. 超上限时腾地方的规矩跟钓鱼 / 评级同款 (10/30: 不再随机丢一半,
/// 刚扫的这封留着; 见 email_state::trim_cache)。
pub fn political_store_insert(id: &str, result: &PoliticalScanResult) {
    if let Ok(mut store) = political_store().lock() {
        store.insert(id.to_string(), result.clone());
        trim_cache(&mut store, URGENCY_CACHE_MAX, &[id]);
    }
}

/// 段 2A: 对 new_items 跑 light scan + LLM batch 复审, 存 PHISHING_STORE +
/// audit chain 留档. 失败静默, 不阻塞 scheduler.
///
/// 林舟 6/12 拍板:
///   - 所有邮件都调 LLM 复审 (含未触发规则的)
///   - audit 只记触发规则或 LLM 标 phishing/suspicious 的
async fn scan_phishing_for_new(new_items: &[EmailItem]) {
    if new_items.is_empty() { return; }

    // 10/31: 员工自己的邮箱域 (邮件客户端里配的账号 + 登录员工)。原来这里是
    // our_domains_from_items: 把**这批每一封的发件人域**都算成本单位, 再写死
    // example-group.cn / example-corp.cn —— 装到别的单位就是别人的域; 更糟的是冒充者的域
    // 也算本单位, 「显示名自称安全中心 / 形近域 / 子域冒充」三条规则 (PHISH-001/002/003)
    // 实际上一直没生效。
    let own_domains = super::email_own_domains::own_mail_domains().await;
    let our_domains = own_domains.clone();

    // 1. 规则 light scan
    let mut scans: Vec<PhishingScanResult> = new_items
        .iter()
        .map(|it| phishing_scan::scan_rules_light(&it.id, &it.subject, &it.sender, &our_domains))
        .collect();

    // 2. LLM batch 复审 (林舟拍板"所有邮件都调")
    let llm_inputs: Vec<LlmReviewInput> = new_items
        .iter()
        .zip(scans.iter())
        .map(|(it, sr)| {
            let summary = if sr.flags.is_empty() {
                "无触发".to_string()
            } else {
                sr.flags.iter()
                    .map(|f| format!("{} ({:?})", f.rule_id, f.severity))
                    .collect::<Vec<_>>()
                    .join(", ")
            };
            LlmReviewInput {
                subject: it.subject.clone(),
                sender: it.sender.clone(),
                rule_summary: summary,
                internal: is_own_sender(&it.sender, &own_domains),
            }
        })
        .collect();

    // P3.5.140 (6/29 林舟"数据流应该是 companion → hermes → gateway(8999), 不是双路径"):
    // 单路径: Companion → hermes 8642 → gateway 8999 → LLM. 没有 fallback.
    // hermes_api.key 没配 → 跳 LLM 复审 (仅规则结果存盘), 不再 fallback gateway OAuth.
    let hermes_cfg = hermes_api_config::hermes_api_config();
    let (base_url, token) = match hermes_cfg.key.as_deref() {
        Some(k) => (hermes_cfg.url.clone(), k.to_string()),
        None => {
            log::debug!(
                "[phishing] hermes_api.key 没配, 跳 LLM 复审 (~/.catfish/companion.yaml \
                 hermes_api.key 必填). 仅规则结果存盘."
            );
            store_and_audit(new_items, scans).await;
            return;
        }
    };
    // P3.5.29 Phase 4 (6/17 林舟): 钓鱼复审跟评级共享 chain picker > role > yaml > Err.
    // 员工 chat picker 切 private, phishing scan 跟着走.
    // 数据零出端红线一致 + 客户改 roles.yaml 跟着走.
    //
    // P3.5.139 (6/29 林舟"都要去除硬编码"): chain 最后一段从 unwrap_or_else
    // 兜底 hardcode 改成 Err. 没拿到 model 说明 picker 没选 + roles.yaml 没 load
    // + yaml 没 override — 这种情况评级本来就该挂, 别静默走 hardcode 字面值.
    //
    // P3.5.140 (6/29 林舟"TS和Rust 后端 都用硬chain"): 硬 chain 保留, 跟 TS 端
    // DetailPane / Chat 同款. 没 model 不 silent 兜底, 不走 LLM.
    // 8/9 林舟: **模型只能来自 picker**, 不许有第二个来源。
    //
    // 原来这里是 picker → roles.yaml(rate_fast) → email.rate_model 三级链。
    // 后两级的问题不是"可能指向死模型", 是**员工不知道自己在用哪个模型** ——
    // 后台悄悄换一个来源, 界面上毫无痕迹。而 rate_fast 默认还可能是内网模型
    // (见本文件顶部 P3.5.27 数据零出端红线那段), 公网/内网切换更不该静默发生。
    //
    // 同一条判断已经在 P46 (plugin 侧 model_authority.py) 对 hermes 的会话级
    // override 做过一次: picker 是唯一真源。
    //
    // 拿不到 picker 就**不跑** —— 不猜、不兜底。日志用 warn 不用 debug: 悄悄
    // 不跑跟跑错模型一样难查。
    let model = match picker_config::current_model() {
        Some(m) => m,
        None => {
            log::warn!(
                "[phishing] picker 未选模型 (~/.catfish/picker_model 空/不在), \
                 跳过 LLM 复审。开一次 Companion 的对话 tab 让 picker 落盘即可。"
            );
            store_and_audit(new_items, scans).await;
            return;
        }
    };

    // 11/07: 员工标过的发件人当参考一起给模型 (phishing_marks.rs)
    let hints = super::phishing_marks::llm_hints(&super::phishing_marks::load());
    match phishing_llm::batch_llm_review(&llm_inputs, &hints, &base_url, &token, &model).await {
        Ok(mut verdicts) if verdicts.len() == scans.len() => {
            // 10/31: 本单位发的不进营销档 —— 提示词里说了, 这里再兜一道, 不赌模型每次都听。
            for (v, input) in verdicts.iter_mut().zip(llm_inputs.iter()) {
                if input.internal && v.verdict == "marketing" {
                    v.verdict = "safe".into();
                    v.reason = format!("本单位发出的工作邮件, 不算营销 (模型原判营销: {})", v.reason);
                }
            }
            for (s, v) in scans.iter_mut().zip(verdicts.iter()) {
                s.llm_verdict = Some(v.verdict.clone());
                s.llm_reason = Some(v.reason.clone());
                // P3.5.197 (7/7 林舟军规审判): verdict → severity 分档映射.
                // phishing → High (红 banner "钓鱼嫌疑")
                // suspicious → Medium (橙 banner "可疑")
                // marketing → Low (灰 badge "营销", 不显 banner 避免警报麻木)
                // safe → None (无 banner 无 badge)
                //
                // 高危规则继续优先；但 PHISH-011 单独命中的中风险是低置信度
                // 信号，LLM 明确判 safe 时应撤掉可疑标记，避免正常业务通知误报。
                if is_low_confidence_rule_only(s) && (v.verdict == "safe" || v.verdict == "marketing") {
                    // 10/31: 营销也一样 —— 外部云厂商「技术支持」发的 newsletter 会命中 PHISH-001,
                    // 模型看过说是营销, 就按营销 (灰标) 而不是钓鱼 (红标)
                    s.highest_severity = if v.verdict == "marketing" { Severity::Low } else { Severity::None };
                } else if s.highest_severity == Severity::None {
                    s.highest_severity = match v.verdict.as_str() {
                        "phishing" => Severity::High,
                        "suspicious" => Severity::Medium,
                        "marketing" => Severity::Low,
                        _ => Severity::None, // safe / 未知 verdict
                    };
                }
            }
            log::info!(
                "[phishing] LLM 复审 {} 封: {} phishing / {} suspicious / {} marketing",
                scans.len(),
                scans.iter().filter(|s| s.llm_verdict.as_deref() == Some("phishing")).count(),
                scans.iter().filter(|s| s.llm_verdict.as_deref() == Some("suspicious")).count(),
                scans.iter().filter(|s| s.llm_verdict.as_deref() == Some("marketing")).count(),
            );
        }
        Ok(verdicts) => {
            log::warn!("[phishing] LLM 返 {} verdict != {} 期望 (仅规则)", verdicts.len(), scans.len());
        }
        Err(e) => {
            // 10/31: debug → warn, 理由同评级失败
            log::warn!("[phishing] LLM 复审失败 (先只留规则结果, 下次打开邮件页重扫): {e}");
        }
    }

    // 10/31: 只有模型真看过的才记「按当前规则扫过」。复审失败 (超时 / 上游挂) 的只留规则结果,
    // 版本留 0 —— email_phishing_scan_now 认它没扫完, 下次打开邮件页再送; 重启加载时也会丢掉重扫。
    for s in scans.iter_mut() {
        if s.llm_verdict.is_some() {
            s.review_rev = phishing_scan::PHISHING_REVIEW_REV;
        }
    }
    store_and_audit(new_items, scans).await;
}

/// 11/07: 结果里有「冒充本单位」类的规则 (PHISH-001/002/003), 但按现在的本单位邮箱域再跑一遍规则已经不命中了 ——
/// 那次是本单位域没取到 (或中央后来下发了新域名) 判错的, 要重扫。员工标过的不动。
pub(crate) fn spoof_flags_stale(r: &PhishingScanResult, it: &EmailItemInput, own: &[String]) -> bool {
    const SPOOF: &[&str] = &["PHISH-001", "PHISH-002", "PHISH-003"];
    let is_spoof = |id: &str| SPOOF.iter().any(|p| id.starts_with(p));
    if r.user_mark.is_some() || !r.flags.iter().any(|f| is_spoof(&f.rule_id)) {
        return false;
    }
    let now = phishing_scan::scan_rules_light(&it.id, &it.subject, &it.sender, own);
    let had: Vec<&str> = r.flags.iter().map(|f| f.rule_id.as_str()).filter(|id| is_spoof(id)).collect();
    had.iter().any(|id| !now.flags.iter().any(|f| f.rule_id == *id))
}

/// 只命中「低置信度」规则 —— 模型明确判 safe 时撤掉标记。
///
/// PHISH-011 (主题含「紧急」) 早就在这张表里。10/31 加 PHISH-001 (显示名含「安全 / 客服 /
/// 财务」但域不是本单位): 本单位域修对之后它才真正生效, 而外部正规机构 (银行客服、云厂商
/// 技术支持) 的来信也会命中 —— 光凭显示名不够定罪, 让模型看过再说。形近域 (002) /
/// 子域冒充 (003) 是硬证据, 不在表里, 模型说 safe 也照样标。
fn is_low_confidence_rule_only(scan: &PhishingScanResult) -> bool {
    const LOW_CONFIDENCE: &[&str] = &["PHISH-011-urgent-keywords", "PHISH-001-display-name-mismatch"];
    !scan.flags.is_empty() && scan.flags.iter().all(|flag| LOW_CONFIDENCE.contains(&flag.rule_id.as_str()))
}

/// store + audit 提抽成单独函数防多入口重复.
async fn store_and_audit(items: &[EmailItem], mut scans: Vec<PhishingScanResult>) {
    // 11/07: 员工标过的发件人, 按标注改 (标过就算按当前规则判过了, 不再重送模型)
    let marks = super::phishing_marks::load();
    for (it, s) in items.iter().zip(scans.iter_mut()) {
        if let Some(v) = super::phishing_marks::verdict_for(&marks, &it.sender) {
            super::phishing_marks::apply(s, v);
            s.review_rev = phishing_scan::PHISHING_REVIEW_REV;
        }
    }
    // store
    if let Ok(mut store) = phishing_store().lock() {
        for s in &scans {
            store.insert(s.message_id.clone(), s.clone());
        }
        // 10/30: 500 → URGENCY_CACHE_MAX。上限不高于列表上限 (500) 就是 8/15 永动机的
        // 燃料, 评级那边修了, 这里漏了; 超了也不再随机丢 (见 trim_cache)。
        let keep: Vec<&str> = items.iter().map(|it| it.id.as_str()).collect();
        trim_cache(&mut store, URGENCY_CACHE_MAX, &keep);
    }
    persist_phishing_store();
    // audit (林舟拍板"只记触发规则的", persist_audit 内部已 filter)
    for (it, s) in items.iter().zip(scans.iter()) {
        phishing_scan::persist_audit(s, &it.subject, &it.sender).await;
    }
}

/// 评级新邮件. 调 gateway 快速 model. 失败 fallback 全标 Medium (不通知 + 不阻塞).
///
/// CATFISH_EMAIL_RATE=0 → 一律 Urgent (回 step2 行为, 任何新邮件都通知).
/// urgency_cache 上限。**必须 > EmailTab 的 MAX_EMAIL_LIST_LIMIT (500)**。
///
/// 8/15 之前是 200, 而列表一次能拉 500 (email.rs:164 `clamp(1, 500)`)。
/// 于是缓存永远装不下整个列表, 每次超限丢一半, `email_classify_now` 返回的
/// map 就比员工可见的邮件少 —— 前端把"不在 map 里"当成"没评过", 再评一遍,
/// 再撑爆, 再丢一半。**这是 8/15 那个评级永动机的燃料之一**
/// (另外两处: EmailTab 那两个 effect 依赖自己写的 state; store 的
/// setUrgencyMap 是整份覆盖不是 merge。三处一起修才堵得住)。
///
/// 改这个值之前先确认 MAX_EMAIL_LIST_LIMIT 没变大 —— 两者的大小关系是
/// 这里唯一要守的不变量, 见 tests 里的 `urgency_cache_上限必须大于列表上限`。
///
/// 10/30: 600 → 5000。600 只比列表多 100, 新邮件一来就超, 超了随机丢一半
/// (含正在显示的), 打开邮件页就成批重评。5000 条 urgency/action 盘上不到 1MB,
/// 钓鱼那份几 MB; 满了怎么丢见 email_state::trim_cache。
pub(crate) const URGENCY_CACHE_MAX: usize = 5000;

async fn rate_emails(items: &[EmailItem]) -> Vec<Urgency> {
    let cfg = email_config::email_config();
    if !cfg.rate_enabled {
        // 评级关掉 → 一律 Urgent (回 step2 行为, 任何新邮件都通知)
        return vec![Urgency::Urgent; items.len()];
    }
    if items.is_empty() {
        return Vec::new();
    }

    // 8/8: 冷却期内直接跳 —— 上游刚把错误当正文返过, 再敲也是白敲
    // (而且每次经 hermes ×3)。到点自动再试, 见 upstream_error_guard.rs。
    if let Some(left) = upstream_error_guard::cooling_down() {
        log::info!(
            "email_scheduler: 上游冷却中 (还剩 {}s), 本轮跳过评级, 全标 Medium",
            left.as_secs()
        );
        return vec![Urgency::Medium; items.len()];
    }

    // 8/21 分诊升级: call_rate_llm 现在返 Vec<Classification> (u + a + d)。
    // 签名保持 Vec<Urgency> —— 两个调用方 (classify_now / 后台通知循环) 的
    // urgency 消费逻辑一行不用动; action/deadline 顺手写进平行的 action_cache,
    // classify_now 返回时把它 snapshot 给前端。
    //
    // 三个 fallback 分支 (关评级/冷却/失败) 都**不写** action_cache —— fallback
    // 的 Medium 是占位不是判断, action 占位没有意义, 缺席让 badge 空白即可。
    match call_rate_llm(items).await {
        Ok(cls) if cls.len() == items.len() => {
            if let Ok(mut ac) = action_cache().lock() {
                for (it, c) in items.iter().zip(cls.iter()) {
                    // 模型没给 action (老格式退化 / 没认出) → 写空串**哨兵**:
                    // 表示"评过, 没结果"。前端 "" 不匹配 办/回, 不显 badge;
                    // classify_now 的跳过判据认它, 所以不会反复重评同一封
                    // (没有哨兵的话, "action 缺就再评"会在模型持续不给时
                    // 变成每次挂载重评一轮 —— 8/15 永动机的低频版)。
                    let entry = match &c.action {
                        Some(a) => ActionEntry { action: a.clone(), deadline: c.deadline.clone(), rev: ACTION_RULES_REV },
                        None => ActionEntry { action: String::new(), deadline: None, rev: ACTION_RULES_REV },
                    };
                    ac.insert(it.id.clone(), entry);
                }
                // 上限跟 urgency 同款 (8/15: 上限低于列表上限是永动机燃料; 10/30: 不随机丢)
                let keep: Vec<&str> = items.iter().map(|it| it.id.as_str()).collect();
                trim_cache(&mut ac, URGENCY_CACHE_MAX, &keep);
            }
            persist_action_cache();
            cls.iter().map(|c| Urgency::from_label(&c.urgency_label)).collect()
        }
        Ok(cls) => {
            log::warn!(
                "email_scheduler: 评级返 {} 条 != 期望 {}, fallback Medium",
                cls.len(), items.len()
            );
            vec![Urgency::Medium; items.len()]
        }
        Err(e) => {
            // 10/31: debug → warn。1.2.12 重判全部超时, 日志里一个字都没有, 只看到「办 / 回」没了
            log::warn!("email_scheduler: 评级失败 (fallback Medium, 下次打开邮件页重评): {e}");
            vec![Urgency::Medium; items.len()]
        }
    }
}


#[cfg(test)]
#[path = "email_scheduler_tests.rs"]
mod tests;
