// @vitest-environment jsdom
// 12/07 林舟截图: 「登录密码」框挂在输入框里, 被输入框那层截住 —— 居中到输入框而不是窗口,
// 输密码那一行掉到窗口外面。两个从输入框里弹的框都要挂到 document.body 上。
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../lib/tauri", () => ({
  listTeachingCredentials: async () => [],
  saveTeachingCredential: async () => {},
  addTeachingCredentialSite: async () => {},
  deleteTeachingCredential: async () => {},
}));

import CredentialModal from "./CredentialModal";
import WeChatImportDialog from "./WeChatImportDialog";
import type { WeChatStage } from "../../../lib/wechatImport";

afterEach(() => cleanup());

const stage: WeChatStage = {
  stageId: "s1", filename: "群聊.zip", sizeBytes: 1024, needsConsent: false, pickerModel: null,
  inspect: {
    message_count: 3, start: "2026-12-01", end: "2026-12-02", senders: [],
    attachments: { in_archive: 0, referenced: 0, missing: 0 },
    already_imported_group_id: null, matched_group_id: null, candidates: [],
    suggested_name: "项目群", known_self_name: null,
  },
};

describe("输入框里弹出的框挂在 body 上, 不被输入框截住", () => {
  it("登录密码", () => {
    const { container } = render(<div className="chat-composer__surface"><CredentialModal onClose={() => {}} /></div>);
    const dlg = screen.getByRole("dialog", { name: "登录密码" });
    expect(dlg.parentElement).toBe(document.body);
    expect(container.contains(dlg)).toBe(false);
  });
  it("导入微信聊天记录", () => {
    const { container } = render(
      <div className="chat-composer__surface">
        <WeChatImportDialog stage={stage} maxDocuments={5} busy={false} error={null} onConfirm={() => {}} onCancel={() => {}} />
      </div>,
    );
    const dlg = screen.getByRole("dialog", { name: "导入微信聊天记录" });
    expect(dlg.parentElement).toBe(document.body);
    expect(container.contains(dlg)).toBe(false);
  });
});
