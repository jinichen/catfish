// 12/08: needs_username —— 跟 needs_credential 同一套剥壳 / 工具名把关。
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { parseNeedsCredential, parseNeedsUsername, usernameRetryPrompt } from "./needsCredential";

const TOOL = "mcp__catfish_tools__catfish_browser_fill";
const body = {
  type: "error", error: "neis.example-corp.cn 没存登录用户名", needs_username: true,
  site: "neis.example-corp.cn", selector: "#username", summary: "…",
};

describe("needs_username", () => {
  it("认出来", () => {
    expect(parseNeedsUsername(JSON.stringify(body), TOOL)).toEqual({ site: "neis.example-corp.cn", selector: "#username" });
  });
  it("hermes 信封里套着也认 (真 fixture 的外壳, 内容换成 needs_username)", () => {
    const real = readFileSync(join(__dirname, "__fixtures__", "hermes_needs_credential.txt"), "utf-8");
    const start = real.indexOf('{"result"');
    const end = real.lastIndexOf("}") + 1;
    const inner = JSON.stringify({ ok: true, result: body });
    const wrapped = real.slice(0, start) + JSON.stringify({ result: inner }) + real.slice(end);
    expect(wrapped).toContain("<untrusted_tool_result");
    expect(parseNeedsUsername(wrapped, TOOL)?.site).toBe("neis.example-corp.cn");
    expect(parseNeedsCredential(wrapped, TOOL)).toBeNull();
  });
  it("别的工具不认", () => {
    expect(parseNeedsUsername(JSON.stringify(body), "mcp__x__catfish_browser_fill_form")).toBeNull();
    expect(parseNeedsUsername(JSON.stringify(body), "web_fetch")).toBeNull();
  });
  it("只认布尔 true", () => {
    expect(parseNeedsUsername(JSON.stringify({ ...body, needs_username: "true" }), TOOL)).toBeNull();
  });
  it("没有 site 不认", () => {
    expect(parseNeedsUsername(JSON.stringify({ ...body, site: "" }), TOOL)).toBeNull();
  });
  it("跟密码框互不串", () => {
    expect(parseNeedsCredential(JSON.stringify(body), TOOL)).toBeNull();
    expect(parseNeedsUsername(JSON.stringify({ ...body, needs_username: undefined, needs_credential: true }), TOOL)).toBeNull();
  });
  it("重试提示带站点", () => {
    expect(usernameRetryPrompt("a.example-corp.cn")).toContain("a.example-corp.cn");
  });
});
