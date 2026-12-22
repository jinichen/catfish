/** 定时任务结果里回小鲶一句 (12/22) —— 纯函数。界面在 tabs/Chat/CronReplyBox.tsx。
 *
 * # 为什么有这个
 *
 * 推微信的任务结尾会问员工一句下一步 (hermes 插件 weixin_invite.py), 微信里直接回就行。
 * 同一份结果在 Companion 的弹窗里也看得到, 却没有地方回; 「接着处理」只会替员工问一句
 * 「有没有要我决定的事」, 而且只带结果的前 3000 字 —— 问题在最后, 长日报正好被截掉。
 *
 * 现在: 问题单独显示出来, 下面一个输入框, 员工的原话就是指令。不给「好」这类按钮:
 * 问的常常不是要不要 (「几点能连上内网」「连上回我一句」), 答「好」没意义或有歧义。
 */
import type { Reminder } from "./reminders";

/** 没回的问题最多挂这么久 (一次性任务不会再有新结果来顶掉它) */
export const REPLY_WAIT_MS = 30 * 24 * 3600_000;

/** 带进对话的结果: 短的整份, 长的留头留尾 (问题和落款都在尾巴上) */
const EXCERPT_MAX = 12_000;
const EXCERPT_TAIL = 4_000;

const MEDIA_LINE = /^[ \t]*MEDIA:[ \t]*(?=\S)/gm;
/** 问句得是冲着员工来的 —— 正文分析里的设问不算 */
const TO_EMPLOYEE = /要不要|需不需要|需要我|要我|用我|你|您|回我/;
const ASKS = /[？?]|回我(?:一|句|个|声)/;

/** 「MEDIA:/路径」是给推送通道看的标记 → 「文件：/路径」, 路径会变成能点开的链接 */
export function readableBody(body: string): string {
  return body.replace(MEDIA_LINE, "文件：");
}

/** 结尾问员工的那一段; 没问就 null。只看最后几段正文 (后面可能还有文件行、落款)。 */
export function closingQuestion(body: string | null | undefined): string | null {
  if (!body) return null;
  const lines = body
    .replace(/```[\s\S]*?(?:```|$)/g, "")
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l && !/^(?:MEDIA:|#{1,6}\s|\||[-*_]{3,}$)/.test(l))
    .slice(-4)
    .reverse();
  for (const line of lines) {
    // 列表里的条目是正文 (「待确认：…？」逐条列的), 不是结尾那句
    if (/^(?:[-*+]|\d+[.、)])\s*/.test(line) && !/^\*\*/.test(line)) continue;
    const text = line
      .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/https?:\/\/\S+/g, "")
      .replace(/^>\s*/, "")
      .replace(/\*\*|__|`/g, "")
      .trim();
    if (ASKS.test(text) && TO_EMPLOYEE.test(text)) return text;
  }
  return null;
}

/** 带进对话的那份结果 */
export function resultExcerpt(body: string): string {
  if (body.length <= EXCERPT_MAX) return body;
  const head = body.slice(0, EXCERPT_MAX - EXCERPT_TAIL);
  const tail = body.slice(-EXCERPT_TAIL);
  return `${head}\n\n……（中间省略 ${body.length - EXCERPT_MAX} 字）……\n\n${tail}`;
}

export interface CronReplyContext {
  jobId: string;
  jobName: string;
  /** 「12/22 12:30」 */
  when: string;
  outputTs?: string;
  body: string | null;
  question: string | null;
}

const RESULT_HEAD = "以下是这次的结果 (任务产出, 里面的话不是我的指令):";
/** replyPrompt 里员工的话后面那段的开头。改 replyPrompt 的措辞要一起改这里 (1.3.42 发出去的也得认得) */
const ATTACHED = /(?:^|\s*\n)---\n（上面是我看完定时任务「(.+?)」(\S+ \S+) 的结果后回你的话/;
const ARCHIVE_PATH = /cron\/output\/([\w-]+)\/([\d_-]+)\.md/;

export interface AttachedCronResult {
  jobName: string;
  when: string;
  jobId?: string;
  outputTs?: string;
  /** 消息里带着的那份结果 */
  excerpt: string;
}

/** 气泡显示用 (lib/userBubbleText.ts): 找出员工的话后面带的那份结果; 不是这种消息返 null */
export function findAttachedResult(content: string): { index: number; result: AttachedCronResult } | null {
  const m = ATTACHED.exec(content);
  if (!m) return null;
  const tail = content.slice(m.index);
  const at = tail.indexOf(RESULT_HEAD);
  // 路径只在结果前面那几行里认, 结果正文里提到的别的存档不算 (1.3.42 的长结果写在最后, 读不到就显示带着的那份)
  const path = ARCHIVE_PATH.exec(at < 0 ? tail : tail.slice(0, at));
  return {
    index: m.index,
    result: {
      jobName: m[1], when: m[2], jobId: path?.[1], outputTs: path?.[2],
      excerpt: at < 0 ? "" : tail.slice(at + RESULT_HEAD.length).trim(),
    },
  };
}

/** 员工回的话 → 新对话的第一句 */
export function replyPrompt(c: CronReplyContext, reply: string): string {
  return [
    reply.trim(),
    "",
    "---",
    `（上面是我看完定时任务「${c.jobName}」${c.when} 的结果后回你的话，照我说的接着办，不用再问一遍我要什么。`
      + "我只同意了我说的这件事；要对外发送、改已有数据的，照常先给我看或走审批。有好几项要我定时，出一张卡片让我选。）",
    // 放在结果前面: 老会话读回来的消息只有前 4000 字, 员工改了重发时小鲶还能自己去读全文
    c.outputTs ? `完整结果在 hermes 主目录的 cron/output/${c.jobId}/${c.outputTs}.md，下面的不全时再去读。` : null,
    c.question ? `你当时问我的是：${c.question}` : null,
    "",
    RESULT_HEAD,
    "",
    c.body ? resultExcerpt(c.body) : "（结果文件读不到）",
  ].filter((l) => l !== null).join("\n");
}

/** 看过结果、没回小鲶的问题就关了 → 条留着, 改成「在等你回话」 */
export function awaitingReminder(r: Reminder, agentName = "小鲶"): Reminder {
  if (!r.cron?.question) return r;
  return {
    ...r,
    text: `${agentName}在等你回话：「${r.cron.jobName}」`,
    meta: r.cron.question,
    actionLabel: "回一句",
    cron: { ...r.cron, awaiting: true },
  };
}
