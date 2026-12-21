// @vitest-environment jsdom
/** 12/21: 高精度转写组件的下载入口在会议页左栏 —— 会议组件装了、高精度没装才出; 点「下载」展开组件下载面板。 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  hq: vi.fn(async () => ({ installed: null, pack_ready: null, installing: false, base_installed: true }) as unknown),
}));
vi.mock("../../lib/tauri_components", () => ({
  componentsList: vi.fn(async () => ({ platform: "mac-arm64", components: [
    { name: "meeting-asr-hq", version: "1.0.0", platform: "mac-arm64", file: "f", size: 3.1e9, sha256: "x",
      status: { state: "absent" }, busy: false },
  ] })),
  componentsDownload: vi.fn(), componentsCancel: vi.fn(), componentsVerify: vi.fn(),
  onComponentProgress: vi.fn(async () => () => undefined),
}));
vi.mock("../../lib/tauri_meeting", async (orig) => ({
  ...(await orig<typeof import("../../lib/tauri_meeting")>()),
  meetingHqStatus: api.hq,
  onAsrInstallProgress: vi.fn(async () => () => undefined),
  onHqInstallProgress: vi.fn(async () => () => undefined),
}));

import { AsrHqOffer } from "./AsrSetup";

afterEach(cleanup);
const installed = { version: "1.0.0", python: "p", models: "m" };

describe("高精度转写下载入口 (会议页左栏)", () => {
  it("没装: 一行说明 + 下载, 点了展开下载面板", async () => {
    await act(async () => { render(<AsrHqOffer transcribing={false} />); });
    expect(screen.getByText("高精度转写 (可选)")).toBeTruthy();
    expect(screen.queryByText(/Qwen3-ASR 重新识别/)).toBeNull();
    await act(async () => { fireEvent.click(screen.getByText("下载")); });
    expect(screen.getByText(/Qwen3-ASR 重新识别/)).toBeTruthy();
  });

  it("装好了: 什么都不显示", async () => {
    api.hq.mockResolvedValueOnce({ installed, pack_ready: null, installing: false, base_installed: true });
    const { container } = render(<AsrHqOffer transcribing={false} />);
    await act(async () => undefined);
    expect(container.innerHTML).toBe("");
  });

  it("会议组件都还没装: 不出 (先装会议组件)", async () => {
    api.hq.mockResolvedValueOnce({ installed: null, pack_ready: null, installing: false, base_installed: false });
    const { container } = render(<AsrHqOffer transcribing={false} />);
    await act(async () => undefined);
    expect(container.innerHTML).toBe("");
  });
});
