"""Windows Foxmail adapter tests.

测试使用仓库记录的 .box 格式夹具，验证的是适配器的发现、筛选、稳定 ID 和
只读边界；真实 Foxmail 版本的二进制格式仍需要在 Windows 现场用导出的样本
做一次验收。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from catfish_email.adapters.base import DataNotFoundError, ListFilter, NotSupportedError
from catfish_email.adapters.foxmail_win import FoxmailWinAdapter
import catfish_email.inbox as inbox


def _make_storage(make_box_file, tmp_path: Path):
    source = make_box_file([
        {"subject": "旧通知", "body": "不用处理", "flags": 1},
        {"subject": "Foxmail 周报", "body": "请查看附件和进度"},
    ])
    storage = tmp_path / "Storage"
    box_dir = storage / "linzhou@example.com" / "Mail"
    box_dir.mkdir(parents=True)
    target = box_dir / "Inbox.box"
    target.write_bytes(source.read_bytes())
    (box_dir / "Inbox.ind").write_bytes(b"")
    return storage


def test_windows_foxmail_lists_and_reads_box_messages(make_box_file, tmp_path):
    storage = _make_storage(make_box_file, tmp_path)
    adapter = FoxmailWinAdapter(profiles_dir=storage)

    accounts = adapter.list_accounts()
    assert accounts[0].address == "linzhou@example.com"
    messages = adapter.list_messages(ListFilter(folder="Inbox", limit=10))
    assert {message.subject for message in messages} == {"Foxmail 周报", "旧通知"}
    report = next(message for message in messages if message.subject == "Foxmail 周报")
    assert report.body_text.strip() == "请查看附件和进度"

    full = adapter.read_message(report.id)
    assert full.body_text.strip() == "请查看附件和进度"
    assert full.sender == "张三 <zhang@example.com>"
    assert full.recipients == ("林舟 <linzhou@example.com>",)


def test_windows_foxmail_filters_unread_and_searches(make_box_file, tmp_path):
    storage = _make_storage(make_box_file, tmp_path)
    adapter = FoxmailWinAdapter(profiles_dir=storage)

    unread = adapter.list_messages(ListFilter(folder="Inbox", unread_only=True))
    assert [message.subject for message in unread] == ["Foxmail 周报"]
    found = adapter.search("附件", folder="Inbox")
    assert [message.subject for message in found] == ["Foxmail 周报"]


def test_windows_foxmail_reads_the_requested_eml_sibling(tmp_path):
    inbox = tmp_path / "Storage" / "linzhou@example.com" / "Mail" / "Inbox"
    inbox.mkdir(parents=True)
    (inbox / "001.eml").write_text(
        "Subject: first\nFrom: a@example.com\n\nfirst body\n", encoding="utf-8"
    )
    (inbox / "002.eml").write_text(
        "Subject: second\nFrom: b@example.com\n\nsecond body\n", encoding="utf-8"
    )

    adapter = FoxmailWinAdapter(profiles_dir=tmp_path / "Storage")
    messages = adapter.list_messages(ListFilter(folder="Inbox", limit=10))
    second = next(message for message in messages if message.subject == "second")

    assert adapter.read_message(second.id).body_text == "second body\n"


def test_windows_foxmail_supports_explicit_root(monkeypatch, make_box_file, tmp_path):
    storage = _make_storage(make_box_file, tmp_path)
    monkeypatch.setenv("CATFISH_FOXMAIL_ROOT", str(storage))
    adapter = FoxmailWinAdapter()
    assert adapter.list_accounts()[0].address == "linzhou@example.com"


def test_windows_foxmail_supports_custom_root_pointing_at_one_account(
    monkeypatch, make_box_file, tmp_path
):
    """用户配置的路径可以直接指向一个账号目录，而不要求补写 Storage 父目录。"""
    storage = _make_storage(make_box_file, tmp_path)
    account_root = storage / "linzhou@example.com"
    monkeypatch.setenv("CATFISH_FOXMAIL_ROOT", str(account_root))

    adapter = FoxmailWinAdapter()

    assert [account.address for account in adapter.list_accounts()] == [
        "linzhou@example.com"
    ]


def test_configured_windows_root_does_not_probe_outlook(monkeypatch):
    """配置 Foxmail 根目录时，自动探测不应触发 Outlook COM。"""
    called: list[str] = []
    monkeypatch.setattr(inbox.platform, "system", lambda: "Windows")
    monkeypatch.setenv("CATFISH_FOXMAIL_ROOT", "E:/mail/Storage")
    monkeypatch.setattr(
        inbox,
        "_get_adapter_explicit",
        lambda client: called.append(client) or object(),
    )

    adapters = inbox.get_all_adapters()

    assert len(adapters) == 1
    assert called == ["foxmail-win"]


def test_windows_foxmail_missing_message_is_data_error(make_box_file, tmp_path):
    adapter = FoxmailWinAdapter(profiles_dir=_make_storage(make_box_file, tmp_path))
    with pytest.raises(DataNotFoundError):
        adapter.read_message("foxmail-win|linzhou%40example.com|Mail%2Fmissing.box|0")


def test_windows_foxmail_does_not_claim_writes(make_box_file, tmp_path):
    adapter = FoxmailWinAdapter(profiles_dir=_make_storage(make_box_file, tmp_path))
    with pytest.raises(NotSupportedError):
        adapter.create_draft(to=("a@example.com",), subject="x", body="y")


def test_missing_storage_raises_data_not_found_not_name_error(monkeypatch):
    """9/17 Windows 现场: 没装 Foxmail 的机器上, "找不到 Storage" 这条报错本身炸了 ——
    错误文案里引用了不存在的 `_ROOT_ENV` (9/4 dcd2bce 改名漏了一处), NameError 一路
    冒到 discovery 子进程, 前端显示整段 traceback。发现路径必须拿到 DataNotFoundError。"""
    from catfish_email.adapters import foxmail_win
    from catfish_email.adapters.base import DataNotFoundError

    monkeypatch.setattr(foxmail_win, "_detect_profiles_dir", lambda: None)
    with pytest.raises(DataNotFoundError) as excinfo:
        foxmail_win.FoxmailWinAdapter()
    assert "CATFISH_FOXMAIL_ROOT" in str(excinfo.value)
