"""分享技能收哪些文件 (12/12, 1.3.21): 什么都带 (排除杂物 / 隐藏 / 密钥), 10 MB / 20 MB 上限,
没带上的告诉员工; 二进制和 Office 文件原样带, 自动脱敏不把它们改坏。"""
from __future__ import annotations

import io
import os
import zipfile

import httpx
import pytest

from catfish_tool_bridge import skill_publish
from catfish_tool_bridge import skill_publish_files as files

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4  # 不是 UTF-8


def _docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f"<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()


@pytest.fixture()
def skill(tmp_path):
    d = tmp_path / "skills" / "personal" / "report"
    (d / "templates").mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: report\nversion: 1.0.0\n---\n按模板出周报\n", encoding="utf-8")
    (d / "templates" / "周报模板.docx").write_bytes(_docx("本周完成"))
    (d / "templates" / "logo.png").write_bytes(PNG)
    (d / "fill.js").write_text("console.log('x')\n", encoding="utf-8")
    (d / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    return d


def test_带上模板图片脚本_路径用斜杠(skill):
    fm, skipped, too_big = files.collect(skill)
    assert too_big is None and skipped == []
    assert set(fm) == {"SKILL.md", "templates/周报模板.docx", "templates/logo.png", "fill.js", "data.csv"}
    assert fm["templates/logo.png"] == PNG


def test_杂物不带也不报_隐藏和密钥不带要报(skill):
    (skill / ".git").mkdir()
    (skill / ".git" / "config").write_text("x", encoding="utf-8")
    (skill / "__pycache__").mkdir()
    (skill / "__pycache__" / "a.cpython-314.pyc").write_bytes(b"\0")
    (skill / ".DS_Store").write_bytes(b"\0")
    (skill / ".env").write_text("TOKEN=1\n", encoding="utf-8")
    (skill / "server.pem").write_text("-----\n", encoding="utf-8")
    (skill / "id_rsa").write_text("-----\n", encoding="utf-8")
    fm, skipped, _ = files.collect(skill)
    assert not any(k.startswith((".git", "__pycache__", ".DS_Store")) for k in fm)
    assert {s["file"] for s in skipped} == {".env", "server.pem", "id_rsa"}
    assert ".env" not in fm and "server.pem" not in fm


def test_单个超过10MB不带要报_整个超过20MB不让发(skill):
    (skill / "big.bin").write_bytes(b"\0" * (files.MAX_FILE_BYTES + 1))
    fm, skipped, too_big = files.collect(skill)
    assert "big.bin" not in fm and too_big is None
    assert skipped[0]["file"] == "big.bin" and "10.0 MB" in skipped[0]["reason"]
    for i in range(3):
        (skill / f"part{i}.bin").write_bytes(b"\0" * (8 * 1024 * 1024))
    _, _, too_big = files.collect(skill)
    assert too_big and "20.0 MB" in too_big and "part0.bin" in too_big


@pytest.mark.skipif(os.name == "nt", reason="Windows 建软链要权限")
def test_指到目录外的软链不带(skill, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("私密", encoding="utf-8")
    (skill / "link.txt").symlink_to(secret)
    (skill / "inside.md").symlink_to(skill / "SKILL.md")
    fm, skipped, _ = files.collect(skill)
    assert "link.txt" not in fm and skipped[0]["file"] == "link.txt"
    assert "inside.md" in fm


def test_Office里的手机号扫得到():
    hits = skill_publish._scan_pii({"a.docx": _docx("联系 13800138000")})
    assert hits and hits[0].startswith("a.docx")
    assert skill_publish._scan_pii({"logo.png": PNG}) == []


def test_自动脱敏不改坏二进制和Office():
    doc = _docx("本周完成")
    fm = {"SKILL.md": "电话 13800138000\n".encode(), "logo.png": PNG, "t.docx": doc}
    new, records, _ = skill_publish._scrub_pii(fm)
    assert records and b"13800138000" not in new["SKILL.md"]
    assert new["logo.png"] is PNG and new["t.docx"] is doc


@pytest.fixture()
def upload(monkeypatch, tmp_path):
    sent: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append(req)
        return httpx.Response(200, json={"ok": True, "namespace": "personal", "name": "report", "version": "1.0.0",
                                         "review": {"status": "pending"}})

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    tok = tmp_path / "id_token"
    tok.write_text("tok", encoding="utf-8")
    monkeypatch.setattr(skill_publish, "OAUTH_ID_TOKEN_PATH", tok)
    return sent


def test_分享结果告诉员工哪些没带上_二进制原样传(skill, upload):
    (skill / "big.bin").write_bytes(b"\0" * (files.MAX_FILE_BYTES + 1))
    r = skill_publish.skill_publish({"skill_path": str(skill), "namespace": "personal"})
    assert r["ok"] is True
    assert r["skipped_files"][0]["file"] == "big.bin"
    assert "有 1 个文件没带上: big.bin" in r["summary"]
    body = upload[0].content
    assert PNG in body and "templates/周报模板.docx".encode() in body


def test_Office里有手机号_自动脱敏也拦下并说清楚(skill, upload):
    (skill / "templates" / "名单.docx").write_bytes(_docx("张三 13800138000"))
    r = skill_publish.skill_publish({"skill_path": str(skill), "namespace": "personal", "auto_scrub_pii": True})
    assert r["ok"] is False and r["scan_phase"] == "pii_postscrub"
    assert "改不了 Word" in r["error"] and "templates/名单.docx" in r["error"]
    assert upload == []


def test_整个太大_不上传(skill, upload):
    for i in range(3):
        (skill / f"part{i}.bin").write_bytes(b"\0" * (8 * 1024 * 1024))
    r = skill_publish.skill_publish({"skill_path": str(skill), "namespace": "personal"})
    assert r["ok"] is False and r["scan_phase"] == "size" and upload == []
