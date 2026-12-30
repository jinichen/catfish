/** 这一轮中途换过模型没有 (12/31)。
 *
 * 中央的管理员可以打开「失败切换」: 模型限流 / 出故障时换备用模型来答。换在中央网关里发生, hermes 不会把它
 * 转给界面, 所以一轮答完单独问一次, 换过就在回答下面说清楚是谁答的。
 * 问不到 (老中央没有这个接口 / 断网) 就不显示, 不影响回答。 */
import { config } from "./env";
import { fetchWithAuth } from "./me";

export interface ModelSwitch { from: string; to: string; reason: string }

/** startedAt: 这一轮开始的 Date.now()。只传「多久以前」, 不比两边的钟。 */
export async function fetchModelSwitch(
  sessions: (string | null | undefined)[], startedAt: number,
): Promise<ModelSwitch | null> {
  const ids = [...new Set(sessions.filter((s): s is string => !!s))];
  if (!ids.length) return null;
  const q = new URLSearchParams({
    session: ids.join(","),
    within_s: String(Math.ceil((Date.now() - startedAt) / 1000) + 5),
  });
  try {
    const resp = await fetchWithAuth(`${config.gatewayUrl}/api/me/model-switch?${q}`);
    if (!resp.ok) return null;
    const s = ((await resp.json()) as { switch?: ModelSwitch | null }).switch;
    return s && s.from && s.to && s.reason ? s : null;
  } catch {
    return null;
  }
}

export function modelSwitchText(s: ModelSwitch): string {
  return `「${s.from}」${s.reason}，本次由「${s.to}」回答`;
}
