// @vitest-environment jsdom
// 12/09: 多邮箱写新邮件可选发件人 (林舟「对于多邮箱, 应该能够让我选用哪个邮箱发送」)。
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { createDraft } = vi.hoisted(() => ({
  createDraft: vi.fn(async () => JSON.stringify({ draft_id: "imap|Drafts|1|9" })),
}));
vi.mock("../../../lib/tauri", () => ({
  emailPickAttachments: vi.fn(),
  emailCreateDraft: createDraft,
  emailSendMessage: vi.fn(),
  emailReadMessage: vi.fn(),
  emailAttachmentPreview: vi.fn(),
  getPickerModel: vi.fn(),
}));

import ComposeCore from "./ComposeCore";
import { pickFromAccount, sendableAccounts } from "./FromAccountSelect";

const accounts = [
  { name: "qq", address: "me@qq.example", is_default: true, client: "imap", can_draft: true },
  { name: "work", address: "me@example-corp.cn", is_default: false, client: "apple_mail", can_draft: true },
  { name: "fox", address: "fox@example.com", is_default: true, client: "foxmail_mac", can_draft: false },
  { name: "dup", address: "ME@example-corp.cn", is_default: false, client: "imap", can_draft: true },
];

beforeEach(() => {
  const data = new Map<string, string>();
  Object.defineProperty(window, "localStorage", {
    configurable: true,
    value: { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v),
      removeItem: (k: string) => void data.delete(k), clear: () => data.clear() },
  });
});
afterEach(() => {
  cleanup();
  createDraft.mockClear();
});

function renderCompose(extra: Record<string, unknown> = {}) {
  return render(
    <ComposeCore
      isOpen
      onClose={() => undefined}
      initialTo="a@example.com"
      initialSubject="报价"
      account="me@qq.example"
      accounts={accounts}
      agentName="小鲶"
      agentPersonality={undefined}
      resetKey="k"
      {...extra}
    />,
  );
}

describe("发件人", () => {
  it("只列能写信的账号, 同一地址只留一个", () => {
    expect(sendableAccounts(accounts).map((a) => a.address)).toEqual(["me@qq.example", "me@example-corp.cn"]);
  });

  it("默认: 上次用过的优先, 其次上层给的默认账号", () => {
    const choices = sendableAccounts(accounts);
    expect(pickFromAccount(choices, "me@qq.example")).toBe("me@qq.example");
    localStorage.setItem("catfish.email.lastFrom", "me@example-corp.cn");
    expect(pickFromAccount(choices, "me@qq.example")).toBe("me@example-corp.cn");
    localStorage.setItem("catfish.email.lastFrom", "gone@example.com");
    expect(pickFromAccount(choices, "me@qq.example")).toBe("me@qq.example");
  });

  it("新邮件换发件人 → 起草用选中的账号, 并记住下次默认", async () => {
    renderCompose();
    const select = screen.getByLabelText("发件人") as HTMLSelectElement;
    expect(select.value).toBe("me@qq.example");
    fireEvent.change(select, { target: { value: "me@example-corp.cn" } });
    await act(async () => {
      fireEvent.click(screen.getByText("仅保存草稿"));
    });
    expect(createDraft).toHaveBeenCalledWith(expect.objectContaining({ account: "me@example-corp.cn" }));
    expect(localStorage.getItem("catfish.email.lastFrom")).toBe("me@example-corp.cn");
  });

  it("回复不给选, 用原邮件的账号", async () => {
    renderCompose({ inReplyToMsgId: "apple_mail|INBOX|1|5", account: "me@example-corp.cn" });
    expect(screen.queryByLabelText("发件人")).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByText("仅保存草稿"));
    });
    expect(createDraft).toHaveBeenCalledWith(expect.objectContaining({ account: "me@example-corp.cn" }));
  });

  it("没传账号列表 (老调用方) 不出这一栏", () => {
    renderCompose({ accounts: undefined });
    expect(screen.queryByLabelText("发件人")).toBeNull();
  });
});
