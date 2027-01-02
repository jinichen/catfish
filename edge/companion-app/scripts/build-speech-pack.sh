#!/bin/bash
# 打 catfish-speech.tar.gz —— 随安装包带的「小语音模型」(1.3.64): 聊天框 🎤 和微信语音都用它。
#   引擎  hermes-asr (Nous Research 在 tinyasr 外面包的命令行, 一个静态程序, ~1 MB)
#   模型  TinyASR 中文 (也听得懂英文) + Silero VAD (判断有没有人在说话)
# 引擎和模型都是 Apache-2.0 / MIT, 许可文件一起带着。会议转写不用它, 还是会议组件包。
#
# 用法: bash scripts/build-speech-pack.sh <aarch64-apple-darwin|x86_64-apple-darwin|x86_64-pc-windows-msvc> <输出.tar.gz> [python]
# 版本和 sha256 都钉死: 对不上直接停, 不打进包。升级时先重跑识别率对比再改这里。
set -euo pipefail
TRIPLE="$1"; DEST="$2"; PY="${3:-python3}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
. "$SCRIPT_DIR/lib-download.sh"

BASE="https://github.com/NousResearch/hermes-asr/releases/download"
ENGINE_VERSION="0.1.0"
case "$TRIPLE" in
    aarch64-apple-darwin)    ENGINE="hermes-asr-$ENGINE_VERSION-$TRIPLE.tar.gz"; ENGINE_SHA=92652833a0b5cbcf786c01470db4995a4d144ec1f2cc7acce0da306335a64275 ;;
    x86_64-apple-darwin)     ENGINE="hermes-asr-$ENGINE_VERSION-$TRIPLE.tar.gz"; ENGINE_SHA=5113e224f56e354d70937bf5c739321d22b9e73cb27adf002ae3b5d2a146a269 ;;
    x86_64-pc-windows-msvc)  ENGINE="hermes-asr-$ENGINE_VERSION-$TRIPLE.zip";    ENGINE_SHA=9124565bb64269a9178be6aebb104c34833167a356b3f6f9049bab0ec69b696b ;;
    *) echo "❌ 不认识的平台: $TRIPLE"; exit 1 ;;
esac
MODEL_SHA=533cd1ccf30fc6f4e0308dfa81f80f0323bacc51a927c1850a24e7a8e176bb59
VAD_SHA=4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13

WORK="$(mktemp -d "${TMPDIR:-/tmp}/catfish-speech.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
download_with_retry "$BASE/v$ENGINE_VERSION/$ENGINE" "$WORK/$ENGINE"
download_with_retry "$BASE/models-0b8ad96c/zh.tzf.gz" "$WORK/zh.tzf.gz"
download_with_retry "$BASE/models-0b8ad96c/silero_vad.onnx.gz" "$WORK/silero_vad.onnx.gz"

"$PY" "$SCRIPT_DIR/build_speech_pack.py" "$DEST" \
    "$WORK/$ENGINE" "$ENGINE_SHA" "$WORK/zh.tzf.gz" "$MODEL_SHA" "$WORK/silero_vad.onnx.gz" "$VAD_SHA"
