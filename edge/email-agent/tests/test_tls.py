"""收发信 TLS 上下文: Windows 走系统证书校验 (truststore), 其它平台不变。"""

from __future__ import annotations

import smtplib
import ssl
import sys
import types

import pytest

from catfish_email import smtp_send, tls


class _FakeTrustCtx:
    def __init__(self, protocol):
        self.protocol = protocol


def _fake_truststore(monkeypatch):
    mod = types.ModuleType("truststore")
    mod.SSLContext = _FakeTrustCtx
    monkeypatch.setitem(sys.modules, "truststore", mod)


def test_windows_uses_system_verifier(monkeypatch):
    monkeypatch.setattr(tls.sys, "platform", "win32")
    _fake_truststore(monkeypatch)
    ctx = tls.client_context()
    assert isinstance(ctx, _FakeTrustCtx)
    assert ctx.protocol == ssl.PROTOCOL_TLS_CLIENT


def test_windows_without_truststore_still_verifies(monkeypatch):
    monkeypatch.setattr(tls.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "truststore", None)  # import 失败
    default = object()
    monkeypatch.setattr(tls.ssl, "create_default_context", lambda: default)
    assert tls.client_context() is default  # 照常校验, 不会放宽


def test_other_platforms_unchanged(monkeypatch):
    monkeypatch.setattr(tls.sys, "platform", "darwin")
    _fake_truststore(monkeypatch)
    ctx = tls.client_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED


def test_cert_error_is_explained():
    msg = tls.describe_error(ssl.SSLCertVerificationError("x"))
    assert "证书校验没通过" in msg
    assert tls.describe_error(TimeoutError()) == "TimeoutError"


def test_smtp_ssl_uses_client_context(monkeypatch):
    sentinel = object()
    seen = {}
    monkeypatch.setattr(smtp_send, "client_context", lambda: sentinel)

    def fake_smtp_ssl(host, port, timeout, context):
        seen["context"] = context
        raise ssl.SSLCertVerificationError("bad chain")

    monkeypatch.setattr(smtplib, "SMTP_SSL", fake_smtp_ssl)
    cfg = types.SimpleNamespace(
        host="imap.example.com", port=993, user="u@example.com",
        password="p", redacted=lambda: "u@example.com",
    )
    env = {smtp_send.HOST_ENV: "smtp.example.com", smtp_send.PORT_ENV: "465"}
    with pytest.raises(smtp_send.SmtpError) as info:
        smtp_send.send(cfg, b"raw", ["a@example.com"], env=env)
    assert seen["context"] is sentinel
    assert "证书校验没通过" in str(info.value)
