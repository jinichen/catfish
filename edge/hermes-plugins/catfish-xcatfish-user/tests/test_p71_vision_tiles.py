"""P71 (12/31): 看大图自动切块放大。图是现画的, 模型是假的。"""
import asyncio
import base64
import importlib.util
import io
import random
import sys
import types
from pathlib import Path

import pytest

Image = pytest.importorskip("PIL.Image")
from PIL import ImageDraw  # noqa: E402

spec = importlib.util.spec_from_file_location("plugin_vision_tiles", Path(__file__).resolve().parent.parent / "plugin_vision_tiles.py")
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


def _url(im, fmt="PNG"):
    b = io.BytesIO()
    im.save(b, fmt)
    return f"data:image/{fmt.lower()};base64," + base64.b64encode(b.getvalue()).decode()


def _drawing(w, h, mode="RGB", bg="white"):
    im = Image.new(mode, (w, h), bg)
    d = ImageDraw.Draw(im)
    for x in range(0, w, 200):
        d.line((x, 0, x, h), fill="black", width=3)
    return im


def _photo(w, h):
    rnd = random.Random(1)
    return Image.frombytes("L", (64, 48), bytes(rnd.randrange(256) for _ in range(64 * 48))).resize((w, h), Image.BICUBIC).convert("RGB")


def _kw(url, **more):
    return {"task": "vision", "timeout": 120.0, "temperature": 0.1, **more,
            "messages": [{"role": "user", "content": [{"type": "text", "text": "读编号"}, {"type": "image_url", "image_url": {"url": url}}]}]}


def _run(url, fail=None, **more):
    calls = []

    async def real(*a, **kw):
        calls.append(kw)
        if fail and len(calls) == 1:
            raise fail
        return "答案"
    kw = _kw(url, **more)
    before = repr(kw["messages"])[:200]
    out = asyncio.run(p.wrap(lambda: real)(**kw))
    assert repr(kw["messages"])[:200] == before   # hermes 自己的重试还要用原来那份
    return out, calls


def _images(call):
    return [c["image_url"]["url"] for c in call["messages"][0]["content"] if c["type"] == "image_url"]


def _size(url):
    return Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))).size


def test_big_drawing_goes_as_whole_plus_12_tiles():
    out, (call,) = _run(_url(_drawing(8573, 6778)))
    imgs = _images(call)
    assert out == "答案" and len(imgs) == 13
    assert all(max(_size(u)) <= 2000 for u in imgs)
    text = call["messages"][0]["content"][0]["text"]
    assert text.startswith("读编号") and "4 列 × 3 行" in text and "不要重复数" in text
    assert call["timeout"] == 240.0 and call["temperature"] == 0.1


def test_tiles_cover_everything_with_overlap():
    for w, h in ((8573, 6778), (6778, 8573), (1080, 20000), (30000, 900)):
        bs = p.boxes(w, h)
        assert len(bs) == 12
        assert min(b[0] for b in bs) == 0 == min(b[1] for b in bs)
        assert max(b[2] for b in bs) == w and max(b[3] for b in bs) == h
        for lo, hi in ((0, 2), (1, 3)):
            spans = sorted({(b[lo], b[hi]) for b in bs})
            assert all(b[0] < a[1] for a, b in zip(spans, spans[1:]))


def test_small_images_and_photos_untouched():
    for im in (_drawing(1920, 1080), _drawing(3456, 2234), _photo(4032, 3024)):
        url = _url(im, "JPEG")
        _, (call,) = _run(url)
        assert _images(call) == [url] and call["timeout"] == 120.0


def test_over_8000_px_photo_is_shrunk_not_tiled():
    _, (call,) = _run(_url(_photo(9000, 3000)))
    (u,) = _images(call)
    assert max(_size(u)) == 7900


def test_very_long_screenshot_is_cut_top_to_bottom():
    _, (call,) = _run(_url(_drawing(1000, 9000)))   # 不到一千万像素, 但缩完字一样糊
    imgs = _images(call)
    assert len(imgs) == 13 and "1 列 × 12 行" in call["messages"][0]["content"][0]["text"]
    assert _size(imgs[1])[0] == 1000                 # 宽度没被压


def test_dark_background_and_transparent_drawings_count():
    dark = Image.new("RGB", (5000, 3000), (20, 24, 30))
    assert len(_images(_run(_url(dark))[1][0])) == 13
    clear = Image.new("RGBA", (5000, 3000), (0, 0, 0, 0))
    whole = _images(_run(_url(clear))[1][0])[0]
    im = Image.open(io.BytesIO(base64.b64decode(whole.split(",")[1])))
    assert im.getpixel((10, 10)) == (255, 255, 255)   # 透明底不能变黑


def test_model_refusing_many_images_falls_back_to_whole():
    out, calls = _run(_url(_drawing(8573, 6778)), fail=RuntimeError("400 At most 1 image(s) may be provided"))
    assert out == "答案" and [len(_images(c)) for c in calls] == [13, 1]
    assert max(_size(_images(calls[1])[0])) == 7900 and calls[1]["timeout"] == 120.0


def test_timeout_is_not_retried():
    with pytest.raises(RuntimeError):
        _run(_url(_drawing(8573, 6778)), fail=RuntimeError("Request timed out: APITimeoutError"))


def test_undecodable_and_other_requests_pass_through():
    bad = "data:image/png;base64," + base64.b64encode(b"nope").decode()
    assert _images(_run(bad)[1][0]) == [bad]
    big = _url(_drawing(8573, 6778))
    assert len(_images(_run(big, task="compression")[1][0])) == 1


def test_patch_installs_once_and_uses_the_live_client(monkeypatch):
    vt = types.ModuleType("tools.vision_tools")
    vt.async_call_llm, vt._load_auxiliary_client = None, lambda: None
    aux = types.ModuleType("agent.auxiliary_client")
    tools, agent = types.ModuleType("tools"), types.ModuleType("agent")
    tools.vision_tools, agent.auxiliary_client = vt, aux
    for n, m in (("tools", tools), ("tools.vision_tools", vt), ("agent", agent), ("agent.auxiliary_client", aux)):
        monkeypatch.setitem(sys.modules, n, m)
    p._patch_p71_vision_tiles()
    first = vt.async_call_llm
    p._patch_p71_vision_tiles()
    assert vt.async_call_llm is first

    async def later(**kw):   # 别的补丁后来才换上的
        return "后来的"
    aux.async_call_llm = later
    assert asyncio.run(first(**_kw(_url(_drawing(100, 100))))) == "后来的"
