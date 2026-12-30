"""失败切换的管理接口 (12/31): 保存时的拦截 / 总开关 / 测试 / 记录 / 员工提示。

fixture 从 test_admin_models_api 复用 (内存版 store)。真 SQL 在 test_fallback_real_pg.py。
"""
from __future__ import annotations

import pytest

from .test_admin_models_api import _model, client  # noqa: F401


def _put(c, name, **kw):
    return c.put(f"/api/admin/models/{name}", json=_model(name, **kw))


def _fb(*chain, on_errors=("rate_limit",)):
    return {"chain": list(chain), "on_errors": list(on_errors)}


@pytest.fixture()
def models(client):  # noqa: F811
    c, store, *_ = client
    for name, kw in {
        "pub1": {}, "pub2": {}, "pub3": {}, "priv1": {"tier": "private"}, "priv2": {"tier": "private"},
        "emb": {"mode": "embedding"},
    }.items():
        assert _put(c, name, **kw).status_code == 200, name
    return c, store


@pytest.mark.parametrize("tier, fallback, why", [
    ("private", _fb("pub1"), "内网模型不能切到公网"),
    ("private", _fb("priv2", "pub1"), "pub1"),
    ("public", _fb("m"), "不能选自己"),
    ("public", _fb("没有"), "不存在"),
    ("public", _fb("emb"), "用途不同"),
    ("public", _fb("pub1", "pub1"), "重复"),
    ("public", _fb("pub1", "pub2", "pub3"), "最多加 2 个"),
    ("public", _fb("pub1", on_errors=()), "一个触发原因都没勾"),
])
def test_配错了保存时就拦(models, tier, fallback, why):
    c, store = models
    r = _put(c, "m", tier=tier, fallback=fallback)
    assert r.status_code == 400 and why in r.json()["detail"], r.text
    assert "m" not in store


def test_配对了能存_老写法换成原因名(models):
    c, store = models
    assert _put(c, "m", tier="private", fallback=_fb("priv1", "priv2")).status_code == 200
    r = _put(c, "m2", fallback={"on_errors": [429, 503, "rate limit"], "chain": ["pub1", "priv1"], "max_hops": 2})
    assert r.status_code == 200, r.text
    assert store["m2"]["fallback"] == {"on_errors": ["rate_limit", "upstream"], "chain": ["pub1", "priv1"]}


def test_总开关(models, monkeypatch):
    from catfish_gateway import model_store as MS

    c, _ = models
    state = {"on": False}
    monkeypatch.setattr(MS, "auto_fallback", lambda: state["on"])
    monkeypatch.setattr(MS, "set_auto_fallback", lambda on: state.update(on=on))
    assert c.get("/api/admin/models").json()["auto_fallback"] is False
    assert c.put("/api/admin/model-fallback", json={"enabled": "yes"}).status_code == 400
    assert c.put("/api/admin/model-fallback", json={"enabled": True}).status_code == 200
    assert c.get("/api/admin/models").json()["auto_fallback"] is True


def test_不是管理员不能碰(client):  # noqa: F811
    c, _store, as_role, app, dep = client
    app.dependency_overrides[dep] = as_role("employee")
    assert c.put("/api/admin/model-fallback", json={"enabled": True}).status_code == 403
    assert c.post("/api/admin/model-fallback-test", json={"chain": ["x"]}).status_code == 403
    assert c.get("/api/admin/model-switches").status_code == 403


def test_测试切换_真的去问每个备用(models, monkeypatch):
    import litellm

    from catfish_gateway import quota

    monkeypatch.setenv("K", "k")
    monkeypatch.setattr(quota, "record_usage", lambda **_: None)
    c, _ = models
    asked = []

    async def fake(**p):
        asked.append(p["model"])
        return {"ok": 1}

    monkeypatch.setattr(litellm, "acompletion", fake)
    r = c.post("/api/admin/model-fallback-test",
               json={"name": "m", "tier": "private", "mode": "chat", "chain": ["pub1", "priv1"]}).json()["results"]
    assert r[0] == {"model": "pub1", "ok": False, "problem": "内网模型不能切到公网"}
    assert r[1]["model"] == "priv1" and r[1]["ok"] is True
    assert len(asked) == 1, "公网那个不许真的发过去"

    async def boom(**_p):
        raise RuntimeError("Error code: 401 - Incorrect API key provided")

    monkeypatch.setattr(litellm, "acompletion", boom)
    r = c.post("/api/admin/model-fallback-test",
               json={"name": "m", "tier": "public", "mode": "chat", "chain": ["pub1"]}).json()["results"]
    assert r[0]["ok"] is False and r[0]["problem"]


def test_员工只问得到自己的(client, monkeypatch):  # noqa: F811
    from catfish_gateway import model_store as MS
    from catfish_gateway import model_switches

    c, _store, as_role, app, dep = client
    app.dependency_overrides[dep] = as_role("employee")
    seen = []

    def last(user, sessions, within):
        seen.append((user, sessions, within))
        return {"from_model": "a", "to_model": "b", "reason": "rate_limit"}

    monkeypatch.setattr(model_switches, "last_for", last)
    monkeypatch.setattr(MS, "auto_fallback", lambda: False)
    url = "/api/me/model-switch?session=s1,s0&within_s=30"
    assert c.get(url).json() == {"switch": None} and not seen, "没开总开关不用查库"
    MS.upsert_model("m", _model("m"), "x")   # 代次变一下, 配置才会重读
    monkeypatch.setattr(MS, "auto_fallback", lambda: True)
    r = c.get("/api/me/model-switch?session=s1,s0&within_s=30", headers={"X-Catfish-User": "other@x.com"})
    assert r.json() == {"switch": {"from": "a", "to": "b", "reason": "限流"}}
    assert seen == [("admin@x.com", ("s1", "s0"), 30.0)], "带别人的邮箱也只能查自己"
