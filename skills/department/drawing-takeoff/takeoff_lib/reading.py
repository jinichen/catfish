"""一张图怎么读: 先看版面 → 表格整块放大读、平面图切小块读 → 两个模型核对 → 有分歧的单独放大再看一次。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from . import compare as c
from . import sheets

NULL = "看不清的填 null, 不要猜, 不要按规律推算。没有就输出 []。只输出 JSON 数组, 不要别的文字。"
KIND_NAMES = {"door": "门窗表", "foundation": "独立基础", "column": "柱", "beam": "梁"}

LAYOUT = (
    "这是一张建筑工程图纸。找出图里所有的表格、平面图、图签 (写单位名、项目名、图号的标题栏), 给出名称和外框。"
    "同一张图上下或左右放了几层平面图时, 每一层单独写一条。单个门窗立面、构件剖面归为「详图」。"
    "外框按 [左, 上, 右, 下] 写, 整张图宽高各 1000。"
    '只输出 JSON 数组: [{"kind": "表格|平面图|图签|详图|说明", "title": "图上写的名称", "box": [0, 0, 0, 0]}]'
)
TABLES = {
    "door": "图里有一张门窗表。逐行抄出每一行 (表里写什么抄什么, 同一编号出现两次就写两行)。floors 是合计前面各层的樘数, 空格写 0。"
            '格式: [{"code": "编号", "w": 洞口宽, "h": 洞口高, "floors": [各层樘数], "total": 合计樘数}]。',
    "foundation": "图里有一张独立基础的尺寸配筋表。逐行抄出。注意区分 JC2 和 JC2a 这类编号。"
                  'H 是基础高度, 分两阶写成 "300/300"。格式: [{"code": "编号", "A": 长, "B": 宽, "H": "高", "r1": "①号底筋", "r2": "②号底筋"}]。',
    "column": '图里有一张柱表。逐行抄出。格式: [{"code": "柱编号", "size": "b x h", "main": "纵筋", "stirrup": "箍筋"}]。',
}
LABELS = {
    "foundation": ("JC、DJ、J、ZJ、CT 等开头的基础编号", "基础平面图"),
    "column": ("KZ、Z、GBZ、XZ 等开头的柱编号", "柱平面图"),
}
LABEL_PROMPT = (
    "这是{plan}的一小块。找出这一块里每一个{what}标注, 给出编号文字和这行文字中心的位置 (这一块宽高各 1000)。"
    "同一个编号出现几处就写几条。注意有没有小写字母后缀 (例如 2 和 2a 是两种)。"
    "表格、图名、说明文字、单独的构件剖面图下面的编号不要写; 被边缘切掉一半的不要写。"
    '格式: [{{"code": "编号", "x": 0, "y": 0}}]。' + NULL
)
SECTION_PROMPT = (
    "这是柱配筋图的一小块。如果里面有单独画的柱截面大样 (下面写着柱编号, 边上标着截面尺寸), 逐个抄出; 平面图里的柱不要写。"
    '格式: [{"code": "柱编号", "size": "b x h (b 是水平方向尺寸)", "main": "纵筋", "stirrup": "箍筋"}]。' + NULL
)
BEAM_PROMPT = (
    "这是梁平面配筋图的一小块。找出所有**集中标注** (引出线旁边的几行字, 第一行是梁编号, 后面有截面和箍筋)。"
    "只写了钢筋、没有编号的是原位标注, 不要写。竖着写的也要读。被边缘切掉一部分的不要写。"
    '格式: [{"code": "梁编号", "span": "括号里的内容, 如 7 或 2A", "section": "宽x高", "stirrup": "箍筋", "bars": "其余钢筋", '
    '"x": 编号文字中心横坐标, "y": 纵坐标}]。位置按这一块宽高各 1000。' + NULL
)


def _box(o: dict):
    """模型给的外框字段名不一 (box / bbox_2d), 也有给反的。"""
    v = o.get("box") or o.get("bbox_2d") or o.get("bbox")
    if not (isinstance(v, list) and len(v) == 4):
        return None
    try:
        l, t, r, b = (min(1.0, max(0.0, float(x) / 1000)) for x in v)
    except (TypeError, ValueError):
        return None
    l, r, t, b = min(l, r), max(l, r), min(t, b), max(t, b)
    return (l, t, r, b) if r - l > 0.01 and b - t > 0.01 else None


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _overlap(a, b) -> float:
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))


def _pad(b, p: float):
    return (max(0.0, b[0] - p), max(0.0, b[1] - p), min(1.0, b[2] + p), min(1.0, b[3] + p))


def _inside(it: dict, b) -> bool:
    return b[0] <= it["x"] <= b[2] and b[1] <= it["y"] <= b[3]


class Page:
    def __init__(self, drawing, page: int, models: list[str], reader, pool: ThreadPoolExecutor):
        self.d, self.page, self.models, self.reader, self.pool = drawing, page, models, reader, pool
        w, h = drawing.size(page)
        self.aspect = w / h
        self.wh = (w, h)
        self.areas: list[dict] = []
        self.missed: dict[str, int] = {}   # 模型 → 没读成的块数

    # ── 问模型 ──────────────────────────────────────────────
    def _each(self, jobs):
        """jobs: [(tag, prompt, images)] → {(tag, model): 对象列表 | None}"""
        fs = {(tag, m): self.pool.submit(self.reader.ask, m, p, imgs) for tag, p, imgs in jobs for m in self.models}
        out = {k: f.result() for k, f in fs.items()}
        for (_t, m), v in out.items():
            if v is None:
                self.missed[m] = self.missed.get(m, 0) + 1
        return out

    def layout(self) -> list[dict]:
        got = self._each([("lay", LAYOUT, [sheets.data_url(self.d.crop(self.page, (0, 0, 1, 1), 1600))])])
        areas: list[dict] = []
        for objs in got.values():
            for o in objs or []:
                box = _box(o)
                title = str(o.get("title") or o.get("text_content") or o.get("label") or "").strip()
                kind = str(o.get("kind") or "")
                if not kind:
                    kind = "表格" if "表" in title else "平面图" if "平面" in title else ""
                if not box or not kind:
                    continue
                same = next((a for a in areas if a["kind"] == kind and _overlap(a["box"], box) > 0.6), None)
                if same:
                    same["box"] = _union(same["box"], box)
                    same["title"] = max(same["title"], title, key=len)
                else:
                    areas.append({"kind": kind, "title": title, "box": box})
        self.areas = areas
        return areas

    def holes(self):
        """图签: 只认贴着图边的窄条, 免得模型认错把图涂掉一块。"""
        return [a["box"] for a in self.areas if a["kind"] == "图签"
                and (a["box"][2] > 0.95 or a["box"][3] > 0.95)
                and (a["box"][2] - a["box"][0]) * (a["box"][3] - a["box"][1]) < 0.15]

    def guess(self) -> list[str]:
        """按图名、表名判断这张图能算什么。"""
        out = []
        for a in self.areas:
            t = a["title"]
            if a["kind"] == "表格" and "门窗" in t:
                out.append("door")
            if "基础" in t and a["kind"] in ("平面图", "表格") and "梁" not in t:
                out.append("foundation")
            if a["kind"] == "平面图" and "柱" in t:
                out.append("column")
            if a["kind"] == "平面图" and "梁" in t and "基础" not in t:
                out.append("beam")
        return [k for k in KIND_NAMES if k in out]

    # ── 表格 ────────────────────────────────────────────────
    def _table_images(self, box) -> list[str]:
        """表格放大; 高的切成几段, 每段上面拼上表头, 两段之间重叠。"""
        from PIL import Image  # noqa: PLC0415
        im = self.d.crop(self.page, box, 3200)
        if im.width > 1500:
            im = im.resize((1500, round(im.height * 1500 / im.width)), Image.LANCZOS)
        band = 1100
        if im.height <= band * 1.25:
            return [sheets.data_url(im)]
        head = im.crop((0, 0, im.width, 230))
        out, y = [sheets.data_url(im.crop((0, 0, im.width, band)))], band - 90
        while y < im.height - 100:
            part = im.crop((0, y, im.width, min(im.height, y + band - 230)))
            page = Image.new("RGB", (im.width, 230 + 24 + part.height), "white")
            page.paste(head, (0, 0))
            page.paste(part, (0, 254))
            out.append(sheets.data_url(page))
            y += band - 230 - 90
        return out

    def table(self, kind: str) -> dict | None:
        words = {"door": ("门窗",), "foundation": ("基础", "独基", "JC", "配筋表", "尺寸"), "column": ("柱",)}[kind]
        cand = [a for a in self.areas if a["kind"] == "表格" and any(w in a["title"] for w in words)]
        if kind == "door":
            cand = [a for a in cand if "说明" not in a["title"]]
        if not cand and kind == "foundation":
            cand = [a for a in self.areas if a["kind"] == "表格" and "层高" not in a["title"]]
        if not cand:
            return None
        area = cand[0]
        for a in cand[1:]:
            if _overlap(_pad(area["box"], 0.02), _pad(a["box"], 0.02)) > 0:
                area = {**area, "box": _union(area["box"], a["box"])}
        box = _pad(area["box"], 0.035)
        imgs = self._table_images(box)
        note = "" if len(imgs) == 1 else (f"这 {len(imgs)} 张图是同一张表从上到下的几段, 上面都拼了表头, 相邻两段有几行重叠: "
                                          "重叠的行只写一次, 按从上到下的顺序写。")
        got = self._each([("t", TABLES[kind] + note + NULL, imgs)])
        return {"box": box, "title": area["title"], "rows": {m: got[("t", m)] for m in self.models}}

    # ── 平面图上的编号 ──────────────────────────────────────
    def _tiles(self, frac_key: str):
        holes = self.holes()
        for i, box in enumerate(sheets.tiles(self.wh, sheets.TILE[frac_key])):
            im = sheets.whiten(self.d.crop(self.page, box, 1500), box, holes)
            if not sheets.is_blank(im):
                yield i, box, sheets.data_url(im)

    def _place(self, objs, tile: int, box) -> list[dict]:
        out = []
        for o in objs or []:
            x, y, cd = c.number(o.get("x")), c.number(o.get("y")), c.code(o.get("code"))
            if x is None or y is None or not cd or not (0 <= x <= 1000 and 0 <= y <= 1000):
                continue
            out.append({**o, "code": cd, "tile": tile, "margin": min(x, y, 1000 - x, 1000 - y),
                        "x": box[0] + x / 1000 * (box[2] - box[0]), "y": box[1] + y / 1000 * (box[3] - box[1])})
        return out

    def _plan_of(self, it: dict) -> str | None:
        """标注落在哪张平面图里。版面没认出平面图时全算; 认出来了就只算图里的。"""
        plans = [a for a in self.areas if a["kind"] == "平面图"]
        if not plans:
            return ""
        hit = [a for a in plans if _inside(it, _pad(a["box"], 0.03))]
        if not hit:
            return None
        return min(hit, key=lambda a: abs((a["box"][1] + a["box"][3]) / 2 - it["y"]))["title"]

    def _collect(self, prompt: str, frac_key: str, prefix_ok) -> tuple[dict[str, list[dict]], dict[int, tuple]]:
        ts = list(self._tiles(frac_key))
        got = self._each([(i, prompt, [u]) for i, _b, u in ts])
        tables = [_pad(a["box"], 0.01) for a in self.areas if a["kind"] == "表格"]
        out = {}
        for m in self.models:
            items = [it for i, b, _u in ts for it in self._place(got[(i, m)], i, b) if prefix_ok(it["code"])]
            items = [it for it in items if not any(_inside(it, t) for t in tables)]
            for it in items:
                it["plan"] = self._plan_of(it)
            out[m] = [it for it in items if it["plan"] is not None]
        self.failed_tiles = {m: {i for i, _b, _u in ts if got[(i, m)] is None} for m in self.models}
        return out, {i: b for i, b, _u in ts}

    def labels(self, kind: str) -> list[dict]:
        """返回 [{code, x, y, plan, reads: [甲, 乙], relook: [甲, 乙], status}]"""
        what, plan = LABELS[kind]
        starts = {"foundation": ("JC", "DJ", "J", "ZJ", "CT", "BJ"), "column": ("KZ", "Z", "GBZ", "YBZ", "XZ", "LZ", "QZ")}[kind]
        ok = lambda s: s.rstrip("0123456789abcdefghijklmnopqrstuvwxyz-") in starts and any(ch.isdigit() for ch in s)  # noqa: E731
        got, _ = self._collect(LABEL_PROMPT.format(plan=plan, what=what), "plan", ok)
        lists = [c.dedupe(got[m], self.aspect) for m in self.models]
        if len(lists) == 1:
            return [{**i, "reads": [i["code"]], "relook": [], "status": "single"} for i in lists[0]]
        out = []
        for a, b in c.match(lists[0], lists[1], self.aspect):
            base = a or b
            out.append({"code": base["code"], "x": base["x"], "y": base["y"], "plan": base["plan"],
                        "reads": [a and a["code"], b and b["code"]], "relook": [],
                        "status": "ok" if a and b and a["code"] == b["code"] else "check"})
        doubt = [i for i in out if i["status"] == "check"]
        return c.settle(out, self._reread(doubt, LABEL_PROMPT.format(plan=plan, what=what), ok), self.aspect) if doubt else out

    def _reread(self, doubt: list[dict], prompt: str, ok) -> list[tuple]:
        """有争议的地方各截一小块 (边长约为第一遍的 6 成) 重读, 位置和字都准得多。"""
        zones: list[tuple] = []
        for it in doubt:
            if not any(_inside(it, _pad(z, -0.05)) for z in zones):
                zones.append(self._around(it, 0.1))
        jobs = [(n, prompt, [sheets.data_url(sheets.whiten(self.d.crop(self.page, z, 1300), z, self.holes()))]) for n, z in enumerate(zones)]
        got = self._each(jobs)
        lists = []
        for m in self.models:
            items = [i for n, z in enumerate(zones) for i in self._place(got[(n, m)], n, z) if ok(i["code"]) and i["margin"] > 30]
            for i in items:
                i["plan"] = self._plan_of(i)
            lists.append(c.dedupe([i for i in items if i["plan"] is not None], self.aspect, c.TIGHT))
        return c.match(lists[0], lists[1], self.aspect, c.TIGHT)

    def _around(self, it: dict, r: float):
        rx, ry = (r / self.aspect, r) if self.aspect >= 1 else (r, r * self.aspect)
        x, y = min(1 - rx, max(rx, it["x"])), min(1 - ry, max(ry, it["y"]))
        return (x - rx, y - ry, x + rx, y + ry)

    def column_sections(self) -> dict[str, list[dict] | None]:
        ts = list(self._tiles("plan"))
        got = self._each([(i, SECTION_PROMPT, [u]) for i, _b, u in ts])
        return {m: [o for i, _b, _u in ts for o in got[(i, m)] or []] for m in self.models}

    # ── 梁 ──────────────────────────────────────────────────
    def beams(self) -> dict[str, list[dict]]:
        ok = lambda s: s.startswith(("KL", "WKL", "L", "KZL", "XL", "JZL", "DL", "TL", "JL", "WL"))  # noqa: E731
        got, _ = self._collect(BEAM_PROMPT, "beam", ok)
        return {m: [i for i in items if c.section(i.get("section"))] for m, items in got.items()}
