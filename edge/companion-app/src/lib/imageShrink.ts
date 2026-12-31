/** 大图缩小后再进对话 (10/2 从 attachmentHelpers 起; 10/14 搬到 lib, 会话恢复时也用)。 */

/** 照片超过这个大小才缩 (手机拍的发票 3-8MB; 截图一般 < 1MB, 不动) */
export const IMAGE_SHRINK_ABOVE_BYTES = 1.5 * 1024 * 1024;
/** 缩到长边这么多像素: 发票上的小字在 2000px 下仍清楚, 体积约原来的 1/10 */
export const IMAGE_MAX_EDGE = 2000;

/** 等比缩放后的尺寸, 长边不超过 maxEdge (本来就小就不变)。 */
export function shrinkTarget(w: number, h: number, maxEdge = IMAGE_MAX_EDGE): { w: number; h: number } {
  const long = Math.max(w, h);
  if (long <= maxEdge) return { w, h };
  const k = maxEdge / long;
  return { w: Math.round(w * k), h: Math.round(h * k) };
}

/** 供应商单边上限 8000 像素 (DeepSeek 超了直接拒收), 留一点余量 */
export const IMAGE_MAX_SIDE = 7900;
/** 这么多像素的图缩完小字会糊。跟看图工具切块用同一条线 (plugin_vision_tiles.py MIN_PIXELS) */
export const IMAGE_BIG_PIXELS = 10_000_000;

/** 从文件头读宽高 (PNG / JPEG), 不用整张解码。认不出 → null。 */
export function headerSize(b: Uint8Array): { w: number; h: number } | null {
  const v = new DataView(b.buffer, b.byteOffset, b.byteLength);
  if (b.length > 24 && v.getUint32(0) === 0x89504e47) return { w: v.getUint32(16), h: v.getUint32(20) };
  if (b.length < 4 || v.getUint16(0) !== 0xffd8) return null;
  for (let i = 2; i + 9 < b.length;) {
    if (b[i] !== 0xff) return null;
    const m = b[i + 1];
    if (m === 0xff) { i += 1; continue; }
    // SOF0–SOF15, 去掉 DHT(c4) / JPG(c8) / DAC(cc)
    if (m >= 0xc0 && m <= 0xcf && m !== 0xc4 && m !== 0xc8 && m !== 0xcc) {
      return { w: v.getUint16(i + 7), h: v.getUint16(i + 5) };
    }
    i += 2 + v.getUint16(i + 2);
  }
  return null;
}

/** 发进对话的图缩到长边多少。超长截图按宽度看才清楚, 只压到供应商收得下。 */
export function wireEdgeFor(w: number, h: number): number {
  return Math.max(w, h) > 3 * Math.min(w, h) ? IMAGE_MAX_SIDE : IMAGE_MAX_EDGE;
}

/** 一多半是同一种底色 = 图纸 / 表格 / 截图; 照片不是。rgba 是缩略图的像素。 */
export function looksLikeDocument(rgba: Uint8ClampedArray): boolean {
  const hist = new Array<number>(256).fill(0);
  for (let i = 0; i < rgba.length; i += 4) {
    hist[Math.round(0.299 * rgba[i] + 0.587 * rgba[i + 1] + 0.114 * rgba[i + 2])] += 1;
  }
  const peak = hist.indexOf(Math.max(...hist));
  const near = hist.slice(Math.max(0, peak - 10), peak + 11).reduce((a, n) => a + n, 0);
  return near >= 0.55 * (rgba.length / 4);
}

export interface ShrunkImage {
  base64: string;
  mimeType: string;
  /** 原图是图纸 / 大表格这种大图: 缩完小字会糊, 告诉模型去读原图 (chatWire) */
  original?: { w: number; h: number };
}

/** 大图 → 长边 2000px 的 JPEG (base64)。小图 / 不大的 gif svg / 缩完反而更大 → null (用原图)。
 *  10/14: 超过 IMAGE_WIRE_MAX_BYTES 的 gif 也缩 (取第一帧), 不然整份几十 MB 进对话。
 *  12/31: 文件不大但像素很多的 (线条图纸) 也缩 —— 单边超 8000 有的模型直接拒收。 */
export async function shrinkImage(file: Blob): Promise<ShrunkImage | null> {
  if (/gif|svg/.test(file.type) && file.size <= IMAGE_WIRE_MAX_BYTES) return null;
  try {
    const head = headerSize(new Uint8Array(await file.slice(0, 256 * 1024).arrayBuffer()));
    const big = !!head && head.w * head.h >= IMAGE_BIG_PIXELS;
    const tooLong = !!head && Math.max(head.w, head.h) > IMAGE_MAX_SIDE;
    if (file.size <= IMAGE_SHRINK_ABOVE_BYTES && !big && !tooLong) return null;
    const bmp = await createImageBitmap(file);
    const { w, h } = shrinkTarget(bmp.width, bmp.height, wireEdgeFor(bmp.width, bmp.height));
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.fillStyle = "#fff"; // 透明 PNG 转 JPEG 不要变黑底
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(bmp, 0, 0, w, h);
    const original = { w: bmp.width, h: bmp.height };
    bmp.close();
    const uri = canvas.toDataURL("image/jpeg", 0.85);
    const base64 = uri.slice(uri.indexOf(",") + 1);
    const doc = (big || tooLong) && looksLikeDocument(ctx.getImageData(0, 0, w, h).data);
    // 单边超限的必须用缩过的, 哪怕体积没变小; 不大的照片照旧原样发
    if (!tooLong && (base64.length * 0.75 >= file.size || (file.size <= IMAGE_SHRINK_ABOVE_BYTES && !doc))) return null;
    return { base64, mimeType: "image/jpeg", ...(doc ? { original } : {}) };
  } catch (e) {
    console.warn("图片缩小失败, 用原图:", e);
    return null;
  }
}

/** 发给模型的图片不能超过这个大小 —— 更大的必须能缩 (缩不了就请员工转格式) */
export const IMAGE_WIRE_MAX_BYTES = 20 * 1024 * 1024;
