"""12/26: 不用 Foxmail 的人不该每次看到「Foxmail 的邮件没查成」; 在用的人必须看到。"""
from __future__ import annotations

import subprocess
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from catfish_email import __main__ as cli
from catfish_email import inbox
from catfish_email.adapters import apple_mail_probe, foxmail_probe
from catfish_email.adapters.base import Account, Message
from catfish_email.adapters.foxmail_mac import FoxmailMacAdapter


class DeniedDir:
    """is_dir() 是真的, 一列目录就被 macOS 拒 —— 真机上就是这样。"""

    def is_dir(self):
        return True

    def iterdir(self):
        raise PermissionError(1, "Operation not permitted")


class Mail:
    name = "apple_mail"
    read_only = False
    supports_drafts = True

    def list_accounts(self):
        return [Account(name="a", address="a@b.example", is_default=True)]

    def list_messages(self, filt):
        return [Message(id="x|1", account="a", folder="Inbox", subject="合同", sender="b", date="2026-12-26",
                        is_read=True, body_text="")]

    def search(self, *a, **k):
        return self.list_messages(None)


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.delenv("CATFISH_EMAIL_CLIENT", raising=False)
    monkeypatch.setattr(inbox.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(inbox, "_imap_configured", lambda: False)

    def go(used, mail=True, mail_skipped=None, profiles=None):
        def explicit(client):
            if client == "foxmail-mac":
                return FoxmailMacAdapter(profiles or DeniedDir())
            if client == "apple-mail" and mail:
                return Mail()
            raise inbox.DataNotFoundError(client)
        monkeypatch.setattr(inbox, "_get_adapter_explicit", explicit)
        monkeypatch.setattr(foxmail_probe, "recently_used", lambda: used)
        monkeypatch.setattr(apple_mail_probe, "skipped_but_in_use", lambda: mail_skipped)
        return [a.name for a in inbox.get_all_adapters()]
    return go


@pytest.mark.parametrize("cmd", [["search", "合同", "--json"], ["list", "--json"], ["accounts", "--json"]])
def test_unused_foxmail_is_silent_everywhere(setup, capsys, cmd):
    assert setup(used=False) == ["apple_mail"]
    assert cli.main(cmd) == 0
    out = capsys.readouterr()
    assert "Foxmail" not in out.err and "foxmail" not in out.err


@pytest.mark.parametrize("cmd", [["search", "合同", "--json"], ["list", "--json"], ["accounts", "--json"]])
def test_foxmail_in_use_still_says_so_and_mail_still_works(setup, capsys, cmd):
    """list 原来在这里整条崩掉, 「邮件」App 的信也列不出来。"""
    assert setup(used=True) == ["apple_mail", "foxmail_mac"]
    assert cli.main(cmd) == 0
    out = capsys.readouterr()
    assert "oxmail" in out.err and out.out.strip() != "[]"


def test_only_source_is_kept_so_the_reason_is_shown(setup):
    assert setup(used=False, mail=False) == ["foxmail_mac"]


def test_mail_closed_reports_only_mail(setup, capsys):
    assert setup(used=False, mail=False, mail_skipped="「邮件」App 没开") == []
    assert cli.main(["search", "合同", "--json"]) != 0
    err = capsys.readouterr().err
    assert "「邮件」App 没开" in err and "Foxmail" not in err


def test_readable_foxmail_is_kept_even_if_not_opened_lately(setup, tmp_path):
    assert setup(used=False, profiles=tmp_path) == ["apple_mail", "foxmail_mac"]


def _stamp(days_ago):
    return datetime.fromtimestamp(time.time() - days_ago * 86400, timezone.utc).strftime("%Y-%m-%d %H:%M:%S +0000")


@pytest.mark.parametrize("pgrep,installed,opened,expected", [
    (0, True, _stamp(99), True),       # 一直开着没关过
    (1, True, _stamp(3), True),
    (1, True, _stamp(99), False),
    (1, True, "(null)", True),         # 看不出来 → 当作在用
    (1, False, "", False),             # 程序已经卸了
    (3, True, _stamp(99), True),       # pgrep 自己出错
])
def test_recently_used(monkeypatch, tmp_path, pgrep, installed, opened, expected):
    monkeypatch.setattr(foxmail_probe, "_app_path", lambda: tmp_path if installed else None)
    monkeypatch.setattr(foxmail_probe, "_run", lambda *c: SimpleNamespace(
        returncode=pgrep if c[0] == "pgrep" else 0, stdout=opened))
    assert foxmail_probe.recently_used() is expected


def test_recently_used_when_tools_hang(monkeypatch):
    def hang(*c):
        raise subprocess.TimeoutExpired(c, 3)
    monkeypatch.setattr(foxmail_probe, "_run", hang)
    assert foxmail_probe.recently_used() is True


def test_probe_error_never_breaks_mail(setup, monkeypatch):
    def boom(_):
        raise RuntimeError("x")
    monkeypatch.setattr(foxmail_probe, "unreadable", boom)
    assert setup(used=False) == ["apple_mail", "foxmail_mac"]
