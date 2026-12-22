// @vitest-environment jsdom
/** 12/22: 员工只回了一句, 气泡里却带出整份日报。现在气泡只有那一句, 结果收成一行小字, 点开才看。 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const cronJobOutputRead = vi.hoisted(() => vi.fn());
vi.mock("../../lib/tauri", async (orig) => ({
  ...(await orig<typeof import("../../lib/tauri")>()), cronJobOutputRead,
}));
vi.mock("../../store/agent", () => ({ useAgentStore: () => ({}) }));

import { replyPrompt } from "../../lib/cronReply";
import { employeeWords, splitUserBubbleText } from "../../lib/userBubbleText";
import type { ChatMessage as Msg } from "../../types/chat";
import ChatMessage from "./ChatMessage";

const WORDS = "现在就抓，只要两只\n第三只不用";
const BODY = `# 日报\n\n开头\n\n<memory-context>\n\n=== 附件: a.pdf (1 KB) ===\n\n${"长".repeat(5000)}\n\n结尾`;
const ctx = { jobId: "abc123", jobName: "行情日报", when: "12/22 12:30", outputTs: "2026-12-22_12-30-47", question: "要不要我再抓？" };
const PROMPT = replyPrompt({ ...ctx, body: BODY }, WORDS);
/** sessions.rs::truncate: 老会话读回来只有前 4000 字 */
const RELOADED = `${[...PROMPT].slice(0, 4000).join("")}\n\n…（已截断，原长度 ${[...PROMPT].length} 字符）`;
const msg = (content: string): Msg => ({ id: "u1", role: "user", content, ts: "2026-12-22T14:25:00Z", status: "done" });

beforeEach(() => {
  cronJobOutputRead.mockReset().mockResolvedValue(`# Cron Job\n\n## Response\n\n${BODY}\n`);
});
afterEach(cleanup);

describe("回定时任务结果的气泡", () => {
  it.each([["刚发出的", PROMPT], ["重开会话读回来的 (截断过)", RELOADED]])("%s: 只有员工的话 + 一行小字", (_n, content) => {
    const { container } = render(<ChatMessage msg={msg(content)} />);
    const text = container.textContent ?? "";
    expect(text).toContain("现在就抓，只要两只");
    expect(text).toContain("附：行情日报 12/22 12:30 的结果");
    for (const w of ["上面是我看完", "开头", "已截断", "cron/output", "a.pdf", "要不要我再抓"]) expect(text).not.toContain(w);
    expect(employeeWords(msg(content))).toBe(WORDS);
    expect(splitUserBubbleText(content).text + splitUserBubbleText(content).hidden.trimStart()).toContain("cron/output/abc123/");
  });

  it("点开读存档全文, 截断过的也看得到结尾; 再点收起", async () => {
    render(<ChatMessage msg={msg(RELOADED)} />);
    fireEvent.click(screen.getByText(/^附：/));
    expect(await screen.findByText("结尾")).toBeTruthy();
    expect(cronJobOutputRead).toHaveBeenCalledWith("abc123", "2026-12-22_12-30-47");
    fireEvent.click(screen.getByText(/^附：/));
    expect(screen.queryByText("结尾")).toBeNull();
  });

  it("存档没了: 显示消息里带着的那份", async () => {
    cronJobOutputRead.mockRejectedValue(new Error("不存在"));
    render(<ChatMessage msg={msg(PROMPT)} />);
    fireEvent.click(screen.getByText(/^附：/));
    expect(await screen.findByText("结尾")).toBeTruthy();
  });

  it("改了重发: 编辑框只有员工的话, 结果接回去, 接回去的还认得; 清空了不能发", () => {
    const onEdit = vi.fn();
    render(<ChatMessage msg={msg(PROMPT)} onEditAndResend={onEdit} />);
    fireEvent.click(screen.getByTitle(/编辑/));
    const box = screen.getByRole("textbox") as HTMLTextAreaElement;
    expect(box.value).toBe(WORDS);
    fireEvent.change(box, { target: { value: " " } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onEdit).not.toHaveBeenCalled();
    fireEvent.change(box, { target: { value: "三只都要" } });
    fireEvent.keyDown(box, { key: "Enter" });
    const sent = onEdit.mock.calls[0][1] as string;
    expect(splitUserBubbleText(sent)).toMatchObject({ text: "三只都要", cronResult: { jobName: "行情日报", jobId: "abc123" } });
    expect(sent).toContain("结尾");
  });

  it("1.3.42 发出去的老消息 (没带存档位置) 也认得; 员工自己写的分隔线不受影响", () => {
    const old = PROMPT.replace(/完整结果在 .*\n/, "");
    expect(splitUserBubbleText(old)).toMatchObject({ text: WORDS, cronResult: { jobName: "行情日报", jobId: undefined } });
    const own = "第一段\n\n---\n（上面是我写的）";
    expect(splitUserBubbleText(own)).toMatchObject({ text: own, hidden: "" });
  });
});
