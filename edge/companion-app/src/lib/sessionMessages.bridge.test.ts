import { describe, expect, it } from "vitest";

import fixture from "./__fixtures__/tool_call_bridge_login_1688.json";
import { parseNeedsCredential, parseNeedsUsername } from "./needsCredential";
import { dbMessageToChat, loadSessionMessagesAsChat, unwrapBridgeCall } from "./sessionMessages";

/** 12/09 实测: 小鲶登录 1688, 工具走 hermes 的 `tool_call` 包装, 存密码卡片没出来。
 *  夹具是那一轮库里的原样三行 (assistant 两个 tool_call + 两条结果), 只把站点名换成示例。 */
describe("hermes tool_call 包装剥回真工具", () => {
  const detail = { meta: { id: "s", messageCount: 3 }, messages: fixture } as never;

  it("历史里的 tool_call 换回 catfish_browser_fill 和它自己的参数", () => {
    const calls = loadSessionMessagesAsChat(detail)[0].tool_calls ?? [];
    expect(calls.map((c) => c.name)).toEqual([
      "mcp__catfish_tools__catfish_browser_fill",
      "mcp__catfish_tools__catfish_browser_fill",
    ]);
    expect(calls[1].args).toEqual({ selector: "#fm-login-password", secret_for_site: true });
  });

  it("剥完之后存密码 / 填用户名的卡片认得出来", () => {
    const [user, pass] = loadSessionMessagesAsChat(detail)[0].tool_calls ?? [];
    expect(parseNeedsUsername(user.result ?? "", user.name)?.site).toBe("login.taobao.com");
    expect(parseNeedsCredential(pass.result ?? "", pass.name)?.site).toBe("login.taobao.com");
  });

  it("不是 tool_call / 一次带几条 / 里层没名字 → 原样不动", () => {
    expect(unwrapBridgeCall("terminal", { command: "ls" })).toEqual({ name: "terminal", args: { command: "ls" } });
    const multi = { calls: [{ name: "a", arguments: {} }, { name: "b", arguments: {} }] };
    expect(unwrapBridgeCall("tool_call", multi)).toEqual({ name: "tool_call", args: multi });
    expect(unwrapBridgeCall("tool_call", { calls: [{ arguments: {} }] }).name).toBe("tool_call");
    expect(unwrapBridgeCall("tool_call", {}).name).toBe("tool_call");
  });

  it("里层参数是字符串也认", () => {
    const m = dbMessageToChat({
      id: 9, role: "assistant", content: "", timestamp: "2026-12-09T05:42:24Z",
      toolCalls: JSON.stringify([{ id: "c1", function: { name: "tool_call", arguments: JSON.stringify({
        calls: [{ name: "mcp__catfish_tools__catfish_browser_goto", arguments: "{\"url\": \"https://login.1688.com\"}" }],
      }) } }]),
    } as never);
    expect(m.tool_calls?.[0]).toMatchObject({ name: "mcp__catfish_tools__catfish_browser_goto", args: { url: "https://login.1688.com" } });
  });
});
