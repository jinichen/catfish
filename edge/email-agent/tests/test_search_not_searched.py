"""12/26: 「邮件」App 没开时, 搜索要说「没查成」, 不能返空列表 + 退出码 0 (被说成「没找到邮件」)。"""
from __future__ import annotations

import json
import os
import time

import pytest

from catfish_email import __main__ as cli
from catfish_email.adapters import apple_mail_account_map as account_map
from catfish_email.adapters import apple_mail_probe as probe
from catfish_email.adapters.base import Account, ClientNotRunningError, EmailAdapterError, Message


class Fake:
    read_only = False

    def __init__(self, name, result=(), read_only=False):
        self.name, self.result, self.read_only = name, result, read_only

    def search(self, *a, **k):
        if isinstance(self.result, Exception):
            raise self.result
        return list(self.result)


def hit():
    return Message(id="x|1", account="a", folder="Inbox", subject="s", sender="b", date="2026-12-26",
                   is_read=True, body_text="")


@pytest.fixture
def run(monkeypatch, capsys):
    monkeypatch.delenv("CATFISH_EMAIL_CLIENT", raising=False)

    def go(adapters, running=False, used=True):
        monkeypatch.setattr(cli, "get_all_adapters", lambda: adapters)
        monkeypatch.setattr(probe, "mail_app_running", lambda: running)
        if used:
            account_map.save({"U": {"name": "工作", "address": "a@b.example"}})
        rc = cli.main(["search", "合同", "--json"])
        out = capsys.readouterr()
        return rc, out.out, out.err
    return go


FOX_DENIED = PermissionError(1, "Operation not permitted")


def test_mail_skipped_and_foxmail_unreadable(run):
    """12/25 真机那次的样子。"""
    rc, out, err = run([Fake("foxmail_mac", FOX_DENIED)])
    assert rc == 1 and json.loads(out) == []
    assert "⚠ 「邮件」App 没开" in err and "Foxmail 的邮件没查成" in err


def test_mail_skipped_and_nothing_else(run):
    rc, _, err = run([])
    assert rc == 1 and err.startswith("⚠ 「邮件」App 没开")


def test_mail_skipped_foxmail_empty_is_still_not_searched(run):
    assert run([Fake("foxmail_mac")])[0] == 1


def test_mail_skipped_but_hits_elsewhere_is_ok_with_warning(run):
    rc, out, err = run([Fake("foxmail_mac", [hit()])])
    assert rc == 0 and len(json.loads(out)) == 1 and "没开" in err


def test_imap_covers_closed_mail(run):
    rc, _, err = run([Fake("imap", read_only=True)])
    assert rc == 0 and "没开" in err


def test_never_used_mail_stays_quiet(run):
    rc, _, err = run([Fake("foxmail_mac")], used=False)
    assert rc == 0 and err == ""


def test_stopped_using_mail_long_ago_stays_quiet(run):
    account_map.save({"U": {"name": "工作", "address": "a@b.example"}})
    old = time.time() - 40 * 86400
    os.utime(account_map.map_path(), (old, old))
    assert run([Fake("foxmail_mac")], used=False)[0] == 0


def test_mail_open_but_no_permission(run):
    rc, _, err = run([Fake("apple_mail", ClientNotRunningError("x"))], running=True)
    assert rc == 1 and "自动化" in err and "没开" not in err


def test_mail_searched_and_really_empty(run):
    rc, _, err = run([Fake("apple_mail"), Fake("foxmail_mac", FOX_DENIED)], running=True)
    assert rc == 0 and "Foxmail" in err


def test_every_account_failing_is_an_error(monkeypatch):
    from catfish_email.adapters.apple_mail import AppleMailAdapter
    a = AppleMailAdapter()
    monkeypatch.setattr(a, "list_accounts", lambda: [Account("x", "x@b.example", True), Account("y", "y@b.example", False)])

    def boom(*_, **__):
        raise EmailAdapterError("超时")
    monkeypatch.setattr(a, "_do_as_search", boom)
    with pytest.raises(EmailAdapterError, match="超时"):
        a.search("合同", folder="*")
