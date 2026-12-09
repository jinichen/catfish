"""12/09: 新写的邮件落到员工选的发件账号所在的来源。

原来新邮件一律落「第一个能起草的来源」(Apple Mail)。员工默认账号是 IMAP 直连的邮箱时,
Apple Mail 里没有这个账号, 起草报「Mail.app 里找不到账号」, 邮件发不出去。
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from catfish_email import cli_action, cli_read
from catfish_email.adapters.base import Account, EmailAdapterError


class _Src:
    def __init__(self, name, addresses, *, drafts=True, broken=False):
        self.name = name
        self.supports_drafts = drafts
        self._addresses = addresses
        self._broken = broken
        self.drafts: list[dict] = []

    def list_accounts(self):
        if self._broken:
            raise EmailAdapterError("读不到")
        return [Account(name=a, address=a, is_default=(i == 0)) for i, a in enumerate(self._addresses)]

    def create_draft(self, *, to, subject, body, cc=(), bcc=(), in_reply_to=None, account=None):
        self.drafts.append({"account": account, "to": list(to)})
        return f"{self.name}|Drafts|1|1"


def _args(**kw):
    base = dict(to="a@example.com", cc="", bcc="", subject="报价", body="见附件", body_file=None,
                in_reply_to=None, replace=None, account=None, json=True, attach=[], keep_attachment=[],
                forward=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _run(adapters, args):
    with patch("catfish_email.last_draft.record"):
        return cli_action._cmd_draft(adapters, args)


def test_new_mail_goes_to_the_source_that_owns_the_chosen_account():
    apple = _Src("apple_mail", ["me@example-corp.cn", "me@icloud.example"])
    imap = _Src("imap", ["me@qq.example"])
    assert _run([apple, imap], _args(account="me@qq.example")) == 0
    assert apple.drafts == []
    assert imap.drafts == [{"account": "me@qq.example", "to": ["a@example.com"]}]


def test_address_match_ignores_case_and_skips_sources_that_cannot_draft():
    foxmail = _Src("foxmail_mac", ["Me@QQ.example"], drafts=False)
    imap = _Src("imap", ["me@qq.example"])
    assert _run([foxmail, imap], _args(account="ME@qq.example")) == 0
    assert len(imap.drafts) == 1


def test_broken_source_is_skipped_not_fatal():
    broken = _Src("apple_mail", [], broken=True)
    imap = _Src("imap", ["me@qq.example"])
    assert _run([broken, imap], _args(account="me@qq.example")) == 0
    assert len(imap.drafts) == 1


def test_unknown_account_keeps_old_rule_first_draft_capable_source():
    apple = _Src("apple_mail", ["me@example-corp.cn"])
    imap = _Src("imap", ["me@qq.example"])
    assert _run([apple, imap], _args(account="nobody@example.com")) == 0
    assert len(apple.drafts) == 1 and imap.drafts == []


def test_reply_still_follows_the_original_mail_source():
    apple = _Src("apple_mail", ["me@example-corp.cn"])
    imap = _Src("imap", ["me@qq.example"])
    assert _run([apple, imap], _args(account="me@qq.example", in_reply_to="apple_mail|INBOX|1|5")) == 0
    assert len(apple.drafts) == 1 and imap.drafts == []


def test_accounts_listing_says_which_accounts_can_write(capsys):
    foxmail = _Src("foxmail_mac", ["f@example.com"], drafts=False)
    imap = _Src("imap", ["me@qq.example"])
    assert cli_read._cmd_accounts([foxmail, imap], SimpleNamespace(json=True)) == 0
    import json

    out = json.loads(capsys.readouterr().out)
    assert [(a["client"], a["can_draft"]) for a in out] == [("foxmail_mac", False), ("imap", True)]


def test_apple_mail_empty_body_read_is_guarded():
    """12/09: 正文空着 → 正文临时文件是空的, AppleScript read 空文件报 -39 (文件结尾错误),
    只带附件不写正文的新邮件整个起草失败。读正文要跟读附件清单一样包 try。"""
    from catfish_email.adapters.apple_mail_drafts import _AS_CREATE_DRAFT

    head = _AS_CREATE_DRAFT.split("read fileRef", 1)[0]
    assert 'set bodyText to ""' in head
    assert head.rsplit('set bodyText to ""', 1)[1].split()[0] == "try"  # 读之前先进 try
    tail = _AS_CREATE_DRAFT.split("read fileRef", 1)[1]
    assert tail.index("end try") < tail.index("close access fileRef")
