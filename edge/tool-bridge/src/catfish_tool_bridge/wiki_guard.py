"""知识库写入把关 (11/08, docs/WIKI-TYPE-SCHEMA.md §下一步 / 林舟「小鲶基于本体的知识库还有什么需要优化」):

以前的毛病: 整页覆写没备份、改了不更新时间 (界面的「过期检查」只看 updated)、并发写最后写的赢、
查重只看名字完全一样 (「云堤」「云堤公司」两页)、关系不按类型定义校验 (人→证书写「包含」也收)、
引用不存在的页只说「待确认」不说缺哪一页。

这里四件事, 工具写入 (catfish_wiki_create / update / 改属性) 和记忆整理挪进知识库都走:
  snapshot()           改之前把整份文件存进 wiki/.history/<页>/<时间>.md, 每页留最近 HISTORY_KEEP 份
  touch_updated()      frontmatter 的 updated 换成今天 (没有就补一行)
  similar_names()      去掉公司后缀 / 标点 / 大小写 / 全角之后一样的已有条目 —— 建页前拦, 更新时提醒
  relation_problems()  按类型定义 (contracts/wiki_type_schema.json 的 relations) 查 rel 用得对不对,
                       以及 related 指向的名字有没有页 (缺的点名)
"""
from __future__ import annotations

import logging
import re
import shutil
import time
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

logger = logging.getLogger("catfish.tool_bridge.wiki_guard")

HISTORY_KEEP = 20
_SUFFIX = re.compile(r"(集团)?(股份)?(有限)?(责任)?公司$|有限公司|股份有限公司|科技公司$|信息科技|信息技术|科技$|公司$")
_STRIP = re.compile(r"[\s\-_·•・.,，。、:：;；()（）\[\]【】「」『』《》<>“”\"'’‘!！?？~～/\\|]+")


# ── 备份 + 更新时间 ───────────────────────────────────────────────

def history_dir(home: Path, rel_path: str) -> Path:
    return home / "wiki" / ".history" / rel_path.replace("\\", "/").removeprefix("wiki/").removesuffix(".md")


def snapshot(home: Path, rel_path: str) -> str | None:
    """写之前把现在这份存一份。返回备份路径 (没有旧文件就 None)。失败不拦写入, 只记日志。"""
    src = home / rel_path
    if not src.is_file():
        return None
    d = history_dir(home, rel_path)
    try:
        d.mkdir(parents=True, exist_ok=True)
        # 秒 + 秒内纳秒: 同一秒内改好几次 (脚本批量改) 也一份不少, 文件名按时间排, 删了旧的也不会重用名字
        dst = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000_000:09d}.md"
        while dst.exists():
            dst = d / f"{dst.stem}x.md"
        shutil.copy2(src, dst)
        olds = sorted(d.glob("*.md"))
        for old in olds[:-HISTORY_KEEP]:
            old.unlink(missing_ok=True)
        return str(dst)
    except OSError as e:
        logger.warning("知识库备份失败 %s: %s", rel_path, e)
        return None


def history(home: Path, rel_path: str) -> list[dict[str, Any]]:
    d = history_dir(home, rel_path)
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.md"), reverse=True):
        try:
            out.append({"path": str(p), "saved_at": p.name[:-3], "bytes": p.stat().st_size})
        except OSError:
            continue
    return out


KEPT_FRONTMATTER_NOTE = ("你传的内容没带 frontmatter (--- 之间的标题 / 类型 / 标签 / 来源), 已保留原来的; "
                         "要改这些字段, 带上改过的 frontmatter 整篇传, 或者只改属性用 props。")


def keep_frontmatter(abs_path: Path, content: str, split) -> tuple[str, bool]:
    """11/09: 整篇覆写时传进来的内容没带 frontmatter、原文件有 → 保留原来的。

    11/02 小鲶换证时只给了正文, 「AAA信用等级证书」的标题 / 类型 / 标签 / 来源全丢, 掉进「未分类」,
    员工在界面上也改不回来。整篇去掉 frontmatter 没有正当理由; 要改字段就带着改过的 frontmatter 传。
    split = wiki_files._split_frontmatter (传进来, 免得循环 import)。"""
    try:
        old_fm, _ = split(abs_path.read_text(encoding="utf-8"))
    except OSError:
        return content, False
    new_fm, new_body = split(content)
    if old_fm.strip() and not new_fm.strip():
        return f"---\n{old_fm.strip()}\n---\n\n{new_body.lstrip()}", True
    return content, False


def canon_related(content: str) -> str:
    """11/09: 整篇覆写时 related 里的关系也按词表归一 (表外 → 兜底「关联」), 跟新建同一个口径。
    以前只有新建过词表, 小鲶整篇覆写写进了「被依据」「涉及」这种表外的词 (11/08「一级建造师持证人员名单」)。
    只改 related 那一行, 没有要改的就原样返回。"""
    from . import wiki_files as wf  # noqa: PLC0415
    fm, _body = wf._split_frontmatter(content)
    rows = fm.splitlines()
    at = next((i for i, r in enumerate(rows) if r.startswith("related:")), -1)
    related = wf._parse_related(fm)
    if at < 0 or not related or not rows[at].rstrip().endswith("]"):
        return content
    new = "related: [" + ", ".join(wf._relation_render(r if r.get("rel") else r["name"]) for r in related) + "]"
    if new == rows[at].rstrip():
        return content
    changed = [r for r in related if r.get("rel") and wf._canonical_relation(str(r["rel"])) != str(r["rel"]).strip()]
    if not changed:
        return content
    return content.replace(rows[at], new, 1)


def touch_updated(content: str, today: str | None = None) -> str:
    """frontmatter 的 updated 换成今天; 没有这一行就补在 created 后面 (没 created 就补在 title 后面)。没 frontmatter 原样返回。"""
    from .wiki_files import _split_frontmatter  # noqa: PLC0415
    fm, _body = _split_frontmatter(content)
    if not fm:
        return content
    today = today or date.today().isoformat()
    rows = fm.splitlines()
    for i, row in enumerate(rows):
        if row.startswith("updated:"):
            if row.strip() == f"updated: {today}":
                return content
            rows[i] = f"updated: {today}"
            break
    else:
        anchor = next((i for i, r in enumerate(rows) if r.startswith("created:")), None)
        if anchor is None:
            anchor = next((i for i, r in enumerate(rows) if r.startswith("title:")), len(rows) - 1)
        rows.insert(anchor + 1, f"updated: {today}")
    return content.replace(fm, "\n".join(rows), 1)


# ── 相似名 ───────────────────────────────────────────────────────

def normalize_name(name: str) -> str:
    s = unicodedata.normalize("NFKC", name or "").strip().lower()
    s = _STRIP.sub("", s)
    s = _SUFFIX.sub("", s)
    return s or unicodedata.normalize("NFKC", name or "").strip().lower()


_GENERIC_TAIL = frozenset({"平台", "机制", "系统", "项目", "专项", "方案", "办法", "制度", "规范", "流程", "中心", "部", "部门", "处", "组", "室"})


def _subsequence(short: str, long: str) -> bool:
    it = iter(long)
    return all(c in it for c in short)


def names_alike(a: str, b: str) -> bool:
    """「像」的定义 (跟界面 wikiRelationshipTasks.namesAlike 同一条): 归一后一样 (云堤 / 云堤公司),
    或者短的是长的子序列且长度不少于长的一半 (人力部 / 人力资源部; 「北京分公司」对「示例科技北京公司…福州分公司」就不算)。"""
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) < 3 or len(short) * 2 < len(long) or short == long or not _subsequence(short, long):
        return False
    # 短的是长的开头 (「示例集团」/「示例集团海南公司」「CCRC 资质」/「CCRC 资质…二级」) 多半是上下级 / 母子, 不是同一个;
    # 只有后面多的是「平台 / 机制 / 系统」这类泛称才算 (「墨攻」/「墨攻平台」)
    return not long.startswith(short) or long[len(short):] in _GENERIC_TAIL


def similar_names(title: str, *, exclude: str = "") -> list[dict[str, str]]:
    """跟已有条目的标题 / 别名归一后一样的 (完全一样的归 wiki_names.name_owners 管, 这里管「像」)。"""
    from . import wiki_files  # noqa: PLC0415
    want = normalize_name(title)
    if not want:
        return []
    exact = (title or "").strip().lower()
    out = []
    for item in wiki_files.list_wiki_files(limit=100000).get("items", []):
        if item["rel_path"] == exclude or item["kind"] not in ("entity", "concept"):
            continue
        if (item.get("ontology_status") or "active").lower() in ("rejected", "deprecated"):
            continue
        names = [item["title"], *(item.get("aliases") or [])]
        if any(n.strip().lower() == exact for n in names):
            continue   # 完全一样的另有规则 (那是同一个东西, 直接指过去)
        hit = next((n for n in names if names_alike(n, title)), None)
        if hit:
            out.append({"rel_path": item["rel_path"], "title": item["title"], "matched": hit})
    return out


def similar_message(title: str, hits: list[dict[str, str]]) -> str:
    names = "、".join(f"「{h['title']}」({h['rel_path']})" for h in hits[:3])
    return (f"「{title}」跟已有的 {names} 很像, 多半是同一个东西: 是同一个就用 catfish_wiki_update 改那一条 "
            "(可以把这个写法加进 aliases); 确认是两个不同的东西再带 allow_similar=true 建。")


# ── 关系按类型定义校验 ────────────────────────────────────────────

def _allowed(schema: dict[str, Any], src: str, rel: str, dst: str) -> bool | None:
    """True 允许 / False 不允许 / None 不归类型定义管 (两头有一头没有类型定义, 或 rel 是词表外 / 自定义的)。
    两头都有定义时按定义来: 合法 = src 的定义里有 {rel, to ∋ dst} 或 dst 的定义里有 {rel, from ∋ src}。
    (11/08 按林舟机器上 425 条已有关系把内置定义补齐过, 剩下拦的十来条都是真写错的: 证书隶属项目、公司遵循项目…)"""
    if not src or not dst or src not in schema or dst not in schema:
        return None
    from . import wiki_relations  # noqa: PLC0415
    builtin, _aliases, fallback = wiki_relations._load_relation_vocab()
    if rel == fallback or rel not in builtin:
        return None
    src_rels = [r for r in (schema.get(src) or {}).get("relations") or [] if r.get("rel") == rel and r.get("to")]
    dst_rels = [r for r in (schema.get(dst) or {}).get("relations") or [] if r.get("rel") == rel and r.get("from")]
    return any(dst in r["to"] for r in src_rels) or any(src in r["from"] for r in dst_rels)


def bad_relations(subtype: str, related: list[Any], *, self_title: str = "",
                  rel_path: str = "") -> tuple[list[dict[str, str]], list[str]]:
    """结构化版本: ([{name, rel, why}], 找不到页的名字)。蒸馏那边按它把写错的关系降成「关联」交给人定。
    11/26 加两条 (wiki_constraints): 「最多几个」(人最多隶属一个部门 / 组织, 反向的「包含」一起算) 和不能绕成环
    (隶属 / 替代 / 前置); 只报这次改动造成的, 老数据里已有的不挡。"""
    from . import wiki_constraints, wiki_files, wiki_types  # noqa: PLC0415
    if not related:
        return [], []
    kb = wiki_constraints.KB()
    schema = kb.schema
    src = wiki_types.type_key_of_subtype(subtype or "", schema) or ""
    # 这一页是谁: 给了 rel_path 就按它; 对不上 (蒸馏给的是别的写法 / 老调用方没给) 再按标题认 —— 认错成「新页」
    # 会把它原有的关系再算一遍, 平白多出一个上级。新建撞了已有标题的另有规则拦 (wiki_files「已是 X 的名字」)。
    node = rel_path if rel_path in kb.type else (kb.resolve(self_title) or f"new:{self_title or '本条目'}")
    bad, missing, out = [], [], []
    label = lambda k: (schema.get(k) or {}).get("label") or k or "未分类"  # noqa: E731
    for raw in related:
        name = wiki_files._relation_name(raw)
        rel = (raw.get("rel") if isinstance(raw, dict) else None) or ""
        if not name or name.strip().lower() == (self_title or "").strip().lower():
            continue
        dst = kb.resolve(name)
        if dst is None:
            missing.append(name)
            continue
        dst_type = kb.type.get(dst, "")
        if rel and src and _allowed(schema, src, rel, dst_type) is False:
            ok_rels = sorted({r["rel"] for r in (schema.get(src) or {}).get("relations") or [] if dst_type in (r.get("to") or [])}
                             | {r["rel"] for r in (schema.get(dst_type) or {}).get("relations") or [] if src in (r.get("from") or [])})
            bad.append({"name": name, "rel": rel, "why": f"{label(src)}→{label(dst_type)}「{name}」不能用「{rel}」"
                        + (f", 这两类之间能用: {' / '.join(ok_rels)}" if ok_rels else ", 类型定义里这两类之间没有这种关系")})
            continue
        if rel:
            out.append((wiki_files._canonical_relation(rel), dst, name))
    bad += wiki_constraints.relation_problems(kb, node, src, out)
    return bad, missing


def relation_problems(subtype: str, related: list[Any], *, self_title: str = "",
                      rel_path: str = "") -> tuple[list[str], list[str]]:
    """返回 (不允许的关系的说法, 找不到页的名字)。related 每项 {name, rel} 或裸名字。"""
    bad, missing = bad_relations(subtype, related, self_title=self_title, rel_path=rel_path)
    return [b["why"] for b in bad], missing


def check(params: dict[str, Any]) -> dict[str, Any]:
    """界面保存前的校验 (Companion wiki_guard_check → RPC wiki/guard_check): 新建 / 改关系前先问一声。
    params: {title, subtype, related: [{name, rel}], rel_path? (改已有页时给, 相似名查重跳过自己), new? (true = 新建)}"""
    title = str(params.get("title") or "").strip()
    rel_path = str(params.get("rel_path") or "")
    bad, missing = bad_relations(str(params.get("subtype") or ""), list(params.get("related") or []), self_title=title,
                                 rel_path=rel_path)
    similar = similar_names(title, exclude=rel_path) if title and params.get("new") else []
    return {"ok": not bad, "bad": bad, "missing": missing, "similar": similar,
            "similar_message": similar_message(title, similar) if similar else "",
            "missing_message": missing_message(missing) if missing else ""}


def missing_message(missing: list[str]) -> str:
    names = "、".join(f"「{n}」" for n in missing[:5])
    return (f"related 里的 {names}, 知识库里没有这一页 (标题和别名都没对上): 先用 catfish_wiki_search 找找是不是写法不同, "
            "有就改成那一页的标题; 真没有就先建那一页, 或者先不写这条关系。")
