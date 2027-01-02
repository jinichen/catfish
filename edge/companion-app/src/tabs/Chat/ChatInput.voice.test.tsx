// @vitest-environment jsdom
/** 1.3.65 🎤: 小模型的字先出来, 更准的再换上; 等的时候能改; 点了发送就等换好再发 (1.3.67)。 */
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

const enter = (repeat = false) => act(async () => void fireEvent.keyDown(box(), { key: "Enter", repeat }));

it("核对没完就点发送: 等字换好自动发, 发的是准的那份, 只发一次", async () => {
  render(<ChatInput {...props} />);
  await speak();
  await enter();
  expect(props.onSend).not.toHaveBeenCalled();
  expect(screen.getByText(/好了自动发/)).toBeTruthy();
  await enter(true); // 按住回车没松开, 不算再点一次
  expect(props.onSend).not.toHaveBeenCalled();
  await act(async () => refined("评审会改到三点"));
  expect(props.onSend.mock.calls).toEqual([["评审会改到三点", []]]);
  expect(box().value).toBe("");
  expect(screen.queryByText(/正在核对/)).toBeNull();
});

it("等的时候再点一次发送: 马上发当前的字, 准的不会再冒出来", async () => {
  render(<ChatInput {...props} />);
  await speak();
  await enter();
  await act(async () => void fireEvent.click(screen.getByRole("button", { name: /^发送/ })));
  expect(props.onSend.mock.calls).toEqual([["评审会感到三点", []]]);
  await act(async () => refined("评审会改到三点"));
  expect(box().value).toBe("");
  expect(props.onSend).toHaveBeenCalledTimes(1);
});

it("核对失败: 发原来的字", async () => {
  render(<ChatInput {...props} />);
  await speak();
  await enter();
  await act(async () => refined(null));
  expect(props.onSend.mock.calls).toEqual([["评审会感到三点", []]]);
});

it("最多等 15 秒, 到点发当前的字", async () => {
  render(<ChatInput {...props} />);
  await speak();
  vi.useFakeTimers();
  try {
    fireEvent.keyDown(box(), { key: "Enter" });
    await act(async () => void vi.advanceTimersByTime(14_900));
    expect(props.onSend).not.toHaveBeenCalled();
    await act(async () => void vi.advanceTimersByTime(200));
    expect(props.onSend.mock.calls).toEqual([["评审会感到三点", []]]);
  } finally {
    vi.useRealTimers();
  }
});

it("等的时候又改字: 不自动发了; 改过的那段不用等, 一点就发", async () => {
  render(<ChatInput {...props} />);
  await speak();
  await enter();
  fireEvent.change(box(), { target: { value: "评审会改到四点" } });
  await act(async () => refined("评审会改到三点"));
  expect(props.onSend).not.toHaveBeenCalled();
  await enter();
  expect(props.onSend.mock.calls).toEqual([["评审会改到四点", []]]);
});

it("等的时候换了会话: 不会发到别的会话, 那句留在原会话的草稿里", async () => {
  render(<ChatInput {...props} />);
  await speak();
  await enter();
  await act(async () => useChatStore.setState({ persistedSessionId: "s2" }));
  await act(async () => refined("评审会改到三点"));
  expect(props.onSend).not.toHaveBeenCalled();
  expect(box().value).toBe("");
  await act(async () => useChatStore.setState({ persistedSessionId: "s1" }));
  expect(box().value).toBe("评审会感到三点");
});

it("等的时候切到别的页: 照样发出去, 回来输入框是空的", async () => {
  const view = render(<ChatInput {...props} />);
  await speak();
  await enter();
  view.unmount();
  expect(props.onSend.mock.calls).toEqual([["评审会感到三点", []]]);
  render(<ChatInput {...props} />);
  expect(box().value).toBe("");
});

it("没有语音在核对: 一点就发", async () => {
  render(<ChatInput {...props} />);
  fireEvent.change(box(), { target: { value: "你好" } });
  await enter();
  expect(props.onSend.mock.calls).toEqual([["你好", []]]);
});

it("两步都没听出来: 说一声", async () => {
  quick = { text: "", clip: "8" };
  render(<ChatInput {...props} />);
  await speak();
  expect(screen.getByText(/正在仔细听/)).toBeTruthy();
  await act(async () => refined(null));
  expect(screen.getByText(/没识别出文字/)).toBeTruthy();
});
