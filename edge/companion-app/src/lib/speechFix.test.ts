import { beforeEach, describe, expect, it, vi } from "vitest";

const { fetchWithAuth } = vi.hoisted(() => ({ fetchWithAuth: vi.fn() }));
vi.mock("./me", () => ({ fetchWithAuth }));
import { acceptFix, fixSpoken } from "./speechFix";

const answer = (content: string) => new Response(JSON.stringify({ choices: [{ message: { content } }] }));
beforeEach(() => void fetchWithAuth.mockReset());

describe("听写校对: 只收改了几个字的", () => {
  it("改同音字, 收", () => {
    expect(acceptFix("付款十分三期，首付款30%，剩下的坐至宝金。", "付款是分三期，首付款30%，剩下的做质保金。\n")).toBe("付款是分三期，首付款30%，剩下的做质保金。");
  });

  it("动了数字 / 去回答问题 / 润色 / 分行 / 空的 / 没改: 不收", () => {
    const before = "下周3下午帮我查一下上个月的差旅报销到哪一步了";
    for (const after of [
      "下周2下午帮我查一下上个月的差旅报销到哪一步了",
      "好的，我来帮你查一下上个月的差旅报销。请问你的报销单号是多少？",
      "请查询上月差旅报销进度",
      "下周3下午帮我查一下\n上个月的差旅报销到哪一步了",
      "",
      before,
    ]) expect(acceptFix(before, after), after).toBeNull();
  });
});

describe("请求", () => {
  it("直连网关, 只带这段文字和员工选的模型, 关思考, 登录过期不弹窗", async () => {
    fetchWithAuth.mockResolvedValue(answer("评审会改到三点"));
    expect(await fixSpoken("评审会感到三点", "m1")).toBe("评审会改到三点");
    const [url, init, opts] = fetchWithAuth.mock.calls[0];
    expect(url).toContain("catfish_source=companion-speech-fix");
    expect(url).toContain("catfish_direct=1");
    expect(init.headers["X-Catfish-Thinking"]).toBe("off");
    const body = JSON.parse(init.body);
    expect(body.model).toBe("m1");
    expect(body.messages).toHaveLength(2);
    expect(body.messages[1]).toEqual({ role: "user", content: "评审会感到三点" });
    expect(opts).toEqual({ skipReauth: true });
  });

  it("太短 / 没选模型不发; 出错、超时用原文", async () => {
    expect(await fixSpoken("好的。", "m1")).toBeNull();
    expect(await fixSpoken("评审会感到三点", "")).toBeNull();
    expect(fetchWithAuth).not.toHaveBeenCalled();
    fetchWithAuth.mockResolvedValueOnce(new Response("", { status: 401 }));
    expect(await fixSpoken("评审会感到三点", "m1")).toBeNull();
    fetchWithAuth.mockRejectedValueOnce(new Error("断网"));
    expect(await fixSpoken("评审会感到三点", "m1")).toBeNull();
    vi.useFakeTimers();
    fetchWithAuth.mockReturnValueOnce(new Promise(() => {}));
    const p = fixSpoken("评审会感到三点", "m1");
    await vi.advanceTimersByTimeAsync(13_000);
    expect(await p).toBeNull();
    vi.useRealTimers();
  });
});
