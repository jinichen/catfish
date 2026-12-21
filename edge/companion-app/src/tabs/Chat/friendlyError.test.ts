import { describe, expect, it } from "vitest";
import { friendlyError } from "./ChatMessage";

// 12/21: 连不上被说成「上游内部错误 (500)」—— litellm 把 DNS 失败包成 InternalServerError。
describe("friendlyError", () => {
  it("连不上不再说成上游 500", () => {
    const msg = friendlyError("litellm.InternalServerError: InternalServerError: OpenAIException - Connection error.");
    expect(msg).toContain("网络连不上");
    expect(msg).not.toContain("500");
  });

  it("真的 500 / 503 照旧", () => {
    expect(friendlyError("500 Internal Server Error")).toContain("(500)");
    expect(friendlyError("503 Service Unavailable")).toContain("503");
  });

  it("网关已经翻好的中文原样显示", () => {
    const msg = "网络连不上 — 本机网络或 VPN / Clash 有问题, 网络恢复后再试 (不是上游挂了)";
    expect(friendlyError(msg)).toBe(msg);
  });
});
