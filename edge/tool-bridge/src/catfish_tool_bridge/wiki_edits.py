"""知识库页的小改动 (12/26, Companion 1.3.52): 给「原来那段 → 换成什么」, 不用整篇重写。

12/26 查出小鲶绕过 catfish_wiki_update、用代码直接 open(页, "w") 改了两页, 没有备份也没过检查。它这么干有原因:
正规工具只能整篇覆写, 改一行要传几千字, 还会把「待确认」状态重算一遍 —— 它自己的技能里就写着「小改动用 patch 直改」。
所以拦住直接改文件 (hermes 插件 wiki_file_guard.py) 的同时, 正规工具要能小改:

  apply_edits()   每段原文必须在页里**刚好出现一次** (0 次 / 多次都不改, 说清是哪一段), 全部对得上才一起生效
  add_history()   被换掉的原话收进页尾「## 变更历史」, 一个字不丢 (进度更新用, 见 wiki_progress.py)
"""
from __future__ import annotations

import re
from typing import Any

HISTORY_HEAD = "## 变更历史"


def _short(s: str, n: int = 40) -> str:
    one = re.sub(r"\s+", " ", s).strip()
    return one if len(one) <= n else one[:n] + "…"


def apply_edits(content: str, edits: Any) -> tuple[str, str | None]:
    """→ (新内容, 错误)。有一段对不上就整个不改。"""
    if not isinstance(edits, list) or not edits:
        return content, "edits 要给 [{old, new}], 至少一段"
    spans: list[tuple[int, int, str]] = []
    for i, e in enumerate(edits, 1):
        old = e.get("old") if isinstance(e, dict) else None
        new = e.get("new") if isinstance(e, dict) else None
        if not isinstance(old, str) or not old.strip() or not isinstance(new, str):
            return content, f"第 {i} 段缺 old 或 new (old 是页里现有的原文, 照抄)"
        n = content.count(old)
        if n != 1:
            why = "页里找不到这段原文" if n == 0 else f"这段原文在页里出现了 {n} 次, 多抄几个字让它唯一"
            return content, f"第 {i} 段「{_short(old)}」: {why}。整页都没改"
        at = content.index(old)
        spans.append((at, at + len(old), new))
    spans.sort()
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
        return content, "有两段原文互相重叠, 合成一段再改。整页都没改"
    for start, end, new in reversed(spans):
        content = content[:start] + new + content[end:]
    return content, None


def add_history(content: str, day: str, olds: list[str]) -> str:
    """被换掉的原话记进「## 变更历史」(有就接在那一节最前面, 没有就在页尾新建)。"""
    flat = [re.sub(r"\s*\n\s*", " / ", o.strip()) for o in olds]
    rows = [f"- {day} 更新，原来写的：{o}" for o in flat if o]
    if not rows:
        return content
    m = re.search(rf"^{HISTORY_HEAD}[^\n]*\n+", content, re.MULTILINE)
    block = "\n".join(rows) + "\n"
    if m:
        return content[: m.end()] + block + content[m.end():]
    return f"{content.rstrip()}\n\n{HISTORY_HEAD}\n\n{block}"


def history_start(content: str) -> int:
    """「变更历史」那一节从哪开始 (没有就是页尾)。"""
    m = re.search(rf"^{HISTORY_HEAD}", content, re.MULTILINE)
    return m.start() if m else len(content)


def status_untouched(old: str, new: str) -> bool:
    """类型 / 关系没动 → 「待确认」状态照旧, 不重算 (以前改一句话也会把手工定的状态冲掉)。"""
    keys = ("related:", "entity_type:", "concept_type:", "ontology_status:")

    def rows(text: str) -> list[str]:
        head = text.split("\n---", 1)[0]
        return [r.rstrip() for r in head.splitlines() if r.startswith(keys)]
    return rows(old) == rows(new)
