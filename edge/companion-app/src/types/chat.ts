/** 聊天会话的核心类型 —— 给 useChat / Chat tab 内部用。
 *
 * 不直接对应 ~/.hermes/state.db 的 messages 表（那是 Hermes 的存储格式）；
 * 这里是 Companion 内存里的运行时表示，Week 3 持久化时再做映射。
 */

export type ChatRole = "user" | "assistant" | "system" | "tool";

/** 工具调用 —— assistant 消息里可能含一个或多个,每个独立 status。 */
export interface ToolCall {
  /** OpenAI 兼容的 call id, 如 "call_abc123" */
  id: string;
  /** 工具名,如 "read_file" / "browser_navigate" / "session_search" */
  name: string;
  /** 解析后的参数。如果 LLM 返回的 arguments JSON 还在累积中, 可能是 {} */
  args: Record<string, unknown>;
  /** UI 状态 —— 不发给 LLM, 只用于 Companion 渲染 */
  status: "pending" | "running" | "done" | "error";
  /** 执行结果(tool_bridge 返回的 result 字段, 通常是 JSON 字符串) */
  result?: unknown;
  /** 执行失败时的错误描述 */
  error?: string;
}

/** 用户附件 —— image / file (PDF/Excel/Word/CSV/TXT/MD).
 *
 * MVP 选型:
 *   - image: data 走 base64 完整放内存, 跟 vision LLM 协议直接对齐
 *   - file: 文件提取的纯文本 (text 字段), 后端 (Tauri Rust → Python helper) 解析
 *           不传 base64 给 LLM (LLM 看不懂 PDF 二进制)
 *
 * 都不写磁盘也不进 state.db (state.db 只存"[📎 N]"占位).
 * 切会话回来附件消失 (只剩文字).
 */
export type AttachmentKind = "image" | "file";

export interface Attachment {
  kind: AttachmentKind;
  /** MIME 类型, 如 "image/png" / "application/pdf" */
  mimeType: string;
  /** 文件名(显示用), 例 "汇报模板.docx" */
  name: string;
  /** 字节大小, 给 UI 显示用 */
  sizeBytes: number;

  /** image 才有: base64 编码 (不含 data URI 前缀, gateway 那边拼) */
  base64?: string;
  /** image 才有: 一条消息的图合计太大、发送前一起缩到的长边 (像素)。只在发出去的那份上, 原图不动 (lib/imageBudget) */
  wireEdge?: number;
  /** image 才有: 原图是图纸 / 大表格这种大图时的宽高 —— 发出去的是缩小版, 小字会糊 (lib/imageShrink) */
  original?: { w: number; h: number };

  // 5/5 重构 (preview-only mode): 不再塞全文进 prompt. file attach 只放 preview
  // (~5K 字), 完整数据 LLM 调 execute_code 走 pandas/openpyxl/pypdfium2 读.

  /** file 才有: parser 类型 — "excel" | "pdf" | "word" | "csv" | "text" */
  fileKind?: string;
  /** file 才有: preview 文本 (~5K 字, sheet 列表 + 列头 + 前 N 行 / 前 N 页 / 前 N 段) */
  previewText?: string;
  /** file 才有: 结构化元信息. excel: {sheets, row_counts}; pdf: {page_count}; etc */
  meta?: Record<string, unknown>;
  /** file 才有: 原文件 absolute path (~/.catfish/uploads/<ts>-<name>),
   *  LLM 用 execute_code 调 pandas/openpyxl 读完整数据. 永远有 (preview-only mode 下没截断概念). */
  keptPath?: string;

  /** BL-L26 (5/7): 大文件 (≥50KB 全文) 的 BM25 sidecar 路径.
   *  发消息时调 attachment_bm25_search(parsedTextPath, query) 取 top-K 段落,
   *  在 toWire() 里替换 previewText 注入 user message. 小文件没这字段. */
  parsedTextPath?: string;

  /** BL-L26: BM25 检索结果 (上面 parsedTextPath 跑出来的 top-K 段落).
   *  useChat send 时填充, toWire 拼进 user message 文本块. */
  bm25Passages?: Array<{ text: string; score: number; ord: number }>;
}

export interface ChatMessage {
  /** 客户端生成的 uuid,渲染 React key 用 */
  id: string;
  role: ChatRole;
  /** 主文本内容;assistant 在 streaming 时这里持续 append */
  content: string;
  /** user 消息的图片/文件附件 (in-memory, 不持久化到 state.db) */
  attachments?: Attachment[];
  /** assistant 消息可能伴随多个 tool_calls(并行 / 串行都有可能) */
  tool_calls?: ToolCall[];
  /** tool 角色消息携带的 call id —— 关联到对应 assistant 的 tool_calls[i].id */
  tool_call_id?: string;
  /** ISO-8601;客户端打的本地时间,纯展示用 */
  ts: string;
  /** streaming 中、完成、出错的状态 */
  status?: "streaming" | "done" | "error";
  /** 错误消息(status=error 时填) */
  error?: string;
  /** BL-AUTO-CONTINUE (5/13 林舟"长程任务咋办"): 这条 user msg 是 Companion
   *  自动续跑发的, UI 渲染要标记 (淡色 + "🔄 自动续 N/M" 角标). 用户原发的没这字段. */
  _autoContinue?: { round: number; max: number };
  /** 10/27: hermes 一轮工具调用步数到上限 (agent.max_turns), 这条是它停下前做的小结 —— 界面在下面说清楚并给「继续」。
   *  只在界面上, 不落库 (hermes 自己存消息)。 */
  _stepLimit?: { used: number; max: number };
  /** 12/31: 这条是中央换了备用模型答的 (lib/modelSwitch.ts), 界面在下面说明。只在界面上, 不落库。 */
  _modelSwitch?: { from: string; to: string; reason: string };
  /** 10/16: hermes 给这条打的显示标记, 从 state.db 带出来 (types/session.ts SessionMessage.displayKind)。
   *  ChatMessage 组件先看它再看 role: "compaction" → 一行「整理成了摘要」, "hidden" → 不显示,
   *  "internal_notification" → 一行系统说明。没标的照旧按正文认 (lib/userBubbleText)。 */
  displayKind?: string;
  /** 12/26 displayKind = "failed_turn" 时的失败原因 (lib/failedTurn.ts) */
  displayError?: string;
  // P3.5.20.1 (6/17 林舟): _steered 字段砍 — BL-HERMES013-RED-1B (5/13) 设计
  // 意图 (LLM 看 partial 接力) 未实现, 跟 cancelAndSend 实测同效. 砍整链.
  // 8/13 砍 _promise_check —— BL-TASK-ASSESS (5/15) 嘴炮 badge 整套。
  // 判据来自 gateway 的 task_assessment SSE, 而 5/19 切 hermes 后那条事件到不了
  // Companion (hermes 不转发), badge 从未显示过。判据的正确归属是 hermes ——
  // 只有它知道一整回合调了几次工具, gateway 只看得见其中一轮。
  // 详见 runOneRound.ts 里那段说明。
}

/** 一次会话的运行时状态(目前 store 直接展开到顶层,这个 type 留给 Week 3 持久化) */
export interface ChatSession {
  id: string;
  created_at: string;
  model: string;
  messages: ChatMessage[];
}
