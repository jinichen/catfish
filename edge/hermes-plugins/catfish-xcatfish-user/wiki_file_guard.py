"""知识库页只能走 catfish_wiki_update / create 改, 不许用代码、终端、write_file、patch 直接写文件 (12/26, 1.3.52)。

# 为什么

12/26 小鲶核对进度时, 两页走了 catfish_wiki_update (改前有备份), 另外两页是
`open(p, "w").write(t)` 直接写的: 没有备份、没过关系和属性检查, 改错了找不回来。
正规工具原来只能整篇覆写, 小改动不划算, 它自己的技能里就写着「改两行用 patch 直改」。
所以同一版给 catfish_wiki_update 加了 edits (只给要换的几段), 再把直接写文件拦住。

# 判什么 (hermes pre_tool_call 钩子)

只看**往哪写**, 不看代码里提没提到知识库 —— 「读知识库页 → 算出新内容 → 存到临时文件 → catfish_wiki_update(content_file)」
是正常用法, 不能拦。所以代码用 ast 把写入目标的路径推出来 (变量、拼接、os.path.join、Path / 、for 循环变量),
落在 .catfish/wiki/entities 或 concepts 里才拦。推不出来的放行; 删除另有审批 (destructive_code.py)。
execute_code 的变量跨次保留 (上一次写 `WP = 页`, 这一次直接 `open(WP, "w")`), 所以按会话记住上几次的变量。
钩子自己出错放行 (跟 journal_guard 一样)。
"""
from __future__ import annotations

import ast
import re
import warnings
from collections import OrderedDict
from typing import Any

_PAGE = re.compile(r"\.catfish[/\\]+wiki[/\\]+(?:entities|concepts|\*|\0)|(?:^|[/\\\0 '\"=])wiki[/\\]+(?:entities|concepts)(?:[/\\\0]|$)")
_WRITE_MODES = re.compile(r"[wax+]")
_DEST_SECOND = {"copy", "copy2", "copyfile", "move", "rename", "replace"}   # 第二个参数是写到哪
_SH_PAGE = r"[^\s;|&<>]*wiki/(?:entities|concepts)/[^\s;|&<>]*"
_SH_WRITE = re.compile(
    rf""">>?\s*["']?{_SH_PAGE}"""
    rf"""|\bsed\s+(?:-[a-zA-Z]*i|--in-place)[^\n;|&]*{_SH_PAGE}"""
    rf"""|\bperl\s+-[a-zA-Z]*i[^\n;|&]*{_SH_PAGE}"""
    rf"""|\btee\s+(?:-a\s+)?["']?{_SH_PAGE}"""
    rf"""|\b(?:cp|mv|install)\s+[^\n;|&]*\s["']?{_SH_PAGE}["']?\s*(?:$|[\n;|&])""",
)
_INLINE_PY = re.compile(r"python[\d.]*\s+(?:-\w+\s+)*-c\s+(\"(?:[^\"\\]|\\.)*\"|'[^']*')|<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)\n\s*\2\b", re.S)

BLOCK_MESSAGE = (
    "⛔ 知识库的页不能用代码 / 终端 / write_file / patch 直接写: 那样没有备份, 改错了找不回来。这一次没有改任何东西。\n"
    "· 改几句话: catfish_wiki_update, 传 rel_path + edits=[{old: 页里的原文, new: 换成什么}], 不用整篇传; "
    "没动关系时「待确认」状态不会变。\n"
    "· 大改: 新内容先存成临时文件, 再 catfish_wiki_update 传 rel_path + content_file。只改属性用 props。\n"
    "· 新建: catfish_wiki_create。\n"
    "· 多页要改就一页调一次。读知识库文件不受影响。"
)


class _Paths(ast.NodeVisitor):
    """把写入目标推成字符串 (不知道的部分记成 \\0)。"""

    def __init__(self, known: dict[str, set[str]] | None = None) -> None:
        self.vars: dict[str, set[str]] = dict(known or {})
        self.hit = False

    def text(self, node: ast.AST | None, depth: int = 0) -> set[str]:
        if node is None or depth > 12:
            return {"\0"}
        d = depth + 1
        if isinstance(node, ast.Constant):
            return {node.value} if isinstance(node.value, str) else {"\0"}
        if isinstance(node, ast.Name):
            return self.vars.get(node.id) or {"\0"}
        if isinstance(node, ast.JoinedStr):
            return self._cat([self.text(v.value if isinstance(v, ast.FormattedValue) else v, d) for v in node.values], "")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self._cat([self.text(node.left, d), self.text(node.right, d)], "")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self._cat([self.text(node.left, d), self.text(node.right, d)], "/")
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return self._union([self.text(e, d) for e in node.elts])
        if isinstance(node, ast.Dict):
            return self._union([self.text(e, d) for e in [*node.keys, *node.values] if e is not None])
        if isinstance(node, ast.IfExp):
            return self.text(node.body, d) | self.text(node.orelse, d)
        if isinstance(node, (ast.Subscript, ast.Starred)):
            return self.text(node.value, d)
        if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            for g in node.generators:
                self._bind(g.target, self.text(g.iter, d))
            return self.text(node.elt, d)
        if isinstance(node, ast.Attribute):
            return {"\0"} if node.attr in ("name", "stem", "suffix") else self.text(node.value, d)
        if isinstance(node, ast.Call):
            return self._call(node, d)
        return {"\0"}

    def _call(self, node: ast.Call, d: int) -> set[str]:
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        args = [self.text(a, d) for a in node.args]
        if name in ("join", "Path", "PurePath") and args:
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Constant):   # "".join(...) 是拼文字, 不是路径
                return {"\0"}
            return self._cat(args, "/")
        if name == "home":
            return {"\0"}
        if name in ("joinpath", "glob", "rglob", "with_name", "with_suffix") and isinstance(f, ast.Attribute):
            if isinstance(f.value, ast.Name) and f.value.id == "glob":
                return self._union(args)
            return self._cat([self.text(f.value, d), *args], "/")
        if name in ("read", "read_text", "basename", "read_bytes", "loads", "load"):
            return {"\0"}
        if name in ("resolve", "expanduser", "absolute", "replace", "strip", "format", "items", "keys", "values") and isinstance(f, ast.Attribute):
            if isinstance(f.value, ast.Attribute) or isinstance(f.value, ast.Name) and f.value.id == "os":
                return self._union(args)
            return self.text(f.value, d)
        return self._union(args) if args else {"\0"}

    @staticmethod
    def _cat(parts: list[set[str]], sep: str) -> set[str]:
        out = {""}
        for i, p in enumerate(parts):
            out = {(a + (sep if i else "") + b) for a in out for b in p}
            if len(out) > 60:
                out = set(sorted(out, key=lambda s: "wiki" not in s)[:60])
        return out

    @staticmethod
    def _union(parts: list[set[str]]) -> set[str]:
        return set().union(*parts) if parts else {"\0"}

    def _bind(self, target: ast.AST, val: set[str]) -> None:
        if isinstance(target, ast.Name):
            self.vars[target.id] = val
        elif isinstance(target, (ast.Tuple, ast.List)):
            for t in target.elts:
                self._bind(t, val)

    def _target(self, node: ast.AST | None) -> None:
        if any(_PAGE.search(t) for t in self.text(node)):
            self.hit = True

    def visit_Assign(self, node: ast.Assign) -> None:
        self.generic_visit(node)
        for t in node.targets:
            if isinstance(t, (ast.Tuple, ast.List)) and isinstance(node.value, (ast.Tuple, ast.List)) and len(t.elts) == len(node.value.elts):
                for a, b in zip(t.elts, node.value.elts):
                    self._bind(a, self.text(b))
            else:
                self._bind(t, self.text(node.value))

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.generic_visit(node)
        if node.value is not None:
            self._bind(node.target, self.text(node.value))

    def visit_For(self, node: ast.For) -> None:
        self._bind(node.target, self.text(node.iter))
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._funcs = getattr(self, "_funcs", {})
        self._funcs[node.name] = node
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        f = node.func
        attr = f.attr if isinstance(f, ast.Attribute) else ""
        name = f.id if isinstance(f, ast.Name) else attr
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        fn = getattr(self, "_funcs", {}).get(name) if isinstance(f, ast.Name) else None
        if fn is not None and not getattr(self, "_busy", False):   # 自己写的小函数 (def save(p, t): open(p,'w')…): 带着实参再走一遍
            saved, self._busy = dict(self.vars), True
            for a, v in [*zip(fn.args.args, node.args), *((a, kw[a.arg]) for a in fn.args.args if a.arg in kw)]:
                self.vars[a.arg] = self.text(v)
            for stmt in fn.body:
                self.visit(stmt)
            self.vars, self._busy = saved, False
        if name == "open":
            path_open = attr and not (isinstance(f.value, ast.Name) and f.value.id in ("io", "os", "codecs"))
            pos = 0 if path_open else 1
            mode = kw.get("mode") or (node.args[pos] if len(node.args) > pos else None)
            if any(_WRITE_MODES.search(m) for m in self.text(mode) if m != "\0") if mode is not None else False:
                self._target(f.value if path_open else (node.args[0] if node.args else kw.get("file")))
        elif attr in ("write_text", "write_bytes"):
            self._target(f.value)
        elif attr in _DEST_SECOND and isinstance(f.value, ast.Name) and f.value.id in ("os", "shutil"):
            self._target(node.args[1] if len(node.args) > 1 else kw.get("dst"))
        elif attr in ("rename", "replace") and len(node.args) == 1:   # Path(tmp).replace(page)
            self._target(node.args[0])
        elif name in ("write_file", "patch"):                          # hermes 在代码里给的同名工具
            self._target(node.args[0] if node.args else kw.get("path") or kw.get("file_path"))
        elif name in ("terminal", "system", "run", "Popen", "check_call", "check_output", "call"):
            for a in [*node.args[:1], *([kw["command"]] if "command" in kw else [])]:
                parts = [" ".join(sorted(self.text(e))) for e in a.elts] if isinstance(a, (ast.List, ast.Tuple)) else []
                for cmd in ([" ".join(parts)] if parts else self.text(a)):
                    if _shell_writes(cmd):
                        self.hit = True
        self.generic_visit(node)


#: 会话 → 上几次代码留下的变量 (只记推得出文字的)
_SESSION_VARS: OrderedDict[str, dict[str, set[str]]] = OrderedDict()
_SESSIONS_KEPT = 40


def _code_writes(code: str, session: str = "") -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")   # 小鲶的代码里常有 "\\d" 这类转义警告, 别打到网关日志里
            tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    v = _Paths(_SESSION_VARS.get(session) if session else None)
    v.visit(tree)
    if session and not v.hit:
        _SESSION_VARS[session] = {k: t for k, t in v.vars.items() if any("wiki" in x and len(x) < 500 for x in t)}
        _SESSION_VARS.move_to_end(session)
        while len(_SESSION_VARS) > _SESSIONS_KEPT:
            _SESSION_VARS.popitem(last=False)
    return v.hit


def _shell_writes(cmd: str) -> bool:
    if _SH_WRITE.search(cmd):
        return True
    for m in _INLINE_PY.finditer(cmd):
        code = m.group(3) if m.group(3) is not None else m.group(1)[1:-1].replace('\\"', '"')
        if _code_writes(code):
            return True
    return False


def blocks(tool_name: str, args: Any, session: str = "") -> bool:
    if not isinstance(args, dict):
        return False
    if tool_name == "execute_code":
        return _code_writes(str(args.get("code") or ""), session)
    if tool_name == "terminal":
        return _shell_writes(str(args.get("command") or ""))
    if tool_name in ("write_file", "patch"):
        if _PAGE.search(str(args.get("path") or args.get("file_path") or "")):
            return True
        # 多文件补丁: 路径写在补丁正文的「*** Update File: …」里
        return any(_PAGE.search(ln) for ln in str(args.get("patch") or "").splitlines() if ln.startswith("*** "))
    return False


def wiki_file_guard_hook(*, tool_name: str = "", args: Any = None, task_id: str = "", session_id: str = "", **_: Any) -> dict[str, str] | None:
    """hermes pre_tool_call 钩子。出错放行。"""
    try:
        if blocks(tool_name, args, session_id or task_id):
            return {"action": "block", "message": BLOCK_MESSAGE}
    except Exception:  # noqa: BLE001
        return None
    return None


__all__ = ["wiki_file_guard_hook", "blocks", "BLOCK_MESSAGE"]
