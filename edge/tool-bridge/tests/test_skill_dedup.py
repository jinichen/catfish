"""12/16 技能去重: 装技能时多复制到 hermes 的那份合回 ~/.catfish/skills。"""
from __future__ import annotations

import os

from catfish_tool_bridge import skill_dedup


def _skill(d, name, body, *, title=None, meta=False, mtime=None, extra=None):
    d.mkdir(parents=True, exist_ok=True)
    fm = f"---\nname: {name}\n" + (f'title: "{title}"\n' if title else "") + "description: x\n---\n"
    (d / "SKILL.md").write_text(fm + body, encoding="utf-8")
    if meta:
        (d / "proposal_meta.json").write_text("{}", encoding="utf-8")
    for k, v in (extra or {}).items():
        (d / k).parent.mkdir(parents=True, exist_ok=True)
        (d / k).write_text(v, encoding="utf-8")
    if mtime:
        os.utime(d / "SKILL.md", (mtime, mtime))


def _roots(tmp_path):
    return tmp_path / "catfish" / "skills", tmp_path / "hermes" / "skills", tmp_path / "bk"


def test_hermes那份较新_内容合进来_保留中文名_多的那份移走(tmp_path):
    c, h, bk = _roots(tmp_path)
    _skill(c / "personal" / "video-sum", "video-sum", "旧步骤\n", title="视频摘要", meta=True, mtime=1_000)
    _skill(h / "video-sum", "video-sum", "新步骤\n", meta=True, mtime=2_000, extra={"references/a.md": "参考"})
    out = skill_dedup.merge_duplicates(c, h, bk)
    assert [o["name"] for o in out] == ["video-sum"] and out[0]["kept"] == "hermes"
    text = (c / "personal" / "video-sum" / "SKILL.md").read_text(encoding="utf-8")
    assert "新步骤" in text and 'title: "视频摘要"' in text
    assert text.index("name:") < text.index("title:") < text.index("description:")
    assert (c / "personal" / "video-sum" / "references" / "a.md").read_text(encoding="utf-8") == "参考"
    assert not (h / "video-sum").exists()
    assert (bk.glob("*/video-sum/SKILL.md").__next__()).read_text(encoding="utf-8").endswith("新步骤\n")


def test_技能页那份较新_留它_多的那份也移走(tmp_path):
    c, h, bk = _roots(tmp_path)
    _skill(c / "department" / "eis", "eis", "员工改过\n", title="EIS", mtime=3_000)
    _skill(h / "eis", "eis", "老复制\n", meta=True, mtime=1_000)
    out = skill_dedup.merge_duplicates(c, h, bk)
    assert out[0]["kept"] == "catfish"
    assert "员工改过" in (c / "department" / "eis" / "SKILL.md").read_text(encoding="utf-8")
    assert not (h / "eis").exists()


def test_hermes里自建的同名技能不碰(tmp_path):
    c, h, bk = _roots(tmp_path)
    _skill(c / "personal" / "weekly", "weekly", "a\n")
    _skill(h / "weekly", "weekly", "小鲶自己建的\n")  # 没有 proposal_meta.json
    assert skill_dedup.merge_duplicates(c, h, bk) == []
    assert (h / "weekly" / "SKILL.md").exists()


def test_没有重复_什么都不做_跑两遍也一样(tmp_path):
    c, h, bk = _roots(tmp_path)
    _skill(c / "personal" / "only", "only", "a\n")
    _skill(h / "other", "other", "b\n", meta=True)
    assert skill_dedup.merge_duplicates(c, h, bk) == []
    assert skill_dedup.merge_duplicates(c, h, bk) == []
    assert not bk.exists()


def test_目录不在_不报错(tmp_path):
    c, h, bk = _roots(tmp_path)
    assert skill_dedup.merge_duplicates(c, h, bk) == []
