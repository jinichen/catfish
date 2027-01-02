#!/usr/bin/env python3
"""随包的小语音模型真能用 (1.3.64): 用包里的 Python 解一段微信格式 (silk) 的真人录音, 再用包里的引擎转成字。

用法: <hermes venv 的 python> smoke_speech.py --speech <catfish-speech.tar.gz 解开的目录>
Windows CI 和 Mac 出包后都跑。录音来自 FLEURS 数据集 (CC BY 4.0), 见 tests/fixtures/README.md。
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "hermes-plugins" / "catfish-xcatfish-user"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--speech", type=Path, required=True)
    args = ap.parse_args()
    spec = importlib.util.spec_from_file_location("weixin_voice", PLUGIN / "weixin_voice.py")
    voice = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(voice)
    with tempfile.TemporaryDirectory(prefix="鲶鱼 speech ") as tmp:  # 中文 + 空格的路径: 员工的用户名常这样
        os.environ["CATFISH_HOME"] = tmp
        shutil.copytree(args.speech, Path(tmp) / "speech")
        wav = voice.silk_to_wav((PLUGIN / "tests/fixtures/voice_zh.silk").read_bytes())
        if not wav:
            sys.exit("❌ silk 没解开")
        path = Path(tmp) / "v.wav"
        path.write_bytes(wav)
        at = time.time()
        text = voice.transcribe_wav(str(path))
        print(f"{time.time() - at:.2f}s · {text}")
        if not text or "河流" not in text or "英里" not in text:
            sys.exit(f"❌ 转出来的字不对: {text!r}")
    print("✓ 小语音模型可用")
    return 0


if __name__ == "__main__":
    sys.exit(main())
