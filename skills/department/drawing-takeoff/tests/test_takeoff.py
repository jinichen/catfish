"""图纸算量: 不联网, 用假的模型回答验证切块 / 去重 / 核对 / 出表。"""
import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("PIL")
pytest.importorskip("openpyxl")
pdfium = pytest.importorskip("pypdfium2")

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def skill():
    spec = importlib.util.spec_from_file_location("catfish_skill_drawing_takeoff", ROOT / "script.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


A, B = "qwen-x", "deepseek-x"
AVAIL = [{"id": A, "tier": "public", "supports_vision": True}, {"id": B, "tier": "public", "supports_vision": True},
         {"id": "qwen-in", "tier": "private", "supports_vision": True}]


# ── 纯计算 ─────────────────────────────────────────────────

def test_code_and_rebar_normalise(skill):
    c = skill.takeoff.c
    assert c.code(" kl-1（3A） ") == "KL-1"
    assert c.code("JC2a") == "JC2a" != c.code("JC2")
    assert c.rebar("Φ8@100/200(2)") == c.rebar("c8@100/200(2)") == c.rebar("¡¡8@100/200(2)")
    assert c.rebar("8@100") != c.rebar("8@150")
    assert c.section("200 × 700") == c.section("200x700") == "200x700"


def test_tiles_cover_the_whole_sheet(skill):
    for size in ((841, 594), (594, 841), (1200, 594), (100, 100)):
        ts = skill.sheets.tiles(size, 0.33)
        assert min(t[0] for t in ts) == 0 and min(t[1] for t in ts) == 0
        assert max(t[2] for t in ts) == pytest.approx(1) and max(t[3] for t in ts) == pytest.approx(1)
        xs = sorted({(t[0], t[2]) for t in ts})
        assert all(b[0] < a[1] for a, b in zip(xs, xs[1:]))   # 相邻有重叠, 没有缝


def _lab(code, x, y, tile=0, status="ok", reads=None):
    return {"code": code, "x": x, "y": y, "tile": tile, "margin": 100, "plan": "图", "status": status,
            "reads": reads or [code, code], "relook": []}


def test_same_label_read_in_two_tiles_counts_once(skill):
    c = skill.takeoff.c
    got = c.dedupe([_lab("JC1", .30, .30, 0), _lab("JC1", .31, .30, 1), _lab("JC1", .50, .30, 1)], 1.4)
    assert len(got) == 2


def test_misplaced_read_is_not_counted_twice(skill):
    """12/31 真撞到: 一个模型把位置报偏 0.07, 40 个基础数成 43 个。放大重读要能认出是同一个。"""
    c = skill.takeoff.c
    old = [_lab("JC2a", .60, .30), _lab("JC2", .66, .30, status="check", reads=["JC2a", "JC2"])]
    fresh = [(_lab("JC2a", .605, .30), _lab("JC2a", .604, .30)), (_lab("JC2", .73, .30), _lab("JC2", .73, .301))]
    got = c.settle(old, fresh, 1.4)
    assert sorted(i["code"] for i in got) == ["JC2", "JC2a"]
    assert all(i["status"] == "ok" for i in got)


def test_still_disputed_after_reread_stays_pending(skill):
    c = skill.takeoff.c
    old = [_lab("JC4", .1, .1), _lab("JC4", .5, .5, status="check", reads=["JC4", None])]
    got = c.settle(old, [(_lab("JC4", .5, .5), None)], 1.4)
    assert [i["status"] for i in got] == ["ok", "check"]
    assert got[1]["reads"] == ["JC4", None] and got[1]["relook"] == ["JC4", None] and got[1]["code"] == "JC4"


def test_misread_door_code_pairs_into_one_row(skill):
    c = skill.takeoff.c
    x, y = {"code": "FM乙1621", "w": 1600, "h": 2100, "total": 18}, {"code": "FMZ1621", "w": 1600, "h": 2100, "total": 18}
    assert c.pair_rows([x], [y], lambda r: r["code"], ("w", "h", "total")) == [(x, y)]


def test_same_door_code_twice_keeps_both_rows(skill):
    c = skill.takeoff.c
    r1, r2 = {"code": "M1", "w": 1, "h": 2, "total": 3}, {"code": "M1", "w": 9, "h": 8, "total": 7}
    assert c.pair_rows([r1, r2], [r2, r1], lambda r: r["code"], ("w", "h", "total")) == [(r1, r1), (r2, r2)]


def test_broken_json_keeps_the_good_objects(skill):
    f = skill.models.objects
    assert f('```json\n[{"code":"JC1"},{"code":"JC2",x:}, {"code":"JC3"}]```') == [{"code": "JC1"}, {"code": "JC3"}]
    assert f("[]") == []


# ── 选模型 ─────────────────────────────────────────────────

def test_second_model_is_another_family_same_tier(skill):
    assert skill.models.choose(AVAIL, [], A) == [A, B]


def test_private_model_never_paired_with_public(skill):
    assert skill.models.choose(AVAIL, [], "qwen-in") == ["qwen-in"]


def test_picker_that_cannot_see_is_an_error_not_a_swap(skill):
    with pytest.raises(ValueError, match="不能看图"):
        skill.models.choose(AVAIL, [], "text-only")


# ── 整条走一遍 (假模型, 真 PDF) ────────────────────────────

LABELS = [("JC1", .2, .2), ("JC2", .5, .2), ("JC1", .8, .2), ("JC2a", .2, .5), ("JC2", .5, .5)]


@pytest.fixture()
def pdf(tmp_path):
    """一页 A1 横放的 PDF, 画几个黑块占位 (内容由假模型回答)。"""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (2378, 1682), "white")
    d = ImageDraw.Draw(im)
    for _c, x, y in LABELS:
        d.rectangle((x * 2378 - 60, y * 1682 - 60, x * 2378 + 60, y * 1682 + 60), fill="black")
    f = tmp_path / "图纸 1.pdf"
    im.save(f, "PDF", resolution=72)
    return f


class FakeReader:
    """按截图的位置回答: 拿 crop 时记下的框, 算出块里有哪些标注。"""
    fail: set = set()

    def __init__(self, _deadline):
        self.errors, self.calls = {}, 0

    def ask(self, model, prompt, images):
        self.calls += 1
        if model in self.fail:
            self.errors.setdefault(model, []).append("限流或额度不够 (429)")
            return None
        if "图签" in prompt:
            return [{"kind": "平面图", "title": "基础平面布置图", "box": [50, 50, 950, 700]},
                    {"kind": "表格", "title": "独基尺寸配筋表", "box": [50, 800, 300, 950]}]
        if "尺寸配筋表" in prompt:
            return [{"code": "JC1", "A": 1500, "B": 1500, "H": "800", "r1": "Φ14@120", "r2": "Φ14@120"},
                    {"code": "JC2", "A": 2000, "B": 2000 if model == A else 2200, "H": "800", "r1": "14@120", "r2": "14@120"}]
        l, t, r, b = json.loads(images[0])
        out = []
        for i, (cd, x, y) in enumerate(LABELS):
            if l < x < r and t < y < b and not (i == 4 and model == B):   # 第 5 个乙模型看不见
                out.append({"code": cd, "x": (x - l) / (r - l) * 1000, "y": (y - t) / (b - t) * 1000})
        return out


@pytest.fixture()
def wired(skill, monkeypatch):
    real = skill.sheets.Drawing.crop

    def crop(self, page, box, long_px):
        im = real(self, page, box, min(long_px, 500))
        im.info["box"] = json.dumps(list(box))
        return im
    monkeypatch.setattr(skill.sheets.Drawing, "crop", crop)
    monkeypatch.setattr(skill.sheets, "data_url", lambda im: im.info.get("box", "[0,0,1,1]"))
    monkeypatch.setattr(skill.models, "vision_models", lambda: AVAIL)
    monkeypatch.setattr(skill.models, "Reader", FakeReader)
    monkeypatch.setattr(skill, "_picker", lambda: A)
    monkeypatch.setattr(FakeReader, "fail", set())
    return skill


def test_first_call_only_asks(wired, pdf, monkeypatch):
    monkeypatch.setattr(wired.models, "Reader", None)   # 真去读就炸
    r = wired.render_takeoff(str(pdf))
    assert r["status"] == "need_confirm" and r["leaves_company"] and r["models"] == [A, B]
    assert "出公司" in r["say"]


def test_end_to_end_counts_formulas_and_pending(wired, pdf, tmp_path):
    from openpyxl import load_workbook
    r = wired.render_takeoff(str(pdf), confirmed=True, output_dir=str(tmp_path / "o"))
    assert r["ok"] and r["status"] == "done", r
    assert r["totals"]["独立基础个数"] == 5
    assert any("JC2a" in d for d in r["doubts"])               # 平面图有, 表里没有
    fields = {(p["where"], p["field"]) for p in r["pending"]}
    assert ("JC2", "宽") in fields and len(fields) == 2          # 宽读得不一样 + 第 5 个只有一个模型看到
    f, v = (load_workbook(r["files"][0], data_only=x)["独立基础"] for x in (False, True))
    rows = {f.cell(i, 1).value: i for i in range(3, 6)}
    assert f.cell(rows["JC1"], 2).value.startswith("=COUNTIFS") and v.cell(rows["JC1"], 2).value == 2
    assert v.cell(rows["JC1"], 7).value == pytest.approx(3.6)
    assert f.cell(rows["JC2"], 4).value.startswith("=待确认!$H$")
    assert Path(r["files"][1]).stat().st_size > 1000


def test_one_model_down_is_reported_not_hidden(wired, pdf, tmp_path, monkeypatch):
    monkeypatch.setattr(FakeReader, "fail", {B})
    r = wired.render_takeoff(str(pdf), confirmed=True, output_dir=str(tmp_path / "o"))
    assert r["ok"] and any(B in t and "没读成" in t for t in r["not_read"])
    assert r["model_errors"][B] == ["限流或额度不够 (429)"]
    assert r["pending_count"] >= 5   # 没有核对过的不能当成一致


def test_both_models_down_fails(wired, pdf, tmp_path, monkeypatch):
    monkeypatch.setattr(FakeReader, "fail", {A, B})
    r = wired.render_takeoff(str(pdf), confirmed=True, output_dir=str(tmp_path / "o"))
    assert r["ok"] is False and "429" in r["error"]


def test_out_of_time_then_continue(wired, pdf, tmp_path, monkeypatch):
    doc = pdfium.PdfDocument.new()
    src = pdfium.PdfDocument(str(pdf))
    doc.import_pages(src, [0])
    doc.import_pages(src, [0])
    two = tmp_path / "两页.pdf"
    doc.save(str(two))
    monkeypatch.setattr(wired, "BUDGET_S", 0.001)
    r = wired.render_takeoff(str(two), confirmed=True, output_dir=str(tmp_path / "o"))
    assert r["status"] == "partial" and r["pages_left"] == [2]
    monkeypatch.setattr(wired, "BUDGET_S", 200)
    r2 = wired.render_takeoff(str(two), confirmed=True, continue_from=r["continue_from"])
    assert r2["status"] == "done" and r2["totals"]["独立基础个数"] == 10


def test_bad_input_is_a_message(wired, pdf, tmp_path):
    assert wired.render_takeoff(str(tmp_path / "missing.pdf"))["ok"] is False
    (tmp_path / "a.dwg").write_bytes(b"x")
    assert "打印成 PDF" in wired.render_takeoff(str(tmp_path / "a.dwg"))["error"]
    assert "没有第 9 页" in wired.render_takeoff(str(pdf), pages="9")["error"]
    assert "算不了" in wired.render_takeoff(str(pdf), kinds="水电")["error"]


def test_crop_matches_on_rotated_pages(skill, tmp_path):
    """CAD 打印的 PDF 常带 /Rotate, 截的块要跟整张图对得上。"""
    from PIL import Image, ImageChops, ImageDraw
    im = Image.new("RGB", (600, 400), "white")
    ImageDraw.Draw(im).rectangle((30, 20, 200, 90), fill="black")
    base = tmp_path / "r.pdf"
    im.save(base, "PDF", resolution=72)
    for rot in (0, 90, 180, 270):
        doc = pdfium.PdfDocument(str(base))
        doc[0].set_rotation(rot)
        f = tmp_path / f"r{rot}.pdf"
        doc.save(str(f))
        d = skill.sheets.Drawing(str(f))
        whole = d.crop(1, (0, 0, 1, 1), 1200)
        box = (.0, .0, .5, .5)
        part = d.crop(1, box, 600)
        want = whole.crop((0, 0, whole.width // 2, whole.height // 2)).resize(part.size)
        diff = ImageChops.difference(part.convert("L"), want.convert("L")).point(lambda v: 255 if v > 128 else 0)
        assert sum(diff.histogram()[255:]) < part.width * part.height * 0.01, rot


def test_formula_like_text_from_drawing_is_text(skill, tmp_path):
    from openpyxl import load_workbook
    bk = skill.book.Book([], [A])
    bk.lines("x", "t", ["=cmd|calc", "=SUM(1)"])
    bk.save(tmp_path / "x.xlsx")
    ws = load_workbook(tmp_path / "x.xlsx")["x"]
    assert ws["A3"].data_type == "s"


def test_deadline_stops_asking(skill, monkeypatch):
    monkeypatch.setattr(skill.models, "_gateway", lambda: ("http://127.0.0.1:1", "t"))
    r = skill.models.Reader(time.monotonic() - 1)
    assert r.ask(A, "x", []) is None and r.calls == 0 and r.errors[A] == ["时间不够"]
