/**
 * 定时任务监控 · P3.5.105 (6/25 林舟 catch「定时任务跑没跑结果如何都看不到」)
 *
 * 2026-08-15 从 lib/tauri.ts 切出来 (1309 行超限)。纯搬迁, 逻辑一行未改。
 * 边界照抄原文件里作者早就画好的 `// ── xxx ──` 分节, 不是我另起的划分。
 *
 * lib/tauri.ts 现在是 barrel, 只做 re-export —— 62 个调用方一行没动。
 */

import { invoke as rawInvoke } from "@tauri-apps/api/core";

// ── P3.5.105 (6/25 林舟 catch '定时任务跑没跑结果如何都看不到'): cron 监控 ──

/** ~/.hermes/cron/jobs.json 真 schema (25 字段, nullable 严格按真数据). */
export interface CronJob {
  id: string;
  name: string;
  prompt?: string | null;
  skills: string[];
  skill?: string | null;
  model?: string | null;
  schedule?: { kind?: string; expr?: string; display?: string } | null;
  schedule_display?: string | null;
  repeat?: { times?: number | null; completed?: number } | null;
  enabled: boolean;
  state: string;
  paused_at?: string | null;
  paused_reason?: string | null;
  created_at?: string | null;
  next_run_at?: string | null;
  last_run_at?: string | null;
  /** "ok" / "error" / "delivery_failed" (跑完了但没送到微信等渠道) / "cancelled" */
  last_status?: "ok" | "error" | "delivery_failed" | "cancelled" | string | null;
  last_error?: string | null;
  last_delivery_error?: string | null;
  deliver?: string | null;
  // P3.5.106 P27 (6/25): 自动重试 5/10/15 三档状态
  catfish_retry_attempt?: number | null; // 0/1/2/3
  catfish_retry_exhausted?: boolean | null; // 3 次都失败后 true
}

export interface CronOutputMeta {
  timestamp: string;
  size_bytes: number;
  snippet: string;
}

/** 读 ~/.hermes/cron/jobs.json 返 jobs[]. 0 hermes 不影响, 返空 list. */
export const cronJobsList = () => rawInvoke<CronJob[]>("cron_jobs_list");

/** 列单 job 历史 outputs (按 mtime 倒序, limit 默认 10). */
export const cronJobOutputs = (jobId: string, limit?: number) =>
  rawInvoke<CronOutputMeta[]>("cron_job_outputs", { jobId, limit });

/** 读单个 output .md 完整内容. */
export const cronJobOutputRead = (jobId: string, timestamp: string) =>
  rawInvoke<string>("cron_job_output_read", { jobId, timestamp });

/** POST /api/cron/jobs/{id}/pause 走 P26 endpoint (走 hermes Python public function). */
export const cronJobPause = (jobId: string, reason?: string) =>
  rawInvoke<void>("cron_job_pause", { jobId, reason });

/** POST /api/cron/jobs/{id}/resume */
export const cronJobResume = (jobId: string) =>
  rawInvoke<void>("cron_job_resume", { jobId });

/** DELETE /api/cron/jobs/{id} — 真删 jobs.json 条目 + 清 output. */
export const cronJobDelete = (jobId: string) =>
  rawInvoke<void>("cron_job_delete", { jobId });

/** 11/09: 马上跑一次 (hermes 原生 POST /api/jobs/{id}/run, 不动排期)。提醒条上的「重跑」。 */
export const cronJobRun = (jobId: string) => rawInvoke<void>("cron_job_run", { jobId });

export interface CronJobCreateArgs {
  name: string;
  /** cron 表达式 ("0 8 * * 1") 或本地时间 ISO ("2026-11-10T16:00") */
  schedule: string;
  prompt: string;
  /** 一次性任务传 1 */
  repeat?: number;
}
/** 11/09: 建一条定时任务 (hermes 原生 POST /api/jobs, deliver=local —— 结果由提醒条报)。 */
export const cronJobCreate = (args: CronJobCreateArgs) =>
  rawInvoke<CronJob>("cron_job_create", { args: { ...args, repeat: args.repeat ?? null } });

// BL-COMPANION-HERMES-API-CONFIG (5/19 Phase 2-2A): 暴露 hermes API server 配置
// 给 chat.ts. 不返 key (key 在 Rust 端拼 header, 不发 JS, 防 XSS / 误 log).
// Phase 2-2B 实施 chat.ts 切换时读这个判断走 gateway 还是 hermes.
export interface HermesApiConfigPublic {
  enabled: boolean;
  url: string;
  has_key: boolean;
}
export const hermesApiConfigGet = () =>
  rawInvoke<HermesApiConfigPublic>("hermes_api_config_get");
// BL-COMPANION-CHAT-SWITCH-TO-HERMES (5/19 Phase 2-2B): 拿完整 "Bearer <key>"
// 字符串塞 fetch headers. enabled=false 或没 key → 返 null, caller fallback gateway.
export const hermesApiAuthHeader = () =>
  rawInvoke<string | null>("hermes_api_auth_header");
export interface CreateDraftArgs {
  to: string;
  subject: string;
  body: string;
  cc?: string;
  bcc?: string;
  inReplyTo?: string;
  account?: string;
  /** 9/26: 改草稿 —— 被替换的旧草稿 id */
  replaces?: string;
  /** 10/29: 附件的本地路径 */
  attachments?: string[];
  /** 10/29: 改草稿时要保留的旧草稿附件 (文件名) —— 旧草稿存完新的就去掉了, 不带过去就丢 */
  keepAttachments?: string[];
  /** 11/12: 附件合计上限 (MB), 员工在「邮件 → 设置」里改 */
  maxAttachMb?: number;
  /** 11/18: 转发 —— 原邮件 id; 后台把原文接在正文 (附言) 后面、原附件一并带上 */
  forward?: string;
  /** 12/16: 转发时员工去掉的原附件 (文件名) */
  dropForwardAttachments?: string[];
}
/** 10/29: 写邮件「添加附件」选中的文件 */
export interface PickedAttachment {
  path: string;
  name: string;
  size: number;
}
/** 原生多选文件框; 取消返回空数组 */
export const emailPickAttachments = () => rawInvoke<PickedAttachment[]>("email_pick_attachments");
/** 12/09: 拖进来的文件一段 (base64) 写进本机暂存, 第一段 path=null, 后面传第一段交回的 path */
export const emailStageDroppedPart = (path: string | null, name: string, dataB64: string) =>
  rawInvoke<PickedAttachment>("email_stage_dropped_part", { path, name, dataB64 });
export const emailCreateDraft = (args: CreateDraftArgs) =>
  rawInvoke<string>("email_create_draft", {
    to: args.to,
    cc: args.cc ?? null,
    bcc: args.bcc ?? null,
    subject: args.subject,
    body: args.body,
    inReplyTo: args.inReplyTo ?? null,
    account: args.account ?? null,
    replaces: args.replaces ?? null,
    attachments: args.attachments ?? null,
    keepAttachments: args.keepAttachments ?? null,
    maxAttachMb: args.maxAttachMb ?? null,
    forward: args.forward ?? null,
    dropForwardAttachments: args.dropForwardAttachments ?? null,
  });
/** id → "急" | "中" | "低" map, scheduler 后台评级缓存. */
/** 9/27: 邮件 id 改名表 {旧 id: 新 id} (IMAP id 里的 UIDVALIDITY 从 0 改成真值)。 */
export const emailIdMigrationMap = () =>
  rawInvoke<Record<string, string>>("email_id_migration_map");
export const emailUrgencyMap = () =>
  rawInvoke<Record<string, string>>("email_urgency_map");

/** 8/21 分诊升级: 一封邮件的行动分诊 (知悉/要回/要办 + 截止日)。 */
export interface EmailActionEntry {
  /** "知" | "回" | "办" */
  action: string;
  /** YYYY-MM-DD, 只有 回/办 且邮件里有明确日期才有 */
  deadline?: string;
}

/** BL-EMAIL-URGENCY-BADGE (5/18): 前端主动评级一批邮件 (历史邮件也能评).
 * 已 cache 的跳过, 只评新 id. 返完整 cache snapshot.
 * 性能: 一次评 batch (LLM 调一次), 前端最好 batch <=30 避免 prompt 太长.
 *
 * 8/21 分诊升级: 传 body_text (列表场景的 snippet) —— 分诊要看正文才提得出
 * 截止日; 返回从裸 urgency map 变 {urgency, actions} (同一次 LLM 调用三个产出)。 */
export const emailClassifyNow = (
  items: Array<{
    id: string;
    subject: string;
    sender: string;
    account?: string;
    date?: string;
    is_read?: boolean;
    body_text?: string;
    /** 10/31: 分诊判「直接发给我 / 抄送我 / 群发」用 */
    recipients?: string[];
    cc?: string[];
  }>,
) =>
  rawInvoke<{
    urgency: Record<string, string>;
    actions: Record<string, EmailActionEntry>;
  }>("email_classify_now", { items });

/** catfish-email list --json 单条 message 的 schema. 字段跟 base.py Message dataclass 对齐. */
export interface EmailDigestItem {
  id: string;
  account: string;
  folder: string;
  subject: string;
  sender: string;
  date: string;          // ISO-8601 UTC
  is_read: boolean;
  has_attachments: boolean;
  body_text: string;     // list 场景为 snippet
  /** 收件人 / 抄送 (base.py Message 本来就有, 客户端不给时为空数组或缺省) */
  recipients?: string[];
  cc?: string[];
  // P3.5.58 (6/22 林舟 catch "有回复了为啥还让小鲶处理"): RFC 822 thread chain
  // 三件套, 让 isReplied(msg, list) 算法可靠判定 — ∃ R: R.in_reply_to ==
  // M.message_id OR M.message_id ∈ R.references.split().
  // 老邮件 / 老 Mail.app 版本可能为 undefined, 算法兜空.
  message_id?: string;   // RFC 822 Message-ID, 形如 <abc@x.com>
  in_reply_to?: string;  // RFC 822 In-Reply-To, 直接父级 Message-ID
  references?: string;   // RFC 822 References, 空格分隔的完整祖先链

  // ─── 档案馆 (9/21) ────────────────────────────────────────
  /** 原文已落到本地档案**并且独立回读核对过**。注意不是"写过"。 */
  archived?: boolean;
  /** 服务器上还有没有这封。
   *
   *  false 时删除/标已读这些写操作**做不了** —— 后端 _locate() 会抛
   *  DataNotFoundError。界面要据此禁按钮并说明原因, 不能让员工点了才报错。
   *  老数据/非 IMAP 来源没有这个字段, 按 true 处理 (原有行为不变)。 */
  on_server?: boolean;
}
/** catfish-email accounts --json 单条 schema.
 * BL-EMAIL-MULTI-CLIENT (5/18): 多客户端时每个 account 多了 client 字段标识来源.
 */
export interface EmailAccountItem {
  name: string;
  address: string;
  is_default: boolean;
  client?: string;  // apple_mail / foxmail_mac, 老 CLI 输出可能没这字段
  can_draft?: boolean;  // 12/09: 这个来源能不能写新邮件, 老 CLI 没这字段 (当能)
}
