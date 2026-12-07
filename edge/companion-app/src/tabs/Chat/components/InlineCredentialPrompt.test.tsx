// @vitest-environment jsdom
// 12/07: 教学时就地存密码, 顺手把用户名 (选填) 一起存上 —— 小鲶下次按站点取, 不用再问。
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const save = vi.fn(async () => "ref");
vi.mock("../../../lib/tauri", () => ({
  listTeachingCredentials: async () => [],
  addTeachingCredentialSite: async () => [],
  saveTeachingCredential: (...a: unknown[]) => save(...(a as [])),
}));

import InlineCredentialPrompt from "./InlineCredentialPrompt";
import type { CredentialRequest } from "../../../lib/needsCredential";

afterEach(() => { cleanup(); save.mockClear(); });

const req = {
  site: "neis.example-corp.cn", pageUrl: "http://neis.example-corp.cn/cas/login",
  pageTitle: "统一身份认证", selector: "#password", reason: "missing",
} as CredentialRequest;

async function fillAndSave(user: string) {
  render(<InlineCredentialPrompt req={req} />);
  await screen.findByPlaceholderText("neis.example-corp.cn 的登录密码");
  if (user) fireEvent.change(screen.getByRole("textbox", { name: "登录用户名" }), { target: { value: user } });
  fireEvent.change(screen.getByPlaceholderText("neis.example-corp.cn 的登录密码"), { target: { value: "pw" } });
  fireEvent.click(screen.getByRole("button", { name: "保存并继续" }));
}

describe("教学时就地存密码", () => {
  it("填了用户名就一起存", async () => {
    await fillAndSave("  linzhou ");
    await vi.waitFor(() =>
      expect(save).toHaveBeenCalledWith("neis.example-corp.cn", "pw", ["neis.example-corp.cn"], "linzhou"));
  });
  it("没填用户名就不传 (存过的原样留着)", async () => {
    await fillAndSave("");
    await vi.waitFor(() =>
      expect(save).toHaveBeenCalledWith("neis.example-corp.cn", "pw", ["neis.example-corp.cn"], undefined));
  });
});
