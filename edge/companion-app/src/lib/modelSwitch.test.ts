import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const fetchWithAuth = vi.fn();
vi.mock("./me", () => ({ fetchWithAuth: (...a: unknown[]) => fetchWithAuth(...a) }));
vi.mock("./env", () => ({ config: { gatewayUrl: "http://gw:8999" } }));

import { fetchModelSwitch, modelSwitchText } from "./modelSwitch";

const sw = { from: "甲", to: "乙", reason: "限流" };
const reply = (body: unknown, ok = true) => ({ ok, json: async () => body });

describe("换模型说明", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(100_000); fetchWithAuth.mockReset(); });
  afterEach(() => vi.useRealTimers());

  it("只问这一轮、只带会话号", async () => {
    fetchWithAuth.mockResolvedValue(reply({ switch: sw }));
    expect(await fetchModelSwitch(["s1", null, "s1", "s2"], 70_000)).toEqual(sw);
    const url = new URL(fetchWithAuth.mock.calls[0][0]);
    expect(url.pathname).toBe("/api/me/model-switch");
    expect(Object.fromEntries(url.searchParams)).toEqual({ session: "s1,s2", within_s: "35" });
  });

  it("没换过 / 老中央没有接口 / 断网 / 没有会话: 都不显示", async () => {
    fetchWithAuth.mockResolvedValueOnce(reply({ switch: null }));
    expect(await fetchModelSwitch(["s"], 0)).toBeNull();
    fetchWithAuth.mockResolvedValueOnce(reply({ detail: "Not Found" }, false));
    expect(await fetchModelSwitch(["s"], 0)).toBeNull();
    fetchWithAuth.mockRejectedValueOnce(new Error("offline"));
    expect(await fetchModelSwitch(["s"], 0)).toBeNull();
    fetchWithAuth.mockClear();
    expect(await fetchModelSwitch([null], 0)).toBeNull();
    expect(fetchWithAuth).not.toHaveBeenCalled();
  });

  it("说清楚原来是谁、为什么、谁答的", () => {
    expect(modelSwitchText(sw)).toBe("「甲」限流，本次由「乙」回答");
  });
});
