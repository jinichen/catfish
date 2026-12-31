"""图纸算量: 门窗表 / 独立基础 / 柱 / 梁。

入口 render_takeoff。先不带 confirmed 调一次, 看要读哪几页、图纸会发给哪两个模型; 员工同意后带 confirmed=true 真跑。
内部模块在 takeoff_lib/。
"""
from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
# 工具服务是常驻进程: 技能升级后要用新代码, 先清掉上次载入的
for _m in [m for m in sys.modules if m == "takeoff_lib" or m.startswith("takeoff_lib.")]:
    del sys.modules[_m]
sys.path.insert(0, str(_HERE))
try:
    from takeoff_lib import book, models, reading, sheets, takeoff
finally:
    sys.path.remove(str(_HERE))

#: 工具调用 5 分钟超时, 留出写表的时间。没读完的页下次接着读
BUDGET_S = 210
#: 一页大约要问多少次 (切块数 × 模型数), 只用来提前告诉员工
CALLS_PER_PAGE = {"door": 4, "foundation": 50, "column": 85, "beam": 65}


def _page_list(text, total: int) -> list[int]:
    if not text:
        return list(range(1, total + 1))
    out: list[int] = []
    for part in re.split(r"[,，、\s]+", str(text).strip("[] ")):
        m = re.fullmatch(r"(\d+)(?:[-~～](\d+))?", part)
        if not m:
            raise ValueError(f"页码看不懂: {part} (写法: 1,3,5-7)")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        out += range(a, b + 1)
    bad = [p for p in out if not 1 <= p <= total]
    if bad:
        raise ValueError(f"图纸一共 {total} 页, 没有第 {bad[0]} 页")
    return list(dict.fromkeys(out))


def _kind_list(text) -> list[str]:
    if not text:
        return []
    names = {"门窗": "door", "基础": "foundation", "柱": "column", "梁": "beam"}
    raw = text if isinstance(text, list) else re.split(r"[,，、\s]+", str(text))
    out = []
    for t in filter(None, map(str, raw)):
        k = t if t in reading.KIND_NAMES else next((v for n, v in names.items() if n in t), None)
        if not k:
            raise ValueError(f"算不了「{t}」。能算的: 门窗、基础、柱、梁")
        out.append(k)
    return list(dict.fromkeys(out))


def _picker() -> str | None:
    try:
        from catfish_tool_bridge import picker_state, role_resolver  # noqa: PLC0415
        return picker_state.read_picker_model() or role_resolver.resolve("chat_default")
    except Exception:  # noqa: BLE001
        return None


def _read_page(drawing, page: int, kinds: list[str], use: list[str], reader, pool) -> dict:
    """读一页, 返回可以存 JSON 的原始结果 (接着读下一批时要合并)。"""
    p = reading.Page(drawing, page, use, reader, pool)
    p.layout()
    todo = kinds or p.guess()
    got: dict = {"page": page, "titles": [a["title"] for a in p.areas if a["kind"] in ("平面图", "表格") and a["title"]], "kinds": todo}
    if "door" in todo:
        got["door"] = p.table("door")
    if "foundation" in todo:
        got["foundation_table"] = p.table("foundation")
        got["foundation"] = p.labels("foundation")
    if "column" in todo:
        got["column"] = p.labels("column")
        got["column_spec"] = p.column_sections()
    if "beam" in todo:
        got["beam"] = p.beams()
    got["missed"] = p.missed
    return got


def _write(drawing, results: list[dict], use: list[str], out: Path, stem: str) -> dict:
    """原始结果 → Excel + 标注图 + 给小鲶的摘要。"""
    pend, doubts = takeoff.Pending(), []
    doors, found, cols, beams = [], [], [], []
    fspec: dict = {}
    cspec: dict = {}
    for r in results:
        pg = r["page"]
        if r.get("door"):
            doors += takeoff.doors(r["door"], use, pg, pend, doubts)
        if r.get("foundation_table"):
            fspec.update(takeoff.foundation_spec(r["foundation_table"], use, pg, pend))
        if r.get("foundation"):
            found += takeoff.labels(r["foundation"], pg, book.S_FND, pend)
        if r.get("column"):
            now = takeoff.labels(r["column"], pg, book.S_COL, pend)
            cols += now
            seen = {c["code"]["v"] for c in now}
            cspec.update(takeoff.column_spec(r["column_spec"], use, pg, None, pend, seen))
        if r.get("beam"):
            w, h = drawing.size(pg)
            beams += takeoff.beams(r["beam"], use, pg, pend, w / h)
    takeoff.cross_checks(found, fspec, cols, doubts)
    points = found + cols

    def image_of(p):
        b = p.get("box")
        if isinstance(b, dict):
            w, h = drawing.size(p["page"])
            q = 0.075
            rx, ry = (q * h / w, q * 0.6) if w >= h else (q, q * 0.6 * w / h)
            x, y = b["at"]
            return drawing.crop(p["page"], (x - rx, y - ry, x + rx, y + ry), 420)
        return None   # 表格里的字对着表看更快, 不贴图

    bk = book.Book(pend.items, use)
    totals: dict = {}
    if doors:
        totals.update(bk.doors(doors))
    if found or fspec:
        totals.update(bk.foundations(fspec, points))
    if cols:
        totals.update(bk.columns(cspec, points))
    if beams:
        totals.update(bk.beams(beams))
    if points:
        bk.points(points)
    bk.pending(image_of)
    unread = [f"第 {r['page']} 页: {m} 有 {n} 块没读成" for r in results for m, n in (r.get("missed") or {}).items()]
    nothing = [f"第 {r['page']} 页没认出能算的内容 (图上有: {'、'.join(r['titles'][:6]) or '没认出图名'})" for r in results if not r["kinds"]]
    notes = [f"图纸: {drawing.path.name}, 读了第 {'、'.join(str(r['page']) for r in results)} 页",
             "读图的模型: " + " 和 ".join(use) + ("。两个模型分别读、逐项核对" if len(use) > 1 else "。只有一个模型, 没有互相核对, 橙色格子都要人看"),
             f"待确认 {len(pend.items)} 处, 见「待确认」表; 改那张表的 H 列, 数量会自动更新",
             "两个模型读得一样也可能都错 (试验时偶尔有), 报价或定案前请对着标注图抽查",
             "这是工程量, 没有套定额、没有价格; 梁长、柱高、钢筋长度要人填或另算"] + unread + nothing
    bk.lines("图纸疑点", "不靠模型、只看数字就对不上的地方 (可能是图纸本身写错, 建议问设计)", doubts or ["没有发现"], 0)
    bk.lines("说明", "说明", notes, 0)
    xlsx = out / f"{stem}-算量.xlsx"
    bk.save(xlsx)
    files = [str(xlsx)]
    for r in results:
        pts, bms = ([x for x in xs if x["page"] == r["page"]] for xs in (points, beams))
        if pts or bms:
            f = out / f"{stem}-第{r['page']}页-标注图.png"
            book.marked(drawing, r["page"], pts, bms).save(f)
            files.append(str(f))
    return {"files": files, "totals": totals, "pending_count": len(pend.items), "doubts": doubts, "not_read": unread + nothing,
            "pending": [{"page": p["page"], "where": p["where"], "field": p["field"], "reads": p["reads"], "suggest": p["value"]}
                        for p in pend.items[:20]]}


def render_takeoff(file: str, pages: str = "", kinds: str = "", models_to_use: str = "", confirmed: bool = False,
                   continue_from: str = "", output_dir: str = "") -> dict:
    """从施工图 PDF 里读门窗表、独立基础、柱、梁, 出算量 Excel 和标注图。

    file: 图纸 PDF 或图片的绝对路径。
    pages: 读哪几页, 如 "3" 或 "1,4-6"; 不写 = 全部。
    kinds: 只算哪几样, 门窗 / 基础 / 柱 / 梁, 逗号分隔; 不写 = 按图名自动认。
    models_to_use: 指定用哪两个看图模型 (逗号分隔); 不写 = 对话里选的 + 同范围另一家的。
    confirmed: 先不带 (只返回要读的页和会用到的模型); 员工同意图纸发给这些模型后再传 true。
    continue_from: 上次没读完时返回的记录文件, 接着读。
    output_dir: 放哪; 不写 = 鲶鱼产出目录。
    """
    try:
        drawing = sheets.Drawing(file)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    try:
        try:
            todo, only = _page_list(pages, drawing.pages), _kind_list(kinds)
            avail = models.vision_models()
            want = [m for m in re.split(r"[,，、\s]+", models_to_use or "") if m]
            use = models.choose(avail, want, _picker())
        except (ValueError, RuntimeError) as e:
            return {"ok": False, "error": str(e)}
        if not confirmed:
            tier = {m["id"]: m.get("tier") for m in avail}
            per = sum(CALLS_PER_PAGE[k] for k in only) if only else 60
            return {"ok": True, "status": "need_confirm", "pages": todo, "total_pages": drawing.pages, "models": use,
                    "leaves_company": any(tier.get(m) == "public" for m in use),
                    "other_models": [m["id"] for m in avail if m["id"] not in use], "calls_about": per * len(todo) * len(use) // 2,
                    "say": f"要读 {len(todo)} 页, 图纸会切成小块发给 {' 和 '.join(use)}"
                           + (" (公网模型, 图纸内容会出公司)" if any(tier.get(m) == "public" for m in use) else " (内网模型)")
                           + "。图签会尽量涂掉, 但第一眼看整张图时单位和项目名还在。"
                           + ("" if len(use) > 1 else "只有一个能用的模型, 没法互相核对, 结果要全部人工看。") + "员工同意后带 confirmed=true 再调。"}
        prev: dict = {}
        if continue_from:
            try:
                prev = json.loads(Path(continue_from).expanduser().read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                return {"ok": False, "error": f"接着读的记录打不开: {e}"}
            if prev.get("file") != str(drawing.path) or prev.get("models") != use:
                return {"ok": False, "error": f"这份记录是别的图纸或别的模型读的 ({prev.get('file')}, {prev.get('models')}), 不能接着用"}
        now = datetime.now()
        stem = re.sub(r'[\\/:*?"<>|\s]+', "-", drawing.path.stem)[:60]
        out = Path(continue_from).expanduser().parent if continue_from else (
            Path(output_dir).expanduser() if output_dir else
            Path.home() / ".catfish" / "outputs" / now.strftime("%Y-%m-%d") / f"{now.strftime('%H%M%S')}_图纸算量-{stem}")
        out.mkdir(parents=True, exist_ok=True)
        results = prev.get("results") or []
        done = {r["page"] for r in results}
        todo = [p for p in todo if p not in done]
        started = time.monotonic()
        reader = models.Reader(started + BUDGET_S)
        longest, left = 0.0, []
        with ThreadPoolExecutor(max_workers=10) as pool:
            for i, page in enumerate(todo):
                t0 = time.monotonic()
                if i and t0 - started + longest * 1.2 > BUDGET_S:
                    left = todo[i:]
                    break
                got = _read_page(drawing, page, only, use, reader, pool)
                longest = max(longest, time.monotonic() - t0)
                results.append(got)
        results.sort(key=lambda r: r["page"])
        dead = [m for m in use if reader.calls and all((r.get("missed") or {}).get(m) for r in results)
                and not any(_has(r, use.index(m)) for r in results)]
        if len(dead) == len(use):
            why = "; ".join(f"{m}: {', '.join(sorted(set(v)))}" for m, v in reader.errors.items())
            return {"ok": False, "error": f"模型都没读成: {why}"}
        record = out / f"{stem}-识别记录.json"
        record.write_text(json.dumps({"file": str(drawing.path), "models": use, "results": results}, ensure_ascii=False), encoding="utf-8")
        summary = _write(drawing, results, use, out, stem)
        res = {"ok": True, "status": "partial" if left else "done", **summary, "models": use, "calls": reader.calls,
               "model_errors": {m: sorted(set(v)) for m, v in reader.errors.items()}}
        if left:
            res["pages_left"] = left
            res["continue_from"] = str(record)
            res["say"] = f"还有第 {'、'.join(map(str, left))} 页没读, 用 continue_from 接着调 (pages 写剩下的页)"
        return res
    finally:
        drawing.close()


def _has(result: dict, index: int) -> bool:
    """这个模型在这一页上有没有读到过东西。"""
    for k in ("foundation", "column"):
        if any(len(i["reads"]) > index and i["reads"][index] for i in result.get(k) or []):
            return True
    for k in ("door", "foundation_table"):
        rows = list(((result.get(k) or {}).get("rows") or {}).values())
        if len(rows) > index and rows[index]:
            return True
    beams = list((result.get("beam") or {}).values())
    return len(beams) > index and bool(beams[index])
