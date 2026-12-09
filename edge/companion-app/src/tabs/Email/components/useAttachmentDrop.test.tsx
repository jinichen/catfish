// @vitest-environment jsdom
// 12/09: 文件直接拖进写信区当附件 (林舟「应该支持附件拖拽进去才合理」)。
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const { stage, createDraft } = vi.hoisted(() => ({
  stage: vi.fn(),
  createDraft: vi.fn(async () => JSON.stringify({ draft_id: "x" })),
}));
vi.mock("../../../lib/tauri", () => ({
  emailStageDroppedPart: stage,
  emailPickAttachments: vi.fn(),
  emailCreateDraft: createDraft,
  emailSendMessage: vi.fn(),
  emailReadMessage: vi.fn(),
  emailAttachmentPreview: vi.fn(),
  getPickerModel: vi.fn(),
}));

import ComposeCore from "./ComposeCore";
import { stageDroppedFile } from "./useAttachmentDrop";

afterEach(() => {
  cleanup();
  stage.mockReset();
  createDraft.mockClear();
});

function fakeStage() {
  const written: Record<string, string> = {};
  return {
    written,
    fn: vi.fn(async (path: string | null, name: string, data: string) => {
      const p = path ?? `/tmp/drop/${name}`;
      written[p] = (written[p] ?? "") + atob(data);
      return { path: p, name, size: written[p].length };
    }),
  };
}

describe("拖进来的附件", () => {
  it("大文件按 1MB 分段, 后面几段续写同一个文件", async () => {
    const s = fakeStage();
    const big = new File([new Uint8Array(1024 * 1024 * 2 + 5).fill(65)], "合同.pdf");
    const got = await stageDroppedFile(big, s.fn);
    expect(s.fn).toHaveBeenCalledTimes(3);
    expect(s.fn.mock.calls[0][0]).toBeNull();
    expect(s.fn.mock.calls[1][0]).toBe("/tmp/drop/合同.pdf");
    expect(got.size).toBe(1024 * 1024 * 2 + 5);
  });

  it("空文件也传一段 (起草时就是个空附件)", async () => {
    const s = fakeStage();
    await stageDroppedFile(new File([], "空.txt"), s.fn);
    expect(s.fn).toHaveBeenCalledTimes(1);
  });

  it("拖进写信区 → 出现在附件里 → 存草稿时交给后端", async () => {
    const s = fakeStage();
    stage.mockImplementation(s.fn);
    render(<ComposeCore isOpen onClose={() => undefined} initialTo="a@example.com" initialSubject="合同"
                        agentName="小鲶" agentPersonality={undefined} resetKey="k" />);
    const zone = screen.getByText("仅保存草稿").closest("div")!.parentElement!;
    const file = new File(["PK"], "采购合同.zip");
    await act(async () => {
      fireEvent.drop(zone, { dataTransfer: { types: ["Files"], files: [file] } });
    });
    expect(await screen.findByText("采购合同.zip")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByText("仅保存草稿"));
    });
    expect(createDraft).toHaveBeenCalledWith(expect.objectContaining({ attachments: ["/tmp/drop/采购合同.zip"] }));
  });

  it("读不了的 (文件夹) 给出原因", async () => {
    const bad = { name: "资料", size: 0, slice: () => ({ arrayBuffer: () => Promise.reject(new Error("dir")) }) } as unknown as File;
    await expect(stageDroppedFile(bad, vi.fn())).rejects.toThrow("文件夹要先压缩成 zip");
  });
});
