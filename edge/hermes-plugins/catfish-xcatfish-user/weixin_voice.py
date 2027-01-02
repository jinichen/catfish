"""P73 (1/2): 微信语音消息听得懂。

官方微信插件收到语音时, 只要有录音就把腾讯转好的文字扔掉, 下载录音自己转 —— 可员工机上没有能转的东西
(上游要 pilk 解 silk、要 faster-whisper 转字, 都没有), 结果小鲶只看到「这条语音没能转成文字」。

1. 腾讯给了文字 → 就用它, 录音不下载。上游不用它是因为说外语时会转错; 我们的员工说中文。
2. 没给文字 → 把 silk 解成 WAV (silk-python), 先让 hermes 按它自己的设置转, 转不成再用随 Companion 带的
   小模型 (~/.catfish/speech/, 跟聊天框 🎤 同一份, 见 companion-app services/speech_pack.rs)。

第 2 条的转写放在 hermes 认完人、下载完录音之后: 没批准的陌生人发来的语音不会被处理。
"""
from __future__ import annotations

import array
import asyncio
import functools
import io
import json
import logging
import os
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("catfish.xcatfish_user.weixin_voice")

UPSTREAM_MARK = "[Voice transcription provided by Weixin]\n"
MARK = "（语音）"
RATE = 16_000
ENGINE_TIMEOUT_S = 60
# 切段: 跟 speech_pack.rs 一样 (一次超过 ~30 秒会丢后半截), 6–15 秒之间找最安静的地方
CUT_MIN_S, CUT_MAX_S, FRAME, SMOOTH = 6, 15, 320, 15


# ── 1. 腾讯转好的文字 ─────────────────────────────────────────────

def prefer_text(message: dict, voice_type: int) -> dict:
    """语音条目有文字的, 去掉录音那块 → 上游就会用文字、也不去下载。不改原来的 dict。"""
    items = message.get("item_list") or []

    def one(item: Any) -> Any:
        voice = item.get("voice_item") if isinstance(item, dict) and item.get("type") == voice_type else None
        if not voice or not voice.get("media") or not str(voice.get("text") or "").strip():
            return item
        return {**item, "voice_item": {**voice, "media": None}}

    new = [one(i) for i in items]
    return {**message, "item_list": new} if any(a is not b for a, b in zip(new, items)) else message


def wrap_process(orig: Callable[..., Any], voice_type: int) -> Callable[..., Any]:
    @functools.wraps(orig)
    async def _process_message(self, message, *args, **kwargs):
        return await orig(self, prefer_text(message, voice_type), *args, **kwargs)

    _process_message._catfish_p73 = True  # type: ignore[attr-defined]
    return _process_message


def wrap_extract(orig: Callable[..., str]) -> Callable[..., str]:
    """上游在前面加一行英文说明, 会原样显示在对话列表和聊天记录里 → 换成短的中文。"""
    @functools.wraps(orig)
    def _extract_text(*args, **kwargs):
        text = orig(*args, **kwargs)
        return MARK + text[len(UPSTREAM_MARK):] if text.startswith(UPSTREAM_MARK) else text

    return _extract_text


# ── 2. 没有文字: 自己解码、转写 ───────────────────────────────────

def silk_to_wav(data: bytes, *_args: Any) -> Optional[bytes]:
    """替掉上游的 _transcode_silk_to_wav_bytes (要 pilk)。解不开返回 None, 上游会留着原文件。"""
    try:
        import pysilk  # noqa: PLC0415
        pcm = io.BytesIO()
        pysilk.decode(io.BytesIO(data), pcm, RATE)
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm.getvalue())
        return out.getvalue()
    except Exception as e:  # noqa: BLE001
        logger.warning("微信语音: silk 没解开 (%d 字节): %s", len(data), e)
        return None


def speech_dir() -> Path:
    return Path(os.environ.get("CATFISH_HOME") or (Path.home() / ".catfish")) / "speech"


def _engine() -> Path:
    return speech_dir() / ("hermes-asr.exe" if os.name == "nt" else "hermes-asr")


def cut_at_pauses(pcm: array.array) -> list[array.array]:
    loud = [sum(map(abs, pcm[i:i + FRAME])) for i in range(0, len(pcm), FRAME)]

    def around(i: int) -> float:
        near = loud[max(0, i - SMOOTH // 2):i + SMOOTH // 2 + 1]
        return sum(near) / len(near)

    out, start = [], 0
    while len(pcm) - start > CUT_MAX_S * RATE:
        at = min(range((start + CUT_MIN_S * RATE) // FRAME, (start + CUT_MAX_S * RATE) // FRAME), key=around) * FRAME
        out.append(pcm[start:at])
        start = at
    return [*out, pcm[start:]]


def join_text(parts: list[str]) -> str:
    out = ""
    for p in filter(None, (p.strip() for p in parts)):
        out += (" " if out and out[-1].isascii() and p[0].isascii() and p[0].isalnum() else "") + p
    return out


def transcribe_wav(path: str) -> Optional[str]:
    """小模型转一段 WAV。None = 转不了 (不是我们解出来的格式 / 小模型不在 / 出错); 空串 = 没人说话。"""
    engine, home = _engine(), speech_dir()
    if not str(path).lower().endswith(".wav") or not engine.is_file():
        return None
    try:
        with wave.open(str(path), "rb") as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
                return None
            pcm = array.array("h", w.readframes(w.getnframes()))
        if sys.byteorder == "big":
            pcm.byteswap()
        parts = []
        for seg in cut_at_pauses(pcm):
            r = subprocess.run(
                [str(engine), "transcribe", "--language", "zh-Hans", "--threads", "4",
                 "--model", str(home / "zh.tzf"), "--vad", str(home / "silero_vad.onnx")],
                input=seg.tobytes(), capture_output=True, timeout=ENGINE_TIMEOUT_S, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            parts.append(str(json.loads(r.stdout)["text"]))
        return join_text(parts)
    except Exception as e:  # noqa: BLE001
        logger.warning("微信语音: 小模型没转成: %s", e)
        return None


def wrap_transcribe(orig: Callable[..., Any], note: Callable[[str, str], str]) -> Callable[..., Any]:
    """run_inbound_transcription 的 _transcribe_one_clip: 上游转不了的再用小模型。"""
    @functools.wraps(orig)
    async def _transcribe_one_clip(self, path, *args, **kwargs):
        transcript, said = await orig(self, path, *args, **kwargs)
        if transcript is None:
            ours = await asyncio.to_thread(transcribe_wav, path)
            if ours:
                logger.info("微信语音: 用随包小模型转好了 (%d 字)", len(ours))
                return ours, note(ours, path)
        return transcript, said

    _transcribe_one_clip._catfish_p73 = True  # type: ignore[attr-defined]
    return _transcribe_one_clip


def _apply_adapter(mod: Any) -> None:
    missing = [n for n in ("ITEM_VOICE", "_extract_text", "_transcode_silk_to_wav_bytes") if not hasattr(mod, n)]
    orig = getattr(mod.WeixinAdapter, "_process_message", None)
    if missing or orig is None:
        logger.warning("P73: 微信适配器里少了 %s (插件改了?), 跳过 —— 微信语音可能听不懂", missing or "_process_message")
        return
    if getattr(orig, "_catfish_p73", False):
        return
    mod.WeixinAdapter._process_message = wrap_process(orig, mod.ITEM_VOICE)
    mod._extract_text = wrap_extract(mod._extract_text)
    mod._transcode_silk_to_wav_bytes = silk_to_wav
    logger.info("P73 ✓ 微信语音: 先用腾讯转好的文字, 没有再自己转")


def install(when_adapter_module: Callable[..., None]) -> None:
    when_adapter_module(_apply_adapter, "P73")
    try:
        from gateway import run_inbound_transcription as rit  # noqa: PLC0415
        mixin = rit.GatewayInboundTranscriptionMixin
        orig, note = mixin._transcribe_one_clip, rit.transcript_note
    except (ImportError, AttributeError) as e:
        logger.warning("P73: 网关的语音转写换地方了 (%s), 腾讯没给文字的语音转不了", e)
        return
    if not getattr(orig, "_catfish_p73", False):
        mixin._transcribe_one_clip = wrap_transcribe(orig, note)
