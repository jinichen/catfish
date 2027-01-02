"""在**真 hermes 的 venv** 里跑: P73 装到随包的官方微信适配器和真网关类上。
由 tests/test_weixin_voice.py 起子进程调用, HERMES_HOME 指向临时目录。"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

sys.path[:0] = [sys.argv[1], sys.argv[2]]
MEDIA = {"encrypt_query_param": "q", "aes_key": "k"}


def report(check: str, ok: bool) -> None:
    print(json.dumps({"check": check, "ok": bool(ok)}, ensure_ascii=False), flush=True)


def main() -> None:
    root = Path(sys.argv[2]).parent / "hermes-weixin"
    spec = importlib.util.spec_from_file_location("wxp", root / "__init__.py", submodule_search_locations=[str(root)])
    sys.modules["wxp"] = importlib.util.module_from_spec(spec)
    import wxp.adapter as adapter
    from gateway.run import GatewayRunner
    import weixin_voice as wv

    got: list = []

    async def process(self, message):
        items = message["item_list"]
        got.append((adapter._extract_text(items), [adapter._inbound_media_spec(i) is not None for i in items]))

    adapter.WeixinAdapter._process_message = process
    wv.install(lambda fn, _label: fn(adapter))
    wv.install(lambda fn, _label: fn(adapter))  # 重复装不能包两层
    ours = adapter.WeixinAdapter._process_message
    report("装上了, 只包一层", getattr(ours, "_catfish_p73", False) and ours.__wrapped__ is process)

    def voice(**kw):
        return {"item_list": [{"type": adapter.ITEM_VOICE, "voice_item": {"media": MEDIA, **kw}}]}

    asyncio.run(ours(None, voice(text="明天几点开会")))
    report("有文字: 用文字, 不下载录音", got[-1] == ("（语音）明天几点开会", [False]))
    asyncio.run(ours(None, voice()))
    report("没文字: 照旧下载录音", got[-1] == ("", [True]))

    data = (Path(sys.argv[2]) / "tests/fixtures/voice_zh.silk").read_bytes()
    try:
        import pysilk  # noqa: F401
        wav = adapter._transcode_silk_to_wav_bytes(data)
        report("silk 解成 16k WAV", bool(wav) and wav[:4] == b"RIFF" and len(wav) > 7 * 32000)
    except ImportError:  # 老 hermes 环境还没装 silk-python: 不能抛错, 留原文件
        report("没装解码库: 返回 None", adapter._transcode_silk_to_wav_bytes(data) is None)
    report("坏的 silk 不抛错", adapter._transcode_silk_to_wav_bytes(b"junk") is None)

    clip = GatewayRunner._transcribe_one_clip
    wv.transcribe_wav = lambda p: "小模型转的"
    from speech.transcription.transcriber import transcribe_audio, transcribe_audio_local_fallback
    said = asyncio.run(clip(GatewayRunner.__new__(GatewayRunner), "/tmp/没有这个文件.wav",
                            transcribe_audio, transcribe_audio_local_fallback))
    report("网关转不了的, 换小模型, 格式跟上游一样",
           getattr(clip, "_catfish_p73", False) and said[0] == "小模型转的" and said[1].startswith('"小模型转的"'))


main()
