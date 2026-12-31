"""纯计算: 编号归一、重叠处去重、两个模型逐项核对。不碰网络和文件, 单测覆盖。"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

#: 两个标注算同一个的距离 (占图纸短边的比例)。模型报的位置误差约为小块边长的 5%
NEAR = 0.045
#: 偶尔会偏到这么远 (12/31 连跑几遍撞到 0.06~0.075): 判「是不是已经数过的那一个」用它, 而且编号必须相同
FAR = 0.08
#: 放大重读时的块小, 位置准得多
TIGHT = 0.025


def code(v: Any) -> str:
    """编号归一: 全角 → 半角, 去空格和括号里的跨数, 字头大写、后缀小写 (JC2a / FM甲1021)。"""
    s = str(v or "").strip().translate(str.maketrans("（）－—–　", "()--- "))
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"\s+", "", s)
    m = re.match(r"([A-Za-z]+)(.*)", s)
    return m.group(1).upper() + m.group(2) if m else s


def number(v: Any) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", "")) if v not in (None, "") else None
    if not m:
        return None
    f = float(m.group())
    return int(f) if f.is_integer() else f


def rebar(v: Any) -> str:
    """配筋文字归一, 只为比较: 钢筋等级符号两家写法不一, 去掉; 乘号统一。"""
    s = str(v or "").lower().replace("×", "x").replace("*", "x").replace("phi", "")
    s = re.sub(r"[^0-9a-z@/()+;.\-]", "", s)
    return re.sub(r"(?<![a-z0-9])[abcd](?=\d)", "", s)


def section(v: Any) -> str:
    n = re.findall(r"\d+", str(v or ""))
    return f"{n[0]}x{n[1]}" if len(n) >= 2 else ""


def dist(a: dict, b: dict, aspect: float) -> float:
    """按短边计的距离。aspect = 宽/高 (图纸宽 ≥ 高时 x 方向要放大)。"""
    dx, dy = a["x"] - b["x"], a["y"] - b["y"]
    if aspect >= 1:
        dx *= aspect
    else:
        dy /= aspect
    return (dx * dx + dy * dy) ** 0.5


def dedupe(items: list[dict], aspect: float, near: float = NEAR) -> list[dict]:
    """相邻小块重叠处会各读到一次: 离块边远的那次更可信, 留它。"""
    kept: list[dict] = []
    for it in sorted(items, key=lambda i: -i.get("margin", 0)):
        if any(k["tile"] != it["tile"] and dist(k, it, aspect) < near for k in kept):
            continue
        kept.append(it)
    return kept


def match(a: list[dict], b: list[dict], aspect: float, near: float = NEAR) -> list[tuple[dict | None, dict | None]]:
    """两个模型的标注按位置配对, 近的先配。编号相同的放宽一点, 免得位置报偏了算成两处。"""
    pairs = []
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            d = dist(x, y, aspect)
            if d < near * (1.6 if x["code"] == y["code"] else 1.0):
                pairs.append((d, i, j))
    ua, ub, out = set(), set(), []
    for _d, i, j in sorted(pairs):
        if i in ua or j in ub:
            continue
        ua.add(i)
        ub.add(j)
        out.append((a[i], b[j]))
    out += [(x, None) for i, x in enumerate(a) if i not in ua]
    out += [(None, y) for j, y in enumerate(b) if j not in ub]
    return out


def pair_rows(a: list[dict], b: list[dict], key, fields) -> list[tuple[dict | None, dict | None]]:
    """两份表按编号配行。同一编号可以有多行 (门窗表里真有), 挑相同格子最多的配。"""
    pool = defaultdict(list)
    for r in b:
        pool[key(r)].append(r)
    out = []
    for r in a:
        same = pool.get(key(r)) or []
        if same:
            best = max(same, key=lambda s: sum(s.get(f) == r.get(f) for f in fields))
            same.remove(best)
            out.append((r, best))
        else:
            out.append((r, None))
    # 编号没对上、别的格子几乎都一样的, 多半是同一行编号认错了一个字 (FM乙1621 / FMZ1621), 配成一行让人看编号
    for i, (r, other) in enumerate(out):
        if other is not None:
            continue
        for rows in pool.values():
            hit = next((s for s in rows if sum(s.get(f) == r.get(f) and r.get(f) is not None for f in fields)
                        >= max(2, len(fields) - 1)), None)
            if hit:
                rows.remove(hit)
                out[i] = (r, hit)
                break
    return out + [(None, r) for rows in pool.values() for r in rows]


def settle(old: list[dict], fresh: list[tuple[dict | None, dict | None]], aspect: float) -> list[dict]:
    """有争议的地方放大重读之后, 重新定这一张图上有哪些标注。

    old: 第一遍的结果 (status ok / check); fresh: 重读配好的对。
    第一遍一致的保留; 重读到的如果就是其中一个 (编号同、离得不远) 不再加; 剩下的才是新的。
    第一遍的争议都由重读取代 —— 只有两个模型第一遍都看见、重读却都没看见的, 留着给人看。
    """
    ok = [i for i in old if i["status"] == "ok"]
    doubt = [i for i in old if i["status"] != "ok"]
    known = {i["code"] for i in ok}
    pairs = []
    for n, (a, b) in enumerate(fresh):
        for j, o in enumerate(ok):
            d = dist(a or b, o, aspect)
            if d < FAR and o["code"] in {x["code"] for x in (a, b) if x}:
                pairs.append((d, n, j))
    taken, claimed = set(), set()
    for _d, n, j in sorted(pairs):
        if n not in taken and j not in claimed:
            taken.add(n)
            claimed.add(j)
    out = list(ok)
    for n, (a, b) in enumerate(fresh):
        if n in taken:
            continue
        base = a or b
        again = [a and a["code"], b and b["code"]]
        before = min(doubt, key=lambda i: dist(i, base, aspect), default=None)
        first = before["reads"] if before and dist(before, base, aspect) < FAR else [None, None]
        agree = bool(a and b and a["code"] == b["code"])
        out.append({**base, "reads": first, "relook": again, "status": "ok" if agree else "check",
                    "code": base["code"] if agree else suggest(first, again, known) or base["code"]})
    seen = [a or b for a, b in fresh]
    out += [{**i, "relook": [None, None]} for i in doubt
            if all(i["reads"]) and not any(dist(i, s, aspect) < FAR for s in seen)]
    return out


def suggest(reads: list, relook: list, known: set[str]) -> str | None:
    """有分歧时先填哪个: 只在图上别处出现过的编号里选, 票多的先, 一样多就用第一遍读到的。"""
    votes = [v for v in reads + relook if v]
    good = [v for v in votes if v in known] or votes
    return max(good, key=lambda v: (votes.count(v), -votes.index(v))) if good else None


def size_from_code(cd: str) -> tuple[int, int] | None:
    """门窗编号里的尺寸: PC2631b → (26, 31), 单位分米。没有四位数字就不认。"""
    m = re.search(r"(?<!\d)(\d{2})(\d{2})(?!\d)", cd)
    return (int(m.group(1)), int(m.group(2))) if m else None
