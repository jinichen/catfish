"""认出「网站要真人验证」—— 滑块 / 点选 / 拼图 / 整页人机拦截 (12/08)。

# 为什么要有

12/08 测 1688 查价: 没登录的浏览器连搜几次就被阿里的滑块拦下 (地址跳到
`/_____tmd_____/punish`, 标题「验证码拦截」)。小鲶没有拖动工具, 也不该有 ——
这类验证就是用来拦自动程序的, 绕过它等于破第三方的防护, 而且轨迹 / 指纹检测
也绕不稳, 最后封的是员工自己的账号。

正确做法是交给员工: 鲶鱼浏览器就在员工眼前, 拖一下两秒。这里只负责**认出来**,
工具结果带上 `needs_human_verification`, Companion 弹「已完成，继续」按钮,
SOUL 规定小鲶看到就停。

# 跟原来的字符验证码互不干扰

登录表单上的图片字符码 (内网「请输入验证码」那种) 仍由小鲶自己识别
(catfish_recognize_captcha), **不在这里认**。这里只认几家人机验证厂商的特征,
字符码页面上没有这些东西 —— test_browser_challenge 有一条反向测试钉住。

登录页本身也不算: 登录走凭据流程 (secret_for_site / needs_username)。

# 判据: 必须「看得见」

1688 跳去的淘宝登录页里**常驻**一整套 nocaptcha 滑块 DOM (`#nc_1_wrapper`
等), 宽高都是 0, 只在风控要求时才显示 (12/08 实测)。光看元素在不在就会把每个
淘宝登录页都当成要验证。所以页面里那段 JS 只收宽高 > 0、没被隐藏的元素。

整页拦截 (阿里 punish 页 / Cloudflare「Just a moment」) 看地址和标题就够了。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

# 选择器 → 厂商。只放验证组件**自己**的元素, 不放「登录框」之类通用东西。
_VENDOR_SELECTORS: Dict[str, List[str]] = {
    "aliyun": ["#nc_1_wrapper", ".nc-container", ".nc_wrapper", "#baxia-dialog-content",
               ".baxia-dialog", "#nocaptcha"],
    "geetest": [".geetest_panel_box", ".geetest_holder", ".geetest_box", ".geetest_radar_btn",
                ".geetest_slider", ".geetest_popup_wrap"],
    "netease": [".yidun_popup", ".yidun--jigsaw", ".yidun_slider", ".yidun_panel"],
    "tencent": ["#tcaptcha_iframe", "#tcaptcha_iframe_dy", "#tCaptchaDyMainWrap", "#tcaptcha_transform_dy"],
    "jd": [".JDJRV-wrap", ".JDJRV-slide", ".JDJRV-bigimg"],
    "shumei": [".shumei_captcha_wrapper", ".shumei_captcha"],
    "dingxiang": [".dx_captcha", "#dx_captcha"],
}

# iframe 地址片段 → 厂商。只认可交互的那种 (reCAPTCHA v3 / invisible 不弹题, 不算)。
_VENDOR_IFRAMES: Dict[str, List[str]] = {
    "recaptcha": ["google.com/recaptcha/api2/anchor", "recaptcha.net/recaptcha/api2/anchor",
                  "google.com/recaptcha/api2/bframe", "recaptcha.net/recaptcha/api2/bframe"],
    "hcaptcha": ["hcaptcha.com/captcha"],
    "cloudflare": ["challenges.cloudflare.com"],
    "tencent": ["captcha.qq.com", "turing.captcha.qcloud.com"],
    "aliyun": ["_____tmd_____/punish"],
}

# 整页拦截: 地址 / 标题就能定。
_PAGE_URL_MARKERS = {"_____tmd_____/punish": "aliyun", "/cdn-cgi/challenge-platform": "cloudflare"}
_PAGE_TITLE_MARKERS = {"验证码拦截": "aliyun", "Just a moment...": "cloudflare", "请稍候…": "cloudflare",
                       "Attention Required! | Cloudflare": "cloudflare"}

# 页面上看得见的提示语。只收验证组件专用的说法 ——「请输入验证码」不在里面 (那是字符码)。
_PAGE_TEXT_MARKERS = ("向右滑动完成验证", "请按住滑块，拖动到最右边", "拖动下方滑块完成拼图",
                      "请依次点击", "请按语序依次点击", "向右拖动滑块填充拼图", "请完成安全验证")

VENDOR_LABELS = {
    "aliyun": "阿里滑块验证", "geetest": "极验验证", "netease": "网易易盾验证",
    "tencent": "腾讯验证码", "jd": "京东滑块验证", "shumei": "数美验证", "dingxiang": "顶象验证",
    "recaptcha": "Google 人机验证", "hcaptcha": "hCaptcha 人机验证", "cloudflare": "Cloudflare 人机验证",
    "generic": "网页人机验证",
}

# 页面里跑的 JS: 只收集信号, 判断在 Python (能单测)。
_COLLECT_JS = r"""
(cfg) => {
  const visible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.display !== 'none' && s.visibility !== 'hidden' && Number(s.opacity || 1) > 0.05;
  };
  const sel = [];
  for (const [vendor, list] of Object.entries(cfg.selectors)) {
    for (const q of list) {
      let els = [];
      try { els = document.querySelectorAll(q); } catch (e) { continue; }
      if ([...els].some(visible)) { sel.push(vendor); break; }
    }
  }
  const iframes = [...document.querySelectorAll('iframe')].filter(visible).map(f => String(f.src || '').slice(0, 300));
  let text = '';
  try { text = (document.body && document.body.innerText || '').slice(0, 20000); } catch (e) {}
  const phrases = cfg.phrases.filter(p => text.includes(p));
  return {visible_vendors: sel, visible_iframes: iframes, phrases};
}
"""


def classify(url: str, title: str, signals: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """纯判断。认出来返 {"vendor", "kind"}, 认不出来返 None。永不抛。"""
    url = url or ""
    title = (title or "").strip()
    for marker, vendor in _PAGE_URL_MARKERS.items():
        if marker in url:
            return {"vendor": vendor, "kind": "page"}
    for marker, vendor in _PAGE_TITLE_MARKERS.items():
        if title == marker or title.startswith(marker):
            return {"vendor": vendor, "kind": "page"}
    sig = signals if isinstance(signals, dict) else {}
    raw = sig.get("visible_vendors")
    vendors = [v for v in raw if isinstance(v, str) and v in _VENDOR_SELECTORS] if isinstance(raw, list) else []
    if vendors:
        return {"vendor": vendors[0], "kind": "widget"}
    for src in (sig.get("visible_iframes") or []) if isinstance(sig.get("visible_iframes"), list) else []:
        s = str(src)
        if "size=invisible" in s:
            continue
        for vendor, frags in _VENDOR_IFRAMES.items():
            if any(f in s for f in frags):
                return {"vendor": vendor, "kind": "widget"}
    if isinstance(sig.get("phrases"), list) and sig.get("phrases"):
        return {"vendor": "generic", "kind": "widget"}
    return None


def detect(page: Any) -> Optional[Dict[str, str]]:
    """在当前页上认。任何异常都当没认出来 —— 检测不能把原本能用的工具弄坏。"""
    try:
        url, title = page.url, page.title()
    except Exception:  # noqa: BLE001
        return None
    try:
        signals = page.evaluate(_COLLECT_JS, {"selectors": _VENDOR_SELECTORS, "phrases": list(_PAGE_TEXT_MARKERS)})
    except Exception:  # noqa: BLE001
        signals = None
    hit = classify(url, title, signals)
    if hit:
        hit = {**hit, "page_url": url, "page_title": title}
    return hit


def _site(url: str) -> str:
    from urllib.parse import urlparse  # noqa: PLC0415
    try:
        return urlparse(url).hostname or url
    except Exception:  # noqa: BLE001
        return url


def annotate(result: Dict[str, Any], hit: Optional[Dict[str, str]]) -> Dict[str, Any]:
    """把认出来的结果挂到工具返回上。没认出来原样返回。"""
    if not hit or not isinstance(result, dict):
        return result
    site = _site(hit.get("page_url", ""))
    label = VENDOR_LABELS.get(hit.get("vendor", ""), VENDOR_LABELS["generic"])
    result["needs_human_verification"] = True
    result["site"] = site
    result["vendor"] = hit.get("vendor", "generic")
    result["vendor_label"] = label
    result["page_url"] = hit.get("page_url", "")
    result["page_title"] = hit.get("page_title", "")
    result["hint_for_llm"] = (
        f"⛔ {site} 弹出了{label}, 这一步要员工本人在鲶鱼浏览器里完成。现在停下: "
        f"只跟员工说一句「{site} 要人工验证，请在鲶鱼浏览器里完成，好了点「已完成，继续」」, "
        "不要点、不要拖、不要截图识别、不要换网址重试。员工说继续之后, 从刚才那一步接着做。"
    )
    result["summary"] = f"[需要员工完成{label}] " + str(result.get("summary", ""))
    return result
