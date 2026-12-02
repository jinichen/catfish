/** 一条消息里多张图合计太大时, 发送前一起缩小 (12/02)。
 *
 *  病: 单张图超过 1.5MB 才缩 (lib/imageShrink), 小于这个的原样发; 而 hermes 收的请求体
 *  上限 10MB (api_server MAX_REQUEST_BYTES)。一次贴六七张 1MB 多的截图, 每张都不缩,
 *  base64 后合计超 10MB, 点了发送才报「太大发不出去」。附件上限却写着 30 个。
 *
 *  现在: 最新一条用户消息的图 base64 合计超过 WIRE_IMAGE_BUDGET_CHARS 时, 按长边
 *  1600 → 1280 → 1024 → 800 → 640 一档档把这条的图一起缩, 缩到放得下为止。
 *  只改发出去的那份, 原图 (keptPath) 不动; toWire 会告诉模型缩过、看不清用工具读原图。
 *  更早消息的图仍由 chatWire.pickInlineImages 按同一预算挑, 两者合计不超过预算。 */

import type { ChatMessage, Attachment } from "../types/chat";
import { shrinkTarget } from "./imageShrink";
import { WIRE_IMAGE_BUDGET_CHARS } from "./chatWire";

export const FIT_EDGES = [1600, 1280, 1024, 800, 640];

export type Reencode = (
  base64: string, mimeType: string, maxEdge: number,
) => Promise<{ base64: string; mimeType: string } | null>;

/** base64 图 → 长边 maxEdge 的 JPEG。解不开 / 没变小 → null。 */
export const reencodeInBrowser: Reencode = async (base64, mimeType, maxEdge) => {
  try {
    const bin = atob(base64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const bmp = await createImageBitmap(new Blob([bytes], { type: mimeType }));
    const { w, h } = shrinkTarget(bmp.width, bmp.height, maxEdge);
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) { bmp.close(); return null; }
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(bmp, 0, 0, w, h);
    bmp.close();
    const uri = canvas.toDataURL("image/jpeg", 0.8);
    const out = uri.slice(uri.indexOf(",") + 1);
    return out.length < base64.length ? { base64: out, mimeType: "image/jpeg" } : null;
  } catch (e) {
    console.warn("图片再缩小失败, 用原样:", e);
    return null;
  }
};

const imageChars = (atts: Attachment[]) =>
  atts.reduce((n, a) => n + (a.kind === "image" ? a.base64?.length ?? 0 : 0), 0);

/** 返回新数组; 不超预算时原样返回同一个数组。 */
export async function fitNewestImages(
  messages: ChatMessage[],
  reencode: Reencode = reencodeInBrowser,
  budget: number = WIRE_IMAGE_BUDGET_CHARS,
): Promise<ChatMessage[]> {
  let idx = -1;
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i].role === "user") { idx = i; break; }
  }
  if (idx < 0) return messages;
  const orig = messages[idx].attachments ?? [];
  if (imageChars(orig) <= budget) return messages;

  let atts = orig;
  for (const edge of FIT_EDGES) {
    atts = await Promise.all(orig.map(async (a) => {
      if (a.kind !== "image" || !a.base64) return a;
      const r = await reencode(a.base64, a.mimeType, edge);
      return r ? { ...a, base64: r.base64, mimeType: r.mimeType, wireEdge: edge } : a;
    }));
    if (imageChars(atts) <= budget) break;
  }
  const out = messages.slice();
  out[idx] = { ...messages[idx], attachments: atts };
  return out;
}
