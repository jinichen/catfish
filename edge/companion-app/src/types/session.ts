/**
 * 与 Rust commands::sessions::SessionMeta / SessionMessage / SessionDetail 严格对齐。
 * 数据源是 ~/.hermes/state.db 的 sessions / messages 表。
 *
 * NOTE: Hermes 不记录会话的 cwd / 项目目录，前端用 title 替代项目维度的展示。
 */

export interface SessionMeta {
  id: string;
  /** 人话标题 —— 员工自己起或 Hermes 推断；为空则 fallback 显示 id */
  title: string | null;
  model: string;
  /** ISO-8601 UTC */
  startedAt: string;
  endedAt?: string;
  /** 结束原因，例如 "cli_close"；为空表示会话还活着 */
  endReason?: string;
  messageCount: number;
  /** input + output + cache_read + cache_write + reasoning 之和 */
  totalTokens: number;
  /** "cli" / "companion" / undefined (老数据) —— sidebar 区分来源加 badge 用 */
  source?: string;
  /** BL-SESSION-MGMT A (5/15): 首条 user message 前 80 字, title 没生成时 sidebar 用作 fallback. */
  firstUserMessage?: string;
  /** BL-LONG-RUNNING-V1-PHASE-E (6/1): "可能在 hermes 后台仍跑" 的 heuristic.
   *  Rust 端从 state.db 算: ended_at IS NULL + end_reason IS NULL + 最近 5 分钟有消息.
   *  Companion 关 / 重启后 streamRegistry 内存丢, 这字段帮员工识别"昨天那个长任务跑完没".
   *  跟 streamRegistry 实时标识区分: streamRegistry 100% 在跑, 这个是"可能". */
  isPossiblyStreaming: boolean;
  /** 12/13: 最后一条消息的时间 (ISO-8601 UTC), 没消息就是开始时间。Rust 端按它排序, sidebar 按它分「今天/本周」、显示「几天前」。 */
  lastActiveAt?: string;
}

/** 单条消息 —— 跟 Rust SessionMessage 对齐, resume 时会 map 成 ChatMessage 灌进 store */
export interface SessionMessage {
  id: number;
  role: "user" | "assistant" | "system" | "tool" | string;
  content: string;
  /** OpenAI tool_calls JSON 字符串, 没工具调用就 undefined */
  toolCalls?: string;
  toolCallId?: string;
  toolName?: string;
  /** hermes 自己打的显示标记 (Rust sessions.rs SessionMessage.display_kind):
   *  "compaction" | "hidden" | "internal_notification" | "failed_turn"; 老库 / 没标 → undefined */
  displayKind?: string;
  /** failed_turn 的失败原因 (display_metadata.error) */
  displayError?: string;
  /** ISO-8601 UTC */
  timestamp: string;
}

export interface SessionDetail {
  meta: SessionMeta;
  /** 全部消息 (timestamp asc) —— Plan C Week 3 resume 用 */
  messages: SessionMessage[];
}
