// @vitest-environment jsdom
// 12/08: 网页要真人验证 —— 员工在浏览器里做完, 点「已完成，继续」让小鲶接着做。
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import InlineHumanVerifyPrompt from "./InlineHumanVerifyPrompt";

const sent: string[] = [];
window.addEventListener("catfish:approval-send", (e) => sent.push((e as CustomEvent).detail.text));
afterEach(() => { cleanup(); sent.length = 0; });

describe("人工验证后继续", () => {
  it("显示站点和验证类型, 点一次发一句继续", () => {
    render(<InlineHumanVerifyPrompt req={{ site: "s.1688.com", vendorLabel: "阿里滑块验证", pageUrl: "" }} />);
    expect(screen.getByRole("group", { name: "网页需要人工验证" }).textContent).toContain("阿里滑块验证");
    fireEvent.click(screen.getByRole("button", { name: "已完成，继续" }));
    expect(sent).toEqual(["s.1688.com 的验证我已经在浏览器里完成了，请从刚才那一步接着做。"]);
    expect(screen.queryByRole("button", { name: "已完成，继续" })).toBeNull();
    expect(screen.getByText("已告诉小鲶继续")).toBeTruthy();
  });
});
