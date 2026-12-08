"""人机验证识别 (browser_challenge) 单测 —— 12/08。

正向: 1688 实撞的阿里 punish 页 / 看得见的滑块 / Cloudflare 整页拦截。
反向 (最要紧): 内网字符验证码登录页、淘宝登录页里藏着的 0×0 滑块 —— 都**不能**认成要人工。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from catfish_tool_bridge import browser_challenge as bc
from catfish_tool_bridge import catfish_tools_browser


def _sig(vendors: Optional[List[str]] = None, iframes: Optional[List[str]] = None,
         phrases: Optional[List[str]] = None) -> Dict[str, Any]:
    return {"visible_vendors": vendors or [], "visible_iframes": iframes or [], "phrases": phrases or []}


# ── 正向 ────────────────────────────────────────────────────────────

def test_aliyun_punish_page_by_url() -> None:
    # 12/08 1688 实撞的地址形状
    url = "https://s.1688.com//selloffer/offer_search.htm/_____tmd_____/punish?x5secdata=xf"
    assert bc.classify(url, "验证码拦截", _sig()) == {"vendor": "aliyun", "kind": "page"}


def test_aliyun_punish_page_by_title_only() -> None:
    assert bc.classify("https://x.example.com/a", "验证码拦截", None) == {"vendor": "aliyun", "kind": "page"}


def test_visible_nocaptcha_slider() -> None:
    hit = bc.classify("https://login.taobao.com/", "登录", _sig(vendors=["aliyun"]))
    assert hit == {"vendor": "aliyun", "kind": "widget"}


def test_cloudflare_interstitial() -> None:
    assert bc.classify("https://a.example.com/", "Just a moment...", _sig())["vendor"] == "cloudflare"


def test_visible_recaptcha_checkbox_iframe() -> None:
    sig = _sig(iframes=["https://www.google.com/recaptcha/api2/anchor?ar=1&k=abc&size=normal"])
    assert bc.classify("https://a.example.com/", "Sign in", sig)["vendor"] == "recaptcha"


def test_generic_slider_phrase() -> None:
    sig = _sig(phrases=["向右滑动完成验证"])
    assert bc.classify("https://a.example.com/", "登录", sig) == {"vendor": "generic", "kind": "widget"}


# ── 反向 ────────────────────────────────────────────────────────────

def test_intranet_char_captcha_login_is_not_challenge() -> None:
    """内网登录页上的「请输入验证码」+ 字符图片: 小鲶自己识别, 不交给员工。
    _COLLECT_JS 在这种页面上收不到任何厂商信号 (见 _PAGE_TEXT_MARKERS 不含「请输入验证码」)。"""
    assert "请输入验证码" not in bc._PAGE_TEXT_MARKERS
    assert bc.classify("http://10.10.40.102/eis/login", "EIS 登录", _sig()) is None


def test_hidden_nocaptcha_on_taobao_login_is_not_challenge() -> None:
    """淘宝登录页常驻一套 0×0 的 nc 滑块 DOM (12/08 实测) —— JS 只收看得见的, 这里信号为空。"""
    assert bc.classify("https://login.taobao.com/?redirect_url=x", "全球领先的采购批发平台,批发网", _sig()) is None


def test_invisible_recaptcha_is_not_challenge() -> None:
    sig = _sig(iframes=["https://www.google.com/recaptcha/api2/anchor?k=abc&size=invisible"])
    assert bc.classify("https://a.example.com/", "Shop", sig) is None


def test_ordinary_page() -> None:
    assert bc.classify("https://www.example.com/", "Example", _sig(iframes=["https://www.youtube.com/embed/x"])) is None


@pytest.mark.parametrize("bad", [None, [], "x", {"visible_vendors": "aliyun"}, {"visible_vendors": [1, None]},
                                 {"visible_iframes": "https://hcaptcha.com/captcha"}, {"phrases": "向右滑动完成验证"}])
def test_dirty_signals_never_raise(bad: Any) -> None:
    assert bc.classify("https://a.example.com/", "x", bad) is None


def test_collect_js_has_no_char_captcha_phrase() -> None:
    # 防有人往提示语里加「验证码」这种宽词, 把字符码页面也拦下来
    for p in bc._PAGE_TEXT_MARKERS:
        assert "验证码" not in p


# ── detect / annotate ──────────────────────────────────────────────

class _Page:
    def __init__(self, url: str, title: str, signals: Any = None, raise_eval: bool = False) -> None:
        self.url, self._title, self._signals, self._raise = url, title, signals, raise_eval

    def title(self) -> str:
        return self._title

    def evaluate(self, _js: str, *_a: Any) -> Any:
        if self._raise:
            raise RuntimeError("boom")
        return self._signals


def test_detect_survives_evaluate_error() -> None:
    assert bc.detect(_Page("https://a.example.com/", "x", raise_eval=True)) is None
    # 地址已经说明问题时, evaluate 挂了也认得出
    hit = bc.detect(_Page("https://s.1688.com/_____tmd_____/punish?x=1", "x", raise_eval=True))
    assert hit and hit["vendor"] == "aliyun" and hit["page_url"].startswith("https://s.1688.com")


def test_annotate_shape() -> None:
    hit = {"vendor": "aliyun", "kind": "page", "page_url": "https://s.1688.com/_____tmd_____/punish", "page_title": "验证码拦截"}
    out = bc.annotate({"type": "ok", "summary": "已 navigate"}, hit)
    assert out["needs_human_verification"] is True
    assert out["site"] == "s.1688.com"
    assert out["vendor_label"] == "阿里滑块验证"
    assert "停下" in out["hint_for_llm"] and "不要拖" in out["hint_for_llm"]
    assert out["summary"].startswith("[需要员工完成阿里滑块验证]")


def test_annotate_noop_when_no_hit() -> None:
    r = {"type": "ok", "summary": "s"}
    assert bc.annotate(dict(r), None) == r


def test_with_challenge_skips_error_results() -> None:
    page = _Page("https://s.1688.com/_____tmd_____/punish", "验证码拦截")
    err = {"type": "error", "error": "x"}
    assert catfish_tools_browser._with_challenge(dict(err), page) == err
    ok = catfish_tools_browser._with_challenge({"type": "ok", "summary": ""}, page)
    assert ok["needs_human_verification"] is True
