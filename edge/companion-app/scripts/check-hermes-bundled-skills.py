#!/usr/bin/env python3
"""打包前核对: 钉住版本的 hermes 自带技能, 是不是每个都在 hermes-bundled-skills.txt 里过过目 (12/09)。

用法: check-hermes-bundled-skills.py <hermes 源码目录> [审过的清单]

hermes 装好 / 升级后会把源码 skills/ 下的技能同步进员工的 ~/.hermes/skills (tools/skills_sync.py),
新加的默认是开着的。Companion 只在第一次启动时按 DEFAULT_OFF 关一批 —— 升级带来的新技能没人看就会
直接开着。这个检查让「升级 hermes」这件事必须顺手把新技能过一遍。

找技能的规则照 hermes 自己的 (agent/skill_utils.py is_excluded_skill_path + tools/skill_usage.py
read_skill_name): 跳过 venv / node_modules / .git 这类目录, 跳过技能自己的 references/templates/
assets/scripts 子目录, 名字取 frontmatter 的 name:, 没有就用目录名。只用标准库, 不 import hermes。
"""
from __future__ import annotations

import sys
from pathlib import Path

EXCLUDED = {".git", ".github", ".hub", ".archive", ".curator_backups", ".locks", ".venv", "venv",
            "node_modules", "site-packages", "__pycache__", ".tox", ".nox", ".pytest_cache",
            ".mypy_cache", ".ruff_cache"}
SUPPORT = {"references", "templates", "assets", "scripts"}


def skill_name(md: Path) -> str:
    try:
        lines = [x.strip() for x in md.read_text(encoding="utf-8-sig", errors="replace")[:4000].split("\n")]
    except OSError:
        return md.parent.name
    if "---" not in lines:
        return md.parent.name
    block = lines[lines.index("---") + 1:]
    block = block[:block.index("---")] if "---" in block else block
    vals = (x.split(":", 1)[1].strip().strip("\"'") for x in block if x.startswith("name:"))
    return next((v for v in vals if v), md.parent.name)


def bundled(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for md in sorted(root.rglob("SKILL.md")):
        parts = md.relative_to(root).parts
        if any(p in EXCLUDED for p in parts):
            continue
        if any(p in SUPPORT and (root.joinpath(*parts[:i]) / "SKILL.md").exists()
               for i, p in enumerate(parts[:-1]) if i > 0):
            continue
        out[skill_name(md)] = str(md.parent.relative_to(root))
    return out


def reviewed(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        f = ln.split()
        if len(f) < 2 or f[1] not in ("on", "off"):
            sys.exit(f"❌ {path}: 看不懂这一行「{ln}」(要 技能名 on|off 位置)")
        out[f[0]] = f[1]
    return out


def main() -> int:
    # Windows 打包机的控制台是 cp1252, 打 ✓ / 中文会 UnicodeEncodeError 直接把打包弄挂 (12/09 MSI 实录)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(sys.argv[1]) / "skills"
    lst = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent.parent / "hermes-bundled-skills.txt"
    if not src.is_dir():
        print(f"❌ {src} 不存在 —— hermes 源码目录给错了?", file=sys.stderr)
        return 2
    have, seen = bundled(src), reviewed(lst)
    new = sorted(set(have) - set(seen))
    gone = sorted(set(seen) - set(have))
    if gone:
        print(f"  (hermes 已经不带的 {len(gone)} 个, 可以从 {lst.name} 删掉: {' '.join(gone)})")
    if new:
        print(f"❌ hermes 带了 {len(new)} 个没过目的新技能 —— 升级后它们在员工机上默认是开着的:", file=sys.stderr)
        for n in new:
            print(f"     {n:<28} skills/{have[n]}", file=sys.stderr)
        print(f"   逐个看一下, 写进 {lst} (on / off);", file=sys.stderr)
        print("   办公用不上的同时加进 src-tauri/src/services/hermes_skills_default.rs 的 DEFAULT_OFF, 再打包。", file=sys.stderr)
        return 1
    print(f"✓ hermes 自带的 {len(have)} 个技能都过过目 ({sum(1 for n in have if seen[n] == 'off')} 个默认关)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
