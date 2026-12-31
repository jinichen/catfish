"""读出来的东西 → 可以写表的结构 (纯计算)。

每个数都带「两个模型各读成什么」。读得一样的直接用; 不一样 / 只有一个读到 / 都没读到的进「待确认」,
表里先填建议值并引用待确认那一格 —— 人改那一格, 数量和体积跟着变。
"""
from __future__ import annotations

import re
from collections import Counter

from . import compare as c


class Pending:
    """待确认清单。add 返回这一条的序号 (从 1 开始), 写表时换成单元格引用。"""

    def __init__(self):
        self.items: list[dict] = []

    def add(self, page, where: str, field: str, reads: list, value, why: str, box=None, relook=None) -> dict:
        self.items.append({"page": page, "where": where, "field": field, "reads": reads, "relook": relook or [],
                           "value": value, "why": why, "box": box})
        return {"v": value, "pending": len(self.items)}


def _why(a, b, single: bool) -> str:
    if single:
        return "只有一个模型可用, 没有互相核对"
    if a in (None, "") and b in (None, ""):
        return "两个模型都没读到"
    if a in (None, "") or b in (None, ""):
        return "只有一个模型读到"
    return "两个模型读得不一样"


def _cell(pend: Pending, page, where, field, a, b, single, box, show=None):
    """一格: 一致就是值本身, 不一致登记待确认。show = 给人看的原文 (比较用的是归一后的)。"""
    if not single and a == b and a not in (None, ""):
        return {"v": show if show is not None else a}
    if single and a not in (None, ""):
        return {"v": show if show is not None else a, "unverified": True}
    return pend.add(page, where, field, [a] if single else [a, b], a if a not in (None, "") else b, _why(a, b, single), box)


def _rows_or_none(rows: dict, models: list[str]) -> tuple[list[dict] | None, list[dict] | None, bool]:
    a = rows.get(models[0])
    b = rows.get(models[1]) if len(models) > 1 else None
    if a is None and b is not None:
        a, b = b, None
    return a, b, b is None


def doors(table: dict, models: list[str], page: int, pend: Pending, doubts: list[str]) -> list[dict]:
    def norm(r):
        fl = r.get("floors")
        return {"code": c.code(r.get("code")), "w": c.number(r.get("w")), "h": c.number(r.get("h")),
                "total": c.number(r.get("total")),
                "floors": [c.number(x) or 0 for x in fl] if isinstance(fl, list) else []}
    a, b, single = _rows_or_none(table["rows"], models)
    if a is None:
        return []
    a, b = ([norm(r) for r in x or [] if r.get("code")] for x in (a, b))
    out = []
    pairs = [(r, None) for r in a] if single else c.pair_rows(a, b, lambda r: r["code"], ("w", "h", "total"))
    for x, y in pairs:
        one = x or y
        cells = {"page": page, "code": _cell(pend, page, one["code"], "编号", (x or {}).get("code"), (y or {}).get("code"),
                                             single, table["box"])}
        for f, label in (("w", "洞口宽"), ("h", "洞口高"), ("total", "合计樘数")):
            va, vb = (x or {}).get(f), (y or {}).get(f)
            if (x is None or y is None) and not single:   # 整行只有一个模型读到: 编号那一格已经提示了
                cells[f] = {"v": va if va is not None else vb}
                continue
            cells[f] = _cell(pend, page, one["code"], label, va, vb, single, table["box"])
        out.append(cells)
        fl = one["floors"]
        if sum(fl) and one["total"] is not None and (single or (x and y and x["floors"] == y["floors"])) and sum(fl) != one["total"]:
            doubts.append(f"第 {page} 页门窗表 {one['code']}: 各层加起来 {'+'.join(str(v) for v in fl if v)} = {sum(fl)}, "
                          f"表上合计写 {one['total']}, 图纸自己对不上")
        dm = c.size_from_code(one["code"])
        if dm and one["w"] and one["h"] and (int(one["w"] // 100), int(one["h"] // 100)) != dm:
            doubts.append(f"第 {page} 页门窗表 {one['code']}: 编号像是 {dm[0] * 100}×{dm[1] * 100}, 表上洞口写 {one['w']}×{one['h']}")
    return out


def _by_code(rows: list[dict] | None, norm) -> dict[str, dict]:
    """同一编号读到几遍 (相邻小块重叠) 时留最完整的。"""
    out: dict[str, dict] = {}
    for r in rows or []:
        n = norm(r)
        if n["code"] and (n["code"] not in out or sum(v not in (None, "") for v in n.values())
                          > sum(v not in (None, "") for v in out[n["code"]].values())):
            out[n["code"]] = n
    return out


def spec_rows(rows: dict, models: list[str], page: int, box, norm, fields, pend: Pending, keep=None) -> dict[str, dict]:
    """按编号一行的表 (基础尺寸表 / 柱截面)。fields: [(键, 中文名, 比较用的归一函数)]"""
    a, b, single = _rows_or_none(rows, models)
    if a is None:
        return {}
    da, db = _by_code(a, norm), _by_code(b, norm)
    out = {}
    for cd in list(da) + [k for k in db if k not in da]:
        if keep and not keep(cd):
            continue
        x, y, row = da.get(cd, {}), db.get(cd, {}), {"page": page}
        for f, label, same in fields:
            va, vb = x.get(f), y.get(f)
            if same is not c.rebar and same(va) == same(vb):
                vb = va
            if same is c.rebar:
                row[f] = ({"v": va} if c.rebar(va) == c.rebar(vb) and va else {"v": va or vb or "", "unverified": True} if single or not (va or vb)
                          else _cell(pend, page, cd, label, va, vb, single, box))
            else:
                row[f] = _cell(pend, page, cd, label, va, vb, single, box)
        out[cd] = row
    return out


def _steps(v) -> str:
    return "+".join(str(c.number(p)) for p in str(v or "").replace("+", "/").split("/") if c.number(p) is not None)


def foundation_spec(table, models, page, pend) -> dict[str, dict]:
    def norm(r):
        return {"code": c.code(r.get("code")), "A": c.number(r.get("A")), "B": c.number(r.get("B")),
                "H": _steps(r.get("H")), "r1": r.get("r1"), "r2": r.get("r2")}
    ident = lambda v: v  # noqa: E731
    return spec_rows(table["rows"], models, page, table["box"], norm,
                     [("A", "长", ident), ("B", "宽", ident), ("H", "高", ident), ("r1", "①号底筋", c.rebar), ("r2", "②号底筋", c.rebar)], pend)


def column_spec(rows, models, page, box, pend, seen: set[str]) -> dict[str, dict]:
    def norm(r):
        return {"code": c.code(r.get("code")), "size": c.section(r.get("size")), "main": r.get("main"), "stirrup": r.get("stirrup")}
    ident = lambda v: v  # noqa: E731
    return spec_rows(rows, models, page, box, norm, [("size", "截面", ident)], pend, keep=lambda cd: cd in seen)


def labels(items: list[dict], page: int, kind: str, pend: Pending) -> list[dict]:
    out = []
    for n, i in enumerate(sorted(items, key=lambda i: (i["plan"], round(i["y"], 2), i["x"])), 1):
        row = {"no": n, "page": page, "plan": i["plan"], "x": i["x"], "y": i["y"], "kind": kind}
        if i["status"] == "ok":
            row["code"] = {"v": i["code"]}
        elif i["status"] == "single":
            row["code"] = {"v": i["code"], "unverified": True}
        else:
            a, b = i["reads"]
            row["code"] = pend.add(page, f"{kind} 第 {n} 个", "编号", [a, b], i["code"], _why(a, b, False),
                                   {"at": (i["x"], i["y"])}, i["relook"])
        out.append(row)
    return out


def _clean(v: str) -> str:
    """钢筋符号模型写法不一, 有的是乱码, 显示统一成 Φ (级别以图为准)。"""
    return re.sub(r"[^0-9A-Za-z@/()+;:.,\s×*-]+", "Φ", v).strip()


def beams(read: dict[str, list[dict]], models: list[str], page: int, pend: Pending, aspect: float = 1.414) -> list[dict]:
    """同一张平面图里, 编号 + 跨数是一种梁。同一种读到几遍取多数。"""
    def group(items):
        g: dict[tuple, list[dict]] = {}
        for i in items:
            span = str(i.get("span") or "").strip("()（） ")
            g.setdefault((i["plan"], i["code"], span), []).append(
                {"section": c.section(i.get("section")), "stirrup": str(i.get("stirrup") or ""), "bars": str(i.get("bars") or ""),
                 "x": i["x"], "y": i["y"]})
        out = {}
        for k, rows in g.items():
            most = lambda f, key=lambda v: v: Counter(key(r[f]) for r in rows if r[f]).most_common(1)  # noqa: B023, E731
            sec, st = most("section"), most("stirrup", c.rebar)
            best = next((r for r in rows if st and c.rebar(r["stirrup"]) == st[0][0]), rows[0])
            out[k] = {**best, "section": sec[0][0] if sec else ""}
        for k in [k for k in out if not k[2]]:   # 跨数没读到, 而同一编号别处读到了: 是同一种
            if any(o[:2] == k[:2] and o[2] for o in out):
                del out[k]
        return out
    single = len(models) == 1
    a = group(read[models[0]])
    b = {} if single else group(read[models[1]])
    out = []
    sure = [(k[0], a[k]) for k in a if k in b]
    for k in sorted(set(a) | set(b), key=lambda k: (k[0], k[1], k[2])):
        plan, cd, span = k
        x, y = a.get(k), b.get(k)
        at = {"at": ((x or y)["x"], (x or y)["y"])}
        row = {"page": page, "plan": plan, "code": cd, "span": span, "bars": _clean((x or y)["bars"]), "at": at["at"]}
        for r in (x, y):
            if r:
                r["stirrup"] = _clean(r["stirrup"])
        if not single and (x is None or y is None):
            name = f"{cd}({span})"
            # 同一个位置已经有两个模型都读到的梁: 多半是把它的编号认错了, 先当没有
            twin = any(plan == p2 and c.dist({"x": at["at"][0], "y": at["at"][1]}, o, aspect) < 0.03 for p2, o in sure)
            row["exists"] = pend.add(page, name, "这种梁有没有", [name if x else None, name if y else None], "无" if twin else "有",
                                     "只有一个模型读到" + (", 同一位置已有一种确认过的梁, 可能是编号认错" if twin else ""), at)
            row["section"], row["stirrup"] = {"v": (x or y)["section"]}, {"v": (x or y)["stirrup"]}
        else:
            y = y or {}
            row["section"] = _cell(pend, page, f"{cd}({span})", "截面", x["section"], y.get("section"), single, at)
            legs = lambda v: re.sub(r"\(\d+\)$", "", c.rebar(v))  # noqa: E731
            st = None
            if x["stirrup"] and y.get("stirrup") and legs(x["stirrup"]) == legs(y["stirrup"]) and (
                    c.rebar(x["stirrup"]) == c.rebar(y["stirrup"]) or "(" not in x["stirrup"] or "(" not in y["stirrup"]):
                st = {"v": max(x["stirrup"], y["stirrup"], key=len)}   # 只差一个漏写肢数的, 用写全的
            row["stirrup"] = st or _cell(pend, page, f"{cd}({span})", "箍筋", x["stirrup"], y.get("stirrup"), single, at)
        out.append(row)
    return out


def cross_checks(found: list[dict], spec: dict[str, dict], cols: list[dict], doubts: list[str]) -> None:
    """不靠模型的对账。"""
    used = {r["code"]["v"] for r in found}
    if found and spec:
        if used - set(spec):
            doubts.append(f"平面图上有、配筋表里没有的基础: {'、'.join(sorted(used - set(spec)))}")
        if set(spec) - used:
            doubts.append(f"配筋表里有、平面图上没找到的基础: {'、'.join(sorted(set(spec) - used))}")
    if found and cols:
        by_plan = Counter(r["plan"] for r in cols)
        if len(found) not in by_plan.values():
            doubts.append(f"独立基础 {len(found)} 个, 柱平面图上柱 {' / '.join(map(str, by_plan.values()))} 根, 数量对不上, 看看有没有漏数 "
                          "(两根柱共用一个基础、基础梁上起柱时本来就不一样)")
