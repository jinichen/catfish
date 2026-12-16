"""catfish_email_create_draft —— 只建草稿, 绝不发送 (8/21)。

# 这个工具守的边界

「对话里生成初稿并确认发送」的正确形态: 模型最多把定稿放进**草稿箱**,
发送动作永远是员工在客户端里点。红线 CATFISH-ADVISOR-DESIGN.md:55
「任何级别都不代行: 不替发邮件」—— 落地方式是能力边界而不是 prompt 约定:
tool-bridge 根本没有发送工具。本文件第一条测试就钉这个。

# 正文为什么必须走 --body-file

正文是任意文本 (几 KB、含引号/换行), argv 有转义坑; 更要紧的是 **argv 对
本机所有进程可见** (ps 就能看) —— 正文可能含业务敏感内容。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from catfish_tool_bridge import email_draft_to_client as edc  # noqa: E402


# ─────────────────────────────────────────────────────────────────────
# 0. 红线: 模型工具面里不许出现"发送"
# ─────────────────────────────────────────────────────────────────────
def test_没有任何发送工具暴露给模型():
    """CLI 有 send 子命令, 但它**不许**进任何 schema。

    这条红了 = 有人给模型加了发邮件的能力 —— 那不是 bug 是事故,
    先回滚再讨论。
    """
    import glob

    schema_src = "".join(
        Path(f).read_text(encoding="utf-8", errors="replace")
        for f in glob.glob(str(SRC / "catfish_tool_bridge" / "catfish_tool_schemas*.py"))
    )
    names = set(re.findall(r'"name"\s*:\s*"(catfish_[a-z_]+)"', schema_src))
    senders = {n for n in names if "send" in n}
    assert not senders, (
        f"schema 里出现了发送类工具: {senders} —— "
        "红线「任何级别都不代行: 不替发邮件」是能力边界, 不是 prompt 约定。"
    )
    assert "catfish_email_create_draft" in names, "建草稿工具没注册进 schema"


# ─────────────────────────────────────────────────────────────────────
# 脚手架: 假 CLI
# ─────────────────────────────────────────────────────────────────────
@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    """把 _find_catfish_email 指到一个记录 argv + body 文件内容的假脚本。"""
    record = tmp_path / "record.json"
    script = tmp_path / "catfish-email"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "argv = sys.argv[1:]\n"
        "body = ''\n"
        "if '--body-file' in argv:\n"
        "    body = open(argv[argv.index('--body-file')+1], encoding='utf-8').read()\n"
        f"json.dump({{'argv': argv, 'body': body}}, open({str(record)!r}, 'w'))\n"
        "print(json.dumps({'id': 'draft-123'}))\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setattr(edc, "_find_catfish_email", lambda: str(script))
    return record


def _recorded(record: Path) -> dict:
    return json.loads(record.read_text(encoding="utf-8"))


# ─────────────────────────────────────────────────────────────────────
# 1. 正常路径
# ─────────────────────────────────────────────────────────────────────
def test_建草稿_参数透传_返回draft_id(fake_cli):
    r = edc.tool_email_create_draft({
        "to": "a@x.com,b@x.com",
        "subject": "Re: 摸底",
        "body": "收到, 9/10 前提交。",
        "cc": "c@x.com",
        "in_reply_to": "apple_mail|ExampleGroup|2057",
        "account": "work@x.com",
    })
    assert r["ok"] is True
    assert r["draft_id"] == "draft-123"

    rec = _recorded(fake_cli)
    argv = rec["argv"]
    assert argv[0] == "draft", "调的不是 draft 子命令"
    assert "--to" in argv and argv[argv.index("--to") + 1] == "a@x.com,b@x.com"
    assert "--in-reply-to" in argv, "回复场景 in_reply_to 没透传 — thread 会断"
    assert "--account" in argv and "--cc" in argv


def test_summary把发送在你说死(fake_cli):
    """summary 是模型转述给员工的底稿 —— 必须说清「没有发送」。

    不说清的话, 员工听到「草稿已建」很容易理解成「已经发了」——
    那这个工具就从守红线变成帮着糊弄红线了。
    """
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b"})
    assert "没有发送" in r["summary"]
    assert "自己点发送" in r["summary"]


# ─────────────────────────────────────────────────────────────────────
# 2. 正文走文件不走 argv
# ─────────────────────────────────────────────────────────────────────
def test_正文走body_file不进argv(fake_cli):
    tricky = '第一行\n"引号" $(危险) `反引号` 很长的正文' + "x" * 2000
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": tricky})
    assert r["ok"] is True

    rec = _recorded(fake_cli)
    assert rec["body"] == tricky, "CLI 从 body-file 读到的正文对不上"
    assert "--body-file" in rec["argv"]
    # 正文内容不许出现在 argv 里 (ps 可见面)
    assert not any(tricky[:20] in a for a in rec["argv"]), "正文泄进了 argv"


def test_临时文件用完即删(fake_cli, tmp_path):
    edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b"})
    rec = _recorded(fake_cli)
    body_file = rec["argv"][rec["argv"].index("--body-file") + 1]
    assert not Path(body_file).exists(), f"正文临时文件残留: {body_file}"


# ─────────────────────────────────────────────────────────────────────
# 3. 拒绝空壳
# ─────────────────────────────────────────────────────────────────────
def test_缺必填直接拒绝不落草稿(fake_cli):
    for bad in (
        {"subject": "s", "body": "b"},
        {"to": "a@x.com", "body": "b"},
        {"to": "a@x.com", "subject": "s"},
        {"to": "a@x.com", "subject": "s", "body": "   "},
    ):
        r = edc.tool_email_create_draft(bad)
        assert r["ok"] is False, f"空壳参数被放行了: {bad}"
    assert not fake_cli.exists(), "拒绝路径不该碰 CLI"


def test_CLI失败如实报错(fake_cli, monkeypatch, tmp_path):
    bad = tmp_path / "bad-cli"
    bad.write_text("#!/bin/sh\necho boom >&2\nexit 3\n", encoding="utf-8")
    bad.chmod(0o755)
    monkeypatch.setattr(edc, "_find_catfish_email", lambda: str(bad))
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b"})
    assert r["ok"] is False
    assert "3" in r["error"] and "boom" in r["error"]


def test_改草稿_replaces透传_不留重复(fake_cli):
    """9/27: 员工在对话里让小鲶改草稿, 以前只能再建一封 —— 草稿箱里越改越多。"""
    r = edc.tool_email_create_draft({
        "to": "a@x.com", "subject": "Re: 单价", "body": "改过的",
        "replaces": "imap|%26g0l6P3ux-|2|8519",
    })
    argv = _recorded(fake_cli)["argv"]
    assert argv[argv.index("--replace") + 1] == "imap|%26g0l6P3ux-|2|8519"
    assert "只留这一版" in r["summary"] and "没有发送" in r["summary"]


# ─────────────────────────────────────────────────────────────────────
# 11/4 转发: 小鲶把原邮件 id 填进 in_reply_to 也要按转发办
# ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("subject", ["转发：【通知】安全检查", "转发: x", "Fwd: x", "FW: x", " fw：x"])
def test_转发主题_原邮件id填在in_reply_to也按转发(fake_cli, subject):
    r = edc.tool_email_create_draft({
        "to": "a@x.com", "subject": subject, "body": "各位: 请看下方通知。",
        "in_reply_to": "apple_mail|ExampleGroup|3387",
    })
    assert r["ok"] is True
    argv = _recorded(fake_cli)["argv"]
    assert argv[argv.index("--forward") + 1] == "apple_mail|ExampleGroup|3387"
    assert "--in-reply-to" not in argv, "转发不串回复线程"


def test_回复主题不受影响(fake_cli):
    edc.tool_email_create_draft({"to": "a@x.com", "subject": "Re: 转发的那个事", "body": "收到",
                                 "in_reply_to": "apple_mail|ExampleGroup|1"})
    argv = _recorded(fake_cli)["argv"]
    assert "--in-reply-to" in argv and "--forward" not in argv


def test_明确传了forward_of就用它(fake_cli):
    edc.tool_email_create_draft({"to": "a@x.com", "subject": "转发: x", "body": "b",
                                 "forward_of": "apple_mail|W|7", "in_reply_to": "apple_mail|W|8"})
    argv = _recorded(fake_cli)["argv"]
    assert argv[argv.index("--forward") + 1] == "apple_mail|W|7"


# ─────────────────────────────────────────────────────────────────────
# 11/5: 附件 (同事任务交回文件)
# ─────────────────────────────────────────────────────────────────────
@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    (home / ".ssh").mkdir()
    (home / ".catfish" / "outputs").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    return home


def test_附件_透传attach_超时放宽(fake_cli, fake_home):
    a = fake_home / "Documents" / "拜访记录.xlsx"
    a.write_bytes(b"x" * 10)
    b = fake_home / ".catfish" / "outputs" / "周报.docx"   # 小鲶自己的产出目录可以
    b.write_bytes(b"y")
    r = edc.tool_email_create_draft({"to": "zhou@example.com", "subject": "交回: 周报", "body": "附件是周报",
                                     "attachments": [str(a), "~/.catfish/outputs/周报.docx"]})
    assert r["ok"] is True
    argv = _recorded(fake_cli)["argv"]
    assert [argv[i + 1] for i, x in enumerate(argv) if x == "--attach"] == [str(a.resolve()), str(b.resolve())]


@pytest.mark.parametrize("bad, why", [
    ("~/.ssh/id_rsa", "隐藏目录"),
    ("/etc/hosts", "主目录"),
    ("~/Documents/没有这个.xlsx", "找不到"),
])
def test_附件_拦住隐藏目录_主目录外_不存在的(fake_cli, fake_home, bad, why):
    (fake_home / ".ssh" / "id_rsa").write_text("KEY")
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "attachments": [bad]})
    assert r["ok"] is False and why in r["error"]
    assert not fake_cli.exists(), "不合规的附件不该调 CLI"


def test_附件_太大_太多(fake_cli, fake_home, monkeypatch):
    f = fake_home / "Documents" / "big.pdf"
    f.write_bytes(b"0" * 100)
    monkeypatch.setattr(edc, "ATTACH_MAX_BYTES", 50)
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "attachments": [str(f)]})
    assert r["ok"] is False and "太大" in r["error"]
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "attachments": [str(f)] * 11})
    assert r["ok"] is False and "最多" in r["error"]


# ─────────────────────────────────────────────────────────────────────
# 12/16 改草稿: 原附件默认带过去, 员工说不要的去掉, 还能再加
# ─────────────────────────────────────────────────────────────────────
@pytest.fixture
def fake_cli_with_draft(tmp_path, monkeypatch):
    """read 返回一封带两个附件的旧草稿; draft 记录 argv。"""
    record = tmp_path / "record.json"
    reads = tmp_path / "reads.json"
    script = tmp_path / "catfish-email"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "argv = sys.argv[1:]\n"
        "if argv[0] == 'read':\n"
        f"    json.dump(argv, open({str(reads)!r}, 'w'))\n"
        "    if argv[argv.index('--id')+1] == 'gone':\n"
        "        print('邮件不存在', file=sys.stderr); sys.exit(3)\n"
        "    print(json.dumps({'id': 'd1', 'attachments': [{'filename': '报价单.xlsx', 'size_bytes': 10},"
        " {'filename': '旧合同.pdf', 'size_bytes': 20}]}))\n"
        "    sys.exit(0)\n"
        f"json.dump({{'argv': argv}}, open({str(record)!r}, 'w'))\n"
        "print(json.dumps({'id': 'draft-new'}))\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setattr(edc, "_find_catfish_email", lambda: str(script))
    return record, reads


def _flag_values(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, x in enumerate(argv) if x == flag]


def test_改草稿_原附件默认全部带过去(fake_cli_with_draft):
    record, reads = fake_cli_with_draft
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "replaces": "d1"})
    assert r["ok"] is True
    argv = _recorded(record)["argv"]
    assert _flag_values(argv, "--keep-attachment") == ["报价单.xlsx", "旧合同.pdf"]
    assert "--no-mark-read" in json.loads(reads.read_text(encoding="utf-8"))  # 读旧草稿不改已读状态
    assert "保留原附件 报价单.xlsx、旧合同.pdf" in r["summary"]


def test_改草稿_去掉一个原附件_再加一个新的(fake_cli_with_draft, fake_home):
    record, _ = fake_cli_with_draft
    new = fake_home / "Documents" / "新合同.pdf"
    new.parent.mkdir(parents=True, exist_ok=True)
    new.write_bytes(b"x")
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "replaces": "d1",
                                     "remove_attachments": ["旧合同.pdf"], "attachments": [str(new)]})
    assert r["ok"] is True
    argv = _recorded(record)["argv"]
    assert _flag_values(argv, "--keep-attachment") == ["报价单.xlsx"]
    assert _flag_values(argv, "--attach") == [str(new.resolve())]
    assert "去掉了 旧合同.pdf" in r["summary"] and "新加了 新合同.pdf" in r["summary"]


def test_改草稿_原附件全去掉(fake_cli_with_draft):
    record, _ = fake_cli_with_draft
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "replaces": "d1",
                                     "remove_attachments": ["报价单.xlsx", "旧合同.pdf"]})
    assert r["ok"] is True
    assert "--keep-attachment" not in _recorded(record)["argv"]


def test_改草稿_去掉的附件名不对_不改并列出原附件(fake_cli_with_draft):
    record, _ = fake_cli_with_draft
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "replaces": "d1",
                                     "remove_attachments": ["合同.pdf"]})
    assert r["ok"] is False
    assert "合同.pdf" in r["error"] and "报价单.xlsx、旧合同.pdf" in r["error"]
    assert not record.exists()  # 没建草稿


def test_改草稿_读不到旧草稿就不改_免得丢附件(fake_cli_with_draft):
    record, _ = fake_cli_with_draft
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "replaces": "gone"})
    assert r["ok"] is False and "读不到原草稿" in r["error"]
    assert not record.exists()


def test_去掉附件_只在改草稿时用(fake_cli_with_draft):
    record, _ = fake_cli_with_draft
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b",
                                     "remove_attachments": ["报价单.xlsx"]})
    assert r["ok"] is False and "replaces" in r["error"]
    assert not record.exists()


def test_去掉附件参数_类型不对(fake_cli_with_draft):
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "s", "body": "b", "replaces": "d1",
                                     "remove_attachments": {"x": 1}})
    assert r["ok"] is False and "remove_attachments" in r["error"]


def test_转发时去掉原附件_传给CLI(fake_cli):
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "转发: 结算单", "body": "请看",
                                     "forward_of": "apple_mail|Work|7",
                                     "remove_attachments": ["结算单-第二批.xlsx"]})
    assert r["ok"] is True and "去掉了 结算单-第二批.xlsx" in r["summary"]
    argv = _recorded(fake_cli)["argv"]
    assert argv[argv.index("--forward") + 1] == "apple_mail|Work|7"
    assert argv[argv.index("--drop-forward-attachment") + 1] == "结算单-第二批.xlsx"
    assert "--keep-attachment" not in argv


def test_转发时去掉原附件_原邮件id填在in_reply_to也认(fake_cli):
    r = edc.tool_email_create_draft({"to": "a@x.com", "subject": "Fwd: 结算单", "body": "请看",
                                     "in_reply_to": "apple_mail|Work|7", "remove_attachments": ["a.xlsx"]})
    assert r["ok"] is True
    argv = _recorded(fake_cli)["argv"]
    assert "--in-reply-to" not in argv and argv[argv.index("--drop-forward-attachment") + 1] == "a.xlsx"
