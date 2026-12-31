"""用哪两个模型、怎么调。走员工自己的登录和本机网关, 权限 / 配额 / 外发记录都照常。

不同模型错的地方不一样, 所以两个一起读、互相核对; 同一个模型读两遍会错成一样 (12/31 实测)。
"""
from __future__ import annotations

import json
import re
import threading
import time

SOURCE = "plugin:toolbridge-skill-drawing-takeoff"


def _gateway() -> tuple[str, str]:
    from catfish_tool_bridge.browser_locate import GATEWAY_URL, _read_id_token  # noqa: PLC0415
    token = _read_id_token()
    if not token:
        raise RuntimeError("还没登录鲶鱼账号, 看图用不了模型")
    return GATEWAY_URL, token


def vision_models() -> list[dict]:
    import httpx  # noqa: PLC0415
    url, token = _gateway()
    with httpx.Client(timeout=20, trust_env=False) as c:
        r = c.get(f"{url}/v1/models", headers={"Authorization": f"Bearer {token}"})
    if r.status_code != 200:
        raise RuntimeError(f"拿不到模型列表 ({r.status_code})")
    return [m for m in r.json().get("data", []) if m.get("supports_vision")]


def _family(name: str) -> str:
    n = name.lower()
    return next((f for f in ("qwen", "deepseek", "gemini", "claude", "gpt", "glm", "kimi", "doubao") if f in n), n)


def choose(available: list[dict], wanted: list[str], picker: str | None) -> list[str]:
    """员工点名的优先; 没点名: 对话里选的那个 + 同范围 (内网 / 公网) 里另一家的。
    内网模型绝不自动配一个公网的 —— 图纸会出公司。"""
    by_id = {m["id"]: m for m in available}
    if wanted:
        bad = [w for w in wanted if w not in by_id]
        if bad:
            raise ValueError(f"这些模型不能看图或没有权限: {'、'.join(bad)}。能用的: {'、'.join(by_id) or '没有'}")
        return list(dict.fromkeys(wanted))[:2]
    if not available:
        raise ValueError("没有能看图的模型, 请管理员在模型页配一个支持看图的")
    if picker and picker not in by_id:
        raise ValueError(f"对话里选的模型 ({picker}) 不能看图。请员工从这些里挑: {'、'.join(by_id)}")
    first = by_id[picker] if picker else available[0]
    second = next((m for m in available if m.get("tier") == first.get("tier")
                   and _family(m["id"]) != _family(first["id"])), None)
    return [first["id"]] + ([second["id"]] if second else [])


def objects(text: str) -> list[dict]:
    """模型回答 → 对象列表。整段解析不了就逐个对象捡, 一个写坏不连累别的。"""
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    m = re.search(r"\[.*\]", t, re.S)
    if m:
        try:
            v = json.loads(m.group())
            return [o for o in v if isinstance(o, dict)]
        except ValueError:
            pass
    out = []
    for part in re.findall(r"\{[^{}]*\}", t):
        try:
            v = json.loads(part)
        except ValueError:
            continue
        if isinstance(v, dict):
            out.append(v)
    return out


class Reader:
    """带重试地问一个模型。限流 / 超时记下来, 不换别的模型顶替。"""

    def __init__(self, deadline: float):
        self.url, self.token = _gateway()
        self.deadline = deadline
        self.errors: dict[str, list[str]] = {}
        self.calls = 0
        self._lock = threading.Lock()

    def ask(self, model: str, prompt: str, images: list[str]) -> list[dict] | None:
        """返回对象列表; 没读成返回 None (跟「图上没有」的空列表是两回事)。"""
        import httpx  # noqa: PLC0415
        content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": u}} for u in images]
        why = ""
        for attempt in range(3):
            left = self.deadline - time.monotonic()
            if left < 8:
                why = why or "时间不够"
                break
            with self._lock:
                self.calls += 1
            try:
                with httpx.Client(timeout=min(90, left), trust_env=False) as c:
                    r = c.post(f"{self.url}/v1/chat/completions?catfish_source={SOURCE}",
                               headers={"Authorization": f"Bearer {self.token}", "X-Catfish-Thinking": "off"},
                               json={"model": model, "messages": [{"role": "user", "content": content}],
                                     "temperature": 0, "max_tokens": 8000, "stream": False})
            except httpx.HTTPError as e:
                why = f"连接失败 ({type(e).__name__})"
                continue
            if r.status_code == 200:
                text = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                got = objects(text)
                if got or re.search(r"\[\s*\]", text):
                    return got
                why = "回答不是要求的格式"
                continue
            why = "限流或额度不够 (429)" if r.status_code == 429 or '"code": 429' in r.text else f"模型返回 {r.status_code}"
            if r.status_code in (401, 403, 413):
                break
            time.sleep(min(2 + 4 * attempt, max(0.0, self.deadline - time.monotonic())))
        with self._lock:
            self.errors.setdefault(model, []).append(why)
        return None
