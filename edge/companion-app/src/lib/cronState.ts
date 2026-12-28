/** 定时任务在列表里算哪一种 (12/29)。
 *
 * hermes 把跑完的一次性任务存成 enabled=false + state=completed —— 只看 enabled 会把「做完了」
 * 显示成「已暂停」, 还给一个点了只会报错的「恢复」(时间已过, hermes 不肯恢复)。
 * 跑完不等于做成: 最后一次是失败的, 要说「没做成」, 不能写「已完成」。
 */
import type { CronJob } from "./tauri";

export type CronPhase = "active" | "paused" | "done" | "failed";

export function cronPhase(job: Pick<CronJob, "enabled" | "state" | "last_status">): CronPhase {
  if (job.enabled) return "active";
  if (job.state !== "completed" && job.state !== "error") return "paused";
  // delivery_failed = 做完了只是没送到微信, 结果在, 算完成
  const bad = job.state === "error" || job.last_status === "error" || job.last_status === "cancelled";
  return bad ? "failed" : "done";
}

/** hermes 给一次性任务的时间文案是「once at 2026-12-28 16:00」, 列表里只留时间 */
export function scheduleLabel(job: Pick<CronJob, "schedule_display" | "schedule">): string {
  const s = job.schedule_display || job.schedule?.display || "—";
  return s.replace(/^once at (?=\d)/, "");
}
