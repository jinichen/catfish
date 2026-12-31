"""P70 (12/31): 看大图时自动切块放大。

# 病

施工图、大表格的扫描件字很小。看图工具把整张原图发给模型, 模型那边自己会缩 (千问约 260 万像素,
DeepSeek 约 100 万), 缩完字就糊了, 模型不会说看不清, 会编。12/31 实测 (千问 / DeepSeek, 答案逐格核对):

    门窗表 65% / 41%   基础平面 73% / 40%   梁图 11% / 3%          整张看
          100% / 97%          98% / 95%        99% / 75%          整图 + 切 12 块

另外 DeepSeek 单边超过 8000 像素直接拒收, 而 hermes 只在数据超过 5MB 时才缩小重试 —— A1 图
(约 8600 像素, 才 2MB) 用工具看必定失败。

工具自带的 region (让模型自己挑一块放大) 靠不住: 给到 25 步, 9 题里 6 题没答完。

# 改法

包住 `tools.vision_tools.async_call_llm` (看图工具发给模型的那一步), 不动 hermes 源码:

- 大 (MIN_PIXELS) 或特别长 (MAX_SIDE), 而且像图纸 / 表格 / 截图 (大片同一种底色) → 整图 + 12 块放大图, 一次发完
- 模型不收这么多图 (有的内网模型限张数或上下文短) → 退回只发整图, 跟以前一样
- 不切的图单边超过 MAX_SIDE → 缩到能收的大小
- 其余原样

照片不切: 手机照片也有一千多万像素, 切了多花十几倍 token, 好处没测过。聊天里直接拖进来的图不经过
这里 (每轮都会重发, 切了太贵), 由 Companion 提醒小鲶用工具读原图 (src/lib/chatWire.ts)。

数图形个数不会因此变准: 重叠处可能重复数, 说明里已提醒模型。
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
from typing import Any, Optional

logger = logging.getLogger("catfish.xcatfish_user.plugin")

MIN_PIXELS = 10_000_000
#: 供应商单边上限 8000 (DeepSeek、Anthropic 都是), 留一点余量
MAX_SIDE = 7900
TILES = 12
OVERLAP = 0.08
WHOLE_EDGE, TILE_EDGE = 1600, 2000
#: 13 张图 base64 合计上限; 超了就压得更小
MAX_CHARS = 12_000_000
#: 13 张图比 1 张慢, 工具默认的 120 秒不够 (实测最长 172 秒)
TIMEOUT_S = 240.0

NOTE = ("\n\n[下面第 1 张是整图。字太小，所以又把同一张图切成 {c} 列 × {r} 行放大，按从左到右、从上到下的顺序给你。"
        "相邻两块边上有重叠，同一个东西不要重复数。整体布局看第 1 张，小字看放大的。]")


def grid(w: int, h: int, n: int = TILES) -> tuple[int, int]:
    """(列, 行): n 块里最接近正方形的切法。"""
    def skew(c: int) -> float:
        a = (w / c) / (h / (n // c))
        return max(a, 1 / a)
    c = min((c for c in range(1, n + 1) if n % c == 0), key=skew)
    return c, n // c


def boxes(w: int, h: int) -> list[tuple[int, int, int, int]]:
    c, r = grid(w, h)
    return [(max(0, int((i - OVERLAP) * w / c)), max(0, int((j - OVERLAP) * h / r)),
             min(w, int((i + 1 + OVERLAP) * w / c)), min(h, int((j + 1 + OVERLAP) * h / r)))
            for j in range(r) for i in range(c)]


def looks_like_document(im: Any) -> bool:
    """图纸、表格、截图: 一多半是同一种底色 (白底黑底都算)。照片不是。"""
    small = im.convert("L")
    small.thumbnail((400, 400))
    hist = small.histogram()
    peak = max(range(256), key=lambda i: hist[i])
    return sum(hist[max(0, peak - 10):peak + 11]) >= 0.55 * sum(hist)


def _lanczos() -> Any:
    from PIL import Image
    return Image.LANCZOS


def _jpeg(im: Any, edge: int, quality: int) -> str:
    im = im.copy()
    im.thumbnail((edge, edge), _lanczos())
    b = io.BytesIO()
    im.save(b, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode("ascii")


def _part(url: str) -> dict:
    return {"type": "image_url", "image_url": {"url": url}}


def rebuild(prompt: str, data_url: str) -> Optional[tuple[Optional[list], list]]:
    """(切块后的 content 或 None, 只发整图的 content); 这张图不用动 → None。"""
    from PIL import Image
    im = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1])))
    w, h = im.size
    big, too_long = w * h >= MIN_PIXELS, max(w, h) > MAX_SIDE
    if not big and not too_long or getattr(im, "is_animated", False):
        return None
    if im.mode in ("RGBA", "LA", "P"):   # 透明底转 JPEG 会变黑
        im = im.convert("RGBA")
        base = Image.new("RGB", im.size, "white")
        base.paste(im, mask=im.getchannel("A"))
        im = base
    else:
        im = im.convert("RGB")
    text = {"type": "text", "text": prompt}
    whole = [text, _part(_jpeg(im, MAX_SIDE, 85) if too_long else data_url)]
    if not looks_like_document(im):   # 超长截图像素不一定多, 缩完一样看不清, 也切
        return (None, whole) if too_long else None
    c, r = grid(w, h)
    for edge, quality in ((TILE_EDGE, 85), (TILE_EDGE, 65), (1400, 60)):
        tiles = [_jpeg(im.crop(b), edge, quality) for b in boxes(w, h)]
        if sum(map(len, tiles)) <= MAX_CHARS:
            break
    out = [{"type": "text", "text": prompt + NOTE.format(c=c, r=r)}, _part(_jpeg(im, WHOLE_EDGE, 85))]
    for k, t in enumerate(tiles):
        out += [{"type": "text", "text": f"第 {k // c + 1} 行第 {k % c + 1} 列"}, _part(t)]
    logger.info("P70: %d×%d 的大图切成 %d 列 × %d 行再看", w, h, c, r)
    return out, whole


def _single_image(kw: dict) -> Optional[tuple[str, str]]:
    """看图工具的请求 (一条 user: 一段文字 + 一张 data URL 图) → (文字, 图); 别的 → None。"""
    try:
        (msg,) = kw["messages"]
        text, image = msg["content"]
        url = image["image_url"]["url"]
        return (text["text"], url) if kw.get("task") == "vision" and url.startswith("data:image/") else None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _is_timeout(e: BaseException) -> bool:
    return isinstance(e, (TimeoutError, asyncio.TimeoutError)) or "timeout" in f"{type(e).__name__} {e}".lower().replace(" ", "")


def wrap(call: Any) -> Any:
    """call: 返回真正的 async_call_llm (每次现取, 别的补丁后来换掉它也跟得上)。"""
    async def async_call_llm(*args: Any, **kw: Any) -> Any:
        real = call()
        found = None if args else _single_image(kw)
        if not found:
            return await real(*args, **kw)
        try:   # 解码 + 压 13 张图要一两秒, 不能堵住别的会话
            plan = await asyncio.to_thread(rebuild, *found)
        except Exception as e:  # noqa: BLE001 —— 切不了就照原样看, 不能让看图失败
            logger.warning("P70: 大图没切成, 原样发: %s", e)
            plan = None
        if plan is None:
            return await real(**kw)
        tiled, whole = plan

        def ask(content: list, **more: Any) -> Any:
            return real(**{**kw, "messages": [{"role": "user", "content": content}], **more})
        if tiled is None:
            return await ask(whole)
        try:
            return await ask(tiled, timeout=max(float(kw.get("timeout") or 0), TIMEOUT_S))
        except Exception as e:  # noqa: BLE001
            if _is_timeout(e):   # 已经等了几分钟, 再来一遍只会更久
                raise
            logger.warning("P70: 模型没收切块的图, 改发整图: %s", str(e)[:300])
            return await ask(whole)
    async_call_llm._catfish_p70 = True  # type: ignore[attr-defined]
    return async_call_llm


def _patch_p70_vision_tiles() -> None:
    try:
        from tools import vision_tools
    except ImportError as e:
        logger.warning("P70: hermes 里没有 vision_tools, skip: %s", e)
        return
    if not hasattr(vision_tools, "async_call_llm") or not hasattr(vision_tools, "_load_auxiliary_client"):
        logger.warning("P70: vision_tools.async_call_llm 不在 (上游改名?), 大图不切块")
        return
    if getattr(vision_tools.async_call_llm, "_catfish_p70", False):
        return  # 插件重载

    def current() -> Any:
        from agent import auxiliary_client
        return auxiliary_client.async_call_llm
    # vision_tools 用到时才填这个名字, 已经有值就不覆盖 —— 所以先放进去就行
    vision_tools.async_call_llm = wrap(current)
    logger.info("P70 看大图自动切块放大")
