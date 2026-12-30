// @vitest-environment jsdom
/** 失败切换的配置界面 (12/31): 能选的就是网关会执行的, 改了交上去的就是页面上勾的。 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { backupProblem, backupWarnings, emptyModel, modelConfigApi, validateModel, type ModelConfig } from "../../lib/model_config";
import { FallbackEditor } from "./FallbackEditor";
import { FallbackSwitch } from "./FallbackPanel";

const mk = (name: string, o: Partial<ModelConfig> = {}): ModelConfig => ({
  ...emptyModel(), name, display_name: `显示-${name}`, supports_tool_use: true, supports_vision: true, context_window: 100_000, ...o,
});
const all = [
  mk("pub"), mk("pub2", { supports_vision: false, context_window: 32_000 }), mk("pub3"),
  mk("priv", { tier: "private" }), mk("priv2", { tier: "private", supports_tool_use: false }), mk("emb", { mode: "embedding" }),
];

let latest: ModelConfig;
function Host({ start, on = true }: { start: ModelConfig; on?: boolean }) {
  const [m, setM] = useState(start);
  latest = m;
  return <FallbackEditor model={m} all={all} autoFallback={on} onChange={setM} />;
}
const options = () => [...(screen.getByLabelText("添加备用模型") as HTMLSelectElement).options].map((o) => o.value).filter(Boolean);

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("失败切换", () => {
  it("内网模型只给选内网的, 公网模型两边都能选", () => {
    render(<Host start={all[3]} />);
    expect(options()).toEqual(["priv2"]);
    cleanup();
    render(<Host start={all[0]} />);
    expect(options()).toEqual(["pub2", "pub3", "priv", "priv2"]);
  });

  it("加到两个就不能再加, 默认勾四类原因", () => {
    render(<Host start={all[0]} />);
    for (const v of ["pub2", "pub3"]) fireEvent.change(screen.getByLabelText("添加备用模型"), { target: { value: v } });
    expect(screen.queryByLabelText("添加备用模型")).toBeNull();
    expect(latest.fallback).toEqual({ chain: ["pub2", "pub3"], on_errors: ["rate_limit", "upstream", "connection", "timeout"] });
    fireEvent.click(screen.getByLabelText("限流"));
    fireEvent.click(screen.getByLabelText("内容审核拦截"));
    expect(latest.fallback?.on_errors).toEqual(["upstream", "connection", "timeout", "content"]);
  });

  it("总开关没开要说出来", () => {
    render(<Host start={all[0]} on={false} />);
    expect(screen.getByText(/总开关还没打开/)).toBeTruthy();
  });

  it("测试切换: 测的是还没保存的顺序, 改了就清掉旧结果", async () => {
    const test = vi.spyOn(modelConfigApi, "testFallback").mockResolvedValue({
      ok: true, results: [{ model: "pub2", ok: true, ms: 1500 }, { model: "pub3", ok: false, problem: "没配 API key" }],
    });
    render(<Host start={{ ...all[0], fallback: { chain: ["pub2", "pub3"], on_errors: ["timeout"] } }} />);
    fireEvent.click(screen.getByText("测试切换"));
    await waitFor(() => screen.getByText("测试通过，1.5 秒回答"));
    screen.getByText("用不了：没配 API key");
    expect(test.mock.calls[0][1]).toEqual(["pub2", "pub3"]);
    fireEvent.click(screen.getAllByText("下移")[0]);
    expect(latest.fallback?.chain).toEqual(["pub3", "pub2"]);
    expect(screen.queryByText("用不了：没配 API key")).toBeNull();
  });

  it("能配但接不住某些请求的, 选的时候就说", () => {
    expect(backupProblem(all[3], "pub", all)).toContain("公网");
    expect(backupProblem(all[0], "emb", all)).toBe("用途不同");
    expect(backupWarnings(all[0], "pub2", all)).toEqual(["不支持图片，带图的对话会跳过它", "上下文 32K，比原模型小，长对话会跳过它"]);
    expect(backupWarnings(all[0], "priv2", all)[0]).toContain("工具");
    expect(backupWarnings(all[0], "pub3", all)).toEqual([]);
  });

  it("加了备用却一个原因都没勾, 存不了", () => {
    const m = { ...all[0], upstream: { model: "openai/x", api_key_env: "K" }, fallback: { chain: ["pub2"], on_errors: [] } };
    expect(validateModel(m).join()).toContain("一个都没勾");
  });

  it("总开关: 点了才改, 没人配备用时说清楚", async () => {
    const put = vi.spyOn(modelConfigApi, "setFallback").mockResolvedValue({ ok: true, enabled: true });
    const changed = vi.fn(async () => {});
    render(<FallbackSwitch on={false} editable models={all} onChanged={changed} onError={() => {}} />);
    fireEvent.click(screen.getByRole("checkbox"));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(put).toHaveBeenCalledWith(true);
    cleanup();
    render(<FallbackSwitch on editable models={all} onChanged={changed} onError={() => {}} />);
    screen.getByText(/还没有模型配备用/);
  });
});
