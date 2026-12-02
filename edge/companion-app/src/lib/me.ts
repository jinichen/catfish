/** Current user info — 五一 sprint 5/2 RBAC + 多账号切换.
 *
 * GET /api/me 返当前 user 元信息, Companion 用来按角色 conditional render Dashboard.
 *
 * role 规则:
 *   - employee: 看自己 quota / audit
 *   - manager:  +看 managed_departments 列表里的部门 quota / audit
 *   - admin:    全权
 *
 * 多账号切换 (五一 5/2 加):
 *   - GET /api/dev/users 列出 dev_users.yaml 里所有测试账号
 *   - DevUserSwitcher 让用户选, 选中的 token 存 localStorage
 *   - getOverrideToken() 读 localStorage, 有就返, 没有 fallback 到 .env dev token
 */

import { invoke } from "@tauri-apps/api/core";
import {
  hermesApiConfigGet,
  hermesApiAuthHeader,
  fetchProactiveContext,
} from "./tauri";
import { config } from "./env";
import { centralSet, classifyEgress, describeBody, egressHost, egressPurpose } from "./egressRule";
// BL-CSP-PROXY (7/18 林舟): Rust reqwest HTTP 代理 · CSP connect-src 保持严格.
// 前端所有 fetch (fetchWithHermes / fetchWithOAuth doRequest) 走这个, 不直接 fetch().
import { fetchViaProxy } from "./http_proxy";

// BL-ARCH1 P1 (5/10): 加 sysadmin (catfish-identity 超级管理员).
//   sysadmin > admin > manager > employee, RoleGate 在 web 侧做继承.
//   Companion 这边只用来给 WebPortalLink 决定是否显示 "🔐 系统管理" 锚点.
export type Role = "sysadmin" | "admin" | "manager" | "employee";

export interface MeInfo {
  email: string;
  department: string;
  role: Role;
  managed_departments: string[];
  auth_method: string;
  /** 10/31: 这套部署是哪家客户 (中央 CATFISH_CUSTOMER, 没配 = ""; 老版本中央不带这个字段) */
  customer?: string;
}

const _DEV_USER_STORAGE_KEY = "catfish:dev_user_token";

/** 当前选中的 dev token override (localStorage). 没选 → null, 走 .env 兜底. */
export function getOverrideToken(): string | null {
  if (typeof localStorage === "undefined") return null;
  try {
    const t = localStorage.getItem(_DEV_USER_STORAGE_KEY);
    return t && t.trim() ? t : null;
  } catch {
    return null;
  }
}

export function setOverrideToken(token: string | null): void {
  if (typeof localStorage === "undefined") return;
  try {
    if (token) localStorage.setItem(_DEV_USER_STORAGE_KEY, token);
    else localStorage.removeItem(_DEV_USER_STORAGE_KEY);
  } catch {
    /* ignore */
  }
}

// BL-FIX-STALE-TOKEN-CACHE (5/24 林舟"为啥要这样强制才正常"): 删 _cachedEnvToken
// 模块级缓存. 原 bug: Companion 启动早期 invoke('auth_get_access_token') 偶发返
// null (catfish-identity 没起好 / OAuth 还没完成), getToken() 落到 env 兜底链拿
// dev-token-local 并**永久缓存**. 之后即便 silent refresh 把 OAuth 续好, 只要某
// 次 invoke 返 null 就立即回到这个老 cache → gateway 持续 401 → 必须 killall
// Companion 才能恢复.
//
// P39 (5/22 gateway 解耦收尾): 删 gatewayGetDevToken 兜底层. 生产员工机由
// launchctl 起 gateway, 不再暴露 dev token. OAuth 未完成时直接兜到
// "dev-token-local" 让 gateway 401 → fetchWithAuth 触发 auth_login 重登.

/** BL-D3 Phase 3.1 (5/9): export 给 McpRegistryCard 等其他卡复用.
 *
 * BL-FIX26 (5/9 林舟诊断): 优先级修 — OAuth access_token 必须最优先!
 * 之前不读 OAuth, OIDC 登录的员工 (alice@example-corp.cn) Companion 还是
 * 用 dev_token 调 gateway, gateway 解 dev_token → 'dev-user@catfish.dev'
 * (yaml 虚构 user), 写 quota / audit / chat 全到虚构 user 名下, 真员工
 * Dashboard 永远 0. PG 真证: users 表 [alice, demo], quota_events
 * 501 行全是 dev-user.
 *
 * 优先级 (P39 5/22 gateway 解耦收尾 改):
 *   0. OAuth keychain access_token (登录员工的真 token, 最优先)
 *   1. localStorage 切换器 override (dev 调试用)
 *   2. fallback 'dev-token-local' (让 gateway 401 → fetchWithAuth 触发 auth_login)
 *
 * 老 gatewayGetDevToken 层 (读 gateway .env dev_token) 已删 — 生产员工机
 * 不该有 gateway 源码目录, 该 command 生产返错, 只让 OAuth 失败时静默污染
 * token cache. 直接兜到 fallback 值, 走 auth_login 正确路径.
 */
export async function getToken(): Promise<string> {
  // 0. OAuth 登录的真 access_token (BL-FIX26 5/9)
  try {
    const oauth = await invoke<string | null>("auth_get_access_token");
    if (oauth) return oauth;
  } catch {
    // Tauri command 不可用 (Web mode dev) → fallback
  }
  // 1. 切换器选的覆盖
  const override = getOverrideToken();
  if (override) return override;
  // 2. fallback (让 gateway 401 → fetchWithAuth 触发 auth_login 重登)
  return "dev-token-local";
}

/**
 * BL-FIX45 A+ (5/11): 统一 fetch wrapper, 401 自动 reauth + silent retry.
 *
 * 林舟 5/11 截图: 仪表盘"今日话题"显示"拉不到话题, 看 gateway 起没起". 真因是
 * /api/proactive/starter 返 401 (OAuth token 过期), Companion 没自动 reauth.
 *
 * 原 BL-FIX45 A 只改 chat.ts inline 处理 401. 但 me.ts 里 fetchMe / fetchProactiveStarter /
 * fetchQuota / fetchDevUsers 等十几条 inline fetch 各自都没处理 401.
 *
 * 这个 wrapper 把"加 Authorization header + 检测 401 + 自动 reauth + 重发"一次封装,
 * 所有调 gateway 的 API 都改走它. 不再每条 inline 复制粘贴.
 *
 * 用法:
 *   const resp = await fetchWithAuth(url, { method: "POST", body: ... });
 *   if (!resp.ok) ...
 *
 * 行为:
 *   - 自动加 Authorization: Bearer <token>
 *   - 收 401 → 调 tauri auth_login (浏览器 OAuth flow) → 拿新 token → 重发一次
 *   - retry 上限 1 (防死循环, IdP 挂时还会失败但不无限循环)
 *   - 其它错码 (200/404/500/etc) 原样返, caller 自己处理
 *
 * 不处理 (调用方自己):
 *   - 5xx 上游错 (chat.ts BL-FIX45 B 有 fallback 逻辑, 其它 API 看情况)
 *   - 429 quota (各 caller 有 friendly msg)
 *   - 网络断 (caller catch)
 */
/** hermes **自己**的 /api/* 端点前缀 —— 这些走 API_SERVER_KEY, 不是 OAuth JWT。
 *
 * 默认规则是"含 /api/ 就当 catfish-gateway 8999 的, 用 OAuth JWT"。凡是注册在
 * hermes 8642 上、由 `APIServerAdapter._check_auth` 鉴权的端点, 都必须列在这里,
 * 否则会拿错凭据 → 401 → 触发 auth_login → **反复弹登录页**。
 *
 * 已经踩过两次:
 *   7/8  P3.5.198.b  /api/platforms/*  (微信扫码绑定, 每次点都被踢去 IdP)
 *   8/9  P44         /api/catfish/*    (进度探针 3 秒一轮, 登录页一遍遍弹)
 *
 * 加 hermes 端点时**先来这里加一行**。判据: 这个 URL 打到 8642 还是 8999?
 */
export const HERMES_OWNED_API_PREFIXES = [
  "/api/platforms/",
  "/api/catfish/",
] as const;

export async function fetchWithAuth(
  input: RequestInfo | URL,
  init?: RequestInit,
  opts: { skipReauth?: boolean } = {},
): Promise<Response> {
  // BL-AUTH-DECOUPLE-A5 Phase 2 (5/19): hermes 路径走静态 API_SERVER_KEY +
  // X-Catfish-User 透传 user identity. 不再 OAuth 1h JWT (那是给 catfish-gateway
  // 老路径用的). hermes proxy 拿 service token 替换 Authorization 调下游 gateway,
  // identity 从 X-Catfish-User 读. 详见 BL-AUTH-DECOUPLE-A1/A2/A3 + Phase 1 总览.
  //
  // BL-PLUGIN-P7-PROXY-TOKEN-SWAP (6/1): 之前 me.ts 加了 path 感知补丁
  // (/api/* 强制 OAuth 直连 8999) 绕过 hermes P7 catch-all 的 token swap bug.
  // 真元凶定位在 catfish-xcatfish-user plugin _handle_companion_proxy line 521
  // — 透传 client Bearer 没替换. 改 plugin (6/1 audit), me.ts path 感知补丁
  // 退役. 现在 /api/* /v1/* 全走 hermes, plugin P7 替换 service token 转发.
  //
  // 灰度: config.useHermes=false 时仍走老 OAuth 路径 (backward compat + 安全降级).
  //
  // 6/2 BL-API-PATH-AWARE-AUTH (林舟 6/1 必须修): 5/31 退役的 path 感知补丁
  // 重新启用. hermes 0.15.1 升级后 P7 catch-all middleware 时机问题, token swap
  // 不生效, /api/* 走 hermes 仍用 client API_SERVER_KEY, gateway 8999 不认 → 401.
  //
  // 真路由:
  //   /v1/chat/completions, /v1/models       → hermes 8642, useHermes path
  //   /api/* (catfish 自己 endpoint)         → gateway 8999 (我们已改 URL),
  //                                            必须走 OAuth path (gateway 要 OIDC JWT)
  //   /v1/catalog                            → gateway 8999, OAuth path (catalog 公开
  //                                            匿名也 OK 但走 OAuth 兼容认证用户场景)
  //
  // 真修 P7 时机 (BL-P7-EARLY-PATCH) 留周一, 修后此 path 感知补丁仍兼容 (gateway 直连
  // 仍合法, 只是不再必要).
  const url = typeof input === "string"
    ? input
    : input instanceof URL ? input.href : input.url;
  // P3.3.37 (6/12 林舟): /v1/hub/* (SkillsHub) + /v1/wiki/* (WikiHub) 加直连白名单.
  //   gateway 8999 反代 /v1/hub/* → :8997, /v1/wiki/* → :8994, 设计是 Companion
  //   OAuth 直连 gateway, 不该走 hermes proxy 8642 path.
  //   漏配真因: P3.3.18 (wiki, 6/10) + 5/16 SkillsHub 加 fetch URL 时没同步
  //   isGatewayDirectPath 白名单. hermes proxy 对这俩 endpoint 返 500 (实测
  //   curl http://127.0.0.1:8642/v1/hub/skills) — 用户看的 "Load failed" 真因.
  // P3.4.E (6/15 林舟): catfish_direct=1 query 强走 OAuth 直连 gateway 8999, 不走
  //   hermes 8642 agent loop.
  //   真因: hermes _handle_chat_completions (api_server.py:1820) 把 client request 重 framing
  //   成 agent run (调 _run_agent), **完全不读 client 的 tools / tool_choice 字段** —
  //   client 传啥 tools 都被 hermes 丢弃, 改用 hermes 自己注册的 tools 跑 agent loop.
  //   profile.ts (single-shot) + advisor.ts Call 2 (single-shot 转结构化) 需要 tool_choice
  //   强制 LLM 返结构化, 必须 bypass hermes agent loop 直走 catfish-gateway 8999 (LiteLLM
  //   纯 passthrough, OpenAI 协议透传 DeepSeek).
  //   设计点: 不动 hermes 路由 (那是 hermes 核心), 用 query flag 让客户端能按 endpoint
  //   选择是否走 hermes — caller 显式标 catfish_direct=1 才直走 8999.
  // P3.5.198.b (7/8 林舟 catch modal "Invalid API key 401"): /api/platforms/*
  // 是 hermes 独占 namespace (hermes gateway/platforms/*.py 平台协议 endpoint,
  // P30 wechat qr_login start/poll 就落这里, 未来 telegram/discord 等如果也走
  // hermes 一样落这个前缀). exclude 掉让它走 fetchWithHermes 用 API_SERVER_KEY,
  // 别错拿 OAuth JWT 撞 hermes _check_auth 死 401. gateway 8999 侧代码 grep 无
  // /api/platforms/ 冲突, exclude 安全.
  //
  // 同时修 UX: 老逻辑 → OAuth 401 → 触发 invoke("auth_login") 弹浏览器登录页,
  // 员工每次点 "微信扫码绑定" 都被踢去 IdP, 那个"要求网页再登录"就是这里.
  // 8/9 P44 又踩一次同样的坑, 这次代价是**反复弹登录页**:
  //   新端点 /api/catfish/agent-activity 注册在 hermes 8642 上, 走
  //   adapter._check_auth (要 API_SERVER_KEY)。但它含 "/api/" 且不是
  //   "/api/platforms/" → 判成 gateway direct → 拿 OAuth JWT 去撞 hermes
  //   _check_auth → 401 → invoke("auth_login") → 浏览器登录页。
  //   而那个探针**每 3 秒轮询一次**, 于是登录页一遍遍弹。
  //
  // 教训: "/api/ 一律算 gateway" 这条默认规则, 每加一个 hermes 自己的
  // /api/* 端点就要来这里补一次, 而漏补的表现是"莫名其妙要求重新登录",
  // 离真因非常远。所以把 hermes 独占的前缀提成命名常量, 加端点时看得见。
  const isGatewayDirectPath =
    (url.includes("/api/") &&
      !HERMES_OWNED_API_PREFIXES.some((p) => url.includes(p))) ||
    url.includes("/v1/catalog") ||
    url.includes("/v1/edge/") ||
    url.includes("/v1/hub/") ||
    url.includes("/v1/wiki/") ||
    url.includes("catfish_direct=1");

  // 6/8 BL-EMPLOYEE-SELF-SERVE A4 ⭐: transparent log middleware. 包 fetchWithAuth
  // 的真实 dispatch (Hermes / OAuth path), 每个 outbound 请求都记本机 SQLite ~/.catfish/outbound_log.db.
  // 让员工**自己审计** catfish 中央服务交换数据是不是符合 "数据零出端" 承诺.
  // manifesto 公理 2 的 enforcement 层 — 不是 "我们承诺" 而是 "你自己看".
  return logOutbound(url, init, async () => {
    if (config.useHermes && config.hermesAuthHeader && !isGatewayDirectPath) {
      return fetchWithHermes(input, init);
    }
    return fetchWithOAuth(input, init, opts);
  });
}

/** 6/8 A4: transparent log middleware. 调真 fetch + 把元数据和请求内容写本机 SQLite.
 *
 * 失败 silent (Tauri command 挂了不该阻塞 chat). 不记 response body (隐私 + 大).
 * 保留期员工在本机设 (默认 90 天, transparent_log_store.rs).
 *
 * 11/3: 先登记、后落账 (transparent_log_pending.rs)。原来收到回复后才在后台补写一条, 时间是补写那一刻:
 * 窗口在后台被挂起时晚了 17 分钟 (17:01 发出记成 17:21:42), 等回复时 Companion 被关掉 / 页面重载就整条没了
 * (21:56 早安分析, 中央有记录本机没有)。现在 fetch 前登记 (连内容), 回复到了按**发出时间**落账;
 * 没等到回复的由 Rust 那边以「没收到回应」落账。
 *
 * 走 dynamic import 防 storybook / dev mode 没 Tauri 时崩 (跟 env.ts 同 pattern).
 */
async function logOutbound(
  url: string,
  init: RequestInit | undefined,
  realFetch: () => Promise<Response>,
): Promise<Response> {
  const method = (init?.method || "GET").toUpperCase();

  // 10/24: 只记「带内容出本机」「发给第三方」的 (lib/egressRule.ts); 本机 / 拉取 / 心跳不记。
  // 10/25: 连请求内容一起存 (有争议时要说得清发了什么), 防篡改见 transparent_log_store.rs
  const bodyBytes = typeof init?.body === "string" ? new TextEncoder().encode(init.body).length
    : init?.body instanceof Blob ? init.body.size
    : init?.body instanceof ArrayBuffer ? init.body.byteLength
    : init?.body != null ? 1 : 0;
  const kind = classifyEgress(method, url, bodyBytes, centralSet([config.gatewayUrl, config.webUrl]));
  if (kind === null) return realFetch();

  const tsRequest = new Date().toISOString();
  const pendingId = `ui-${tsRequest}-${Math.random().toString(36).slice(2, 10)}`;
  const base = {
    method,
    url,
    requestBytes: bodyBytes,
    category: kind,
    origin: "companion",
    destKind: kind === "content" ? "central" : "third_party",
    destHost: egressHost(url),
    purpose: egressPurpose(url),
    tsRequest,
  };
  // describeBody 不读流 (流式请求体只写一句说明), 发请求前调安全
  const bodyP = describeBody(init?.body).catch(() => undefined);
  // 登记不阻塞请求; 落账前等它写完, 免得落账先到、登记后到留下一条孤儿登记
  const beginP = (async () => {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("transparent_log_begin", { id: pendingId, req: { ...base, requestBody: await bodyP } });
  })().catch(() => undefined);

  let resp: Response | null = null;
  let networkErr: unknown = null;
  try {
    resp = await realFetch();
  } catch (e) {
    networkErr = e;
  }

  // 后台落账 (不 await 不阻塞主 fetch)
  void (async () => {
    try {
      await beginP;
      const { invoke } = await import("@tauri-apps/api/core");
      let respSummary: string | undefined;
      let respBytes: number | undefined;
      if (resp) {
        const ctype = resp.headers.get("content-type") || "";
        respSummary = `${resp.status} ${ctype.split(";")[0] || "unknown"}`;
        const clen = resp.headers.get("content-length");
        if (clen) respBytes = Number(clen);
      }
      await invoke("transparent_log_record", {
        req: {
          ...base,
          requestBody: await bodyP,
          pendingId,
          status: resp?.status,
          responseBytes: respBytes,
          responseSummary: respSummary,
          error: networkErr ? String(networkErr) : undefined,
        },
      });
    } catch {
      // silent. transparent log 是辅助, 挂了不影响主 fetch.
    }
  })();

  if (networkErr) {
    throw networkErr;
  }
  return resp!;
}

/** BL-AUTH-DECOUPLE-A5 (5/19): hermes 静态 key 路径. 不 reauth (key 不会过期).
 *
 * hermes API_SERVER_KEY 是常驻 static token, 401 没 reauth 必要; 真 401 说明 hermes
 * 自己挂了 / key 错配, 让 caller 看 raw 错码自己决定 (大部分 caller 现在 friendly msg).
 */
async function fetchWithHermes(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  const headers = new Headers(init?.headers || {});
  headers.set("Authorization", config.hermesAuthHeader!);
  // X-Catfish-User: 真员工 email. hermes proxy 据此把请求路给下游 gateway,
  // gateway 用这个 email 取 user (BL-AUTH-DECOUPLE-A1 service token + X-Catfish-User
  // 约定). 拿不到 (未登录 / IdP 挂) 不带, 让 hermes 拒 401 — 不静默走错 user.
  try {
    const email = await getCurrentUserEmail();
    if (email) headers.set("X-Catfish-User", email);
  } catch {
    /* keychain 没 token → 不带 header, hermes 401, caller 触发登录 */
  }
  // BL-CSP-PROXY (7/18): 走 Rust reqwest 代理, CSP 严格. fetchViaProxy auto-detect
  // stream (chat completions 走 event bridge, 其他一次拿完 body).
  const urlStr = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  return fetchViaProxy(urlStr, { ...init, headers });
}

/** P3.5.42.11 (林舟 6/20 catch '反复弹认证'): auth_login 全局节流.
 *
 * 老 bug: 多个 fetchWithOAuth 并发撞 401, 各自 invoke('auth_login') 弹 N 次浏览器;
 * 离单位 IdP 不可达时 invoke 立即失败, 下次再撞 401 又弹, 反复.
 *
 * 节流策略:
 *   - inflight: auth_login 在跑时, 后续 401 等同一 promise, 不再启第二个
 *   - cooldown: 上次 auth_login 失败 30s 内, 不再 invoke (let 401 透传 silent)
 *     成功的话 cooldown 不生效 (新 token 已写盘, 下次 fetch 该过)
 */
let _authLoginInFlight: Promise<void> | null = null;
let _authLoginLastFailMs = 0;
const _AUTH_LOGIN_FAIL_COOLDOWN_MS = 30_000;

/** BL-AUTH-DECOUPLE-A5 (5/19): 老 catfish-gateway 直调路径 (灰度回退). 保留旧 reauth 行为. */
async function fetchWithOAuth(
  input: RequestInfo | URL,
  init?: RequestInit,
  opts: { skipReauth?: boolean } = {},
): Promise<Response> {
  const doRequest = async (token: string): Promise<Response> => {
    const headers = new Headers(init?.headers || {});
    headers.set("Authorization", `Bearer ${token}`);
    // BL-CSP-PROXY (7/18): 走 Rust reqwest 代理, CSP 严格.
    const urlStr = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    return fetchViaProxy(urlStr, { ...init, headers });
  };

  let token = await getToken();
  let resp = await doRequest(token);

  if (resp.status === 401 && !opts.skipReauth) {
    // BL-FIX-STALE-TOKEN-CACHE (5/24): 撞 401 第一时间 invalidate user email cache.
    // 老 bug: 启动早期 _cachedUserEmail 可能存了错 email (whoami 半成功 / 刚登录中),
    // 之后 401 reauth 流程拿不到正确 email 路 hermes 头, 同样 401 死循环.
    _cachedUserEmail = null;

    // P3.5.42.11: cooldown — 上次 auth_login 失败 30s 内, 不再 invoke
    const now = Date.now();
    if (_authLoginLastFailMs > 0 && now - _authLoginLastFailMs < _AUTH_LOGIN_FAIL_COOLDOWN_MS) {
      // 离单位 IdP 不可达时反复 invoke 没意义, silent 透传 401
      return resp;
    }

    // P3.5.42.11: inflight — 已经在弹了, 等同一 promise 不再启第二个浏览器
    if (_authLoginInFlight) {
      try {
        await _authLoginInFlight;
      } catch {
        return resp;
      }
    } else {
      _authLoginInFlight = (async () => {
        try {
          await invoke("auth_login");
          // 5/18 BL-COMPANION-AUTO-RELOGIN: 通知 useAuth 刷新 — 不然 LoginGate /
          // AuthBanner / DevUserSwitcher 的 state 还停在过期那一刻, 显错信息.
          try {
            window.dispatchEvent(new CustomEvent("catfish:auth-refreshed"));
          } catch {
            // 不支持 CustomEvent 的极老环境 (不太可能在 Tauri webview), silent
          }
          _authLoginLastFailMs = 0;  // 成功 → 清 cooldown
        } catch (e) {
          _authLoginLastFailMs = Date.now();  // 失败 → 开 cooldown
          throw e;
        } finally {
          _authLoginInFlight = null;
        }
      })();
      try {
        await _authLoginInFlight;
      } catch {
        // auth_login 失败 (用户关浏览器 / IdP 不可达) → 原 401 透传给 caller
        return resp;
      }
    }
    // 拿新 token 重发一次, 不再 retry (防死循环)
    token = await getToken();
    resp = await doRequest(token);
  }

  return resp;
}

/** BL-AUTH-DECOUPLE-A5 (5/19): 读当前登录员工 email — hermes 路径必须传 X-Catfish-User.
 *
 * 走 auth_whoami Tauri 命令读 keychain OAuth token 解出来的 email (一次 IPC ~1ms).
 * 缓存到 memory (单 process 单员工, 切账号要重启). 不缓 localStorage — 避免脏 cache.
 */
let _cachedUserEmail: string | null = null;
export async function getCurrentUserEmail(): Promise<string | null> {
  if (_cachedUserEmail) return _cachedUserEmail;
  try {
    const who = await invoke<{ authenticated: boolean; email?: string | null }>(
      "auth_whoami",
    );
    if (who.authenticated && who.email) {
      _cachedUserEmail = who.email;
      return who.email;
    }
  } catch {
    /* Tauri 命令不可用 / 没登录 → null */
  }
  return null;
}

/** 测试钩子 — 单测重置 email cache. 生产代码不调. */
export function _resetUserEmailCacheForTest(): void {
  _cachedUserEmail = null;
}

export async function fetchMe(): Promise<MeInfo> {
  // BL-FIX45 A+ (5/11): 走 fetchWithAuth, 401 自动 reauth.
  // BL-AUTH-DECOUPLE-A5 (5/19): backendUrl 路径, hermes proxy 转 gateway.
  const url = `${config.gatewayUrl}/api/me`;
  const resp = await fetchWithAuth(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return (await resp.json()) as MeInfo;
}

export interface DepartmentQuota {
  department: string;
  day: { used: number; limit: number };
  top_users: { user_email: string; tokens_used: number }[];
  viewer_role: Role;
}

export async function fetchDepartmentQuota(dept: string): Promise<DepartmentQuota> {
  // BL-FIX45 A+ (5/11): 走 fetchWithAuth, 401 自动 reauth.
  const url = `${config.gatewayUrl}/api/quota/department/${encodeURIComponent(dept)}`;
  const resp = await fetchWithAuth(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return (await resp.json()) as DepartmentQuota;
}

export interface DepartmentAudit {
  department: string;
  since_ms: number;
  request_count: number;
  total_tokens: number;
  by_model: { model: string; count: number; total_tokens: number }[];
  by_user: { user_email: string; count: number; total_tokens: number }[];
  viewer_role: Role;
}

export async function fetchDepartmentAudit(dept: string): Promise<DepartmentAudit> {
  // BL-FIX45 A+ (5/11): 走 fetchWithAuth, 401 自动 reauth.
  const url = `${config.gatewayUrl}/api/audit/department/${encodeURIComponent(dept)}`;
  const resp = await fetchWithAuth(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return (await resp.json()) as DepartmentAudit;
}

// ── BL-EMPLOYEE-PRIVACY-VERIFICATION (#79, 5/25): 员工自查中央存了我啥 ──
//
// /api/audit/me 返本员工的 metadata (无 prompt / response 文本).
// PrivacyCard + privacy-audit CLI 都用这条.

export interface MyAuditSummary {
  user_email: string;
  department: string;
  since_ms: number;
  schema_note: string;
  request_count: number;
  total_tokens: number;
  by_model: { model: string; count: number; total_tokens: number }[];
  first_seen_ts: number | null;
  last_seen_ts: number | null;
  /** 6/2 BL-PRIVACY-CARD-QUOTA-PROGRESS: 员工本日 token 上限. 0 = 不限.
   * PrivacyCard 用来渲染"本月配额 ███░░ 用了 / 上限" 进度条. */
  quota_day_limit: number;
}

export async function fetchMyAudit(): Promise<MyAuditSummary> {
  const url = `${config.gatewayUrl}/api/audit/me`;
  const resp = await fetchWithAuth(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return (await resp.json()) as MyAuditSummary;
}

// ── P3.5.59 Phase 2 (6/22 林舟 catch "把中央端完成"): 单员工 LLM perf 聚合
// 走 gateway_audit 表 (含 latency_ms / ttft_ms), 跟 /api/audit/me 互补.

export interface RemoteLlmPerfSummary {
  user_email: string;
  since_ms: number;
  window_hours: number;
  schema_note: string;
  request_count: number;
  ok_count: number;
  error_count: number;
  total_tokens: number;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  latency_p99_ms: number | null;
  ttft_p50_ms: number | null;
  ttft_p95_ms: number | null;
  by_model: Array<{
    model: string;
    count: number;
    total_tokens: number;
    p50_ms: number | null;
  }>;
  /** 'pg' (生产 PG) | 'jsonl' (dev / 私有部署 fallback) | 'none' (没数据) */
  source: "pg" | "jsonl" | "none";
}

export async function fetchMyLlmPerf(hours: number = 24): Promise<RemoteLlmPerfSummary> {
  const url = `${config.gatewayUrl}/api/audit/me/perf?hours=${hours}`;
  const resp = await fetchWithAuth(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return (await resp.json()) as RemoteLlmPerfSummary;
}

// ── 多账号切换器 (dev only) ──────────────────────────────────

export interface DevUser {
  email: string;
  name: string;
  department: string;
  role: Role;
  managed_departments: string[];
  token: string; // dev 模式才暴露 (生产 prod 这端点 404)
}

/** 列 dev_users.yaml 配置的所有测试账号. 生产模式 (prod) 端点 404, 切换器隐藏. */
export async function fetchDevUsers(): Promise<DevUser[] | null> {
  try {
    // 5/23 BL-FETCH-DEV-USERS-AUTH (林舟): 老代码裸 fetch 不带 Authorization,
    // hermes proxy 强制 Bearer API_SERVER_KEY → 直接 401, 不到 catfish-gateway 那步.
    // 老注释说 "401 时降级 null 已被 try-catch 兜住" — 功能 OK 但 console 一直打
    // 红色 "Failed to load resource: 401" 误导员工以为有 bug. 修法: 跟 chat.ts
    // 同款拿 hermes auth header (Bearer API_SERVER_KEY), 401 噪音消失.
    let hermesAuth: string | null = null;
    try {
      const hcfg = await hermesApiConfigGet();
      if (hcfg?.enabled && hcfg?.has_key) {
        hermesAuth = await hermesApiAuthHeader();
      }
    } catch {
      // Tauri 命令挂 / hermes proxy 没启用 → 裸 fetch 走老路径 (有 401 也吃了)
    }

    const url = `${config.gatewayUrl}/api/dev/users`;
    const headers: Record<string, string> = {};
    if (hermesAuth) headers["Authorization"] = hermesAuth;
    // BL-CSP-PROXY (7/18): 走 Rust reqwest 代理, CSP 严格.
    const resp = await fetchViaProxy(url, { headers });
    if (!resp.ok) return null; // 404 / prod / 仍 401 (走老 gateway 路径无 hermes auth)
    const data = (await resp.json()) as { users: DevUser[] };
    return data.users || [];
  } catch {
    return null;
  }
}

// ── Manager: 改部门 quota (BL-D8 RBAC manager 第二轮) ────────


export async function updateDepartmentQuota(
  dept: string,
  tokensPerDay: number,
): Promise<{ ok: boolean; tokens_per_day?: number; detail?: string }> {
  // BL-FIX45 A+ (5/11): 走 fetchWithAuth, 401 自动 reauth.
  const url = `${config.gatewayUrl}/api/quota/department/${encodeURIComponent(dept)}`;
  const resp = await fetchWithAuth(url, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ tokens_per_day: tokensPerDay }),
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const j = await resp.json();
      detail = j.detail || detail;
    } catch {
      /* ignore */
    }
    return { ok: false, detail };
  }
  const j = await resp.json();
  return { ok: true, tokens_per_day: j.tokens_per_day };
}


// ── Admin: 全局聚合 (BL-D8 RBAC admin 视图) ─────────────────


export interface GlobalQuota {
  since_ms: number;
  top_departments: { department: string; request_count: number; tokens_used: number }[];
  viewer_role: Role;
}


export async function fetchGlobalQuota(): Promise<GlobalQuota | null> {
  // BL-FIX45 A+ (5/11): 走 fetchWithAuth, 401 自动 reauth.
  const resp = await fetchWithAuth(`${config.gatewayUrl}/api/quota/global`);
  if (!resp.ok) return null;
  return (await resp.json()) as GlobalQuota;
}


export interface GlobalAudit {
  since_ms: number;
  request_count: number;
  total_tokens: number;
  active_users: number;
  active_departments: number;
  by_model: { model: string; count: number; total_tokens: number }[];
  by_department: { department: string; count: number; total_tokens: number }[];
  by_user: { user_email: string; department: string; count: number; total_tokens: number }[];
  viewer_role: Role;
}


export async function fetchGlobalAudit(): Promise<GlobalAudit | null> {
  // BL-FIX45 A+ (5/11): 走 fetchWithAuth, 401 自动 reauth.
  const resp = await fetchWithAuth(`${config.gatewayUrl}/api/audit/global`);
  if (!resp.ok) return null;
  return (await resp.json()) as GlobalAudit;
}


// ── 主动闲聊 (BL-E13 C-MVP) ──────────────────────────────────
//
// BL-PROACTIVE-STARTER-KILL (7/24 林舟): fetchProactiveStarter 整个函数砍了 —
// Dashboard ProactiveCard 和 useProactiveScheduler 死时间 push 都用它, 两处都
// 因为 3 环 bug 被砍 (gateway 只拿 journal_tail 延迟 + memory sync_turn 节流
// 不同步 + LLM 无历史 dedupe → 员工体感 "刚说过又问"). gateway
// /api/proactive/starter endpoint 无害保留 (后端稳定, 前端无 caller).
//
// ProactiveStarter interface 保留 — fetchContextualStarter (下方) 仍用它做返值
// 类型. contextual 只在 useProactiveTriggers 事件触发 (silence/deadline/focus)
// 时调, 场景不重复不 spam.

export interface ProactiveStarter {
  starter: string;
  context_hint: string;
  source: "llm" | "fallback";
}

/** 5/6 BL-E13.5 真主动 Phase B: 信号触发的针对性 starter.
 *
 * signal_kind: 'silence' | 'deadline' | 'focus'
 * context: 各 signal 类型对应字段, 跟 gateway proactive._SIGNAL_KIND_PROMPTS 对齐
 *
 * 超时 / gateway 挂 → 返 null, caller (useProactiveTriggers) 用本地模板兜底.
 *
 * 10/30: 超时 5s → 15s。原来 5s 太紧: 网关那边模型开着思考要 7–19s, 每次都是这里先放弃
 * 用本地模板, 网关的模型白跑一趟 (token 照扣, 中央门户配额日志里一串「未标来源」就是它)。
 * 网关已经关了这一步的思考, 一般几秒内回来; 这里放宽是兜底 —— 主动搭话是后台往对话里
 * 插一句, 没有人在等, 多等几秒没关系, 白烧 token 才有关系。网关那跳等 12s, 比这里短。
 */
const CONTEXTUAL_STARTER_TIMEOUT_MS = 15_000;
export async function fetchContextualStarter(
  signalKind: "silence" | "deadline" | "focus",
  context: Record<string, unknown>,
): Promise<ProactiveStarter | null> {
  try {
    // BL-PROACTIVE-DECOUPLE v2 (5/26 CORS 修): last_model 从 header 挪 body 字段,
    // 跟 /api/proactive/starter 同款 (绕 hermes proxy CORS allowlist).
    let lastModel = "";
    try {
      const ctx = await fetchProactiveContext();
      if (ctx.last_model) lastModel = ctx.last_model;
    } catch (e) {
      console.warn("[proactive contextual] fetchProactiveContext 失败:", e);
    }

    // BL-FIX45 A+ (5/11): 走 fetchWithAuth, 401 自动 reauth.
    const url = `${config.gatewayUrl}/api/proactive/contextual`;
    const ctrl = new AbortController();
    const t = window.setTimeout(() => ctrl.abort(), CONTEXTUAL_STARTER_TIMEOUT_MS);
    try {
      const resp = await fetchWithAuth(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          signal_kind: signalKind,
          context,
          last_model: lastModel,  // BL-PROACTIVE-DECOUPLE v2: body 字段, 不再 header
        }),
        signal: ctrl.signal,
      });
      if (!resp.ok) return null;
      const data = (await resp.json()) as ProactiveStarter;
      // gateway 返 source=fallback + starter 空 — 让 caller 用本地模板
      if (!data.starter) return null;
      return data;
    } finally {
      window.clearTimeout(t);
    }
  } catch {
    return null;
  }
}
