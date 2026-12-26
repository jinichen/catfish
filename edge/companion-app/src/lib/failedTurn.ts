/** 「这一轮没做完」的提示 (12/26 林舟截图: 对话里一行英文 This turn did not complete. Some actions may already have run…)。
 *
 * hermes 一轮失败时在历史里补一条 display_kind = "failed_turn", 正文是写死的英文 (它自己按原文认, 所以库里不改),
 * 真正的原因在 display_metadata.error (Rust sessions.rs 带出来的 displayError)。这里换成员工看得懂的三件事:
 * 没做完、为什么、下一步该怎么办 —— 重点是**有些操作可能已经做了**, 直接重发会做两遍。
 */
import type { ChatMessage } from "../types/chat";

export interface FailedTurn {
  title: string;
  reason: string | null;
  advice: string;
}

const CHECK_FIRST = "中断前有些操作可能已经做了。先看看做到哪一步，再让小鲶接着做，别直接重发，免得做两遍。";
const NOTICES: Array<[RegExp, string, string]> = [
  [/^Gateway (?:restarting|shutting down)/, "小鲶重启，这一轮中断了", CHECK_FIRST],
  [/^Your request was not processed/, "这条没有处理", "什么都没做，可以直接重发。"],
  [/^An automated delivery was interrupted/, "有一次自动任务中途断了，不会自动重跑", "有些操作可能已经做了，请核对一下。"],
  [/^(?:An earlier request in this chat|Hermes restarted before it finished)/, "前面有一条消息处理到一半断了", CHECK_FIRST],
  [/^This turn did not complete/, "这一轮没做完", CHECK_FIRST],
];

/** 错误原文 → 一句人话。网关已经翻成中文的取第一行 (后面是换模型的长建议)。 */
export function failureReason(error: string | undefined, friendly: (e: string) => string): string | null {
  const raw = (error ?? "").trim();
  if (!raw) return null;
  if (/\b429\b|rate.?limit|频率超限/i.test(raw)) return "模型限流了：短时间内请求太多，被模型厂商挡住了。过一两分钟再试，或者换个模型。";
  const inner = /"message"\s*:\s*"((?:[^"\\]|\\.)+)"/.exec(raw)?.[1];
  const text = inner && /[\u4e00-\u9fff]/.test(inner) ? inner : raw;
  if (/[\u4e00-\u9fff]/.test(text)) return text.split("\n")[0].slice(0, 200);
  return friendly(raw);
}

export function failedTurn(
  msg: Pick<ChatMessage, "role" | "content" | "displayKind" | "displayError">,
  friendly: (e: string) => string,
): FailedTurn | null {
  if (msg.role !== "assistant") return null;
  const text = (msg.content ?? "").trim();
  const hit = NOTICES.find(([re]) => re.test(text));
  // 老库没打标记的: 整条就是这句英文才算, 小鲶引用这句话的正常回答不算
  if (msg.displayKind !== "failed_turn" && !(hit && text.length < 320 && !/[\u4e00-\u9fff]/.test(text))) return null;
  return {
    title: hit?.[1] ?? "这一轮没做完",
    reason: failureReason(msg.displayError, friendly),
    advice: hit?.[2] ?? CHECK_FIRST,
  };
}
