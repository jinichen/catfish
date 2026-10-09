//! OAuth 2.0 / OIDC Authorization Code flow (Companion 端).
//!
//! # 流程
//!
//! ```text
//! Companion 启动
//!   ↓ token 文件 (~/.catfish/oauth/) 找 access_token
//!   ├─ 有 + 没过期  → 用之
//!   └─ 没有 / 过期 → 走 OAuth flow:
//!        ↓ 起临时 HTTP server 监听 127.0.0.1:<random_port>
//!        ↓ 浏览器开 https://idp/authorize?...&redirect_uri=http://127.0.0.1:<port>/cb
//!        ↓ 员工登录, IdP redirect 回 cb URL with ?code=xxx
//!        ↓ HTTP server 收到 code, 关掉
//!        ↓ POST /token 换 id_token + access_token
//!        ↓ 存 token 文件 (5/9 BL-FIX32: keychain → 文件, dev binary 适配)
//!        ↓ Companion 用 access_token 调 gateway
//! ```
//!
//! # 跟 catfish-identity / 客户 SSO 配合
//!
//! 配置全部从 env 读 (跟 gateway 一致):
//!   - CATFISH_OIDC_ISSUER       (例 http://127.0.0.1:8998 或 https://sso.client.com)
//!   - CATFISH_OIDC_CLIENT_ID    (例 'catfish-companion')
//!   - CATFISH_OIDC_AUDIENCE     (默认 = client_id)
//!   - CATFISH_OIDC_SCOPE        (默认 'openid email profile')
//!   - CATFISH_OIDC_CALLBACK_PORT (可选, 默认随机选一个空闲端口)
//!
//! # dev_token 兜底
//!
//! env CATFISH_DEV_TOKEN 设了 → 启动时直接用, 跳过 OAuth.
//! Companion UI 显 warning banner "你在用 dev token, 不是真 SSO".
//! 决策 6 (docs/AUTH-DESIGN.md § 13).
//!
//! # Phase 1C 简化
//!
//! - 不做 PKCE (Phase 2 加, 让 catfish-identity 也支持先)
//! - ~~不做 refresh_token rotation~~ (5/23 BL-COMPANION-SILENT-REFRESH 已加, 见
//!   `try_refresh_session` + `ensure_fresh_access_token`. catfish-identity 30 天
//!   refresh_token 已存在 + rotate. 闲置 1h 重新发消息不再 401)
//! - state 用 32 字节 random, 防 CSRF (基础)

use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

use anyhow::{anyhow, bail, Context, Result};
use base64::Engine as _;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use tokio::net::TcpListener;
use tokio::sync::{oneshot, Mutex};

pub use super::oauth_config::OidcConfig;
use super::oauth_store::{delete_from_keyring, load_from_keyring, save_to_keyring};
use super::oauth_token::{decode_id_token_claims_unverified, exchange_code_for_tokens, TokenResponse};

// BL-COMPANION-SILENT-REFRESH (5/23): 全局 mutex, 防并发 refresh.
// 场景: Companion 同时跑 catalog 轮询 + chat + dashboard, 都通过
// auth_get_access_token 拿 token; access 快过期那一刻多个调用并发触发 refresh.
// refresh_token 是 one-time use (rotation), 第一个成功, 其余全 400 invalid_grant
// (catfish-identity routes_token.py:206). 加 mutex 让后来者等第一个完成, 直接
// 读盘上的新 token, 不再多发请求.
static REFRESH_MUTEX: Mutex<()> = Mutex::const_new(());

// BL-FIX32 (5/9): token 存储从 macOS Keychain 改文件 (~/.catfish/oauth/<name>),
// keyring crate 不再用. 老 KEYRING_SERVICE 删. 下面三个仍叫 KEYRING_USERNAME_*
// 是因为 save/load/delete 函数签名 + callers 不动, 现在它们是**文件名**,
// 不是 keychain entry name. 语义改了, 命名沿用减改动.
const KEYRING_USERNAME_ACCESS: &str = "access_token";
const KEYRING_USERNAME_ID: &str = "id_token";
const KEYRING_USERNAME_USER_INFO: &str = "user_info";
// BL-COMPANION-SILENT-REFRESH (5/23): catfish-identity 在 /token 响应里返
// refresh_token (30 天 TTL, rotation). 之前 oauth.rs 解析时连字段都不声明,
// 直接丢. 现在落盘 ~/.catfish/oauth/refresh_token, ensure_fresh_access_token
// 在 access 快过期 / 已过期时拿它去 /token 换新 access + 新 refresh, 员工无感.
const KEYRING_USERNAME_REFRESH: &str = "refresh_token";

/// BL-COMPANION-SILENT-REFRESH (5/23): access_token 还剩 <= 这么多秒就提前续.
/// 5 分钟 = 给 LLM 长流足够缓冲, 不会半截 token 过期.
const REFRESH_WHEN_REMAINING_SECS: i64 = 300;

/// Login 完成后的用户信息 (从 ID Token claims 提).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AuthSession {
    /// User.sub = email (决策 3)
    pub email: String,
    pub name: String,
    pub department: String,
    pub tier: String,
    /// 'oidc' 或 'dev_token'. UI 用这个决定要不要显 warning banner.
    pub auth_method: String,
    /// access_token (gateway 用), unix ts
    pub expires_at: i64,
}


/// 检查 dev_token env (兜底 / 救急 / 演示用 — 决策 6).
pub fn dev_token_from_env() -> Option<String> {
    std::env::var("CATFISH_DEV_TOKEN").ok().filter(|t| !t.is_empty())
}

/// 走完整 OAuth Authorization Code flow, 返 access_token + id_token.
///
/// 步骤:
///   1. 生成 state (CSRF 防御)
///   2. 起临时 HTTP server 监听随机端口
///   3. 浏览器开 authorize URL
///   4. 等 callback 拿 code
///   5. POST /token 换 token
///   6. 存 token 文件 (~/.catfish/oauth/, BL-FIX32 5/9)
///   7. 返 AuthSession
pub async fn run_login_flow(cfg: &OidcConfig) -> Result<AuthSession> {
    // 1. 生成 state
    let state = random_token(32);

    // 2. 起 HTTP server 监听 127.0.0.1:<random_port>
    let listener = TcpListener::bind("127.0.0.1:0")
        .await
        .context("无法监听 127.0.0.1 临时端口")?;
    let bound_port = listener.local_addr()?.port();
    let redirect_uri = format!("http://127.0.0.1:{bound_port}/cb");
    log::info!("OAuth callback 监听: {redirect_uri}");

    // (state, code) 通过 oneshot channel 传出来
    let (tx, rx) = oneshot::channel::<CallbackResult>();
    let expected_state = state.clone();
    tokio::spawn(callback_server(listener, expected_state, tx));

    // 3. 打开浏览器
    let auth_url = build_authorize_url(cfg, &redirect_uri, &state);
    log::info!("打开浏览器走 OAuth: {auth_url}");
    open_in_browser(&auth_url)?;

    // 4. 等 callback (5 分钟超时)
    // 7/16: 60s → 300s.
    //   - 员工首次登录慢 (打字慢/双因子/密码找不到), 60s 常 timeout
    //   - Windows 上 workaround 走 PowerShell 抓 log URL 手动打开, 也需要几十秒
    //   - 5 分钟够长, 员工放弃就直接关 Companion, 不会挂太久
    let cb_result = tokio::time::timeout(Duration::from_secs(300), rx)
        .await
        .map_err(|_| anyhow!("OAuth callback 5 分钟超时, 员工没完成登录"))?
        .map_err(|_| anyhow!("OAuth callback channel 关闭, 内部错误"))?;
    let code = cb_result.code;

    // 5. POST /token 换 token
    let token_resp = exchange_code_for_tokens(cfg, &code, &redirect_uri).await?;

    // 6. 解 id_token claims (仅提 user info, 不验签 — gateway 才验签)
    //    Companion 信任 catfish-identity 因为是同机, 真生产场景 (远程 SSO)
    //    这里也应该验签, Phase 2 加.
    // 登录 (authorization_code) 必须有 id_token —— OIDC 规范要求, 缺了说明
    // 对面不是合规的 OIDC provider, 这里 fail-loud 而不是兜底: 登录是整条链的
    // 起点, 起点就将就, 后面每一步都在错误的基础上继续。
    let id_token = token_resp
        .id_token
        .as_deref()
        .ok_or_else(|| anyhow!("authorization_code 响应缺 id_token — 对端不是合规 OIDC provider"))?;
    let claims = decode_id_token_claims_unverified(id_token)?;

    let now = chrono::Utc::now().timestamp();
    let expires_at = now + token_resp.expires_in.unwrap_or(3600);

    let session = AuthSession {
        email: claims.sub,
        name: claims.name.unwrap_or_default(),
        department: claims.department.unwrap_or_default(),
        tier: claims.tier.unwrap_or_else(|| "employee".into()),
        auth_method: "oidc".into(),
        expires_at,
    };

    // 7. 存 token 文件 (~/.catfish/oauth/, BL-FIX32 5/9): access_token + id_token + session info
    save_to_keyring(KEYRING_USERNAME_ACCESS, &token_resp.access_token)?;
    save_to_keyring(KEYRING_USERNAME_ID, id_token)?;
    save_to_keyring(
        KEYRING_USERNAME_USER_INFO,
        &serde_json::to_string(&session)?,
    )?;
    // BL-COMPANION-SILENT-REFRESH (5/23): 落 refresh_token. 老 catfish-identity
    // (没配 refresh_token_store) → 字段缺省 None, 跳过保存. 老员工升级后
    // 第一次仍然走完整 OAuth, 之后续期是免登的.
    if let Some(rt) = &token_resp.refresh_token {
        save_to_keyring(KEYRING_USERNAME_REFRESH, rt)?;
        log::info!("OAuth login OK: user={} dept={} (refresh_token 已落盘)", session.email, session.department);
    } else {
        // 老 server / 没启用 refresh — 清掉旧的, 防误用过期 refresh
        let _ = delete_from_keyring(KEYRING_USERNAME_REFRESH);
        log::info!("OAuth login OK: user={} dept={} (server 未发 refresh_token, 走老 1h 模式)", session.email, session.department);
    }
    // 10/9: 登录成功立刻同步给 hermes —— 原来要等 25 分钟一次的定时同步, 中央地址
    // 变更后重新登录的这段时间里 hermes 还拿着旧令牌, 聊天照样 401。跟 refresh 路径一致。
    if let Err(e) = crate::services::hermes_jwt_sync::sync_all(&token_resp.access_token) {
        log::warn!("[oauth-login] hermes_jwt_sync 挂 (不阻塞登录成功): {e:#}");
    }
    super::oauth_issuer::clear_notice();
    Ok(session)
}

/// Companion 启动时调. 优先级:
///   1. token 文件有未过期 access_token → 用之 (登录员工的真身份)
///   2. CATFISH_DEV_TOKEN 设了 → 用 dev_token (没登录时的开发兜底)
///   3. 都没有 → 返 None, UI 弹登录
///
/// BL-FIX28 (5/9): 优先级翻转. 老序列让 dev_token 比 token 文件优先, OIDC
/// 登录的员工 (alice@example-corp.cn) Companion 还是用 dev_token 调 gateway,
/// gateway 解码 → 'dev-user@catfish.dev', quota / audit / chat 全挂虚构 user.
/// 跟 me.ts BL-FIX26 的优先级对齐: 真 token 优先, env 兜底.
pub fn try_load_session() -> Option<AuthSession> {
    // 1. token 文件 (~/.catfish/oauth/, BL-FIX32) 找真登录态 (OIDC)
    if let Ok(Some(raw)) = load_from_keyring(KEYRING_USERNAME_USER_INFO) {
        if let Ok(session) = serde_json::from_str::<AuthSession>(&raw) {
            let now = chrono::Utc::now().timestamp();
            if session.expires_at > now {
                return Some(session);
            }
            log::info!("token 文件 access_token 过期, fallback 到 dev_token / 弹登录");
        }
    }
    // 2. dev_token 兜底 (没登录 / token 过期)
    if dev_token_from_env().is_some() {
        return Some(AuthSession {
            email: "dev-user".into(),
            name: "Dev User".into(),
            department: "engineering".into(),
            tier: "employee".into(),
            auth_method: "dev_token".into(),
            expires_at: chrono::Utc::now().timestamp() + 86400 * 365,
        });
    }
    // 3. 都没 → UI 弹登录
    None
}

/// 拿 token 给 gateway 调用. **返 id_token 不是 access_token**.
///
/// BL-FIX31 (5/9 林舟诊断): catfish gateway OIDC validator 显式拒绝
/// token_use=access 的真 access_token (auth/oidc.py:159 安全设计 — access_token
/// 一般不该被当 id_token 用). catfish 这套把 id_token 当 gateway API auth,
/// 所以 token 文件里要返 id_token. Tauri 命令名 auth_get_access_token 是沿用
/// OAuth 习惯命名, 真实语义是 "gateway 收的那个 token".
///
/// BL-FIX28 (5/9): 优先 token 文件, dev_token 兜底. 跟 try_load_session 同序.
/// BL-FIX26 (me.ts) 翻转优先级前提是这个函数返真 OIDC token, 而不是 access_token.
pub fn current_access_token() -> Option<String> {
    // 1. token 文件 id_token (OIDC 真登录的, gateway 接受)
    if let Ok(Some(tok)) = load_from_keyring(KEYRING_USERNAME_ID) {
        if !tok.is_empty() {
            return Some(tok);
        }
    }
    // 2. dev_token 兜底 (.env CATFISH_DEV_TOKEN, 仅 dev 模式)
    dev_token_from_env()
}

/// BL-D3 Phase 3.1 (5/9): 拿当前员工 sub (email) — tool-bridge spawn 时注入,
/// 用作 secret-broker rev key + audit. dev_token 时返 'dev-user@catfish.dev'.
pub fn current_user_sub() -> Option<String> {
    try_load_session().map(|s| s.email)
}

/// BL-COMPANION-SILENT-REFRESH (5/23): 拿 refresh_token 跟 /token 换新一对 token, 不弹浏览器.
///
/// 调用前提:
///   - ~/.catfish/oauth/refresh_token 文件存在 (上次 login flow 落的)
///   - catfish-identity 配了 refresh_token_store + 这条 refresh 还在 30 天 TTL 内 + 没 revoked
///
/// rotation 注意: 服务端验完旧 refresh → 标 revoked → 发新 access + 新 refresh.
/// 所以这里成功后必须把新 refresh 也写盘 (覆盖旧的), 否则下次再 refresh 拿旧的 → 400 invalid_grant.
///
/// 失败原因 (返 Err, caller fallback 走完整 OAuth flow 弹浏览器):
///   - refresh_token 文件不存在 (老版 install 没落)
///   - 服务端没启用 refresh_token_store
///   - refresh 也过期了 (闲置 > 30 天)
///   - 网络挂 / catfish-identity 不可达
///   - refresh 被回放 (并发 refresh 撞车第二个)
pub async fn try_refresh_session(cfg: &OidcConfig) -> Result<AuthSession> {
    // 1. 读 refresh_token
    let refresh_token = load_from_keyring(KEYRING_USERNAME_REFRESH)?
        .ok_or_else(|| anyhow!("没有 refresh_token 文件 (老版 install 或登出过), 需要完整 OAuth"))?;
    if refresh_token.is_empty() {
        bail!("refresh_token 文件存在但是空的, 走完整 OAuth");
    }

    // 2. POST /token 换
    let token_url = format!("{}/token", cfg.issuer);
    // P3.5.80 (7/28): issuer 可能是自签 HTTPS (中央端开了 443).
    // Client::new() 用 reqwest 默认严格校验, 自签证书会直接握手失败 ——
    // 浏览器点过"继续前往"不影响这里. 走 trust_central 挂上 IT 推的证书.
    let client = crate::util::http_client::central_client(std::time::Duration::from_secs(30))
        .map_err(|e| anyhow!(e))?;
    let resp = client
        .post(&token_url)
        .form(&[
            ("grant_type", "refresh_token"),
            ("refresh_token", refresh_token.as_str()),
            ("client_id", cfg.client_id.as_str()),
        ])
        .send()
        .await
        .context("调 /token (refresh_token grant) 失败")?;
    if !resp.status().is_success() {
        let status = resp.status();
        let body = resp.text().await.unwrap_or_default();
        // BL-REFRESH-DONT-DELETE-ON-5XX (7/21 林舟 catch "每天登了跑一阵子浏览器
        // 自弹重登 · 时间不固定"): 老逻辑一律 delete 本地 refresh_token · 网络抖
        // / identity 5xx / 429 rate-limit 也删 · 员工一次 glitch 就得撞 401 走
        // 完整 OAuth · 每天遇好几次.
        //
        // 修: 只在 identity 明确说 refresh_token 已失效时才删本地 (400/401/403 ·
        // 语义是 invalid_grant / invalid_client). 5xx / 429 / gateway 抖 · 保留
        // refresh_token · caller 拿 Err · ensure_fresh_access_token 返旧 access
        // (可能还没到期) 或 gateway 撞 401 后 me.ts 弹重登 · 但**下一次 60s poll
        // 会再试** silent refresh · 抖动过了就自动无感恢复.
        //
        // 参考 OAuth 2.0 RFC 6749 §5.2: invalid_grant/invalid_client 都是 400 ·
        // 401 一般是缺 client auth · 都算 client-side 错. 5xx 是 server 错 · 不
        // 表明 grant 失效.
        let identity_says_grant_dead = status == reqwest::StatusCode::BAD_REQUEST
            || status == reqwest::StatusCode::UNAUTHORIZED
            || status == reqwest::StatusCode::FORBIDDEN;
        if identity_says_grant_dead {
            let _ = delete_from_keyring(KEYRING_USERNAME_REFRESH);
            bail!("/token refresh 返 {status}: {body} (identity 明确拒 · 已删本地 refresh_token · 下次走完整 OAuth)");
        }
        // 其他 (5xx / 429 / 302 之类) — 保留 refresh_token, 下次 poll 自动重试
        bail!("/token refresh 返 {status}: {body} (临时故障 · 保留 refresh_token · 下次 poll 会重试)");
    }
    let token_resp: TokenResponse = resp.json().await.context("解析 refresh /token 响应失败")?;

    // 3. 解新 id_token 拿 claims (跟 login flow 同款, 不验签)
    //
    // P3.5.82 (7/29): 缺 id_token 时用 access_token 兜底, **不能整个失败**。
    //
    // 走到这里时服务端**已经消费掉旧 refresh_token 并 rotation 出新的**了。
    // 这一步一失败, 新 token 就跟着丢, 本地留下的是已作废的那个 —— 下次刷新
    // 必被判"已用过", 会话直接死。所以这里的原则是: 只要拿到了新凭证, 就必须
    // 想办法存下来, 宁可用兜底的 claims 来源, 也不能空手而归。
    //
    // 兜底安全: identity 的 access_token 用同一套 user claims 签, aud 是
    // catfish-gateway (在网关接受的 aud 列表里), 拿它当 bearer 可用。
    let id_like = match token_resp.id_token.as_deref() {
        Some(t) => t,
        None => {
            log::warn!(
                "refresh 响应没带 id_token (老版 identity), 用 access_token 兜底 —— \
                 新 refresh_token 照常落盘, 会话不中断"
            );
            &token_resp.access_token
        }
    };
    let claims = decode_id_token_claims_unverified(id_like)?;
    let now = chrono::Utc::now().timestamp();
    let expires_at = now + token_resp.expires_in.unwrap_or(3600);

    let session = AuthSession {
        email: claims.sub,
        name: claims.name.unwrap_or_default(),
        department: claims.department.unwrap_or_default(),
        tier: claims.tier.unwrap_or_else(|| "employee".into()),
        auth_method: "oidc".into(),
        expires_at,
    };

    // 4. 写盘 — access + id + user_info 全更新. refresh_token 也要更 (rotation).
    save_to_keyring(KEYRING_USERNAME_ACCESS, &token_resp.access_token)?;
    save_to_keyring(KEYRING_USERNAME_ID, id_like)?;
    save_to_keyring(
        KEYRING_USERNAME_USER_INFO,
        &serde_json::to_string(&session)?,
    )?;
    if let Some(rt) = &token_resp.refresh_token {
        save_to_keyring(KEYRING_USERNAME_REFRESH, rt)?;
    } else {
        // 服务端没发新 refresh (理论上 rotation 一定发) — 删旧的保安全
        let _ = delete_from_keyring(KEYRING_USERNAME_REFRESH);
        log::warn!("refresh /token 没返新 refresh_token, 已删本地 — 下次过期会走完整 OAuth");
    }

    log::info!(
        "OAuth refresh OK: user={} new exp={} (远端 catfish-identity rotation)",
        session.email, expires_at,
    );

    // BL-HERMES-JWT-SYNC (7/19 Task #15 林舟): silent refresh 完 · 同步 hermes 3 处.
    // 不 sync = hermes daemon 继续用老 JWT · 老 JWT 30 min 后过期 · 员工撞英文.
    // 3 处: ~/.hermes/.env OPENAI_API_KEY / config.yaml model.api_key / auth.json reset.
    if let Err(e) = crate::services::hermes_jwt_sync::sync_all(&token_resp.access_token) {
        log::warn!(
            "[oauth-refresh] hermes_jwt_sync 挂 (不阻塞 refresh 成功): {e:#}"
        );
    }

    Ok(session)
}

/// BL-COMPANION-SILENT-REFRESH (5/23): 给前端调 gateway 用的 token, **保证够新**.
///
/// 行为决策树:
///
/// ```text
///   1. 当前 session 还剩 > 5 分钟 → 返当前 id_token (sync 路径, 不打 IdP)
///   2. session 不存在 / 已过期 / 还剩 < 5 分钟:
///      a. 尝试 refresh (mutex 防并发):
///         - mutex 拿到后再 try_load_session 一次 (可能已经被别人 refresh 完了)
///         - 还需要续 → 调 try_refresh_session → 写盘 → 返新 id_token
///      b. refresh 失败 → log warn → 返当前 (可能过期) id_token / dev_token
///         gateway 验签 401 → me.ts fetchWithAuth 收到 401 → 弹浏览器走完整 OAuth
/// ```
///
/// 这个函数是 async 的, 因为 refresh 涉及 HTTP. 调用方 (auth_get_access_token Tauri
/// 命令) 也是 async, 顺路改.
///
/// 同步路径 (callers in email_scheduler.rs / tool_bridge.rs) 还在调老的
/// `current_access_token()`, 那里仍是"返磁盘上的 token, 可能过期" 的旧行为, 留给
/// 后续 sweep — 优先级低, 因为 chat 路径 (用户实际敲字的入口) 已经覆盖了.
pub async fn ensure_fresh_access_token() -> Option<String> {
    // P3.5.42.10 (林舟 6/20 catch '反复出现登录'): 老逻辑 try_load_session 返 None
    // 时直接 fallback 不试 refresh — 但 access_token 1h 过期跟 refresh_token 30 天 TTL
    // 是两个时间线. user_info 过期不代表 refresh_token 也过期, 应该试.
    //
    // 新逻辑: session None 时也走 refresh 路径 (try_refresh_session 内部读 refresh_token
    // 文件, 文件不存在 / 真过期都会立即返 Err, 自然 fallback 不死循环).
    let session = try_load_session();

    // dev_token 永不过期 (expires_at = now + 365d), 短路
    if let Some(ref s) = session {
        if s.auth_method == "dev_token" {
            return current_access_token();
        }
    }

    // 10/9: 令牌没过期, 但可能是**旧中央**签的 (中央地址改过) —— 网关会一律 401。
    // 先按身份服务现在声明的签发者核一遍, 见 oauth_issuer.rs。
    if session.is_some() {
        if let (Some(tok), Ok(cfg)) = (current_access_token(), OidcConfig::load()) {
            if let super::oauth_issuer::IssuerDrift::Changed { token_iss, current } =
                super::oauth_issuer::check(&cfg, &tok).await
            {
                return handle_issuer_change(&cfg, &token_iss, &current).await;
            }
        }
    }

    // 还很新 → 直接返
    let now = chrono::Utc::now().timestamp();
    if let Some(ref s) = session {
        if s.expires_at - now > REFRESH_WHEN_REMAINING_SECS {
            return current_access_token();
        }
    }

    // 走到这: session 是 None (access_token 过期 + 无 dev_token) 或 session 还在
    // 但快/已过期. 都尝试 refresh (mutex 防并发同时打 IdP).
    let _guard = REFRESH_MUTEX.lock().await;

    // 拿到锁后再读一次盘 — 可能另一个 task 已经 refresh 完了
    if let Some(s2) = try_load_session() {
        if s2.expires_at - now > REFRESH_WHEN_REMAINING_SECS {
            log::debug!("ensure_fresh: 等锁期间 token 已被别人续上, 直接用");
            return current_access_token();
        }
    }

    // 真要去 refresh
    let cfg = match OidcConfig::load() {
        Ok(c) => c,
        Err(e) => {
            log::warn!("ensure_fresh: OidcConfig::load 失败: {e}, 返旧 token, 让 401 走完整 OAuth");
            return current_access_token();
        }
    };
    match try_refresh_session(&cfg).await {
        Ok(_) => {
            log::info!("ensure_fresh: silent refresh 成功, 员工无感");
            current_access_token() // 读刚写盘的新 id_token
        }
        Err(e) => {
            log::warn!(
                "ensure_fresh: silent refresh 失败: {e:#}. 返旧 token, gateway 401 → fetchWithAuth 会弹浏览器走完整 OAuth (用户选定的 fallback)."
            );
            current_access_token()
        }
    }
}

/// 10/9: 令牌是旧中央签的。先用 refresh_token 找**现在的**身份服务换一对 (同一套
/// 身份库只是改了地址时能成, 员工无感); 换不到或换来的还是旧签发者 → 登出, 留下
/// 「中央地址已变更」提示给登录页, 返 None 让前端弹登录, 而不是一直拿旧令牌撞 401。
async fn handle_issuer_change(cfg: &OidcConfig, token_iss: &str, current: &str) -> Option<String> {
    use super::oauth_issuer::{set_notice, token_issuer};
    log::warn!("[issuer] 令牌签发者 {token_iss} ≠ 身份服务现在的 {current} (中央地址变更), 尝试换新令牌");
    let _guard = REFRESH_MUTEX.lock().await;
    // 等锁期间可能别人已经换好了
    if let Some(tok) = current_access_token() {
        if token_issuer(&tok).as_deref() == Some(current) {
            return Some(tok);
        }
    }
    if try_refresh_session(cfg).await.is_ok() {
        if let Some(tok) = current_access_token() {
            if token_issuer(&tok).as_deref() == Some(current) {
                log::info!("[issuer] 已从新中央 {current} 换到令牌, 员工无感");
                return Some(tok);
            }
        }
    }
    log::warn!("[issuer] 换不到新中央的令牌, 登出并提示重新登录");
    let _ = logout();
    set_notice(format!(
        "中央服务地址已变更（{token_iss} → {current}），原登录已失效，请重新登录。"
    ));
    None
}

/// 登出: 清 token 文件 (~/.catfish/oauth/). dev_token 模式下不动 env (那是员工 explicit 设的).
pub fn logout() -> Result<()> {
    let _ = delete_from_keyring(KEYRING_USERNAME_ACCESS);
    let _ = delete_from_keyring(KEYRING_USERNAME_ID);
    let _ = delete_from_keyring(KEYRING_USERNAME_USER_INFO);
    // BL-COMPANION-SILENT-REFRESH (5/23): 清 refresh_token, 不然 logout 后还能续期.
    let _ = delete_from_keyring(KEYRING_USERNAME_REFRESH);
    Ok(())
}

// ============================================================
// 内部 helpers
// ============================================================

#[derive(Debug)]
struct CallbackResult {
    code: String,
}

/// 临时 HTTP server, 收 IdP 重定向回来的 code.
async fn callback_server(
    listener: TcpListener,
    expected_state: String,
    tx: oneshot::Sender<CallbackResult>,
) {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let mut tx_holder = Some(tx);

    loop {
        let (mut socket, _) = match listener.accept().await {
            Ok(v) => v,
            Err(e) => {
                log::warn!("callback accept 失败: {e}");
                return;
            }
        };

        let mut buf = [0u8; 4096];
        let n = socket.read(&mut buf).await.unwrap_or(0);
        let request = String::from_utf8_lossy(&buf[..n]);

        // 第一行: GET /cb?code=xxx&state=yyy HTTP/1.1
        let first_line = request.lines().next().unwrap_or("");
        let path_query = first_line.split_whitespace().nth(1).unwrap_or("");

        let (code, state) = parse_callback_query(path_query);

        let body: &str = if state != expected_state {
            "<h1>❌ state 不匹配</h1><p>可能 CSRF 攻击, 拒绝</p>"
        } else if code.is_empty() {
            "<h1>❌ 没收到 code</h1>"
        } else {
            "<h1>✅ 登录成功</h1><p>关闭这个标签页, 回 Catfish Companion</p>"
        };

        let response = format!(
            "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\n\r\n{}",
            body.len(),
            body,
        );
        let _ = socket.write_all(response.as_bytes()).await;
        let _ = socket.shutdown().await;

        if state == expected_state && !code.is_empty() {
            if let Some(tx) = tx_holder.take() {
                let _ = tx.send(CallbackResult { code });
            }
            return; // 完事, 关 server
        }
        // state 不对或没 code 继续等 (理论不该发生)
    }
}

fn parse_callback_query(path_query: &str) -> (String, String) {
    let q = path_query.split_once('?').map(|(_, q)| q).unwrap_or("");
    let mut code = String::new();
    let mut state = String::new();
    for pair in q.split('&') {
        if let Some((k, v)) = pair.split_once('=') {
            // url decode
            let v = url::form_urlencoded::parse(format!("x={v}").as_bytes())
                .next()
                .map(|(_, vv)| vv.into_owned())
                .unwrap_or_default();
            match k {
                "code" => code = v,
                "state" => state = v,
                _ => {}
            }
        }
    }
    (code, state)
}

fn build_authorize_url(cfg: &OidcConfig, redirect_uri: &str, state: &str) -> String {
    let mut params = HashMap::new();
    params.insert("response_type", "code");
    params.insert("client_id", cfg.client_id.as_str());
    params.insert("redirect_uri", redirect_uri);
    params.insert("scope", cfg.scope.as_str());
    params.insert("state", state);
    let q: String = params
        .iter()
        .map(|(k, v)| format!("{}={}", k, urlencode(v)))
        .collect::<Vec<_>>()
        .join("&");
    format!("{}/authorize?{}", cfg.issuer, q)
}

fn urlencode(s: &str) -> String {
    url::form_urlencoded::byte_serialize(s.as_bytes()).collect()
}


fn random_token(n: usize) -> String {
    let mut buf = vec![0u8; n];
    rand::thread_rng().fill_bytes(&mut buf);
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(&buf)
}

fn open_in_browser(url: &str) -> Result<()> {
    #[cfg(target_os = "macos")]
    {
        std::process::Command::new("open").arg(url).status()?;
    }
    #[cfg(target_os = "linux")]
    {
        std::process::Command::new("xdg-open").arg(url).status()?;
    }
    #[cfg(target_os = "windows")]
    {
        // 7/16 BL-WIN-OAUTH-URL-TRUNCATE 真根因铁证:
        //   之前用 cmd /C start URL, Windows CMD 遇到 & 会当命令分隔符截断 URL.
        //   OAuth URL 含 &client_id / &redirect_uri / &scope / &state 多个 &,
        //   HashMap iteration 无序 → 每次浏览器看到不同 param (只 client_id 或 只 state).
        //
        //   Fix v1 (试过): cmd /C start "" "URL" — 加双引号包 URL. 实测**还是挂**.
        //     Windows start 对 & 有特殊处理, 即使 quote 也可能失败.
        //   Fix v2 (采用): rundll32 url.dll,FileProtocolHandler URL
        //     - Windows 原生打开 URL 方式 (Explorer / IE / 系统 API 内部用的就是这个)
        //     - **不走 shell**, & 不会被解释
        //     - 单参 URL, 无 quote 问题
        //     - 兼容 Win7+
        std::process::Command::new("rundll32.exe")
            .args(["url.dll,FileProtocolHandler", url])
            .status()?;
    }
    Ok(())
}


// Phase 2 给 caller 可见的 Arc 包装, 避免 lifetime 问题. 现在 OidcConfig 是
// 调用时实例化, 不需要 share. Phase 2 加 background refresh / silent renew
// 时启用此 type alias.
#[allow(dead_code)]
pub type SharedConfig = Arc<OidcConfig>;

