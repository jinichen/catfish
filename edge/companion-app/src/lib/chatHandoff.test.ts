import { describe, expect, it } from "vitest";
import { handoffStep } from "./chatHandoff";

const base = { pendingRequestId: "email-1", sentRequestId: null, hasModel: true, isStreaming: false };

describe("handoffStep (邮件 / 提醒交给小鲶)", () => {
  it("工作台有任务在跑: 不等它跑完, 先开新对话 (12/03 邮件要等工作台任务结束才发)", () => {
    expect(handoffStep({ ...base, isStreaming: true })).toBe("new-chat-first");
  });
  it("没在跑: 直接发", () => {
    expect(handoffStep(base)).toBe("send");
  });
  it("没有待交接的事 / 模型还没好: 等", () => {
    expect(handoffStep({ ...base, pendingRequestId: null })).toBe("wait");
    expect(handoffStep({ ...base, hasModel: false, isStreaming: true })).toBe("wait");
  });
  it("这一条已经发过: 不重复发, 也不再开新对话", () => {
    expect(handoffStep({ ...base, sentRequestId: "email-1", isStreaming: true })).toBe("wait");
  });
});
