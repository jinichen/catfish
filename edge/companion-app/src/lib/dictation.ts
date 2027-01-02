// 聊天框 🎤 分两步 (1.3.65): 小模型的字先进输入框, 更准的出来再换掉那一段。
// 员工改过那段、已经发出去、换了会话 —— 都不动。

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
