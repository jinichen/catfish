import { describe, expect, it } from "vitest";
import { failedTurn, failureReason } from "./failedTurn";

const PARTIAL = "This turn did not complete. Some actions may already have run; verify their effects before resending.";
const friendly = (e: string) => `F(${e})`;
const msg = (content: string, displayKind?: string, displayError?: string) => ({ role: "assistant" as const, content, displayKind, displayError });

describe("「这一轮没做完」", () => {
  it("限流: 说是模型限流, 并提醒先核对做过的操作 (12/26 截图那条)", () => {
    const t = failedTurn(msg(PARTIAL, "failed_turn", "调用频率超限 (429) — 等几秒再试 / 换个模型"), friendly)!;
    expect(t.title).toBe("这一轮没做完");
    expect(t.reason).toContain("模型限流了");
    expect(t.advice).toContain("可能已经做了");
    expect(t.advice).toContain("别直接重发");
    expect(JSON.stringify(t)).not.toMatch(/This turn|429/);
  });

  it("什么都没执行的, 说可以直接重发", () => {
    expect(failedTurn(msg("Your request was not processed. Send it again if you still want me to carry it out.", "failed_turn"), friendly)!.advice)
      .toBe("什么都没做，可以直接重发。");
  });

  it("重启中断 / 后面拼着失败模板的, 都换掉", () => {
    expect(failedTurn(msg("Gateway shutting down: this turn was interrupted and will not be run again.", "failed_turn"), friendly)!.title).toContain("重启");
    expect(failedTurn(msg(`${PARTIAL}\ncustom didn't answer after 3 attempts\n\nProvider said: 上游内部错误`, "failed_turn", "上游内部错误 (500) — 换模型或稍后试\n💡 上游模型可能拥堵"), friendly)!.reason)
      .toBe("上游内部错误 (500) — 换模型或稍后试");
  });

  it("没打标记的老消息按原文认; 正常回答里引用这句的不算", () => {
    expect(failedTurn(msg(PARTIAL), friendly)).not.toBeNull();
    expect(failedTurn(msg(`${PARTIAL} 这句话的意思是上一轮没做完。`), friendly)).toBeNull();
    expect(failedTurn(msg("好的"), friendly)).toBeNull();
    expect(failedTurn({ ...msg(PARTIAL), role: "user" }, friendly)).toBeNull();
  });

  it("原因: JSON 里的中文、纯英文走 friendly、没有就不写", () => {
    expect(failureReason('HTTP 409: {"detail":{"error":"x","message":"本轮工具调用超过上限"}}', friendly)).toBe("本轮工具调用超过上限");
    expect(failureReason("socket hang up", friendly)).toBe("F(socket hang up)");
    expect(failureReason(undefined, friendly)).toBeNull();
  });
});
