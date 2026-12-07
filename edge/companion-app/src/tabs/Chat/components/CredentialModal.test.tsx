// @vitest-environment jsdom
// 12/07 林舟「如果密码很多呢」: 存多了要能搜, 「关闭」不跟着列表滚走。
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

let list: { label: string; reference: string; sites: string[] }[] = [];
vi.mock("../../../lib/tauri", () => ({
  listTeachingCredentials: async () => list,
  saveTeachingCredential: async () => {},
  addTeachingCredentialSite: async () => {},
  deleteTeachingCredential: async () => {},
}));

import CredentialModal, { SEARCH_FROM } from "./CredentialModal";

afterEach(() => cleanup());
/** 每条卡片的名字 (span[title=引用]) —— 网站名在入口 chip 里还会再出现一次, 不能按文字找。 */
const labels = () => [...document.querySelectorAll<HTMLSpanElement>("span[title]")].map((e) => e.textContent);
const card = (ref: string) => document.querySelector<HTMLSpanElement>(`span[title="${ref}"]`);
const make = (n: number) =>
  Array.from({ length: n }, (_, i) => ({ label: `site${i + 1}.example.cn`, reference: `r${i}`, sites: [`site${i + 1}.example.cn`] }));

describe("登录密码: 存多了", () => {
  it(`不超过 ${SEARCH_FROM} 条不出搜索框`, async () => {
    list = make(SEARCH_FROM);
    render(<CredentialModal onClose={() => {}} />);
    await vi.waitFor(() => expect(labels()).toHaveLength(SEARCH_FROM));
    expect(screen.queryByRole("searchbox", { name: "搜网站" })).toBeNull();
  });

  it("多了出搜索框, 按网站名和入口过滤, 搜不到给提示", async () => {
    list = make(30);
    list[4].sites.push("neis.example-corp.cn");
    render(<CredentialModal onClose={() => {}} />);
    await vi.waitFor(() => expect(labels()).toHaveLength(30));
    const box = screen.getByRole("searchbox", { name: "搜网站" });
    fireEvent.change(box, { target: { value: "site1" } });
    // site1, site10–19 = 11 条
    expect(labels()).toEqual(["site1.example.cn", ...Array.from({ length: 10 }, (_, i) => `site1${i}.example.cn`)]);
    fireEvent.change(box, { target: { value: "NEIS" } });
    expect(labels()).toEqual(["site5.example.cn"]);
    fireEvent.change(box, { target: { value: "没有这个" } });
    expect(screen.getByText("没有匹配「没有这个」的网站。")).toBeTruthy();
  });

  it("「关闭」和搜索框不在滚动区里", async () => {
    list = make(30);
    render(<CredentialModal onClose={() => {}} />);
    await vi.waitFor(() => expect(card("r0")).not.toBeNull());
    let scroller: HTMLElement | null = card("r0");
    while (scroller && scroller.style.overflowY !== "auto") scroller = scroller.parentElement;
    expect(scroller).not.toBeNull();
    expect(scroller!.contains(screen.getByRole("button", { name: "关闭" }))).toBe(false);
    expect(scroller!.contains(screen.getByRole("searchbox", { name: "搜网站" }))).toBe(false);
  });
});
