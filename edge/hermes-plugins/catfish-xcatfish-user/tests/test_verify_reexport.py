"""12/21 hermes v1.0.8: gateway/response_filters.py 里的 INTERNAL_NOTIFICATION_DISPLAY_KIND 改成
`from session_rules.display_kinds import (...)` 再导出。静态检查只认「NAME =」会报缺失, 整个插件拒绝加载
(员工消息被存成 internal_notification、请求不带 X-Catfish-* 头)。现在 from-import 进来的名字也算在。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("_test_plugin_verify_reexport", PLUGIN / "plugin_verify.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_from_import_reexport_counts(tmp_path):
    f = tmp_path / "response_filters.py"
    f.write_text("from session_rules.display_kinds import (\n    INTERNAL_NOTIFICATION_DISPLAY_KIND,\n"
                 "    MACHINERY_DISPLAY_KINDS as M,\n)\n", encoding="utf-8")
    mod = _load()
    assert mod._check_attr_in_file(str(f), "INTERNAL_NOTIFICATION_DISPLAY_KIND")
    assert mod._check_attr_in_file(str(f), "M")
    assert not mod._check_attr_in_file(str(f), "MACHINERY_DISPLAY_KINDS")  # 改了名就不算
    assert not mod._check_attr_in_file(str(f), "PRODUCER_NOTICE_DISPLAY_KINDS")


def test_assignment_still_counts_and_nested_import_does_not(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("X = 1\ndef g():\n    from a import Y\n", encoding="utf-8")
    mod = _load()
    assert mod._check_attr_in_file(str(f), "X")
    assert not mod._check_attr_in_file(str(f), "Y")  # 函数里的 import 不是模块属性
