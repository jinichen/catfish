"""12/16: 合并「装技能时多复制的那份」—— 同一个技能在 ~/.catfish/skills 和 hermes 技能目录各一份。

来历: 6/20 起 install_proposal 落档到 ~/.catfish/skills/<namespace>/<name>/ 后, 又复制一份到
<hermes_home>/skills/<name>/。但 ~/.catfish/skills 本来就在 hermes 的 skills.external_dirs 里,
两份同名时 hermes 本地那份优先 —— 小鲶和后台复盘的改动都写进那份, 技能页 / 分享读的
~/.catfish 这份停在装的那天 (真机 3 个技能都这样, hermes 1.0.4 起每次加载都警告 shadowed)。

做法 (tool-bridge 启动时跑, 幂等):
  - 只处理 hermes 那份带 proposal_meta.json 的 (= 当年复制过去的), 员工 / 小鲶在 hermes 里自建的同名技能不碰
  - hermes 那份的 SKILL.md 更新 → 整份内容盖到 ~/.catfish 这份上 (保留 ~/.catfish 这份 frontmatter 里的
    title, 技能页显示的中文名), 多出来的文件一起带上
  - ~/.catfish 这份更新 (员工在技能页改过) → 留 ~/.catfish 这份
  - 然后 hermes 那份移到 ~/.catfish/backups/skills-dedup/<时间>/<name>/ —— 不删
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)

_SKIP = {"__pycache__", ".DS_Store"}
_TITLE = re.compile(r"^title:.*$", re.MULTILINE)


def _catfish_home() -> Path:
    return Path(os.environ.get("CATFISH_HOME") or (Path.home() / ".catfish"))


def _frontmatter_bounds(text: str) -> tuple[int, int] | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    return (4, end) if end != -1 else None


def _keep_title(new_text: str, old_text: str) -> str:
    """把 old 的 frontmatter title 行补进 new (new 已有 title 就不动)。"""
    ob, nb = _frontmatter_bounds(old_text), _frontmatter_bounds(new_text)
    if not ob or not nb:
        return new_text
    title = _TITLE.search(old_text[ob[0]:ob[1]])
    if not title or _TITLE.search(new_text[nb[0]:nb[1]]):
        return new_text
    lines = new_text[:nb[1]].split("\n")
    at = next((i + 1 for i, ln in enumerate(lines) if ln.startswith("name:")), 1)
    lines.insert(at, title.group(0))
    return "\n".join(lines) + new_text[nb[1]:]


def _copy_over(src: Path, dst: Path) -> None:
    for item in src.iterdir():
        if item.name in _SKIP:
            continue
        target = dst / item.name
        if item.is_dir():
            target.mkdir(exist_ok=True)
            _copy_over(item, target)
        else:
            shutil.copy2(item, target)


def merge_duplicates(catfish_skills: Path | None = None, hermes_skills: Path | None = None,
                     backup_root: Path | None = None) -> list[dict]:
    """返回处理过的技能 [{name, kept: 'hermes'|'catfish', backup}]。出错的那个跳过并记日志。"""
    if catfish_skills is None:
        catfish_skills = _catfish_home() / "skills"
    if hermes_skills is None:
        from . import hermes_paths  # noqa: PLC0415
        hermes_skills = hermes_paths.hermes_home() / "skills"
    if backup_root is None:
        backup_root = _catfish_home() / "backups" / "skills-dedup"
    if not catfish_skills.is_dir() or not hermes_skills.is_dir():
        return []
    done: list[dict] = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for ns in sorted(p for p in catfish_skills.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for ours in sorted(p for p in ns.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()):
            theirs = hermes_skills / ours.name
            if not (theirs / "SKILL.md").is_file() or not (theirs / "proposal_meta.json").is_file():
                continue
            try:
                old_text = (ours / "SKILL.md").read_text(encoding="utf-8")
                hermes_newer = (theirs / "SKILL.md").stat().st_mtime > (ours / "SKILL.md").stat().st_mtime
                if hermes_newer:
                    _copy_over(theirs, ours)
                    merged = _keep_title((ours / "SKILL.md").read_text(encoding="utf-8"), old_text)
                    (ours / "SKILL.md").write_text(merged, encoding="utf-8")
                dest = backup_root / stamp / ours.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(theirs), str(dest))
            except OSError as e:
                logger.warning("技能去重: %s 没合并成 (原样留着): %s", ours.name, e)
                continue
            kept = "hermes" if hermes_newer else "catfish"
            logger.info("技能去重: %s 两份合成一份 (用的是%s那份较新的内容), 多的那份移到 %s",
                        ours.name, "小鲶改过的" if hermes_newer else "技能页", dest)
            done.append({"name": ours.name, "kept": kept, "backup": str(dest)})
    return done
