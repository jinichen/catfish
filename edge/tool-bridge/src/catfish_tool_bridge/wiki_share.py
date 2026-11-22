"""分享到部门之前: 这一页发出去是什么样、来源和关系同事那边能不能看到 (11/09)。

# 为什么有这个

11/09 林舟看「市场部」这页: 正文就一句话, 有价值的东西在来源 `raw/sources/…示例科技组织架构20260423` 里;
关系指向「示例科技有限公司」等别的条目。分享只发这一个 md:
  · 来源是发布人电脑上的路径 —— 同事那边点不开, 也不知道找谁要
  · 对话 / 日志来源 (journal: / session:) 更是只在发布人的对话记录里
  · 关系只存名字, 同事那边按名字在**他自己的**知识库里找: 没有就是死链, 恰好同名就连到他那条上 (内容可能完全不同)

# 这里做三件事

1. plan(): 分享对话框的数据 —— 这一页改写后的样子、每条来源 (能不能把原件一起分享)、每条关系
   (同事已经能看到 / 本机有、可以一起分享 / 本机都没有), 以及每一项的内容扫描结果 (凭据拒发、其余警告)。
   一次算好, 员工发之前就看到全部警告, 不用发一次被拦一次。
2. rewrite_for_share(): 发出去那份的改写 (本机文件不动)。来源路径换成人话; 原件一起分享了的换成
   [[原件 · 名称]] 链接, 同事装了就能点开。
3. 原件作为单独一页分享: 标题「原件 · 名称」, 一份原件被好几页引用时只发一次 (wiki_publish 里处理)。

关系本身不改写: 同事那边解析时优先找同一个发布人分享的同名页 (Companion wikiResolve), 不会串到他自己的同名条目上。
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("catfish.tool_bridge.wiki_share")

RAW_PREFIX = "raw/sources/"
SOURCE_TITLE_PREFIX = "原件 · "
#: 原件当一页发, 跟知识页同一个上限 (中央 1MB)
MAX_SOURCE_BYTES = 1024 * 1024
_TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".csv"}
_CONVERSATION = re.compile(r"^(journal:|session:|employee_journal$)")
_BODY_RAW = re.compile(r"raw/sources/[^\s\)\]\"'，。、；;,|]+")
_BODY_CONV = re.compile(r"\b(?:journal|session):[0-9A-Za-z_\-:]+")
# 11/12 林舟「部门知识库」: 原件页开头是小鲶入库时自己写的说明 ——「SOURCE_PATH: /Users/<名>/Downloads/材料库/…」
# 「METHOD: python-pptx …」, 原样发出去, 全部门都看到发布人电脑上的目录。发出去那份去掉这些说明行,
# 正文里别处出现的本机绝对路径只留文件名。本机文件不动。
_META_LINE = re.compile(r"^\s*(?:SOURCE_PATH|SOURCE_FILE|KEPT_PATH|kept_path|METHOD|EXTRACT(?:ED)?_(?:BY|WITH))\s*[:：].*$\n?", re.M)
_UPLOAD_HEAD = re.compile(r"\A\s*#\s*Upload:\s*[^\n]*\n+")
_LOCAL_PATH = re.compile(
    r"(?:~|/Users/[^/\s]+|/home/[^/\s]+|[A-Za-z]:\\Users\\[^\\\s]+)[/\\]"
    # 文件名里常有空格 (「工作汇报（王总） -v1.65.pptx」): 先按「到扩展名为止」最短匹配; 没有扩展名 (目录) 就到空白为止
    r"(?:(?:(?!://)[^\n\"'`<>|;；，。、])*?\.[A-Za-z0-9]{1,8}(?=$|[\s，。；;、）)\]\"'`])|[^\s\"'`<>|，。；;、）)\]]+)",
    re.M,
)


def scrub_local(body: str) -> str:
    """发出去那份去掉本机信息: 原件头上的「# Upload: 文件名」、SOURCE_PATH / METHOD 这类说明行、本机绝对路径 (只留文件名)。"""
    body = _UPLOAD_HEAD.sub("", body)
    body = _META_LINE.sub("", body)

    def keep_name(m: re.Match[str]) -> str:
        name = re.split(r"[/\\]", m.group(0).rstrip("/\\ "))[-1].strip()
        return f"「{name}」" if name else "「本机文件」"

    return _LOCAL_PATH.sub(keep_name, body).lstrip("\n")


def _home() -> Path:
    from .wiki_files import _catfish_home  # noqa: PLC0415
    return _catfish_home()


# ── 来源 ──────────────────────────────────────────────────────


def source_kind(ref: str) -> str:
    r = ref.strip().strip("\"'")
    if r.startswith(RAW_PREFIX):
        return "raw"
    if _CONVERSATION.match(r):
        return "conversation"
    if r == "manual":
        return "manual"
    return "other"


def source_name(ref: str) -> str:
    """raw/sources/1783325598-示例科技组织架构20260423(.md) → 示例科技组织架构20260423"""
    base = ref.strip().strip("\"'").replace("\\", "/").split("/")[-1]
    base = re.sub(r"\.(md|markdown|txt|csv)$", "", base, flags=re.I)
    return re.sub(r"^\d{9,}[_-]", "", base) or base


def source_doc_title(ref: str) -> str:
    return f"{SOURCE_TITLE_PREFIX}{source_name(ref)}"


def source_key(ref: str) -> str:
    """原件的规范引用 (不带扩展名差异): raw/sources/<文件名去 .md>"""
    r = ref.strip().strip("\"'").replace("\\", "/")
    return re.sub(r"\.(md|markdown)$", "", r, flags=re.I)


def source_path(ref: str) -> Path | None:
    """原件在本机哪 (只认 ~/.catfish/wiki/raw/sources/ 下的文本文件); 不在 / 不是文本返 None"""
    r = ref.strip().strip("\"'").replace("\\", "/")
    if not r.startswith(RAW_PREFIX) or ".." in r:
        return None
    root = (_home() / "wiki" / "raw" / "sources").resolve()
    rel = r[len(RAW_PREFIX):]
    for cand in (rel, f"{rel}.md"):
        p = (root / cand).resolve()
        try:
            p.relative_to(root)
        except ValueError:
            return None
        if p.is_file() and p.suffix.lower() in _TEXT_SUFFIXES:
            return p
    return None


def source_publish_path(ref: str) -> str:
    """原件当一页发时的 wiki_rel_path (发布记录按它记 file_id, 再发是更新同一页)"""
    p = source_path(ref)
    name = p.name if p else f"{source_key(ref).split('/')[-1]}.md"
    return f"{RAW_PREFIX}{name}"


def _label(ref: str, attached: set[str]) -> str:
    kind = source_kind(ref)
    if kind == "raw":
        if source_key(ref) in attached:
            return source_doc_title(ref)
        return f"原件「{source_name(ref)}」(在发布人那里, 没随这页分享)"
    if kind == "conversation":
        return "发布人的对话记录 (没随这页分享)"
    return ref.strip().strip("\"'")


# ── 改写发出去那份 ─────────────────────────────────────────────


def _replace_sources_field(fm: str, new_values: list[str]) -> str:
    """frontmatter 里的 sources (一行 [..] 或多行 - x) 换成 new_values, 其余行一字不动"""
    lines = fm.split("\n")
    out: list[str] = []
    i = 0
    replaced = False
    while i < len(lines):
        ln = lines[i]
        if not replaced and re.match(r"^sources\s*:", ln):
            replaced = True
            i += 1
            # 多行写法: 后面缩进的 - 项都属于它
            while i < len(lines) and re.match(r"^\s+-\s", lines[i]):
                i += 1
            out.append("sources: [" + ", ".join(json.dumps(v, ensure_ascii=False) for v in new_values) + "]")
            continue
        out.append(ln)
        i += 1
    return "\n".join(out)


def source_refs(fm: str) -> list[str]:
    """frontmatter 的 sources: 一行 [..] (wiki_files._parse_list 那种) 或多行 - x 都认。
    多行写法 Companion 读不出来, 但发出去的头部里一样会带着本机路径, 所以这里也要认。"""
    from .wiki_files import _parse_list  # noqa: PLC0415
    refs = _parse_list(fm, "sources")
    if refs:
        return refs
    lines = fm.split("\n")
    for i, ln in enumerate(lines):
        if re.match(r"^sources\s*:\s*$", ln):
            out = []
            for nxt in lines[i + 1:]:
                m = re.match(r"^\s+-\s+(.*)$", nxt)
                if not m:
                    break
                v = m.group(1).strip().strip("\"'")
                if v:
                    out.append(v)
            return out
    return []


def rewrite_for_share(fm: str, body: str, attached: set[str] | None = None) -> tuple[str, str]:
    """发出去那份: 来源换成人话 / 原件链接, 正文里的本机路径和对话编号同样处理。本机文件不动。
    attached: 一起分享了的原件 (source_key)。"""
    attached = attached or set()
    refs = source_refs(fm)
    new_fm = _replace_sources_field(fm, [_label(r, attached) for r in refs]) if refs else fm

    def raw_sub(m: re.Match[str]) -> str:
        ref = m.group(0)
        if source_key(ref) in attached:
            return f"[[{source_doc_title(ref)}]]"
        return f"原件「{source_name(ref)}」(在发布人那里, 没随这页分享)"

    new_body = _BODY_RAW.sub(raw_sub, body)
    new_body = _BODY_CONV.sub("发布人的对话记录", new_body)
    return new_fm, scrub_local(new_body)


# ── 扫描 (跟 wiki_publish 同一套) ──────────────────────────────


def scan(name: str, text: str) -> dict[str, Any]:
    """{blocked: 拒发原因 | None, warnings: [...]} —— 凭据拒发, 个人信息 / 内网地址 / 自配敏感词警告"""
    from . import wiki_publish  # noqa: PLC0415
    leaks, warnings = wiki_publish.scan_text(name, text)
    blocked = ("含疑似凭据 (密码 / 密钥 / 私钥), 不能分享: " + "; ".join(leaks)) if leaks else None
    return {"blocked": blocked, "warnings": warnings}


# ── 中央上已经有哪些 (同事能看到的) ─────────────────────────────


def _norm(s: str) -> str:
    return re.sub(r"[\s\-_·・.,，。:：()（）「」\"'【】\[\]]", "", (s or "").lower())


def hub_docs() -> list[dict[str, Any]] | None:
    """我能看到的知识库条目 (本部门的 + 别的部门全公司可见的)。拿不到 (没登录 / 中央连不上) 返 None。"""
    import httpx  # noqa: PLC0415

    from . import wiki_publish  # noqa: PLC0415
    token = wiki_publish._read_id_token()
    if not token:
        return None
    try:
        with httpx.Client(timeout=10.0) as client:
            r = client.get(f"{wiki_publish.GATEWAY_URL}/v1/wiki/documents?include_stale=false",
                           headers={"Authorization": f"Bearer {token}"})
        if r.status_code != 200:
            return None
        docs = r.json().get("documents") or []
    except Exception as e:  # noqa: BLE001
        logger.info("读部门知识库列表失败 (按「不知道」处理): %s", e)
        return None
    return [d for d in docs if not d.get("stale_after_unpublish") and d.get("review_status") != "withdrawn"]


def hub_titles(docs: list[dict[str, Any]] | None = None) -> set[str] | None:
    """我能看到的知识库页标题 (归一化) —— 跟我同部门的同事看到的是同一批。"""
    docs = hub_docs() if docs is None else docs
    return None if docs is None else {_norm(str(d.get("title") or "")) for d in docs}


def company_titles(docs: list[dict[str, Any]] | None) -> set[str] | None:
    """11/09 全公司可见 (管理员已通过) 的页标题 —— 分享到全公司时, 只有这些别的部门点得开。"""
    return None if docs is None else {_norm(str(d.get("title") or "")) for d in docs if d.get("visible_to") == "company"}


# ── 分享对话框的数据 ───────────────────────────────────────────


def _resolve_local(name: str, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """按标题 / 别名唯一命中本机条目 (多个命中不猜)"""
    n = _norm(name)
    if not n:
        return None
    hits = [it for it in items if _norm(it["title"]) == n or any(_norm(a) == n for a in it.get("aliases") or [])]
    return hits[0] if len(hits) == 1 else None


def plan(params: dict[str, Any]) -> dict[str, Any]:
    from . import wiki_publish  # noqa: PLC0415
    from .wiki_files import _merge_related_with_body, _parse_related, list_wiki_files  # noqa: PLC0415

    rel_path = str(params.get("wiki_rel_path") or "").strip()
    if not rel_path.startswith("wiki/") or ".." in rel_path:
        return {"ok": False, "error": f"wiki_rel_path 不合法: {rel_path!r}"}
    path = (_home() / rel_path)
    if not path.is_file():
        return {"ok": False, "error": f"知识页不存在: {rel_path}"}
    text = path.read_text(encoding="utf-8")
    fm, body = wiki_publish._parse_frontmatter(text)
    title = wiki_publish._extract_field(fm, "title") or path.stem
    if wiki_publish._extract_field(fm, "entity_type") == "customer":
        return {"ok": False, "error": "客户档案只存在你本机, 不能整页分享到部门 (里面有客户原话)。"
                                      "要让主管看到进展, 用 设置 →「🤝 销售跟进」→「发布给主管」, 只发阶段 / 金额 / 下一步。"}
    attached = {source_key(r) for r in (params.get("attach_sources") or []) if isinstance(r, str)}

    published = wiki_publish._load_publish_state()
    docs = hub_docs()
    on_hub = hub_titles(docs)
    on_company = company_titles(docs)
    items = list_wiki_files(limit=100000).get("items", [])

    # 来源: 原件能不能一起分享 (本机有、是文本、不超 1MB), 已经分享过没有
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ref in source_refs(fm):
        kind = source_kind(ref)
        key = source_key(ref) if kind == "raw" else ref
        if key in seen:
            continue
        seen.add(key)
        entry: dict[str, Any] = {"ref": ref, "kind": kind, "label": _label(ref, set())}
        if kind == "raw":
            p = source_path(ref)
            size = p.stat().st_size if p else 0
            entry.update(
                key=key,
                title=source_doc_title(ref),
                publish_path=source_publish_path(ref),
                size_bytes=size,
                attachable=bool(p) and size <= MAX_SOURCE_BYTES,
                reason=None if p and size <= MAX_SOURCE_BYTES else ("原件超过 1MB" if p else "本机找不到原件或不是文本"),
                shared=source_publish_path(ref) in published
                or (on_hub is not None and _norm(source_doc_title(ref)) in on_hub),
                # 11/09 全公司: 别的部门也点得开; mine = 我发过 (发到全公司时可以带着一起改成全公司)
                shared_company=on_company is not None and _norm(source_doc_title(ref)) in on_company,
                mine=source_publish_path(ref) in published,
                scan=scan(p.name, p.read_text(encoding="utf-8", errors="replace")) if p and size <= MAX_SOURCE_BYTES else None,
            )
        sources.append(entry)

    def page_status(entry: dict[str, Any], local_path: str, local_title: str, name: str) -> dict[str, Any]:
        """本机有这一页: 同事能看到 (发过 / 部门里有同名的) 还是可以一起分享; 客户档案不能分享。"""
        mine = local_path in published
        shared = mine or (on_hub is not None and (_norm(name) in on_hub or _norm(local_title) in on_hub))
        entry.update(status="shared" if shared else "local", rel_path=local_path, title=local_title, mine=mine,
                     company=on_company is not None and (_norm(name) in on_company or _norm(local_title) in on_company))
        if not shared or (mine and not entry["company"]):
            # 没发过的要扫; 我发过但只在部门里的, 分享到全公司时可以一起重发, 也要扫
            ltext = (_home() / local_path).read_text(encoding="utf-8", errors="replace")
            lfm, _ = wiki_publish._parse_frontmatter(ltext)
            if wiki_publish._extract_field(lfm, "entity_type") == "customer":
                entry.update(status="private", reason="客户档案只存在你本机, 不能分享到部门")
            else:
                entry["scan"] = scan(Path(local_path).name, ltext)
        return entry

    # 关系: 同事能看到 (已在部门知识库) / 本机有、可以一起分享 / 本机都没有
    relations: list[dict[str, Any]] = []
    for r in _merge_related_with_body(_parse_related(fm), body):
        name = str(r["name"])
        if name.startswith(SOURCE_TITLE_PREFIX):
            continue
        local = _resolve_local(name, items)
        entry = {"name": name, "rel": r.get("rel")}
        if local and local["rel_path"] != rel_path:
            page_status(entry, local["rel_path"], local["title"], name)
        elif local:
            continue  # 指向自己
        else:
            entry["status"] = "shared" if on_hub is not None and _norm(name) in on_hub else "missing"
            entry["company"] = on_company is not None and _norm(name) in on_company
        relations.append(entry)

    # 11/23 林舟「知识库在分享关系有同时分享出去吗」: 写在别的条目上、指向这一页的关系 (例「示例科技 持有 本条」)
    # 只存在那一页里 —— 那一页不一起分享, 同事就看不到这条关系。从关系图里找 (正文里「提及」的不算关系), 跟上面一样可以勾一起分享。
    from . import wiki_relations  # noqa: PLC0415
    out_paths = {r.get("rel_path") for r in relations if r.get("rel_path")}
    incoming: list[dict[str, Any]] = []
    seen_in: set[str] = set()
    for x in (wiki_relations.relations_of(_home(), rel_path) or {}).get("in") or []:
        src = str(x.get("rel_path") or "")
        if (x.get("rel") == "提及" or not src.startswith("wiki/") or src == rel_path
                or src in out_paths or src in seen_in or not (_home() / src).is_file()):
            continue
        seen_in.add(src)
        src_title = str(x.get("source") or Path(src).stem)
        incoming.append(page_status({"name": src_title, "rel": x.get("rel")}, src, src_title, src_title))

    new_fm, new_body = rewrite_for_share(fm, body, attached)
    from .wiki_files import _parse_field, _parse_list  # noqa: PLC0415
    # 11/09: 预览按知识页的样子显示 (头部字段一条条列, 正文渲染), 不给员工看 YAML; 解析口径跟知识页同一套
    fields = {
        "title": _parse_field(new_fm, "title") or title,
        "entity_type": _parse_field(new_fm, "entity_type") or _parse_field(new_fm, "concept_type"),
        "aliases": _parse_list(new_fm, "aliases"),
        "tags": _parse_list(new_fm, "tags"),
        "related": _parse_related(new_fm),
        "sources": source_refs(new_fm),
        # 从原件里摘的原话 —— 会跟着发出去, 预览里要单独让员工看到
        "evidence": _parse_list(new_fm, "evidence"),
    }
    prev = published.get(rel_path) or {}
    hub_doc = next((d for d in docs or [] if prev.get("file_id") and d.get("file_id") == prev.get("file_id")
                    and d.get("namespace") == prev.get("namespace")), None)
    return {
        "ok": True,
        "title": title,
        "rel_path": rel_path,
        "shared_before": rel_path in published,
        # 11/09 上次分享的范围 (对话框默认选它) + 中央上的全公司审核状态 (待管理员审 / 已全公司可见 / 驳回原因)
        "scope_before": str((hub_doc or {}).get("scope") or prev.get("scope") or "department"),
        "hub_status": {k: hub_doc.get(k) for k in ("scope", "company_status", "company_note", "visible_to")
                       if hub_doc.get(k) is not None} if hub_doc else None,
        "hub_known": on_hub is not None,
        # 11/14: 中央上这一页是哪个 (对话框里「历史版本」用); 没分享过 = None
        "hub_ref": {"namespace": prev["namespace"], "file_id": prev["file_id"]}
        if prev.get("namespace") and prev.get("file_id") else None,
        "scan": scan(path.name, f"---\n{new_fm}\n---\n\n{new_body}"),
        "preview": {"frontmatter_yaml": new_fm, "body_md": new_body, "fields": fields},
        "sources": sources,
        "relations": relations,
        "incoming": incoming,
    }
