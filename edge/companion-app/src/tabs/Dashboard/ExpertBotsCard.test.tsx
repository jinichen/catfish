// @vitest-environment jsdom
/** 专家 Bot 设置卡 (12/03 去掉「场景总开关」): 没有总开关按钮; 早安工作参谋在场景绑定里直接选, 内置的选了现建。 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  expertBotBind: vi.fn(),
  expertBotCreate: vi.fn(),
  expertBotDelete: vi.fn(),
  expertBotRegisterExisting: vi.fn(),
  expertBotSoulGet: vi.fn(),
  expertBotsList: vi.fn(),
  expertBotUnregister: vi.fn(),
  expertBotUpdate: vi.fn(),
}));
vi.mock("../../lib/tauri", () => api);
vi.mock("../../hooks/useCatalog", () => ({ useCatalog: () => ({ catalog: { models: [] } }) }));
vi.mock("../../components/dialogs", () => ({ confirmDialog: vi.fn() }));

import type { ExpertBotSummary, ExpertBotsSnapshot } from "../../lib/tauri";
import ExpertBotsCard from "./ExpertBotsCard";

afterEach(cleanup);

const bot = (id: string, displayName: string, over: Partial<ExpertBotSummary> = {}): ExpertBotSummary => ({
  id, displayName, description: "", managedByCompanion: true, enabled: true, ready: true, reason: "已就绪",
  modelPolicy: { mode: "inherit_picker" }, configuredModel: null, provider: null, skillCount: 3, boundScenarios: [],
  ...over,
});

const snapshot = (bots: ExpertBotSummary[], briefing: string | null = null): ExpertBotsSnapshot => ({
  bots,
  availableProfiles: [],
  scenarios: [
    { id: "briefing.advisor", label: "早安工作参谋", profileId: briefing },
    { id: "email.draft", label: "邮件起草", profileId: null },
  ],
});

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
});

describe("ExpertBotsCard", () => {
  it("没有总开关; 早安没绑时可以选内置的早安工作参谋 (现建)", async () => {
    const before = snapshot([bot("expert-a", "资质专员")]);
    api.expertBotsList.mockResolvedValue(before);
    api.expertBotBind.mockResolvedValue(snapshot([bot("expert-a", "资质专员"), bot("catfish-advisor", "早安工作参谋")], "catfish-advisor"));
    render(<ExpertBotsCard />);
    await screen.findByLabelText("早安工作参谋", { selector: "select" });

    expect(screen.queryByText(/总开关/)).toBeNull();
    expect(screen.queryByRole("button", { name: "开启" })).toBeNull();
    expect(screen.queryByRole("button", { name: "关闭全部" })).toBeNull();

    const briefing = screen.getByLabelText("早安工作参谋", { selector: "select" });
    const email = screen.getByLabelText("邮件起草", { selector: "select" });
    expect(Array.from(briefing.querySelectorAll("option")).map((o) => o.textContent)).toEqual([
      "不使用专家 Bot（小鲶自己处理）", "资质专员", "早安工作参谋（内置，选了自动建立）",
    ]);
    expect(Array.from(email.querySelectorAll("option")).map((o) => o.value)).toEqual(["", "expert-a"]);

    fireEvent.change(briefing, { target: { value: "catfish-advisor" } });
    await waitFor(() => expect(api.expertBotBind).toHaveBeenCalledWith("briefing.advisor", "catfish-advisor"));
  });

  it("内置早安参谋已经建过时不重复列出", async () => {
    api.expertBotsList.mockResolvedValue(snapshot([bot("catfish-advisor", "早安工作参谋")], "catfish-advisor"));
    render(<ExpertBotsCard />);
    const briefing = await screen.findByLabelText("早安工作参谋", { selector: "select" });
    expect(Array.from(briefing.querySelectorAll("option")).map((o) => o.value)).toEqual(["", "catfish-advisor"]);
    expect((briefing as HTMLSelectElement).value).toBe("catfish-advisor");
  });
});
