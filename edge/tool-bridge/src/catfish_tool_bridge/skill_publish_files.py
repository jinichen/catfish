"""分享技能时收哪些文件、怎么扫 (12/12, Companion 1.3.21)。

以前只收 .md/.py/.json/.yaml/.yml/.txt/.sh 七种后缀、单个文件 1 MB 以内, 别的**悄悄**跳过,
员工看到「分享成功」, 同事装上的技能缺 Word/Excel 模板、图片、.js 脚本, 跑不起来。

现在:
- 什么文件都带, 只排除明显不该带的: 版本库 / 缓存 / 依赖目录、隐藏文件、密钥证书一类、
  指到技能目录外面的软链。
- 单个文件 10 MB 以内, 整个技能 20 MB 以内 (跟专家包一样)。超过单个上限的不带, 整个超了不让发。
- 没带上的 (缓存目录这种杂物除外) 列出来, 分享结果里告诉员工哪几个、为什么。
- 路径一律用 / (Windows 上以前传的是 scripts\\run.py, 中央存成一个带反斜杠的文件名)。

扫描: 能按 UTF-8 读的文件原样扫; Word/Excel/PPT (本身是 zip) 取里面的文字扫; 图片 / PDF 这类扫不了。
自动脱敏只改文本文件, 改不了 Office 文件 —— Office 里扫到的要员工自己改。
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Iterator

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024

#: 整个目录不进去, 也不报 (杂物)
_JUNK_DIRS = {".git", ".svn", ".hg", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache",
              ".pytest_cache", ".ruff_cache", ".idea", ".vscode", ".tox"}
#: 杂物文件, 不报
_JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
_JUNK_EXTS = {".pyc", ".pyo"}
#: 密钥 / 证书 / 密码库: 不带, 要报 (员工可能以为带上了)
_KEY_EXTS = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".kdbx", ".ppk", ".gpg"}
_KEY_NAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials.json", "token.json"}

#: 本身是 zip、文字在 xml 里的 Office 文件
OFFICE_EXTS = {".docx", ".xlsx", ".pptx"}
_XML_TAG = re.compile(r"<[^>]+>")


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB"


def collect(skill_dir: Path) -> tuple[dict[str, bytes], list[dict[str, str]], str | None]:
    """扫技能目录。返 (相对路径 → 内容, 没带上的 [{file, reason}], 整个不能发的原因或 None)。"""
    root = skill_dir.resolve()
    files: dict[str, bytes] = {}
    skipped: list[dict[str, str]] = []
    sizes: dict[str, int] = {}
    for p in sorted(skill_dir.rglob("*")):
        rel_parts = p.relative_to(skill_dir).parts
        if any(part in _JUNK_DIRS for part in rel_parts[:-1]):
            continue
        if p.is_dir() or not (p.is_file() or p.is_symlink()):
            continue
        rel = "/".join(rel_parts)
        name = p.name
        if name in _JUNK_NAMES or p.suffix.lower() in _JUNK_EXTS or name in _JUNK_DIRS:
            continue
        if p.is_symlink():
            try:
                target = p.resolve(strict=True)
            except OSError:
                skipped.append({"file": rel, "reason": "快捷方式指向的文件不在了"})
                continue
            if root != target and root not in target.parents:
                skipped.append({"file": rel, "reason": "快捷方式指到技能目录外面, 不带"})
                continue
            if not target.is_file():
                continue
        if any(part.startswith(".") for part in rel_parts):
            skipped.append({"file": rel, "reason": "隐藏文件, 不带"})
            continue
        if p.suffix.lower() in _KEY_EXTS or name in _KEY_NAMES:
            skipped.append({"file": rel, "reason": "像是密钥 / 证书, 不带"})
            continue
        size = p.stat().st_size
        if size > MAX_FILE_BYTES:
            skipped.append({"file": rel, "reason": f"{_mb(size)}, 超过单个文件 {_mb(MAX_FILE_BYTES)} 的上限"})
            continue
        try:
            files[rel] = p.read_bytes()
        except OSError as e:
            skipped.append({"file": rel, "reason": f"读不了 ({e.strerror or e})"})
            continue
        sizes[rel] = size

    total = sum(sizes.values())
    if total > MAX_TOTAL_BYTES:
        biggest = sorted(sizes.items(), key=lambda kv: kv[1], reverse=True)[:5]
        listing = "、".join(f"{rel} ({_mb(n)})" for rel, n in biggest)
        return files, skipped, (f"整个技能 {_mb(total)}, 超过 {_mb(MAX_TOTAL_BYTES)} 的上限, 没法分享。"
                                f"最大的几个文件: {listing}。把用不到的大文件挪出技能目录后再分享。")
    return files, skipped, None


def text_of(rel: str, content: bytes) -> str | None:
    """能扫的文字: UTF-8 文本原样; Office 文件取 xml 里的文字; 别的 (图片 / PDF / 坏文件) 返 None。"""
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if Path(rel).suffix.lower() not in OFFICE_EXTS:
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            parts = []
            for info in z.infolist():
                if info.filename.endswith(".xml") and info.file_size <= MAX_FILE_BYTES * 5:
                    parts.append(_XML_TAG.sub(" ", z.read(info).decode("utf-8", errors="ignore")))
            return "\n".join(parts)
    except (zipfile.BadZipFile, OSError, RuntimeError):
        return None


def iter_texts(file_map: dict[str, bytes]) -> Iterator[tuple[str, str]]:
    for rel, content in file_map.items():
        text = text_of(rel, content)
        if text is not None:
            yield rel, text


def editable_text(content: bytes) -> str | None:
    """自动脱敏能改的: 只有 UTF-8 文本 (Office 改了会坏)。"""
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return None


def skipped_note(skipped: list[dict[str, str]]) -> str:
    if not skipped:
        return ""
    lines = "; ".join(f"{s['file']} ({s['reason']})" for s in skipped[:10])
    more = " ……" if len(skipped) > 10 else ""
    return f"有 {len(skipped)} 个文件没带上: {lines}{more}。同事装上后如果要用到, 需要另外给他们。"
