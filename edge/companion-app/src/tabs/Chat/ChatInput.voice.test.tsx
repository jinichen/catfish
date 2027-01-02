// @vitest-environment jsdom
/** 1.3.65 🎤: 小模型的字先出来, 更准的再换上; 等的时候能改、能发。 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const { invoke } = vi.hoisted(() => ({ invoke: vi.fn() }));
vi.mock("@tauri-apps/api/core", () => ({ invoke }));

const { fixSpoken } = vi.hoisted(() => ({ fixSpoken: vi.fn() }));
vi.mock("../../lib/speechFix", () => ({ fixSpoken }));

import ChatInput from "./ChatInput";
import { useChatStore } from "../../store/chat";
import { _clearDraftsForTest } from "../../store/composerDraft";

const props = { isStreaming: false, onSend: vi.fn(), onCancel: vi.fn(), onEnqueue: vi.fn(), onReset: vi.fn() };
const box = () => screen.getByRole("textbox") as HTMLTextAreaElement;
let quick = { text: "评审会感到三点", clip: "7" };
let refined: (v: string | null) => void;

beforeEach(() => {
  _clearDraftsForTest();
  props.onSend.mockReset();
  quick = { text: "评审会感到三点", clip: "7" };
  useChatStore.setState({ persistedSessionId: "s1" });
  fixSpoken.mockReset().mockResolvedValue(null);
  invoke.mockReset().mockImplementation(async (cmd: string) => {
    if (cmd === "speech_stop_quick") return quick;
    if (cmd === "speech_refine") return new Promise((r) => (refined = r));
    return null;
  });
});
afterEach(cleanup);

async function speak() {
  await act(async () => void fireEvent.click(screen.getByLabelText("语音输入")));
  await act(async () => void fireEvent.click(screen.getByLabelText("结束录音")));
}

it("先出字, 准的换上; 提示收掉", async () => {
  render(<ChatInput {...props} />);
  await speak();
  expect(box().value).toBe("评审会感到三点");
  expect(screen.getByText(/正在核对听错的字/)).toBeTruthy();
  expect(invoke).toHaveBeenCalledWith("speech_refine", { clip: "7" });
  await act(async () => refined("评审会改到三点"));
  expect(box().value).toBe("评审会改到三点");
  expect(screen.queryByText(/正在核对/)).toBeNull();
  expect(fixSpoken).not.toHaveBeenCalled(); // 高精度组件转了, 文字就不用发给模型
});

it("高精度组件用不了: 请模型改错字", async () => {
  fixSpoken.mockResolvedValue("评审会改到三点");
  render(<ChatInput {...props} />);
  await speak();
  await act(async () => refined(null));
  expect(fixSpoken).toHaveBeenCalledWith("评审会感到三点", useChatStore.getState().model);
  expect(box().value).toBe("评审会改到三点");
});

it("等的时候员工自己改了, 不覆盖", async () => {
  render(<ChatInput {...props} />);
  await speak();
  fireEvent.change(box(), { target: { value: "评审会改到四点" } });
  await act(async () => refined("评审会改到三点"));
  expect(box().value).toBe("评审会改到四点");
});

it("没等核对完就发了, 准的不会再冒出来", async () => {
  render(<ChatInput {...props} />);
  await speak();
  fireEvent.keyDown(box(), { key: "Enter" });
  expect(props.onSend).toHaveBeenCalledWith("评审会感到三点", []);
  await act(async () => refined("评审会改到三点"));
  expect(box().value).toBe("");
});

it("两步都没听出来: 说一声", async () => {
  quick = { text: "", clip: "8" };
  render(<ChatInput {...props} />);
  await speak();
  expect(screen.getByText(/正在仔细听/)).toBeTruthy();
  await act(async () => refined(null));
  expect(screen.getByText(/没识别出文字/)).toBeTruthy();
});
