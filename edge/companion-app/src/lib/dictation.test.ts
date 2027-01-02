import { describe, expect, it } from "vitest";
import { applyRefined, insertSpoken, type SpokenSpan } from "./dictation";

const span = (clip: string, base: string, shown: string, draft = "s1"): SpokenSpan => ({ clip, draft, base, shown });

describe("语音输入: 先出字, 准的再换上", () => {
  it("接在已写的字后面; 换的时候前后的字不动", () => {
    const put = insertSpoken("你好", "评审会感到三点");
    expect(put).toEqual({ text: "你好 评审会感到三点", base: "你好 ", shown: "评审会感到三点" });
    const r = applyRefined(put.text + "，谢谢", "s1", [span("1", put.base, put.shown)], "1", "评审会改到三点");
    expect(r).toEqual({ text: "你好 评审会改到三点，谢谢", spans: [], changed: true });
  });

  it("员工改过那段 / 已经发了 / 换了会话 / 没有更准的: 不动", () => {
    const s = [span("1", "", "评审会感到三点")];
    for (const [cur, draft, better] of [
      ["评审会改在三点", "s1", "评审会改到三点"],
      ["", "s1", "评审会改到三点"],
      ["评审会感到三点", "s2", "评审会改到三点"],
      ["评审会感到三点", "s1", null],
    ] as const) {
      expect(applyRefined(cur, draft, s, "1", better)).toEqual({ text: cur, spans: [], changed: false });
    }
  });

  it("连着说两段: 先换前一段, 后一段照样换得上; 反过来也行", () => {
    const a = insertSpoken("", "一段错");
    const b = insertSpoken(a.text, "二段错");
    const spans = [span("1", a.base, a.shown), span("2", b.base, b.shown)];
    const r1 = applyRefined(b.text, "s1", spans, "1", "第一段对");
    expect(applyRefined(r1.text, "s1", r1.spans, "2", "第二段对").text).toBe("第一段对 第二段对");
    const r2 = applyRefined(b.text, "s1", spans, "2", "第二段对");
    expect(applyRefined(r2.text, "s1", r2.spans, "1", "第一段对").text).toBe("第一段对 第二段对");
  });

  it("小模型没听出来: 准的出来再补上", () => {
    const put = insertSpoken("你好", "");
    expect(put.text).toBe("你好");
    expect(applyRefined("你好啊", "s1", [span("1", put.base, "")], "1", "差旅费").text).toBe("你好啊 差旅费");
  });
});
