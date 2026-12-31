"""写 Excel 和标注图。

数量、面积、体积都是公式; 有分歧的格子引用「待确认」表, 人在那里改一次, 后面全部跟着变。
openpyxl 写的公式没有算好的值, 桌面端预览会是空的 —— 存完把 Python 算的值补进去 (_fill_values)。
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

HEAD, YELLOW, ORANGE, GREY = "D9E2F3", "FFF2CC", "FCE4D6", "F2F2F2"
S_PEND, S_LIST, S_DOOR, S_FND, S_COL, S_BEAM = "待确认", "平面图点数", "门窗", "独立基础", "柱", "梁"


class Book:
    def __init__(self, pend: list[dict], models: list[str]):
        from openpyxl import Workbook  # noqa: PLC0415
        self.wb = Workbook()
        self.wb.remove(self.wb.active)
        self.pend, self.models = pend, models
        self.values: dict[tuple[str, str], object] = {}

    # ── 基本件 ──
    def sheet(self, name: str, heads: list[tuple[str, float]], note: str = ""):
        from openpyxl.styles import Alignment, Font, PatternFill  # noqa: PLC0415
        ws = self.wb.create_sheet(name)
        ws["A1"] = note or name
        ws["A1"].font = Font(name="Microsoft YaHei", size=10, color="595959")
        ws["A1"].alignment = Alignment(wrap_text=True, vertical="center")
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(heads))
        ws.row_dimensions[1].height = 34
        for i, (h, w) in enumerate(heads, 1):
            cell = ws.cell(2, i, h)
            cell.font = Font(name="Microsoft YaHei", size=10, bold=True)
            cell.fill = PatternFill("solid", fgColor=HEAD)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[cell.column_letter].width = w
        ws.freeze_panes = "A3"
        return ws

    def put(self, ws, row: int, col: int, value, *, calc=None, fmt: str | None = None, fill: str | None = None):
        """value 是 {"v":…, "pending":n} / {"v":…, "unverified":True} / 普通值 / 公式 (公式要给 calc)。"""
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: PLC0415
        shown = value
        if isinstance(value, dict):
            shown = value["v"]
            if value.get("pending"):
                calc, value, fill = shown, f"={S_PEND}!$H${value['pending'] + 2}", YELLOW
            else:
                value, fill = shown, ORANGE if value.get("unverified") else fill
        cell = ws.cell(row, col, value)
        if isinstance(value, str) and value.startswith("="):
            if not re.match(r"=[A-Z一-龥$(]", value):
                cell.data_type = "s"   # 图上抄来的文字恰好以 = 开头, 不当公式
            else:
                self.values[(ws.title, cell.coordinate)] = calc
        cell.font = Font(name="Microsoft YaHei", size=10)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        thin = Side(style="thin", color="BFBFBF")
        cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
        if fmt:
            cell.number_format = fmt
        if fill:
            cell.fill = PatternFill("solid", fgColor=fill)
        return calc if calc is not None else shown

    def total(self, ws, row: int, label_col: int, cols: dict[int, float], fmt="0.00"):
        self.put(ws, row, label_col, "合计", fill=GREY)
        for col, v in cols.items():
            letter = ws.cell(2, col).column_letter
            self.put(ws, row, col, f"=SUM({letter}3:{letter}{row - 1})", calc=v, fmt=fmt, fill=GREY)

    # ── 各表 ──
    def pending(self, image_of):
        from openpyxl.drawing.image import Image as XImage  # noqa: PLC0415
        a = self.models[0]
        b = self.models[1] if len(self.models) > 1 else "—"
        ws = self.sheet(S_PEND, [("序号", 6), ("图纸页", 8), ("位置 / 编号", 20), ("要确认什么", 14), (a, 16), (b, 16),
                                 ("放大再看一次", 16), ("确认后的值", 16), ("原因", 24), ("图上这一块", 62)],
                        "对着右边的图看一眼, 把 H 列 (黄色) 改成正确的值, 数量和体积会自动跟着变。H 列先填的是建议值, 不是结论。"
                        "多读出来、图上其实没有的, 把 H 列清成「无」。")
        for n, p in enumerate(self.pend, 1):
            r = n + 2
            reads = list(p["reads"]) + [None] * (2 - len(p["reads"]))
            again = " / ".join(str(v) if v else "看不清" for v in p["relook"])
            for col, v in enumerate([n, p["page"], p["where"], p["field"], reads[0] if reads[0] not in (None, "") else "没读到",
                                     reads[1] if reads[1] not in (None, "") else ("没读到" if len(self.models) > 1 else "—"), again], 1):
                self.put(ws, r, col, v)
            self.put(ws, r, 8, p["value"], fill=YELLOW)
            self.put(ws, r, 9, p["why"])
            im = image_of(p)
            if im is None:
                self.put(ws, r, 10, f"看图纸第 {p['page']} 页的表格")
            if im is not None:
                buf = io.BytesIO()
                im.save(buf, "PNG")
                buf.seek(0)
                x = XImage(buf)
                ws.add_image(x, f"J{r}")
                ws.row_dimensions[r].height = x.height * 0.75 + 6
        return ws

    def points(self, rows: list[dict]):
        ws = self.sheet(S_LIST, [("类别", 10), ("图上序号", 9), ("图纸页", 8), ("平面图", 26), ("编号", 12)],
                        "平面图上数到的每一个编号, 序号和编号跟标注图上写的一样。独立基础和柱的个数按这张表统计。黄色 = 待确认。")
        for i, p in enumerate(rows, 3):
            for col, v in enumerate([p["kind"], p["no"], p["page"], p["plan"], p["code"]], 1):
                self.put(ws, i, col, v)

    @staticmethod
    def _count(rows, kind, code, plan=None):
        return sum(1 for p in rows if p["kind"] == kind and p["code"]["v"] == code and (plan is None or p["plan"] == plan))

    def doors(self, rows: list[dict]):
        ws = self.sheet(S_DOOR, [("图纸页", 8), ("编号", 14), ("洞口宽 mm", 12), ("洞口高 mm", 12), ("樘数", 9), ("洞口面积 m²", 14)],
                        "樘数取门窗表的合计列。面积 = 宽 × 高 × 樘数。黄色 = 待确认; 橙色 = 只有一个模型读, 没核对过。")
        s_n = s_a = 0
        for i, d in enumerate(rows, 3):
            self.put(ws, i, 1, d["page"])
            self.put(ws, i, 2, d["code"])
            w, h, n = (self.put(ws, i, c, d[f]) for c, f in ((3, "w"), (4, "h"), (5, "total")))
            nums = [v if isinstance(v, (int, float)) else 0 for v in (w, h, n)]
            area = nums[0] * nums[1] * nums[2] / 1e6
            s_n, s_a = s_n + nums[2], s_a + area
            self.put(ws, i, 6, f"=N(C{i})*N(D{i})*N(E{i})/1000000", calc=area, fmt="0.00")
        self.total(ws, len(rows) + 3, 2, {5: s_n, 6: s_a})
        ws.cell(len(rows) + 3, 5).number_format = "0"
        return {"门窗樘数": s_n, "门窗洞口面积_m2": round(s_a, 2)}

    def foundations(self, spec: dict[str, dict], points: list[dict]):
        ws = self.sheet(S_FND, [("编号", 10), ("个数", 8), ("长 mm", 10), ("宽 mm", 10), ("高 mm", 12), ("单个 m³", 11), ("混凝土 m³", 12),
                                ("①号底筋", 16), ("②号底筋", 16)],
                        "个数按平面图点数统计。体积按 长 × 宽 × 高 (矩形独立基础, 单阶); 高写成 300+300 这种分阶的、坡形的, 体积要按图另算。")
        codes = list(spec) + sorted({p["code"]["v"] for p in points if p["kind"] == S_FND} - set(spec) - {None})
        s_n = s_v = 0
        for i, cd in enumerate(codes, 3):
            r = spec.get(cd, {})
            n = self._count(points, S_FND, cd)
            self.put(ws, i, 1, cd)
            self.put(ws, i, 2, f'=COUNTIFS({S_LIST}!$A:$A,"{S_FND}",{S_LIST}!$E:$E,A{i})', calc=n)
            a, b, h = (self.put(ws, i, c, r.get(f, {"v": None, "unverified": True})) for c, f in ((3, "A"), (4, "B"), (5, "H")))
            stepped = "+" in str(h or "")
            hv = 0 if stepped else float(h or 0) if re.fullmatch(r"[\d.]+", str(h or "")) else 0
            one = (a or 0) * (b or 0) * hv / 1e9
            if h and not stepped and "pending" not in r.get("H", {}):
                ws.cell(i, 5).value = hv
            self.put(ws, i, 6, f"=IFERROR(C{i}*D{i}*VALUE(E{i})/1000000000,0)", calc=one, fmt="0.000")
            self.put(ws, i, 7, f"=B{i}*F{i}", calc=one * n, fmt="0.00")
            self.put(ws, i, 8, r.get("r1", ""))
            self.put(ws, i, 9, r.get("r2", ""))
            s_n, s_v = s_n + n, s_v + one * n
        self.total(ws, len(codes) + 3, 1, {2: s_n, 7: s_v})
        ws.cell(len(codes) + 3, 2).number_format = "0"
        return {"独立基础个数": s_n, "独立基础混凝土_m3": round(s_v, 2)}

    def columns(self, spec: dict[str, dict], points: list[dict]):
        ws = self.sheet(S_COL, [("平面图", 26), ("编号", 10), ("根数", 8), ("截面 b×h", 14), ("柱高 m", 10), ("相同层数", 10), ("混凝土 m³", 12)],
                        "根数按平面图点数统计。柱高、相同层数图上读不出来, 请在黄色格里填 (柱高 = 基础顶或楼面到上一层楼面)。"
                        "填了柱高才有体积。")
        cols = [p for p in points if p["kind"] == S_COL]
        keys = sorted({(p["plan"], p["code"]["v"]) for p in cols if p["code"]["v"]})
        for i, (plan, cd) in enumerate(keys, 3):
            self.put(ws, i, 1, plan)
            self.put(ws, i, 2, cd)
            self.put(ws, i, 3, f'=COUNTIFS({S_LIST}!$A:$A,"{S_COL}",{S_LIST}!$D:$D,A{i},{S_LIST}!$E:$E,B{i})',
                     calc=self._count(points, S_COL, cd, plan))
            self.put(ws, i, 4, spec.get(cd, {}).get("size", {"v": "图上没读到", "unverified": True}))
            self.put(ws, i, 5, None, fill=YELLOW)
            self.put(ws, i, 6, 1, fill=YELLOW)
            self.put(ws, i, 7, f'=IFERROR(VALUE(LEFT(D{i},FIND("x",D{i})-1))*VALUE(MID(D{i},FIND("x",D{i})+1,9))/1000000*C{i}*E{i}*F{i},0)',
                     calc=0, fmt="0.00")
        self.total(ws, len(keys) + 3, 2, {3: len(cols), 7: 0})
        ws.cell(len(keys) + 3, 3).number_format = "0"
        return {"柱根数": len(cols)}

    def beams(self, rows: list[dict]):
        ws = self.sheet(S_BEAM, [("图纸页", 8), ("平面图", 24), ("编号", 10), ("跨数", 7), ("图上有没有", 10), ("截面 b×h", 12), ("箍筋", 18),
                                 ("其余钢筋", 24), ("根数", 7), ("单根净长 m", 11), ("相同层数", 9), ("混凝土 m³", 11)],
                        "每种梁一行, 截面和箍筋取集中标注。根数、净长、相同层数请在黄色格里填: 梁长要按轴线尺寸扣柱宽算, 模型量不准, 不替你猜。"
                        "体积按全截面算, 没扣板厚。原位标注改了截面的跨要另列。")
        for i, b in enumerate(rows, 3):
            for col, v in enumerate([b["page"], b["plan"], b["code"], b["span"], b.get("exists", "有"), b["section"], b["stirrup"], b["bars"]], 1):
                self.put(ws, i, col, v)
            for col, v in ((9, None), (10, None), (11, 1)):
                self.put(ws, i, col, v, fill=YELLOW)
            self.put(ws, i, 12, f'=IF(E{i}<>"有",0,IFERROR(VALUE(LEFT(F{i},FIND("x",F{i})-1))*VALUE(MID(F{i},FIND("x",F{i})+1,9))'
                                f'/1000000*I{i}*J{i}*K{i},0))', calc=0, fmt="0.00")
        self.total(ws, len(rows) + 3, 3, {12: 0})
        return {"梁种类": sum(1 for b in rows if b.get("exists", {"v": "有"})["v"] == "有")}

    def lines(self, name: str, title: str, rows: list[str], index: int | None = None):
        ws = self.sheet(name, [(title, 110)])
        for i, t in enumerate(rows, 3):
            self.put(ws, i, 1, t)
        if index is not None:
            self.wb.move_sheet(ws, index - len(self.wb.sheetnames) + 1)

    def save(self, path: Path) -> None:
        self.wb.save(path)
        _fill_values(path, self.values)


def _fill_values(path: Path, values: dict[tuple[str, str], object]) -> None:
    """给公式补上算好的值。只动 <c> 里的 <v>, 公式不变; Excel 打开时照样会重算。"""
    from xml.sax.saxutils import escape  # noqa: PLC0415

    from openpyxl import load_workbook  # noqa: PLC0415
    names = load_workbook(path, read_only=True).sheetnames
    src = path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(src)) as zin, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item)
            m = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", item.filename)
            if m:
                name = names[int(m.group(1)) - 1]

                def sub(mm, name=name):
                    v = values.get((name, mm.group(1)))
                    if v is None:
                        return mm.group(0)
                    attrs = re.sub(r'\st="\w+"', "", mm.group(2))
                    if isinstance(v, (int, float)):
                        return f'<c r="{mm.group(1)}"{attrs}>{mm.group(3)}<v>{v}</v></c>'
                    return f'<c r="{mm.group(1)}"{attrs} t="str">{mm.group(3)}<v>{escape(str(v))}</v></c>'
                data = re.sub(r'<c r="([A-Z]+\d+)"([^>]*)>(<f>.*?</f>)<v\s*/?>(?:</v>)?</c>', sub, data.decode("utf-8")).encode("utf-8")
            zout.writestr(item, data)


def marked(drawing, page: int, points: list[dict], beams: list[dict]):
    """整张图上圈出数到的每一个: 绿 = 两个模型一致, 红 = 待确认。"""
    from PIL import ImageDraw, ImageFont  # noqa: PLC0415
    im = drawing.crop(page, (0, 0, 1, 1), 4200)
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=30)
    r = min(im.size) * 0.013
    marks = [(p["x"], p["y"], f"{p['no']} {p['code']['v'] or '?'}", "pending" in p["code"]) for p in points]
    marks += [(*b["at"], b["code"], any("pending" in b.get(f, {}) for f in ("exists", "section", "stirrup"))) for b in beams]
    for x, y, text, bad in marks:
        color = (220, 30, 30) if bad else (0, 140, 60)
        cx, cy = x * im.width, y * im.height
        d.ellipse((cx - r * 1.6, cy - r, cx + r * 1.6, cy + r), outline=color, width=5 if bad else 3)
        d.text((cx + r * 1.6 + 3, cy - r - 8), text, fill=color, font=font)
    return im
