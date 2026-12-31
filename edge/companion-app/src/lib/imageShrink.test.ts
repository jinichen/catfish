import { describe, expect, it } from "vitest";
import { headerSize, looksLikeDocument, wireEdgeFor } from "./imageShrink";
import { toWire } from "./chatWire";
import type { ChatMessage } from "../types/chat";

const png = (w: number, h: number) => {
  const b = new Uint8Array(40);
  const v = new DataView(b.buffer);
  v.setUint32(0, 0x89504e47); v.setUint32(16, w); v.setUint32(20, h);
  return b;
};

describe("大图纸进对话 (12/31)", () => {
  it("从文件头读宽高: PNG, 带 EXIF 的 JPEG; 认不出 → null", () => {
    expect(headerSize(png(8573, 6778))).toEqual({ w: 8573, h: 6778 });
    const jpg = new Uint8Array([0xff, 0xd8, 0xff, 0xe1, 0, 4, 9, 9, 0xff, 0xc4, 0, 3, 1,
      0xff, 0xc2, 0, 17, 8, 0x0f, 0xc0, 0x0b, 0xd0, 3, 0, 0, 0, 0]);
    expect(headerSize(jpg)).toEqual({ w: 0x0bd0, h: 0x0fc0 });
    expect(headerSize(new TextEncoder().encode("GIF89a 不认识的格式"))).toBeNull();
    expect(headerSize(new Uint8Array(0))).toBeNull();
    expect(headerSize(jpg.slice(0, 10))).toBeNull();
  });

  it("超长截图不能按长边 2000 压, 宽度会只剩两百多像素", () => {
    expect(wireEdgeFor(1080, 8890)).toBe(7900);
    expect(wireEdgeFor(8573, 6778)).toBe(2000);
  });

  it("白底黑线、黑底白线都算图纸, 照片不算", () => {
    const px = (f: (i: number) => number) => Uint8ClampedArray.from({ length: 4000 }, (_, i) => (i % 4 === 3 ? 255 : f(i >> 2)));
    expect(looksLikeDocument(px((i) => (i % 10 ? 252 : 0)))).toBe(true);
    expect(looksLikeDocument(px((i) => (i % 10 ? 5 : 255)))).toBe(true);
    expect(looksLikeDocument(px((i) => i % 256))).toBe(false);
  });

  const send = (extra: object) => JSON.stringify(toWire([{ role: "user", content: "看", attachments: [
    { kind: "image", mimeType: "image/jpeg", name: "梁图.png", sizeBytes: 9, base64: "AA", ...extra }] } as ChatMessage]));

  it("缩小的大图纸: 告诉模型原图在哪、用哪个工具", () => {
    const s = send({ keptPath: "/u/beam.png", original: { w: 8573, h: 6778 } });
    expect(s).toContain("8573×6778");
    expect(s).toContain("vision_analyze");
    expect(s).toContain("/u/beam.png");
  });

  it("普通图、没落盘的图不加这句", () => {
    expect(send({ keptPath: "/u/a.png" })).not.toContain("vision_analyze");
    expect(send({ original: { w: 8573, h: 6778 } })).not.toContain("vision_analyze");
  });
});
