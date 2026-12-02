"""10/31 /api/me 带 customer (中央 .env CATFISH_CUSTOMER, 默认空) —— Companion 据此决定加载哪份客户 SOUL。"""
from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch):
    logging.disable(logging.CRITICAL)
    from catfish_gateway import db
    from catfish_gateway.app import app
    from catfish_gateway.auth import User, get_current_user

    async def _no_meta(_email):
        return None

    monkeypatch.setattr(db, "fetch_user_metadata", _no_meta)
    app.dependency_overrides[get_current_user] = lambda: User(sub="alice@x.com", role="employee", department="d")
    yield TestClient(app)
    app.dependency_overrides.clear()
    logging.disable(logging.NOTSET)


def test_没配客户_返空(client, monkeypatch):
    monkeypatch.delenv("CATFISH_CUSTOMER", raising=False)
    assert client.get("/api/me").json()["customer"] == ""


def test_配了客户_返小写(client, monkeypatch):
    monkeypatch.setenv("CATFISH_CUSTOMER", " ACME ")
    assert client.get("/api/me").json()["customer"] == "acme"


# ── 12/02 客户专属 SOUL 由中央下发: GET /v1/edge/customer-soul ──────────────

@pytest.fixture()
def fake_hermes_home(tmp_path, monkeypatch):
    from catfish_gateway import identity_inject

    home = tmp_path / "hermes"
    home.mkdir()
    monkeypatch.setattr(identity_inject, "_hermes_home", lambda: home)
    identity_inject._cache._store.clear()
    yield home
    identity_inject._cache._store.clear()


def test_customer_soul_没配客户_全空(client, fake_hermes_home, monkeypatch):
    monkeypatch.delenv("CATFISH_CUSTOMER", raising=False)
    (fake_hermes_home / "SOUL_ACME.md").write_text("不该下发", encoding="utf-8")
    assert client.get("/v1/edge/customer-soul").json() == {"customer": "", "content": ""}


def test_customer_soul_配了客户_下发文件内容(client, fake_hermes_home, monkeypatch):
    monkeypatch.setenv("CATFISH_CUSTOMER", " ACME ")
    (fake_hermes_home / "SOUL_ACME.md").write_text("# ACME\n.example-corp.cn → http", encoding="utf-8")
    r = client.get("/v1/edge/customer-soul")
    assert r.status_code == 200
    assert r.json() == {"customer": "acme", "content": "# ACME\n.example-corp.cn → http"}


def test_customer_soul_配了客户但没文件_内容空(client, fake_hermes_home, monkeypatch):
    monkeypatch.setenv("CATFISH_CUSTOMER", "byd")
    (fake_hermes_home / "SOUL_ACME.md").write_text("别家的", encoding="utf-8")
    assert client.get("/v1/edge/customer-soul").json() == {"customer": "byd", "content": ""}


def test_customer_soul_要鉴权(monkeypatch):
    """跟 /api/me 一样走 get_current_user: 不带 token 不给。"""
    logging.disable(logging.CRITICAL)
    try:
        from catfish_gateway.app import app

        app.dependency_overrides.clear()
        monkeypatch.setenv("CATFISH_CUSTOMER", "acme")
        r = TestClient(app).get("/v1/edge/customer-soul")
        assert r.status_code == 401
    finally:
        logging.disable(logging.NOTSET)
