import { describe, expect, it } from "vitest";

import { awaitingReminder, closingQuestion, readableBody, replyPrompt, resultExcerpt } from "./cronReply";
import { cronReminder } from "./cronWatch";
import type { CronJob } from "./tauri_cron";

describe("closingQuestion", () => {
  it("后面还有文件行和落款也找得到", () => {
    expect(closingQuestion("# 日报\n\n正文\n\nMEDIA:/Users/dev/a.md\n\n今晚开盘。要不要我 22:00 再抓一次？\n\n日报已落盘 | 状态文件已写入"))
      .toBe("今晚开盘。要不要我 22:00 再抓一次？");
  });
  it("问句在段中间、或者没有问号只说「回我一句」", () => {
    expect(closingQuestion("填好了三格。\n\n你今天大概几点能连上内网？连上回我一句，我马上去复核。")).toContain("几点能连上内网");
    expect(closingQuestion("差两格。\n\n麻烦你重启一下浏览器，好了回我一声。")).toContain("好了回我一声");
  });
  it("没问 / 正文里的设问 / 列表里的条目 / 标题表格代码 → null", () => {
    expect(closingQuestion(null)).toBeNull();
    expect(closingQuestion("今天没有新邮件。")).toBeNull();
    expect(closingQuestion("为什么大跌？因为财报。")).toBeNull();
    expect(closingQuestion("待确认：\n- 你的预算是多少？\n1. 你几点到？")).toBeNull();
    expect(closingQuestion("## 要不要我改？\n| 你？ | 1 |\n```\n要不要我？\n```")).toBeNull();
    expect(closingQuestion("来源 https://a.example/x?you=你")).toBeNull();
  });
  it("离结尾太远的不算", () => {
    expect(closingQuestion("要不要我改？\n一\n二\n三\n四")).toBeNull();
  });
  it("去掉加粗", () => {
    expect(closingQuestion("**要不要我改成 0？**")).toBe("要不要我改成 0？");
  });
});

it("readableBody: MEDIA 标记换成「文件：」, 句子里提到的不动", () => {
  expect(readableBody("a\nMEDIA:/Users/dev/日报.md\nb")).toBe("a\n文件：/Users/dev/日报.md\nb");
  expect(readableBody("用 MEDIA:路径 推送")).toBe("用 MEDIA:路径 推送");
});

describe("replyPrompt", () => {
  const ctx = { jobId: "abc", jobName: "日报", when: "12/22 12:30", outputTs: "2026-12-22_12-30-47", question: "要不要我改？" };
  it("员工的原话打头, 带上问题和结果", () => {
    const p = replyPrompt({ ...ctx, body: "正文" }, "  改两格，第三格先别动 ");
    expect(p.startsWith("改两格，第三格先别动\n")).toBe(true);
    expect(p).toContain("你当时问我的是：要不要我改？");
    expect(p).toContain("正文");
    expect(p.indexOf("cron/output/abc/2026-12-22_12-30-47.md")).toBeLessThan(p.indexOf("正文"));
  });
  it("长结果: 头尾都在, 告诉小鲶完整的在哪", () => {
    const body = `开头${"x".repeat(20_000)}结尾要不要我改？`;
    const p = replyPrompt({ ...ctx, body }, "好");
    expect(p).toContain("开头x");
    expect(p).toContain("结尾要不要我改？");
    expect(p).toContain("cron/output/abc/2026-12-22_12-30-47.md");
    expect(resultExcerpt(body).length).toBeLessThan(12_100);
  });
  it("结果读不到也能回", () => {
    expect(replyPrompt({ ...ctx, body: null, question: null }, "重跑")).toContain("结果文件读不到");
  });
});

describe("提醒条", () => {
  const job = { id: "j1", name: "日报", skills: [], enabled: true, state: "scheduled", schedule: { kind: "cron", expr: "0 9 * * *" } } as unknown as CronJob;
  const now = new Date(2026, 11, 22, 13, 0);
  const mk = (body: string) => cronReminder({ job, runAt: now.toISOString(), status: "ok" }, body, "ts", now);
  it("有问题的留 30 天, 没有的照旧 24 小时; 结尾的问题没被截掉", () => {
    const q = mk(`正文${"长".repeat(5000)}\n\n要不要我改？`);
    expect(q.cron?.question).toBe("要不要我改？");
    expect(q.prompt).toContain("要不要我改？");
    expect(q.expiresAt - now.getTime()).toBe(30 * 24 * 3600_000);
    expect(mk("正文").expiresAt - now.getTime()).toBe(24 * 3600_000);
  });
  it("看过没回 → 在等你回话", () => {
    const r = awaitingReminder(mk("正文\n\n要不要我改？"));
    expect(r).toMatchObject({ text: "小鲶在等你回话：「日报」", meta: "要不要我改？", actionLabel: "回一句", cron: { awaiting: true } });
    const plain = mk("正文");
    expect(awaitingReminder(plain)).toBe(plain);
  });
});
