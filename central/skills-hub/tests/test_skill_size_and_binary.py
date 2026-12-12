"""单个技能的大小上限 + 二进制 / 中文文件名往返 (12/12)。全部虚构。"""
from __future__ import annotations

import urllib.parse

import pytest
from fastapi.testclient import TestClient

from tests.test_skill_review import EMP

MD = b"---\nname: weekly\nversion: 1.0.0\ndescription: x\n---\n\n# weekly\n"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CATFISH_HUB_ROOT", str(tmp_path / "hub"))
    monkeypatch.setenv("CATFISH_DB_URL", "")
    from catfish_skills_hub.app import app
    return TestClient(app)


def test_单个文件超过10MB_拒(client):
    from catfish_skills_hub import storage
    r = client.post("/skills/department", headers=EMP, files=[
        ("files", ("SKILL.md", MD)), ("files", ("big.bin", b"\0" * (storage.MAX_SKILL_FILE_BYTES + 1)))])
    assert r.status_code == 413 and "big.bin" in r.json()["detail"]


def test_整个超过20MB_拒(client):
    parts = [("files", (f"p{i}.bin", b"\0" * (8 * 1024 * 1024))) for i in range(3)]
    r = client.post("/skills/department", headers=EMP, files=[("files", ("SKILL.md", MD)), *parts])
    assert r.status_code == 413 and "20 MB" in r.json()["detail"]


def test_图片和中文文件名_原样存原样取(client):
    r = client.post("/skills/department", headers=EMP, files=[
        ("files", ("SKILL.md", MD)), ("files", ("templates/周报 模板.png", PNG))])
    assert r.status_code == 200, r.text
    meta = client.get("/skills/department/weekly/1.0.0", headers=EMP).json()
    assert "templates/周报 模板.png" in meta["files"]
    got = client.get("/skills/department/weekly/1.0.0/files/" + urllib.parse.quote("templates/周报 模板.png"), headers=EMP)
    assert got.status_code == 200 and got.content == PNG
