/** 1.3.66: 本机服务重启那几秒发的消息, 5 秒后自动重试 —— 重试的必须是同一句、给同一个人。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const fetchViaProxy = vi.fn();
const prepareChatRequest = vi.fn();
vi.mock("./http_proxy", () => ({ fetchViaProxy: (...a: unknown[]) => fetchViaProxy(...a) }));
vi.mock("./me", () => ({ fetchWithAuth: vi.fn() }));
vi.mock("./drafts", () => ({ formatRecentOutputsFootnote: async () => "" }));
vi.mock("./tauri", () => ({
  hermesApiConfigGet: async () => ({ enabled: true, url: "http://h:8642", has_key: true }),
  hermesApiAuthHeader: async () => "Bearer x",
  authWhoami: async () => ({ authenticated: false }),
}));
vi.mock("./chatRequest", () => ({ prepareChatRequest: (...a: unknown[]) => prepareChatRequest(...a) }));

import { streamChat } from "./chat";

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("window", new EventTarget());
  prepareChatRequest.mockResolvedValue({
    url: "http://h:8642/v1/chat/completions", body: {}, agentHeaders: {}, effectiveModel: "m",
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("连不上后的自动重试: 还是给那位专家, 防重复的 key 不变, 回调照样接着", async () => {
  fetchViaProxy
    .mockRejectedValueOnce(new TypeError("Load failed"))
    .mockResolvedValueOnce(new Response(
      'data: {"choices":[{"delta":{"content":"好"},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n',
      { status: 200, headers: { "Content-Type": "text/event-stream" } },
    ));
  const onDone = vi.fn();
  const onError = vi.fn();
  const onTruncated = vi.fn();
  const run = streamChat({
    model: "m", messages: [], sessionId: "s1", profile: "expert-ab12cd3",
    onDelta: vi.fn(), onToolCalls: vi.fn(), onDone, onError, onTruncated,
  } as Parameters<typeof streamChat>[0]);
  await vi.advanceTimersByTimeAsync(5_100);
  await run;

  expect(onError).not.toHaveBeenCalled();
  expect(onDone).toHaveBeenCalledTimes(1);
  expect(onTruncated).toHaveBeenCalled();
  expect(prepareChatRequest.mock.calls.map((c) => c[0].profile)).toEqual(["expert-ab12cd3", "expert-ab12cd3"]);
  const keys = fetchViaProxy.mock.calls.map((c) => new Headers(c[1].headers).get("Idempotency-Key"));
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
});
