// 聊天框 🎤 分两步 (1.3.65): 小模型的字先进输入框, 更准的出来再换掉那一段。
// 员工改过那段、已经发出去、换了会话 —— 都不动。
// 1.3.67: 核对没完就点发送 → 先等它换好再发 (HOLD_MS 封顶); 以前直接发, 发出去的是错字多的那份。

/** 点了发送最多等这么久, 到点发当前的字 */
export const HOLD_MS = 15_000;

/** speech_stop_quick 的返回; text 空 = 小模型没听出来, 等第二步 */
export interface Dictated {
  text: string;
  clip: string;
}

/** 输入框里等着换的一段: 它前面是 base, 它自己是 shown */
export interface SpokenSpan {
  clip: string;
  draft: string;
  base: string;
  shown: string;
}

export function insertSpoken(current: string, spoken: string): { text: string; base: string; shown: string } {
  const base = current && spoken ? current + " " : current;
  return { text: base + spoken, base, shown: spoken };
}

/** 输入框里还有没有会被换掉的字: 有就值得等一下再发 (1.3.67)。员工改过那段的不算 —— 反正不会换 */
export function awaitingRefine(current: string, draft: string, spans: SpokenSpan[]): boolean {
  return spans.some((s) => s.draft === draft && (!s.shown || current.startsWith(s.base + s.shown)));
}

export function applyRefined(
  current: string,
  draft: string,
  spans: SpokenSpan[],
  clip: string,
  better: string | null,
): { text: string; spans: SpokenSpan[]; changed: boolean } {
  const span = spans.find((s) => s.clip === clip);
  const rest = spans.filter((s) => s.clip !== clip);
  const keep = { text: current, spans: rest, changed: false };
  if (!span || !better || span.draft !== draft) return keep;
  if (!span.shown) {
    const put = insertSpoken(current, better);
    return { text: put.text, spans: rest, changed: true };
  }
  const old = span.base + span.shown;
  if (!current.startsWith(old)) return keep;
  const now = span.base + better;
  return {
    text: now + current.slice(old.length),
    // 后面还有一段在等 (连着说了两次): 它前面的字变了, 跟着改
    spans: rest.map((s) => (s.draft === draft && s.base.startsWith(old) ? { ...s, base: now + s.base.slice(old.length) } : s)),
    changed: true,
  };
}
