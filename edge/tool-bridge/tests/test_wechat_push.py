"""提醒同步到微信 (10/12, wechat_push.py): 开关 / 读 hermes .env / 推送结果 / 闹钟联动。
全程假发送, 不碰真微信。"""
from __future__ import annotations

import json
from pathlib import Path
from datetime import datetime

import pytest

from catfish_tool_bridge import local_pim, reminders, wechat_push

ENV = """# hermes
export WEIXIN_TOKEN="tok-abc"
WEIXIN_ACCOUNT_ID=acc-1
WEIXIN_HOME_CHANNEL='wxid_me'
OTHER=1
"""


@pytest.fixture(autouse=True)
def iso(tmp_path, monkeypatch):
    monkeypatch.setattr(wechat_push, "_catfish_dir", lambda: tmp_path / ".catfish")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    monkeypatch.setenv("CATFISH_TASK_LIBRARY_PATH", str(tmp_path / "task_library.db"))
    # 走 Windows 分支 (Catfish 自己的任务库): 不然 mac 上会去写真 Reminders.app
    monkeypatch.setattr("platform.system", lambda: "Windows")
    (tmp_path / "hermes").mkdir()
    return tmp_path


def turn_on(tmp_path, on=True):
    d = tmp_path / ".catfish"
    d.mkdir(exist_ok=True)
    (d / "notify_prefs.json").write_text(json.dumps({"wechat_reminders": on}), encoding="utf-8")


def test_off_by_default_and_reads_switch(iso):
    assert wechat_push.enabled() is False
    turn_on(iso)
    assert wechat_push.enabled() is True


def test_reads_weixin_env_with_quotes_and_export(iso):
    (iso / "hermes" / ".env").write_text(ENV, encoding="utf-8")
    t = wechat_push.target()
    assert t == {"token": "tok-abc", "account_id": "acc-1", "chat_id": "wxid_me", "base_url": ""}


def test_no_binding_means_no_target_and_status_says_why(iso):
    assert wechat_push.target() is None
    assert wechat_push.push("x") is False
    st = json.loads((iso / ".catfish" / "notify_status.json").read_text(encoding="utf-8"))
    assert st["ok"] is False and "绑定微信" in st["error"]


def test_push_success_and_stale_session_message(iso, monkeypatch):
    (iso / "hermes" / ".env").write_text(ENV, encoding="utf-8")
    sent = []

    async def fake_send(tgt, text):
        sent.append((tgt["chat_id"], text))
        return {"success": True}

    monkeypatch.setattr(wechat_push, "_send", fake_send)
    assert wechat_push.push("⏰ 小鲶提醒\n交月报") is True
    assert sent == [("wxid_me", "⏰ 小鲶提醒\n交月报")]

    async def stale(tgt, text):
        return {"error": "Weixin send failed: ret=-14 errmsg=session timeout"}

    monkeypatch.setattr(wechat_push, "_send", stale)
    assert wechat_push.push("x") is False
    st = json.loads((iso / ".catfish" / "notify_status.json").read_text(encoding="utf-8"))
    assert "给小鲶发一句话" in st["error"]
    # 11/10: 会话过期被拒的留给网关补发 (hermes 插件 weixin_resend.py 读这个文件)
    q = [json.loads(x) for x in (iso / ".catfish" / "weixin_resend_direct.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(i["text"], i["chat_id"], i["kind"]) for i in q] == [("x", "wxid_me", "message")]
    assert "自动补发" in st["error"]


def test_only_session_expiry_is_queued_and_test_push_never(iso, monkeypatch):
    turn_on(iso)
    (iso / "hermes" / ".env").write_text(ENV, encoding="utf-8")

    async def not_ready(tgt, text):
        return {"error": "RuntimeError: iLink sendmessage session not ready: ret=-2 errcode=None errmsg= "
                         "— the user must send the bot a message first (or re-pair)"}

    async def broken(tgt, text):
        return {"error": "ClientConnectorError: 连不上"}

    q = iso / ".catfish" / "weixin_resend_direct.jsonl"
    monkeypatch.setattr(wechat_push, "_send", broken)
    assert wechat_push.push("网络坏了") is False
    assert not q.exists()
    monkeypatch.setattr(wechat_push, "_send", not_ready)
    assert wechat_push.push("测试", resend_kind=None) is False
    assert not q.exists()
    assert wechat_push.push_reminder("⏰ 小鲶提醒", "交月报") is False
    item = json.loads(q.read_text(encoding="utf-8"))
    assert item["kind"] == "reminder" and item["text"] == "⏰ 小鲶提醒: 交月报"


def test_offline_push_is_queued_as_network_and_says_so(iso, monkeypatch):
    # 12/11 真机: 电脑睡醒 / 有线断了还没切到热点, 整机没 DNS —— 请求没出本机, 留着等网络恢复补
    (iso / "hermes" / ".env").write_text(ENV, encoding="utf-8")

    async def offline(tgt, text):
        return {"error": "ClientConnectorDNSError: Cannot connect to host ilinkai.weixin.qq.com:443 "
                         "ssl:default [nodename nor servname provided, or not known]"}

    monkeypatch.setattr(wechat_push, "_send", offline)
    assert wechat_push.push("工作流结果") is False
    q = [json.loads(x) for x in (iso / ".catfish" / "weixin_resend_direct.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(i["text"], i["reason"]) for i in q] == [("工作流结果", "network")]
    st = json.loads((iso / ".catfish" / "notify_status.json").read_text(encoding="utf-8"))
    assert "断网" in st["error"] and "自动补发" in st["error"]


def test_network_wording_matches_the_gateway_side():
    """两边各认一遍「请求没出本机」: 写法要一样, 不然一边留了另一边不补。"""
    plugin = (Path(__file__).resolve().parents[2] / "hermes-plugins" / "catfish-xcatfish-user" / "weixin_resend.py")
    assert wechat_push._NEVER_SENT_RE.pattern in plugin.read_text(encoding="utf-8").replace('"\n    r"', "")
    for err in ("Server disconnected", "TimeoutError: timed out", "ret=-14 session timeout"):
        assert not wechat_push.never_sent(err)


def test_reminder_invites_a_reply_only_after_a_quiet_spell(iso, monkeypatch):
    # 12/11: 微信要员工最近说过话才让推。超过 12 小时没说话, 提醒带一句回了有用的话; 刚说过话不加
    turn_on(iso)
    (iso / "hermes" / ".env").write_text(ENV, encoding="utf-8")
    sent = []

    async def ok(tgt, text):
        sent.append(text)
        return {"success": True}

    monkeypatch.setattr(wechat_push, "_send", ok)
    assert wechat_push.push_reminder("⏰ 小鲶提醒", "交月报") is True
    assert sent[-1] == "⏰ 小鲶提醒: 交月报。现在不方便的话回我一句，我晚点再提醒你"
    assert "\n" not in sent[-1] and "回 1" not in sent[-1] and "回复 1" not in sent[-1]
    # 推出去的留给网关插件: 员工回消息时补进对话, 小鲶知道他说的是哪条
    rec = [json.loads(x) for x in (iso / ".catfish" / "weixin_direct_sent.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(r["text"], r["chat_id"]) for r in rec] == [(sent[-1], "wxid_me")]

    (iso / ".catfish" / "weixin_last_inbound.json").write_text(json.dumps({"wxid_me": __import__("time").time() - 3600}))
    assert wechat_push.push_reminder("⏰ 小鲶提醒", "交周报") is True
    assert sent[-1] == "⏰ 小鲶提醒: 交周报"
    # 工作流推送不加那一句; 测试推送不记
    (iso / ".catfish" / "weixin_last_inbound.json").unlink()
    assert wechat_push.push("工作流结果") is True and sent[-1] == "工作流结果"
    n = len((iso / ".catfish" / "weixin_direct_sent.jsonl").read_text(encoding="utf-8").splitlines())
    assert wechat_push.push("测试", resend_kind=None) is True
    assert len((iso / ".catfish" / "weixin_direct_sent.jsonl").read_text(encoding="utf-8").splitlines()) == n


def test_refused_reminder_is_queued_without_the_invite(iso, monkeypatch):
    turn_on(iso)
    (iso / "hermes" / ".env").write_text(ENV, encoding="utf-8")

    async def not_ready(tgt, text):
        return {"error": "iLink sendmessage session not ready: ret=-2 — the user must send the bot a message first"}

    monkeypatch.setattr(wechat_push, "_send", not_ready)
    assert wechat_push.push_reminder("⏰ 小鲶提醒", "交月报") is False
    item = json.loads((iso / ".catfish" / "weixin_resend_direct.jsonl").read_text(encoding="utf-8"))
    assert item["text"] == "⏰ 小鲶提醒: 交月报"   # 补发时他刚说过话, 不用再带那一句
    assert not (iso / ".catfish" / "weixin_direct_sent.jsonl").exists()


def test_invite_files_and_threshold_match_the_gateway_side():
    plugin = (Path(__file__).resolve().parents[2] / "hermes-plugins" / "catfish-xcatfish-user" / "weixin_invite.py").read_text(encoding="utf-8")
    assert f'"{wechat_push.SENT_FILE}"' in plugin and f'"{wechat_push.INBOUND_FILE}"' in plugin
    assert "INVITE_AFTER_S = 12 * 3600" in plugin and wechat_push.INVITE_AFTER_S == 12 * 3600


def test_file_name_matches_the_gateway_side():
    plugin = (Path(__file__).resolve().parents[2] / "hermes-plugins" / "catfish-xcatfish-user" / "weixin_resend.py")
    assert f'"{wechat_push.RESEND_FILE}"' in plugin.read_text(encoding="utf-8")


def test_hermes_rate_limit_report_means_send_one_message():
    # 10/12 真机: 7 天没聊, iLink 拒主动推送, hermes 报 "rate limited; cooldown active"
    msg = wechat_push._friendly("Weixin send failed: iLink sendmessage rate limited; cooldown active for 30.0s")
    assert "给小鲶发一句话" in msg


def test_dates_are_not_mistaken_for_error_codes():
    assert "过期" not in wechat_push._friendly("截止 2026-2-1 发送失败")


def test_alarm_pushes_only_when_switch_on(iso, monkeypatch):
    calls = []
    monkeypatch.setattr(wechat_push, "push", lambda text, tgt=None, **kw: calls.append((text, kw)) and True or True)
    toasts = []
    r = reminders.tool_create_reminder({"title": "交月报", "due_date_iso": "2026-10-09T09:30:00"})
    local_pim.fire_due_alarms(datetime(2026, 10, 9, 9, 31), lambda t, b: toasts.append((t, b)))
    assert toasts and calls == []          # 没开: 只弹系统通知

    turn_on(iso)
    r2 = reminders.tool_create_reminder({"title": "进度会", "due_date_iso": "2026-10-09T14:00:00"})
    local_pim.fire_due_alarms(datetime(2026, 10, 9, 14, 0, 5), lambda t, b: toasts.append((t, b)))
    # 一行, 微信里是一个气泡; 会话过期被拒时按「提醒」留着补发 (1 小时内)
    assert calls == [("⏰ 小鲶提醒: 进度会 · 10-09 14:00", {"resend_kind": "reminder", "invite": True})]
    assert r["task_id"] != r2["task_id"]


def test_push_failure_never_blocks_the_alarm(iso, monkeypatch):
    turn_on(iso)

    def boom(text, tgt=None):
        raise RuntimeError("network down")

    monkeypatch.setattr(wechat_push, "push", boom)
    r = reminders.tool_create_reminder({"title": "打电话", "due_date_iso": "2026-10-09T10:00:00"})
    toasts = []
    assert local_pim.fire_due_alarms(datetime(2026, 10, 9, 10, 0, 5), lambda t, b: toasts.append((t, b))) == [r["task_id"]]
    assert toasts  # 系统通知照弹, 闹钟照样标记已弹


def test_loads_weixin_plugin_installed_in_hermes_home(iso):
    """hermes v0.23.6 起微信移出核心: 适配器从 Companion 装的 <hermes home>/plugins/weixin/ 导入 (插件用相对导入)。"""
    import sys
    d = Path(wechat_push.hermes_home()) / "plugins" / "weixin"
    d.mkdir(parents=True)
    (d / "__init__.py").write_text("from .adapter import register\n", encoding="utf-8")
    (d / "_i18n.py").write_text("T = 'ok'\n", encoding="utf-8")
    (d / "adapter.py").write_text(
        "from ._i18n import T\n"
        "def register(ctx):\n    pass\n"
        "def check_weixin_requirements():\n    return T == 'ok'\n"
        "async def send_weixin_direct(**kw):\n    return {'success': True, 'kw': kw}\n",
        encoding="utf-8")
    for k in [k for k in sys.modules if k.startswith("_catfish_weixin_plugin")]:
        sys.modules.pop(k)
    try:
        mod = wechat_push._load_weixin_plugin_adapter()
        assert mod.check_weixin_requirements() is True
    finally:
        for k in [k for k in sys.modules if k.startswith("_catfish_weixin_plugin")]:
            sys.modules.pop(k)


def test_no_weixin_anywhere_is_import_error(iso):
    import sys
    for k in [k for k in sys.modules if k.startswith("_catfish_weixin_plugin")]:
        sys.modules.pop(k)
    with pytest.raises(ImportError):
        wechat_push._load_weixin_plugin_adapter()
