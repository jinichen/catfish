import { describe, expect, it, vi } from "vitest";

// 模拟 Tauri 的真实行为: 同一个 listener 注销第二次就抛 (12/07 右下角弹错的原因)。
const handlers = new Map<string, (e: { payload: unknown }) => void>();
let unlistenCalls = 0;
vi.mock("@tauri-apps/api/event", () => ({
  listen: async (name: string, cb: (e: { payload: unknown }) => void) => {
    handlers.set(name, cb);
    let gone = false;
    return () => {
      unlistenCalls++;
      if (gone) throw new TypeError("undefined is not an object (evaluating 'listeners[eventId].handlerId')");
      gone = true;
      return Promise.resolve();
    };
  },
}));
vi.mock("@tauri-apps/api/core", () => ({
  invoke: async (cmd: string) => (cmd === "http_proxy_stream" ? { status: 200, headers: {} } : true),
}));

import { httpProxyStream } from "./http_proxy";

describe("httpProxyStream 注销 listener", () => {
  it("done 之后再 cancel, 每个 listener 只注销一次, 不抛", async () => {
    const rejections: unknown[] = [];
    const onRej = (r: unknown) => rejections.push(r);
    process.on("unhandledRejection", onRej);
    try {
      const resp = await httpProxyStream("http://127.0.0.1:8642/v1/chat/completions", { method: "POST", body: "{}" });
      const reader = resp.body!.getReader();
      const id = [...handlers.keys()].find((k) => k.startsWith("http_proxy_done_"))!.slice("http_proxy_done_".length);
      handlers.get(`http_proxy_chunk_${id}`)!({ payload: "data: hi\n\n" });
      handlers.get(`http_proxy_done_${id}`)!({ payload: null });
      await reader.read();
      await reader.cancel(); // chat.ts 读完后 abort → cancel() 再 cleanup 一遍
      handlers.get(`http_proxy_error_${id}`)?.({ payload: "late" });
      await new Promise((r) => setTimeout(r, 20));
      expect(rejections).toEqual([]);
      expect(unlistenCalls).toBe(6); // 3 个占位 + 3 个真 handler, 各一次
    } finally {
      process.off("unhandledRejection", onRej);
    }
  });
});
