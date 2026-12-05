// @vitest-environment jsdom
/** 左边栏 (10/3): 最后一项叫「设置」; 能收起成只剩图标, 收起时名字放 tooltip, 记住状态。 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../lib/roomLinkStore", () => ({ pendingCount: () => 0, useRoomLink: () => ({}) }));
vi.mock("../lib/formsStore", () => ({ pendingFormCount: () => 0, useForms: () => ({}) }));
vi.mock("../lib/colleagueTasksStore", () => ({ pendingTaskCount: () => 0, useColleagueTasks: () => ({}) }));
vi.mock("../lib/colleagueRoomsStore", () => ({ pendingReviseCount: () => 0, pendingRoomCount: () => 0, useColleagueRooms: () => ({}) }));
vi.mock("../lib/workflowStore", () => ({ useWorkflowPending: () => [] }));
vi.mock("../lib/taskDoneStore", () => ({ markSeen: vi.fn(), unseenCount: () => 0, useTaskDone: () => ({}) }));
vi.mock("../lib/runtime", () => ({ isTauriRuntime: () => false }));
const sharedDot = vi.hoisted(() => ({ on: false }));
vi.mock("../lib/sharedCheckStore", () => ({ useSharedCheckDot: () => sharedDot.on }));

import TabBar from "./TabBar";
import { useUIStore } from "../store/ui";

let stored: Map<string, string>;
beforeEach(() => {
  stored = new Map();
  Object.defineProperty(window, "localStorage", {
    configurable: true,
    value: { getItem: (k: string) => stored.get(k) ?? null, setItem: (k: string, v: string) => void stored.set(k, v) },
  });
  useUIStore.setState({ railCollapsed: false, activeTab: "chat" });
  sharedDot.on = false;
});
afterEach(cleanup);

describe("TabBar", () => {
  it("最后一项是「设置」, 不再叫仪表盘", () => {
    render(<TabBar />);
    const items = screen.getByRole("navigation").querySelectorAll(".app-rail__nav .app-rail__item");
    expect(items[items.length - 1].textContent).toBe("设置");
    expect(screen.queryByText("仪表盘")).toBeNull();
  });

  it("收起: 打标记、名字进 tooltip、记进 localStorage; 再点展开", () => {
    render(<TabBar />);
    const nav = screen.getByRole("navigation");
    expect(nav.getAttribute("data-collapsed")).toBeNull();
    expect(screen.getByRole("button", { name: "设置" }).getAttribute("title")).toBeNull();

    act(() => { fireEvent.click(screen.getByRole("button", { name: "收起侧栏" })); });
    expect(nav.getAttribute("data-collapsed")).toBe("true");
    expect(screen.getByRole("button", { name: "设置" }).getAttribute("title")).toBe("设置");
    expect(stored.get("catfish:railCollapsed")).toBe("1");

    act(() => { fireEvent.click(screen.getByRole("button", { name: "展开侧栏" })); });
    expect(nav.getAttribute("data-collapsed")).toBeNull();
    expect(stored.get("catfish:railCollapsed")).toBe("0");
  });

  it("12/05: 装的共享内容有更新 → 「早安」上点个小圆点; 人就在早安页时不点", () => {
    const { rerender } = render(<TabBar />);
    const briefing = () => screen.getByRole("button", { name: /早安/ });
    expect(briefing().querySelector(".app-rail__dot")).toBeNull();

    sharedDot.on = true;
    rerender(<TabBar />);
    expect(briefing().querySelector(".app-rail__dot")?.getAttribute("aria-label")).toBe("装的技能 / 专家 / 知识页有更新");

    act(() => { useUIStore.setState({ activeTab: "briefing" }); });
    expect(briefing().querySelector(".app-rail__dot")).toBeNull();
  });
});
