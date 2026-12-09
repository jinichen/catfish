// @vitest-environment jsdom
/** 12/09: 高级页的全部技能 —— 按来源分组、每行开关、卸载可撤销; 没有单独的「已停用」和「我装的」了。 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const setEnabled = vi.fn(async (_n: string[], _e: boolean) => 1);
const uninstall = vi.fn(async (_p: string) => ({ trashPath: "/t/x", originalPath: "/h/skills/notion" }));
const restore = vi.fn(async (_t: string, _o: string) => {});
vi.mock("../../lib/tauri", () => ({
  setSkillsEnabled: (n: string[], e: boolean) => setEnabled(n, e),
  uninstallSkill: (p: string) => uninstall(p),
  restoreSkill: (t: string, o: string) => restore(t, o),
}));

import SkillsOverview from "./SkillsOverview";
import type { SkillEntry } from "../../types/identity";

const sk = (name: string, origin: string, enabled = true, extra: Partial<SkillEntry> = {}): SkillEntry => ({
  name, origin, enabled, title: name, summary: "", description: "", path: `/h/skills/${name}`, isProtected: false, ...extra,
});
const data = [
  { namespace: "🐟 catfish:x", skills: [sk("weekly-report", "team", true, { isProtected: true, title: "员工周报" })] },
  { namespace: "productivity", skills: [sk("pdf", "bundled"), sk("notion", "bundled_old", false), sk("trip", "learned")] },
  { namespace: "github", skills: [sk("github-auth", "bundled_old", false), sk("excalidraw", "hub")] },
];

const reload = vi.fn();
beforeEach(() => { setEnabled.mockClear(); uninstall.mockClear(); restore.mockClear(); reload.mockClear(); });
afterEach(cleanup);

describe("全部技能按来源分组", () => {
  it("默认只看各组个数; 没有「已停用」「我装的」这种说法", () => {
    render(<SkillsOverview skills={data} reload={reload} />);
    expect(screen.getByText("本机的全部技能 · 6 个, 关着 2 个")).toBeTruthy();
    expect(screen.getByText("部门 / 团队给的")).toBeTruthy();
    expect(screen.getByText("旧版本留下的")).toBeTruthy();
    expect(screen.getByText("2 个 · 关着 2 个")).toBeTruthy();
    expect(screen.getByText("你装的")).toBeTruthy();
    expect(screen.getByText("小鲶自己记下的")).toBeTruthy();
    expect(screen.queryByText("别处来的")).toBeNull(); // 没有的组不显示
    expect(screen.queryByText(/已停用|我装的/)).toBeNull();
    expect(screen.queryByText("pdf")).toBeNull();
    fireEvent.click(screen.getByText("旧版本留下的"));
    expect(screen.getByText(/升级时不会自动删/)).toBeTruthy();
    expect(screen.getByText("notion")).toBeTruthy();
  });

  it("只看关着的 / 搜索时展开有结果的组", () => {
    render(<SkillsOverview skills={data} reload={reload} />);
    fireEvent.click(screen.getByLabelText("只看关着的"));
    expect(screen.getByText("notion")).toBeTruthy();
    expect(screen.getByText("github-auth")).toBeTruthy();
    expect(screen.queryByText("pdf")).toBeNull();
    expect(screen.queryByText("小鲶自己记下的")).toBeNull();
    fireEvent.click(screen.getByLabelText("只看关着的"));
    fireEvent.change(screen.getByLabelText("搜技能"), { target: { value: "周报" } });
    expect(screen.getByText("员工周报")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("搜技能"), { target: { value: "zzz" } });
    expect(screen.getByText("没有叫「zzz」的技能")).toBeTruthy();
  });

  it("开关: 关着的点了打开, 开着的点了关掉; 改完刷新", async () => {
    render(<SkillsOverview skills={data} reload={reload} />);
    fireEvent.change(screen.getByLabelText("搜技能"), { target: { value: "notion" } });
    await act(async () => { fireEvent.click(screen.getByRole("switch", { name: "notion 关着" })); });
    expect(setEnabled).toHaveBeenCalledWith(["notion"], true);
    expect(screen.getByText(/已打开「notion」, 新开的对话里生效/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("搜技能"), { target: { value: "pdf" } });
    await act(async () => { fireEvent.click(screen.getByRole("switch", { name: "pdf 开着" })); });
    expect(setEnabled).toHaveBeenLastCalledWith(["pdf"], false);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("团队审定的不能卸; 别的卸载先确认, 能撤销", async () => {
    render(<SkillsOverview skills={data} reload={reload} />);
    fireEvent.change(screen.getByLabelText("搜技能"), { target: { value: "周报" } });
    expect(screen.queryByText("卸载")).toBeNull();
    fireEvent.change(screen.getByLabelText("搜技能"), { target: { value: "notion" } });
    fireEvent.click(screen.getByText("卸载"));
    expect(screen.getByText("卸载「notion」?")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getAllByText("卸载").at(-1)!); });
    expect(uninstall).toHaveBeenCalledWith("/h/skills/notion");
    expect(screen.getByText(/已卸载「notion」/)).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByText("撤销")); });
    expect(restore).toHaveBeenCalledWith("/t/x", "/h/skills/notion");
  });
});
