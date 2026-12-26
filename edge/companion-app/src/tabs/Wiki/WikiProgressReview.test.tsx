// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const t = vi.hoisted(() => ({ list: vi.fn(), resolve: vi.fn(), check: vi.fn() }));
vi.mock("../../lib/tauri_wiki_types", () => ({ wikiProgressList: t.list, wikiProgressResolve: t.resolve, wikiProgressCheck: t.check }));
vi.mock("../../store/wiki", () => ({ useWikiStore: (f: (s: unknown) => unknown) => f({ loadFiles: vi.fn(), selectFile: vi.fn() }) }));

import { installMemoryLocalStorage } from "../../lib/__fixtures__/memoryLocalStorage";
import WikiProgressReview from "./WikiProgressReview";
import { progressReminder, wikiProgressTick } from "../../hooks/useWikiProgress";
import { useRemindersStore } from "../../store/reminders";
import { useWikiProgressStore } from "../../store/wikiProgress";
import { setPref, WIKI_PROGRESS_KEY } from "../../lib/secretaryPrefs";

const item = (id: string, n = 1, at = 100) => ({
  id, rel_path: `entities/${id}.md`, title: `示例项目${id}`, created_at: at,
  edits: Array.from({ length: n }, (_, i) => ({ key: `k${i}`, old: `合同在走流程${i}`, new: `合同已经寄回${i}`, why: "12-24 你说合同已寄回" })),
});

beforeEach(() => {
  installMemoryLocalStorage();
  localStorage.clear();
  useRemindersStore.setState({ items: [], handled: {}, notifiedAt: null });
  useWikiProgressStore.setState({ items: [], open: false });
  t.resolve.mockReset().mockResolvedValue({ applied: 1, declined: 0 });
  t.check.mockReset();
  t.list.mockReset();
});
afterEach(cleanup);

describe("核对进度", () => {
  it("列出原来写的 / 改成什么; 改过字、去掉勾的照员工的来", async () => {
    t.list.mockResolvedValue({ items: [item("a", 2)] });
    render(<WikiProgressReview onClose={() => undefined} />);
    await screen.findByText("合同在走流程0");
    const boxes = screen.getAllByRole("textbox") as HTMLTextAreaElement[];
    expect(boxes[0].value).toBe("合同已经寄回0");
    fireEvent.change(boxes[0], { target: { value: "12-24 合同已寄回" } });
    fireEvent.click(screen.getAllByRole("checkbox")[1]);
    fireEvent.click(screen.getByText("同意"));
    await waitFor(() => expect(t.resolve).toHaveBeenCalledWith("a", { k0: "12-24 合同已寄回" }));
  });

  it("不要 = 一句都不改", async () => {
    t.list.mockResolvedValue({ items: [item("a")] });
    render(<WikiProgressReview onClose={() => undefined} />);
    fireEvent.click(await screen.findByText("不要"));
    await waitFor(() => expect(t.resolve).toHaveBeenCalledWith("a", {}));
  });

  it("全部同意一页页写, 有一页没成也说清是哪页", async () => {
    t.list.mockResolvedValue({ items: [item("a"), item("b")] });
    t.resolve.mockRejectedValueOnce(new Error("这一页刚被改过")).mockResolvedValueOnce({ applied: 1, declined: 0 });
    render(<WikiProgressReview onClose={() => undefined} />);
    fireEvent.click(await screen.findByText("全部同意（2 页）"));
    const note = await screen.findByRole("status");
    expect(note.textContent).toContain("改好了 1 页");
    expect(note.textContent).toContain("「示例项目a」没改成：这一页刚被改过");
  });

  it("现在查一遍: 没看完就接着看", async () => {
    t.list.mockResolvedValue({ items: [] });
    t.check.mockResolvedValueOnce({ entries: 9, staged: 0, more: true }).mockResolvedValueOnce({ entries: 3, staged: 0, more: false });
    render(<WikiProgressReview onClose={() => undefined} />);
    fireEvent.click(screen.getByText("现在查一遍"));
    expect((await screen.findByText(/看了 12 条新日志/)).textContent).toContain("没有要改的页");
  });
});

describe("提醒条", () => {
  it("有过时的页就挂一条; 处理完自动收; 关掉的不会因为重读又冒出来", async () => {
    t.list.mockResolvedValue({ items: [item("a")] });
    await wikiProgressTick(1000);
    const [r] = useRemindersStore.getState().items;
    expect(r.text).toBe("知识库有 1 页的进度跟你最近说的对不上");
    expect(t.list).toHaveBeenCalledWith(true);
    useRemindersStore.getState().dismiss(r.id, 1000);
    await wikiProgressTick(2000);
    expect(useRemindersStore.getState().items).toEqual([]);
    t.list.mockResolvedValue({ items: [item("a"), item("b", 1, 200)] });
    await wikiProgressTick(3000);
    expect(useRemindersStore.getState().items).toHaveLength(1);   // 又准备好一页: 新的一条
    t.list.mockResolvedValue({ items: [] });
    await wikiProgressTick(4000);
    expect(useRemindersStore.getState().items).toEqual([]);
  });

  it("设置里关了: 不挂提醒, 也告诉后台别再看", async () => {
    setPref(WIKI_PROGRESS_KEY, false);
    t.list.mockResolvedValue({ items: [item("a")] });
    await wikiProgressTick(1000);
    expect(t.list).toHaveBeenCalledWith(false);
    expect(useRemindersStore.getState().items).toEqual([]);
    expect(progressReminder([], 1)).toBeNull();
  });
});
