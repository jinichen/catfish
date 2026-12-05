// @vitest-environment jsdom
/** 12/05: 导航「早安」小红点 —— 跟早安那一条同一份结果、同一个「知道了」 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const invoke = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({ invoke: (...a: unknown[]) => invoke(...a) }));

import { installMemoryLocalStorage } from "./__fixtures__/memoryLocalStorage";
import { __resetSharedCheckForTest, ackShared, fingerprint, setSharedResult, useSharedCheck, useSharedCheckDot } from "./sharedCheckStore";

const UPD = { kind: "skill" as const, key: "department/site-login", title: "site-login", status: "approved", latest_version: "1.10.0" };

installMemoryLocalStorage();

beforeEach(() => {
  invoke.mockReset();
  localStorage.clear();
  __resetSharedCheckForTest();
});

describe("sharedCheckStore", () => {
  it("没变化不亮; 后台查出新版亮; 点「知道了」灭; 同一批不再亮, 又多一条再亮", async () => {
    invoke.mockResolvedValue({ ok: true, updates: [], withdrawn: [], hidden: [] });
    const { result } = renderHook(() => useSharedCheckDot());
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("shared_check_last"));
    expect(result.current).toBe(false);

    act(() => setSharedResult({ updates: [UPD] }));
    expect(result.current).toBe(true);

    act(() => ackShared(fingerprint({ updates: [UPD] })));
    expect(result.current).toBe(false);
    expect(localStorage.getItem("catfish.sharedCheck.ack")).toBe(fingerprint({ updates: [UPD] }));

    act(() => setSharedResult({ updates: [UPD, { ...UPD, key: "department/b", title: "b" }] }));
    expect(result.current).toBe(true);
  });

  it("窗口重新获焦时重读本机结果 (不联网)", async () => {
    invoke.mockResolvedValue({ updates: [] });
    const { result } = renderHook(() => useSharedCheckDot());
    await waitFor(() => expect(invoke).toHaveBeenCalledTimes(1));
    invoke.mockResolvedValue({ updates: [UPD] });
    act(() => { window.dispatchEvent(new Event("focus")); });
    await waitFor(() => expect(result.current).toBe(true));
    expect(invoke.mock.calls.every(([cmd]) => cmd === "shared_check_last")).toBe(true);
  });

  it("读不到 (tool-bridge 还没起来) 不报错, 红点按上次的结果", async () => {
    act(() => setSharedResult({ updates: [UPD] }));
    invoke.mockRejectedValue(new Error("tool-bridge down"));
    const { result } = renderHook(() => useSharedCheckDot());
    await waitFor(() => expect(invoke).toHaveBeenCalled());
    expect(result.current).toBe(true);
    const s = renderHook(() => useSharedCheck()).result.current;
    expect(s.result?.updates).toHaveLength(1);
  });
});
