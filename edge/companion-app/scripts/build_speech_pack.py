#!/usr/bin/env python3
"""把下载好的引擎和模型校验后打成 catfish-speech.tar.gz (由 build-speech-pack.sh 调, 只用标准库)。

同样的输入打出来逐字节一样 (时间、属主都清零) —— 员工机按归档指纹判断要不要重新解。
"""
from __future__ import annotations

import gzip
import hashlib
import io
import sys
import tarfile
import zipfile
from pathlib import Path


def checked(path: str, sha: str) -> bytes:
    data = Path(path).read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        sys.exit(f"❌ {Path(path).name} 的 sha256 对不上: 要 {sha}, 实际 {got}")
    return data


def engine_files(name: str, data: bytes) -> dict[str, bytes]:
    """引擎包里只要程序和许可文件。"""
    found: dict[str, bytes] = {}
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = [(n, z.read(n)) for n in z.namelist() if not n.endswith("/")]
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            entries = [(m.name, t.extractfile(m).read()) for m in t.getmembers() if m.isfile()]
    for entry, body in entries:
        base = entry.replace("\\", "/").rsplit("/", 1)[-1]
        if base in {"hermes-asr", "hermes-asr.exe", "LICENSE", "NOTICE"}:
            found[base] = body
    if not ({"hermes-asr", "hermes-asr.exe"} & found.keys()) or "LICENSE" not in found:
        sys.exit(f"❌ {name} 里没有 hermes-asr 程序或 LICENSE: {sorted(found)}")
    return found


def write_archive(dest: Path, files: dict[str, bytes]) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name in sorted(files):
            info = tarfile.TarInfo(name)
            info.size = len(files[name])
            info.mtime = 0
            info.mode = 0o755 if name.startswith("hermes-asr") else 0o644
            tar.addfile(info, io.BytesIO(files[name]))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f, gzip.GzipFile(filename="", fileobj=f, mode="wb", mtime=0) as gz:
        gz.write(buf.getvalue())


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    dest, engine, engine_sha, model, model_sha, vad, vad_sha = sys.argv[1:]
    files = engine_files(Path(engine).name, checked(engine, engine_sha))
    files["zh.tzf"] = gzip.decompress(checked(model, model_sha))
    files["silero_vad.onnx"] = gzip.decompress(checked(vad, vad_sha))
    write_archive(Path(dest), files)
    print(f"  OK {Path(dest).name} · {', '.join(sorted(files))} · {Path(dest).stat().st_size // 1024 // 1024} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
