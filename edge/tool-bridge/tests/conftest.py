"""全测试默认隔离员工本机数据 (10/17)。

以前每个测试文件自己记得 setenv CATFISH_HOME, 漏了就写进真 ~/.catfish (10/17 工作流测试把草稿
写进了真的 workflow_drafts/, 一次探测往真任务库里建了条任务)。这里默认就指到临时目录;
测试自己再 setenv 会覆盖这个默认。

登录凭据也一样: 这几个模块在 import 时就把 `Path.home()/.catfish/oauth/id_token` 算成常量, 测试走到要调模型的
分支就拿真凭据去打本机 gateway 的真模型 (memory_dedupe 两条测试因此时过时不过 —— 模型每次答得不一样)。
这里把常量默认指到不存在的临时路径: 要模型的分支走离线兜底, 结果固定; 真要凭据的测试自己打桩。
新模块要是也在 import 时算凭据路径, 加进 _TOKEN_MODULES (test_conftest_guard 会提醒)。

hermes 的数据目录也隔离 (12/28): 用带 hermes 的 python 跑时, 「接下同事任务」的测试真的往 ~/.hermes/cron/jobs.json
建了任务, 网关到点就让小鲶去做, 做出一堆文件和邮件草稿 (11/25、12/26 各 22 条)。
"""
from __future__ import annotations

import importlib

import pytest

_TOKEN_MODULES = ("browser_locate", "recognize_captcha", "skill_publish", "wiki_publish")


@pytest.fixture(autouse=True)
def _isolate_catfish_home(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("catfish-home")
    monkeypatch.setenv("CATFISH_HOME", str(base))
    monkeypatch.setenv("CATFISH_TASK_LIBRARY_PATH", str(base / "task_library.db"))
    monkeypatch.setenv("HERMES_HOME", str(base / "hermes"))
    fake_token = base / "no-login" / "id_token"
    for name in _TOKEN_MODULES:
        mod = importlib.import_module(f"catfish_tool_bridge.{name}")
        monkeypatch.setattr(mod, "OAUTH_ID_TOKEN_PATH", fake_token)


@pytest.fixture(autouse=True)
def _no_real_web_search(request, monkeypatch):
    """11/18 web_lookup: 测试里默认不用联网 (不占假模型的回复)、不问中央、不真上网 (test_web_lookup 自己测这几步)。"""
    if request.node.module.__name__.endswith("test_web_lookup"):
        return
    from catfish_tool_bridge import web_lookup

    async def deny(*a, **k):
        return False, "测试里不联网"
    monkeypatch.setattr(web_lookup, "allowed", deny)

    async def no_web(*a, **k):
        return ""
    monkeypatch.setattr(web_lookup, "plan", no_web)
