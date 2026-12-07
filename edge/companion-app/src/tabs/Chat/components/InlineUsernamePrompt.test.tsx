// @vitest-environment jsdom
// 12/08: 小鲶要用户名时就地存 —— 有密码条目只补用户名, 没有就连密码一起存。
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

let list: unknown[] = [];
const save = vi.fn(async () => "ref");
const setUser = vi.fn(async () => []);
vi.mock("../../../lib/tauri", () => ({
  listTeachingCredentials: async () => list,
  saveTeachingCredential: (...a: unknown[]) => save(...(a as [])),
  setTeachingCredentialUsername: (...a: unknown[]) => setUser(...(a as [])),
}));

import InlineUsernamePrompt from "./InlineUsernamePrompt";

const SITE = "neis.example-corp.cn";
const req = { site: SITE, selector: "#username" };
const sent: string[] = [];
const onSend = (e: Event) => sent.push((e as CustomEvent).detail.text);
window.addEventListener("catfish:approval-send", onSend);

afterEach(() => { cleanup(); save.mockClear(); setUser.mockClear(); sent.length = 0; list = []; });

describe("就地存用户名", () => {
  it("已有密码条目: 只补用户名, 然后让小鲶重试", async () => {
    list = [{ label: "NEIS", reference: "r", createdAt: "", sites: [SITE] }];
    render(<InlineUsernamePrompt req={req} />);
    const box = await screen.findByRole("textbox", { name: "登录用户名" });
    expect(screen.queryByPlaceholderText(`${SITE} 的登录密码`)).toBeNull();
    fireEvent.change(box, { target: { value: " linzhou " } });
    fireEvent.click(screen.getByRole("button", { name: "保存并继续" }));
    await vi.waitFor(() => expect(setUser).toHaveBeenCalledWith("NEIS", "linzhou"));
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toContain(SITE);
    expect(save).not.toHaveBeenCalled();
  });

  it("什么都没存: 用户名 + 密码一起存", async () => {
    render(<InlineUsernamePrompt req={req} />);
    const box = await screen.findByRole("textbox", { name: "登录用户名" });
    fireEvent.change(box, { target: { value: "linzhou" } });
    const btn = screen.getByRole("button", { name: "保存并继续" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true); // 没密码不让存
    fireEvent.change(screen.getByPlaceholderText(`${SITE} 的登录密码`), { target: { value: "pw" } });
    fireEvent.click(btn);
    await vi.waitFor(() => expect(save).toHaveBeenCalledWith(SITE, "pw", [SITE], "linzhou"));
    expect(setUser).not.toHaveBeenCalled();
  });

  it("重新加载会话时已经存过了: 不再弹框", async () => {
    list = [{ label: "NEIS", reference: "r", createdAt: "", sites: [SITE], username: "linzhou" }];
    render(<InlineUsernamePrompt req={req} />);
    await screen.findByText(/用户名已经存过了/);
    expect(screen.queryByRole("textbox")).toBeNull();
  });
});
