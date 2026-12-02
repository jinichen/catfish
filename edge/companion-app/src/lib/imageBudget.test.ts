import { describe, expect, it } from "vitest";
import { fitNewestImages, FIT_EDGES, type Reencode } from "./imageBudget";
import { toWire } from "./chatWire";
import type { ChatMessage } from "../types/chat";

const img = (name: string, chars: number) => ({
  kind: "image" as const, mimeType: "image/png", name, sizeBytes: chars,
  base64: "A".repeat(chars), keptPath: `/u/${name}`,
});
// 假再编码: 长边每降一档, 体积按边长平方缩
const fake: Reencode = async (b64, _m, edge) => {
  const k = (edge / 2000) ** 2;
  return { base64: "B".repeat(Math.floor(b64.length * k)), mimeType: "image/jpeg" };
};

describe("fitNewestImages 多图合计太大一起缩 (12/02)", () => {
  it("没超预算原样返回", async () => {
    const msgs: ChatMessage[] = [{ role: "user", content: "看", attachments: [img("a.png", 100)] } as ChatMessage];
    expect(await fitNewestImages(msgs, fake, 1000)).toBe(msgs);
  });

  it("七张 1.4MB 截图: 缩到放得下, 原消息不动, toWire 告诉模型原图在哪", async () => {
    const atts = Array.from({ length: 7 }, (_, i) => img(`s${i}.png`, 1_900_000));
    const msgs: ChatMessage[] = [{ role: "user", content: "看这些", attachments: atts } as ChatMessage];
    const out = await fitNewestImages(msgs, fake, 6_000_000);
    const total = out[0].attachments!.reduce((n, a) => n + (a.base64?.length ?? 0), 0);
    expect(total).toBeLessThanOrEqual(6_000_000);
    expect(FIT_EDGES).toContain(out[0].attachments![0].wireEdge);
    expect(msgs[0].attachments![0].base64!.length).toBe(1_900_000); // 原消息没被改
    const wire = toWire(out);
    const text = (wire[0].content as Array<{ type: string; text?: string }>)[0].text!;
    expect(text).toContain("合计太大");
    expect(text).toContain("/u/s0.png");
  });

  it("只缩最后一条用户消息, 更早的不碰", async () => {
    const old = { role: "user", content: "旧", attachments: [img("old.png", 5_000_000)] } as ChatMessage;
    const cur = { role: "user", content: "新", attachments: [img("n1.png", 4_000_000), img("n2.png", 4_000_000)] } as ChatMessage;
    const out = await fitNewestImages([old, { role: "assistant", content: "好" } as ChatMessage, cur], fake, 6_000_000);
    expect(out[0]).toBe(old);
    expect(out[2].attachments![0].wireEdge).toBeDefined();
  });
});
