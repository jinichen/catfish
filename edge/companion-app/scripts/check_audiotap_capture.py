#!/usr/bin/env python3
"""出包核对: 用安装包里的 catfish-audiotap 真录一次「电脑播放的声音」, 确认录到的不是静音。

会议录音录线上会议对方的声音靠这个小程序 (src-tauri/swift/catfish-audiotap.swift)。
签名 / probe 都过不代表真能录, 所以出包时实际录一段:
  1. 用 `say` 生成一段中文语音 (或用 --audio 指定的文件)
  2. afplay 小音量播放
  3. `catfish-audiotap capture --pids <afplay>` 只录这个进程 3 秒
  4. 看 stderr 第一行是不是 started、采样数和音量 (RMS) 是不是像真声音

用法:
  python3 check_audiotap_capture.py <catfish-audiotap 路径 | .app | .dmg> [--audio 文件] [--seconds 3]

输出一行 `OK ...` 退出码 0, 否则 `FAIL ...` 退出码 1。
第一次跑在新机器上, 系统可能要「屏幕与系统录音」权限 (仅系统录音)。
11/30: 原来这脚本放在会话临时目录, 被清掉后出包核对这项一直报「找不到文件」, 所以收进仓库。
"""
from __future__ import annotations

import argparse
import array
import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SAMPLE_TEXT = "这是鲶鱼会议录音的测试声音，对方正在说话。这是鲶鱼会议录音的测试声音，对方正在说话。"


def find_helper(target: Path) -> tuple[Path, str | None]:
    """返回 (catfish-audiotap 路径, 需要卸载的 DMG 挂载点或 None)。"""
    if target.suffix == ".dmg":
        out = subprocess.run(
            ["hdiutil", "attach", "-nobrowse", "-readonly", str(target)],
            check=True, capture_output=True, text=True,
        ).stdout
        mount = out.strip().splitlines()[-1].split("\t")[-1]
        apps = sorted(Path(mount).glob("*.app"))
        if not apps:
            raise SystemExit(f"FAIL {target} 里没有 .app")
        return apps[0] / "Contents/Resources/catfish-audiotap", mount
    if target.suffix == ".app":
        return target / "Contents/Resources/catfish-audiotap", None
    return target, None


def capture(helper: Path, audio: Path, seconds: float) -> tuple[bool, str]:
    player = subprocess.Popen(["afplay", "-v", "0.3", str(audio)])
    try:
        time.sleep(0.8)  # 等 afplay 真开始出声, 不然 process tap 找不到它的音频
        with tempfile.NamedTemporaryFile(suffix=".f32") as out:
            cap = subprocess.Popen(
                [str(helper), "capture", "--pids", str(player.pid)],
                stdin=subprocess.PIPE, stdout=out, stderr=subprocess.PIPE,
            )
            first = cap.stderr.readline().decode(errors="replace").strip()
            time.sleep(seconds)
            cap.stdin.close()  # 关 stdin = 停止录音
            try:
                cap.wait(10)
            except subprocess.TimeoutExpired:
                cap.kill()
            raw = Path(out.name).read_bytes()
    finally:
        player.kill()
    data = array.array("f", raw[: len(raw) // 4 * 4])
    rms = math.sqrt(sum(x * x for x in data) / len(data)) if data else 0.0
    try:
        event = json.loads(first)
    except ValueError:
        event = {"raw": first}
    ok = event.get("event") == "started" and len(data) > 48000 and rms > 1e-4
    return ok, f"start={event} samples={len(data)} rms={rms:.5f}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("target", type=Path, help="catfish-audiotap / .app / .dmg")
    parser.add_argument("--audio", type=Path, help="要播放的音频文件 (默认用 say 生成)")
    parser.add_argument("--seconds", type=float, default=3.0)
    args = parser.parse_args()

    helper, mount = find_helper(args.target)
    try:
        if not helper.is_file():
            print(f"FAIL 找不到 {helper}")
            return 1
        with tempfile.TemporaryDirectory() as tmp:
            audio = args.audio
            if audio is None:
                audio = Path(tmp) / "remote.aiff"
                subprocess.run(["say", "-o", str(audio), SAMPLE_TEXT], check=True)
            ok, detail = capture(helper, audio, args.seconds)
        print(f"{'OK' if ok else 'FAIL'} {detail}")
        return 0 if ok else 1
    finally:
        if mount:
            subprocess.run(["hdiutil", "detach", "-quiet", mount], check=False)


if __name__ == "__main__":
    sys.exit(main())
