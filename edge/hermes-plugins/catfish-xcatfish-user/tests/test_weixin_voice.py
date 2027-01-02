"""P73 (1/2): 微信语音 —— 腾讯有文字就用, 没有就自己解码转写。"""
from __future__ import annotations

import array
import asyncio
import json
import math
import os
import subprocess
import sys
import wave
from pathlib import Path

import pytest

import weixin_voice as wv
from test_weixin_progress import HERMES_PY, HERMES_ROOT, PLUGIN_DIR

VOICE = 3
MEDIA = {"encrypt_query_param": "q", "aes_key": "k"}


def _msg(*items):
    return {"from_user_id": "u", "item_list": list(items)}


def test_有文字的语音_去掉录音_原消息不动():
    item = {"type": VOICE, "voice_item": {"media": MEDIA, "text": "明天几点开会"}}
    msg = _msg({"type": 1, "text_item": {"text": "在吗"}}, item)
    new = wv.prefer_text(msg, VOICE)
    assert new["item_list"][1]["voice_item"] == {"media": None, "text": "明天几点开会"}
    assert item["voice_item"]["media"] is MEDIA and new["item_list"][0] is msg["item_list"][0]


@pytest.mark.parametrize("item", [
    {"type": VOICE, "voice_item": {"media": MEDIA}},
    {"type": VOICE, "voice_item": {"media": MEDIA, "text": "  "}},
    {"type": VOICE, "voice_item": None},
    {"type": VOICE},
    {"type": 2, "image_item": {"media": MEDIA, "text": "x"}},
    "坏数据",
])
def test_没文字的_不是语音的_一概不动(item):
    msg = _msg(item)
    assert wv.prefer_text(msg, VOICE) is msg
    assert wv.prefer_text({}, VOICE) == {}


def test_英文说明换成中文_别的文字不动():
    f = wv.wrap_extract(lambda t: t)
    assert f("[Voice transcription provided by Weixin]\n帮我查下天气") == "（语音）帮我查下天气"
    assert f("帮我查下天气") == "帮我查下天气"


def test_切段跟桌面端一样_不丢采样():
    tone = array.array("h", (int(8000 * math.sin(i / 8)) for i in range(10 * wv.RATE)))
    x = tone + array.array("h", bytes(2 * wv.RATE)) + tone
    parts = wv.cut_at_pauses(x)
    assert len(parts) == 2 and sum(parts, array.array("h")) == x
    assert 10 <= len(parts[0]) / wv.RATE <= 11
    assert all(len(p) <= 15 * wv.RATE for p in wv.cut_at_pauses(tone * 6))
    assert wv.join_text(["今天。", "", " 明天"]) == "今天。明天"
    assert wv.join_text(["Hi there.", "Bye"]) == "Hi there. Bye"


def _wav(path: Path, rate=wv.RATE, secs=1):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(2 * rate * secs))
    return str(path)


def _fake_engine(tmp_path, monkeypatch, body: str):
    monkeypatch.setenv("CATFISH_HOME", str(tmp_path))
    d = tmp_path / "speech"
    d.mkdir()
    exe = d / "hermes-asr"
    exe.write_text(f"#!{sys.executable}\nimport sys,json\nn=len(sys.stdin.buffer.read())\n{body}\n", encoding="utf-8")
    exe.chmod(0o755)


@pytest.mark.skipif(os.name == "nt", reason="假引擎是脚本")
def test_转不了时返回None_绝不抛错(tmp_path, monkeypatch):
    monkeypatch.setenv("CATFISH_HOME", str(tmp_path / "空"))
    assert wv.transcribe_wav(_wav(tmp_path / "a.wav")) is None          # 小模型不在
    _fake_engine(tmp_path, monkeypatch, "sys.exit(3)")
    assert wv.transcribe_wav(_wav(tmp_path / "a.wav")) is None          # 引擎退出码不对
    assert wv.transcribe_wav(_wav(tmp_path / "b.wav", rate=8000)) is None
    assert wv.transcribe_wav(str(tmp_path / "x.silk")) is None
    (tmp_path / "bad.wav").write_bytes(b"junk")
    assert wv.transcribe_wav(str(tmp_path / "bad.wav")) is None


@pytest.mark.skipif(os.name == "nt", reason="假引擎是脚本")
def test_上游转得了就用上游的_转不了才用小模型(tmp_path, monkeypatch):
    _fake_engine(tmp_path, monkeypatch, "print(json.dumps({'text': f'{n}字节'}))")
    path = _wav(tmp_path / "a.wav")

    def run(upstream):
        async def orig(self, p, *a):
            return upstream
        return asyncio.run(wv.wrap_transcribe(orig, lambda t, p: f"<{t}>")(None, path, None, None))

    assert run(("上游的", "n")) == ("上游的", "n")
    assert run((None, "没转成")) == ("32000字节", "<32000字节>")
    monkeypatch.setenv("CATFISH_HOME", str(tmp_path / "空"))
    assert run((None, "没转成")) == (None, "没转成")


@pytest.mark.skipif(not HERMES_PY.exists(), reason="没有带 venv 的 hermes 树")
def test_真网关真适配器(tmp_path):
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / ".hermes"), "PATH": "/usr/bin:/bin",
           "CATFISH_HOME": str(tmp_path / ".catfish")}
    proc = subprocess.run(
        [str(HERMES_PY), str(Path(__file__).with_name("_real_hermes_weixin_voice_driver.py")),
         str(HERMES_ROOT), str(PLUGIN_DIR)], capture_output=True, text=True, timeout=120, env=env, cwd=str(tmp_path))
    rows = [json.loads(x) for x in proc.stdout.splitlines() if x.startswith("{")]
    bad = [r for r in rows if not r["ok"]]
    assert len(rows) == 6 and not bad and proc.returncode == 0, f"{bad}\n{len(rows)}\n{proc.stderr[-3000:]}"
