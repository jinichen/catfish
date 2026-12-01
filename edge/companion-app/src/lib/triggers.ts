/** BL-E13.5 真主动 Phase A — 信号检测纯函数.
 *
 * 5/6 林舟 "现在那个不好玩, 直接做" 后启动. 跟现有 useProactiveScheduler
 * (9:30/14:00/17:30 死时间) 并存, 后者保留作兜底.
 *
 * 设计:
 *   - 全部纯函数 (无 side-effect, 易测试)
 *   - 输入: state snapshot (chat messages / 任务库活跃待办 / 时间戳 / fired log)
 *   - 输出: { kind: 'silence' | 'deadline' | 'focus' | null, message: string, why: string }
 *   - useProactiveTriggers 1 分钟 tick, 调这堆函数, 第一个非 null 信号触发气泡
 *
 * 不打扰策略 (全在这里实现, hook 只调度):
 *   - 时段 22:00-7:00 不主动
 *   - 今天已主动 ≥ MAX_PROACTIVE_PER_DAY 次封顶
 *   - 最近 SNOOZE_AFTER_DISMISS_MS 内员工 dismiss 过气泡 → 静默
 *   - 同 signal kind 最近 SAME_KIND_COOLDOWN_MS 内不重复
 */

import type { ChatMessage } from "../types/chat";
import { employeeWords, internalMessage } from "./userBubbleText";

export type TriggerKind = "silence" | "deadline" | "focus";

export interface TriggerResult {
  kind: TriggerKind;
  message: string; // 本地模板拼的话 (LLM 不可用时兜底)
  why: string; // 给开发 console / audit 看的触发原因
  context: Record<string, unknown>; // 5/6 Phase B: 给 gateway LLM 重写 starter 用的结构化 context
  /**
   * 5/25 BL-PROACTIVE-RUNAWAY: 内容级 dedupe key.
   *
   * - deadline trigger: "deadline:5/26"  (按日期, 同一 deadline 24h 内不重发)
   * - silence trigger: "silence"          (没有内容粒度, 同 kind 30 min cooldown 就够)
   * - focus trigger: "focus"              (同上)
   *
   * 没填默认 = kind 字符串. shouldStaySilent 看 dedupe_key 比 same-kind cooldown
   * 更严的 cooldown (DEADLINE_CONTENT_COOLDOWN_MS) 来防"同 deadline 不同 ts 反复
   * fire" 这种 bug.
   */
  dedupe_key?: string;
  /** 11/07: deadline 命中的那条待办原样带出来 —— 提醒条用任务库事实拼字, 「已完成」要它的 task_id */
  task?: DueTask;
}

/** 11/07: 提醒条点 ✕ 时写这里, 下一 tick 的 shouldStaySilent 据此静默 SNOOZE_AFTER_DISMISS_MS.
 *  (原来是桌宠气泡关掉时写, 9/12 桌宠删了以后一直没人写, 30 分钟静默形同虚设) */
export const PROACTIVE_DISMISS_TS_KEY = "catfish:proactive_triggers_last_dismiss";

/** 不打扰: 一天最多主动几次.
 *
 * 5/25 BL-PROACTIVE-RUNAWAY (林舟线上撞 7 条 spam): 老 5 + scheduler 死时间 4 条 =
 * 真上限 9 条/天, 过重. 降到 2 — scheduler 4 + triggers 2 = 真上限 6 条仍偏多, 但
 * 起码 triggers 不再无脑加码. 真正修法是 scheduler + triggers 共享 firedLog (后续).
 */
export const MAX_PROACTIVE_PER_DAY = 2;
/** dismiss 后多久内静默 */
export const SNOOZE_AFTER_DISMISS_MS = 30 * 60_000;
/** 同 kind 触发后多久内不重复 */
export const SAME_KIND_COOLDOWN_MS = 30 * 60_000;
/** chat 沉默触发最低门槛 */
export const SILENCE_THRESHOLD_MS = 30 * 60_000;
/** focus 切回 Companion 触发最低门槛 (距上次活跃) */
export const FOCUS_RETURN_MIN_AWAY_MS = 30 * 60_000;
/** 5/25 BL-PROACTIVE-RUNAWAY: 同一个 deadline (按 date_str 识别) 24h cooldown.
 *  防同一条待办每分钟 tick 反复 fire. */
export const DEADLINE_CONTENT_COOLDOWN_MS = 24 * 3600_000;

/** 工作时段 (本地小时) */
export const QUIET_HOURS_START = 22;
export const QUIET_HOURS_END = 7;

interface FiredLogEntry {
  kind: TriggerKind;
  ts: number;
  /** 5/25 BL-PROACTIVE-RUNAWAY: 内容级 dedupe key. 老 entry 没存默认 fallback 到 kind. */
  dedupe_key?: string;
}

/** 时段 / 频率 / dismiss / cooldown / content 5 重不打扰. 返 true = 该静默. */
export function shouldStaySilent(args: {
  now: Date;
  firedLog: FiredLogEntry[];
  lastDismissTs: number | null;
  candidateKind: TriggerKind;
  candidateDedupeKey?: string;
}): { silent: boolean; reason: string } {
  const { now, firedLog, lastDismissTs, candidateKind, candidateDedupeKey } = args;
  const hour = now.getHours();
  if (hour >= QUIET_HOURS_START || hour < QUIET_HOURS_END) {
    return { silent: true, reason: `quiet_hours (${hour}:xx)` };
  }
  // 今天 fired
  const today = todayKey(now);
  const todayFired = firedLog.filter((e) => todayKey(new Date(e.ts)) === today);
  if (todayFired.length >= MAX_PROACTIVE_PER_DAY) {
    return { silent: true, reason: `daily_cap (${todayFired.length})` };
  }
  // dismiss snooze
  if (lastDismissTs && now.getTime() - lastDismissTs < SNOOZE_AFTER_DISMISS_MS) {
    return { silent: true, reason: "recent_dismiss" };
  }
  // 5/25 BL-PROACTIVE-RUNAWAY: 内容级 dedupe — 同一个 deadline (按 date_str) 24h cooldown
  if (candidateDedupeKey) {
    const sameContentRecent = firedLog
      .filter((e) => (e.dedupe_key || e.kind) === candidateDedupeKey)
      .sort((a, b) => b.ts - a.ts)[0];
    if (sameContentRecent) {
      // deadline 类用 24h cooldown, 其他用 same-kind 30 min cooldown
      const cooldown = candidateKind === "deadline"
        ? DEADLINE_CONTENT_COOLDOWN_MS
        : SAME_KIND_COOLDOWN_MS;
      if (now.getTime() - sameContentRecent.ts < cooldown) {
        return {
          silent: true,
          reason: `content_cooldown (${candidateDedupeKey}, ${Math.round((now.getTime() - sameContentRecent.ts) / 60_000)} min ago)`,
        };
      }
    }
  }
  // same-kind cooldown (老的, 内容级没命中时仍然管)
  const sameKindRecent = firedLog
    .filter((e) => e.kind === candidateKind)
    .sort((a, b) => b.ts - a.ts)[0];
  if (
    sameKindRecent &&
    now.getTime() - sameKindRecent.ts < SAME_KIND_COOLDOWN_MS
  ) {
    return { silent: true, reason: `same_kind_cooldown (${candidateKind})` };
  }
  return { silent: false, reason: "" };
}

function todayKey(d: Date): string {
  return `${d.getFullYear()}-${(d.getMonth() + 1)
    .toString()
    .padStart(2, "0")}-${d.getDate().toString().padStart(2, "0")}`;
}

// ── 信号 1: chat 沉默 ──────────────────────────────────────────

/** 末尾消息含动词关键词 (跟员工正在做某事) */
const ACTION_KEYWORDS = [
  "去", "弄", "做", "搞", "写", "整", "看",
  "找", "查", "约", "开", "联系", "等",
  "处理", "跟进", "改", "提交", "上报",
  "材料", "方案", "审", "签",
];

export function detectSilence(args: {
  messages: ChatMessage[];
  now: Date;
}): TriggerResult | null {
  const { now } = args;
  // 10/25: hermes 的内部消息 (压缩摘要 / 压缩占位) 也是 role=user, 不算员工说的话 —— 之前取到了
  // 摘要, 气泡里说「你刚说"[CONTEXT COMPACTION — REFERENCE ONLY] Ea..."」
  const messages = args.messages.filter((m) => !internalMessage(m));
  if (messages.length === 0) return null;
  const last = messages[messages.length - 1];
  if (last.role !== "user") return null;
  // 末尾必须是 user msg (说明员工说了一句话, 鲶鱼回了, 然后沉默)
  // 但实际上可能是 ...user msg → assistant msg → 沉默. 我们要的是"鲶鱼回完后, 员工又沉默 30 min".
  // 改成: 找最后一条 user msg 的 ts, 跟 now 比.
  const lastUser = [...messages].reverse().find((m) => m.role === "user");
  if (!lastUser) return null;
  const lastUserTs = Date.parse(lastUser.ts);
  if (Number.isNaN(lastUserTs)) return null;
  const elapsed = now.getTime() - lastUserTs;
  if (elapsed < SILENCE_THRESHOLD_MS) return null;

  const text = employeeWords(lastUser) ?? "";
  const hits = ACTION_KEYWORDS.filter((kw) => text.includes(kw));
  if (hits.length === 0) return null;

  // 抽出员工在做的事 — 简单取末句或前 40 字
  const snippet = text.length > 40 ? text.slice(0, 40) + "..." : text;
  const minsAgo = Math.round(elapsed / 60000);

  return {
    kind: "silence",
    message: `${minsAgo} 分钟没动静了。你刚说"${snippet}", 现在还在弄吗? 卡哪我帮看看.`,
    why: `silence ${minsAgo}min, last_user 含 [${hits.join(",")}]`,
    context: {
      minutes_ago: minsAgo,
      last_user_text: snippet,
      action_hits: hits.join("/"),
    },
  };
}

// ── 信号 2: 任务库里快到期的待办 ──────────────────────────────
//
// 9/29 林舟: 气泡说 "今天是 9/30 — 你 journal 里提过这个: ISO系列资质采购招投标
// (一期增补/二期) | 9/30", 而那件事 9/7 早就中标、改名、截止改到 12/31 了。
// 两个毛病都出在这段的老实现上:
//   · 数据源错: 它拿 journal 原文 (append-only 的时间线) 用正则抓 "M/D", 8/31
//     那张旧待办表里的 "9/30" 跟今天的待办长得一模一样, 早改掉的事照样冒出来。
//     "现在什么状态" 只有任务库 (catfish_list_tasks, 待办事实源) 说了算。
//   · 日期算错: 用 floor((目标零点 − 现在)/24h) 算"还有几天", 9/29 早上 7 点看
//     9/30 得 0 天 → 说成"今天是 9/30"。按日历天算, 不按小时。

/** 任务库里的一条活跃待办 (remindersWeekFetch 的形状, 只取这里用得到的) */
export interface DueTask {
  /** 任务库主键 (11/07 起 remindersWeekFetch 带出来, 提醒条「已完成」写回用) */
  task_id?: string;
  text: string;
  /** Reminders 清单名 (提醒条上「来自 …」) */
  section?: string;
  due_date_iso?: string | null;
  body?: string;
  priority?: number;
}

/** 本地日历天数差 (目标日 − 今天), 跟当天几点无关 */
export function calendarDaysUntil(target: Date, now: Date): number {
  const a = new Date(target.getFullYear(), target.getMonth(), target.getDate()).getTime();
  const b = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  return Math.round((a - b) / 86400_000);
}

/** 3 天内到期的活跃待办里最急的那条 (同一天的按优先级) */
export function detectDeadline(args: {
  tasks: DueTask[];
  now: Date;
  /** 11/07: 已经挂在提醒条上 / 稍后 / 今天处理过的 dedupe_key —— 跳过它们, 让下一条急的有机会 */
  skipKeys?: ReadonlySet<string>;
}): TriggerResult | null {
  const { tasks, now, skipKeys } = args;
  let best: { task: DueTask; due: Date; daysUntil: number } | null = null;
  for (const task of tasks) {
    if (!task.due_date_iso || !task.text) continue;
    const due = new Date(task.due_date_iso);
    if (Number.isNaN(due.getTime())) continue;
    const daysUntil = calendarDaysUntil(due, now);
    if (daysUntil < 0 || daysUntil > 3) continue;
    if (skipKeys?.has(deadlineKey(due, task.text))) continue;
    const rank = (t: { daysUntil: number; task: DueTask }) =>
      t.daysUntil * 10 + (t.task.priority && t.task.priority > 0 ? t.task.priority : 9);
    if (!best || rank({ daysUntil, task }) < rank(best)) best = { task, due, daysUntil };
  }
  if (!best) return null;

  const { task, due, daysUntil } = best;
  const month = due.getMonth() + 1;
  const day = due.getDate();
  const dayLabel = daysUntil === 0 ? "今天" : daysUntil === 1 ? "明天" : `${daysUntil} 天后`;
  const body = (task.body || "").replace(/\s+/g, " ").trim();
  const note = body ? `（备注: ${body.slice(0, 60)}）` : "";
  return {
    kind: "deadline",
    message: `${dayLabel}是 ${month}/${day} — 待办「${task.text}」到期${note}. 还差啥, 我帮你?`,
    why: `deadline ${month}/${day} in ${daysUntil}d: ${task.text}`,
    context: {
      days_until: daysUntil,
      date_str: `${month}/${day}`,
      task_title: task.text,
      task_body: body.slice(0, 200),
    },
    // 5/25 BL-PROACTIVE-RUNAWAY: 内容级 dedupe — 同一条待办 24h 内只 fire 1 次
    dedupe_key: deadlineKey(due, task.text),
    task,
  };
}

function deadlineKey(due: Date, text: string): string {
  return `deadline:${due.getMonth() + 1}/${due.getDate()}:${text}`;
}

/** 员工说的是「自己要去做 / 正在做」什么 (而不是问小鲶、让小鲶办) */
const SELF_ACTION_RE = /我(先|去|来|在|要|得|正在|马上|待会|等会|一会|回头)|回头|稍后|晚点|等下|待会|一会儿/;

function findLastIndex<T>(arr: T[], pred: (x: T) => boolean): number {
  for (let i = arr.length - 1; i >= 0; i--) if (pred(arr[i])) return i;
  return -1;
}

// ── 信号 3: focus 切回 Companion ───────────────────────────────

/**
 * 员工 ≥ 30 min 前切走 Companion, 现在切回来.
 * lastFocusLeftTs / lastFocusReturnTs 在 useProactiveTriggers 里 useRef 维护.
 */
export function detectFocusReturn(args: {
  lastFocusLeftTs: number | null;
  lastFocusReturnTs: number | null;
  now: Date;
  messages: ChatMessage[];
}): TriggerResult | null {
  const { lastFocusLeftTs, lastFocusReturnTs, now, messages } = args;
  if (!lastFocusLeftTs || !lastFocusReturnTs) return null;
  // 离开时长 ≥ 30 min
  const awayMs = lastFocusReturnTs - lastFocusLeftTs;
  if (awayMs < FOCUS_RETURN_MIN_AWAY_MS) return null;
  // return 必须刚刚发生 (过去 90 秒内)
  if (now.getTime() - lastFocusReturnTs > 90_000) return null;

  // 拿走前员工最后说的一句话 (跳过压缩摘要 / 占位这类 hermes 内部消息, 见 detectSilence)
  const lastUserIdx = findLastIndex(messages, (m) => !!employeeWords(m));
  if (lastUserIdx < 0) return null;
  const lastUser = messages[lastUserIdx];
  const lastUserTs = Date.parse(lastUser.ts);
  if (Number.isNaN(lastUserTs) || lastUserTs > lastFocusLeftTs) return null;

  const words = employeeWords(lastUser) ?? "";
  // 12/01 林舟截图: 问「高新资质进度」, 小鲶已经答完, 切回来提醒条又冒出「高新资质进度咋样了?」——
  // 模型只拿到员工那句原话, 把他的问题原样问了回来。员工那句是问小鲶 / 让小鲶办事、小鲶也回过了,
  // 就没有要接着跟进的事 (答复就在对话里)。只有员工说了自己要去做什么 (「我去弄材料」) 才值得回来问一句。
  const answered = messages.slice(lastUserIdx + 1).some((m) => m.role === "assistant" && !internalMessage(m));
  if (answered && !SELF_ACTION_RE.test(words)) return null;

  const snippet = words.slice(0, 40);
  const minsAway = Math.round(awayMs / 60000);
  return {
    kind: "focus",
    message: `回来啦, ${minsAway} 分钟没见。刚才你说"${snippet}", 还在等我跟进吗?`,
    why: `focus_return after ${minsAway}min, lastUser=${snippet.slice(0, 20)}`,
    context: {
      minutes_away: minsAway,
      last_user_text: snippet,
    },
  };
}

// ── 总入口: 按优先级返第一个命中的 trigger ────────────────────

export function detectAnyTrigger(args: {
  now: Date;
  messages: ChatMessage[];
  /** 任务库里的活跃待办 (9/29 起 deadline 信号只看这个, 不再翻 journal) */
  tasks: DueTask[];
  lastFocusLeftTs: number | null;
  lastFocusReturnTs: number | null;
  firedLog: FiredLogEntry[];
  lastDismissTs: number | null;
  /** 11/07: 提醒条上已有 / 稍后中 / 今天处理过的 (按 dedupe_key, 没有就按 kind)。
   *  不跳过的话, 同一条还挂在条上时信号照样命中, 白占一天 MAX_PROACTIVE_PER_DAY 的名额。 */
  skipKeys?: ReadonlySet<string>;
}): TriggerResult | null {
  // 优先级: deadline > silence > focus
  // (deadline 时效性最强, focus 偶发性最强但场景最具体)
  const candidates = [
    detectDeadline({ tasks: args.tasks, now: args.now, skipKeys: args.skipKeys }),
    detectSilence({ messages: args.messages, now: args.now }),
    detectFocusReturn({
      lastFocusLeftTs: args.lastFocusLeftTs,
      lastFocusReturnTs: args.lastFocusReturnTs,
      now: args.now,
      messages: args.messages,
    }),
  ];
  for (const c of candidates) {
    if (!c) continue;
    if (args.skipKeys?.has(c.dedupe_key || c.kind)) continue;
    const guard = shouldStaySilent({
      now: args.now,
      firedLog: args.firedLog,
      lastDismissTs: args.lastDismissTs,
      candidateKind: c.kind,
      candidateDedupeKey: c.dedupe_key,  // 5/25 BL-PROACTIVE-RUNAWAY 内容级 dedupe
    });
    if (guard.silent) {
      console.log(`[triggers] ${c.kind} 命中但被静默: ${guard.reason}`);
      continue;
    }
    return c;
  }
  return null;
}
