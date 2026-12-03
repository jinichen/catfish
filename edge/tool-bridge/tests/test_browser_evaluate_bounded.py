"""browser_evaluate 的返回值有上限 (12/03)。

12/03 小鲶在网页表格里 evaluate 返回了选区对象 (连着整个工作簿), page.evaluate 把它整个序列化回来,
一次把工具服务撑到 20 GB、整台 Mac 换页卡死。现在走 evaluate_handle + 页面里按上限转好再传。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from contextlib import contextmanager
from typing import Any

import pytest

from catfish_tool_bridge import catfish_tools_browser as cb
from catfish_tool_bridge import catfish_tools_browser_actions as actions
from catfish_tool_bridge.catfish_tools_browser_bounded import BOUNDED_LIMITS, BOUNDED_SERIALIZE_JS


class _Handle:
    def __init__(self, value: Any, cut: bool) -> None:
        self.value, self.cut, self.disposed, self.got_limits = value, cut, False, None

    def evaluate(self, js: str, limits: Any) -> Any:
        assert js == BOUNDED_SERIALIZE_JS
        self.got_limits = limits
        return [self.value, self.cut]

    def dispose(self) -> None:
        self.disposed = True


class _Page:
    url = "https://sheet.example/doc"

    def __init__(self, handle: _Handle | None = None, err: Exception | None = None) -> None:
        self.handle, self.err, self.expr = handle, err, None

    def set_default_timeout(self, _ms: int) -> None:
        pass

    def evaluate(self, *_a: Any) -> Any:
        raise AssertionError("不能再用 page.evaluate: 返回大对象会整个序列化回 Python")

    def evaluate_handle(self, expr: str) -> _Handle:
        self.expr = expr
        if self.err:
            raise self.err
        return self.handle

    def title(self) -> str:
        return "表格"


def _run(monkeypatch: pytest.MonkeyPatch, page: _Page, expr: str = "window.x") -> dict:
    @contextmanager
    def fake_pw():
        yield object()

    monkeypatch.setattr(cb, "_import_playwright", lambda: fake_pw)
    monkeypatch.setattr(cb, "_connect_playwright_browser", lambda _p: (None, None, page))
    return actions._browser_evaluate_impl({"expression": expr})


def test_走句柄_页面里转好_句柄释放(monkeypatch: pytest.MonkeyPatch) -> None:
    h = _Handle({"a": 1}, cut=False)
    page = _Page(h)
    r = _run(monkeypatch, page, "  document.title  ")
    assert r["type"] == "ok" and r["value"] == {"a": 1} and "note" not in r
    assert page.expr == "document.title"
    assert h.disposed and h.got_limits == BOUNDED_LIMITS


def test_截过的结果带提示_大对象给前4000字的JSON(monkeypatch: pytest.MonkeyPatch) -> None:
    big = {f"k{i}": "v" * 50 for i in range(200)}
    r = _run(monkeypatch, _Page(_Handle(big, cut=True)))
    assert r["type"] == "ok"
    assert "note" in r
    assert isinstance(r["value"], str) and r["value"].startswith('{"k0"') and "JSON 截断" in r["value"]


def test_JS出错照旧报错(monkeypatch: pytest.MonkeyPatch) -> None:
    r = _run(monkeypatch, _Page(err=RuntimeError("SyntaxError: Unexpected end of input")), "let x = ")
    assert r["type"] == "error" and "JS 执行失败" in r["error"]


@pytest.mark.skipif(shutil.which("node") is None, reason="没有 node")
def test_序列化JS_巨大循环对象图也有上限() -> None:
    """在 node 里跑页面那段 JS: 40 万个互相引用的单元格 (像表格的工作簿模型)。"""
    script = f"""
const ser = {BOUNDED_SERIALIZE_JS};
const lim = {json.dumps(BOUNDED_LIMITS)};
const wb = {{sheets: []}};
for (let s = 0; s < 4; s++) {{
  const sheet = {{wb, name: 'S' + s, cells: []}};
  for (let i = 0; i < 100000; i++) sheet.cells.push({{sheet, r: i, v: 'value ' + i, style: {{font: 'Arial'}}}});
  wb.sheets.push(sheet);
}}
const flat = Array.from({{length: 300}}, (_, i) => i);
const longs = Array.from({{length: 5000}}, () => 'y'.repeat(3000));
const misc = {{f: function foo() {{}}, n: NaN, d: new Date(0), m: new Map([[1, 'a']]), s: new Set([1, 2]), u: undefined}};
const t0 = Date.now();
const [sel, selCut] = ser({{range: wb.sheets[0].cells.slice(0, 5), wb}}, lim);
const ms = Date.now() - t0;
console.log(JSON.stringify({{
  selLen: JSON.stringify(sel).length, selCut, ms,
  flat: ser(flat, lim), longsLen: JSON.stringify(ser(longs, lim)[0]).length, longsCut: ser(longs, lim)[1],
  misc: ser(misc, lim)[0],
}}));
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert r["selCut"] is True
    assert r["selLen"] < 3_000_000, "选区对象应只带回有限的一部分"
    assert r["ms"] < 5000
    assert r["flat"] == [list(range(300)), False], "几百项的普通数组要完整带回"
    assert r["longsCut"] is True and r["longsLen"] < 700_000, "字符串总量有上限"
    assert r["misc"] == {
        "f": "[函数 foo]", "n": "NaN", "d": "1970-01-01T00:00:00.000Z",
        "m": {"1": "a"}, "s": [1, 2], "u": None,
    }
