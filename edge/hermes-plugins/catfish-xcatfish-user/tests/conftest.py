"""pytest conftest: 把 plugin 根目录加 sys.path, 让 tests 能 `import plugin` 等.

dash 包名 (catfish-xcatfish-user) 让 `from .. import x` 在 pytest 加载时找不到
parent package. 用 sys.path 注入 + 绝对 import 绕过.

C6 (6/6 林舟 CI matrix audit): test_patches_present.py 必须在 hermes-agent
环境跑 (PYTHONPATH 含 agent / run_agent / gateway), CI 装不了完整 hermes 代码 →
ImportError. 当 hermes module 不可用时, collect_ignore 跳过这条 test
(注释明确说 "跑法: cd ~/.hermes/hermes-agent, python -m pytest ..."). 林舟本机
hermes 已装, 跑这条仍 work. CI / 没 hermes 的环境跳过.
"""
from __future__ import annotations

import os
import os as _os_egress

# 10/24: 测试里别处调 register() 会给整个测试进程挂上数据外发记录的钩子 —— 默认关, 只在
# test_egress_log.py 里显式打开
_os_egress.environ.setdefault("CATFISH_EGRESS_LOG", "0")
import sys
import warnings
from pathlib import Path

# hermes maxsplit 弃用提示 (原因见下面 pytest_configure)。下面 _hermes_agent_available() 导入 hermes 时
# 就会触发, 那时 pytest_configure 还没跑, 所以导入前先压一次; pytest_configure 那条管测试运行期间。
_MAXSPLIT_MSG = "'maxsplit' is passed as positional argument"
_MAXSPLIT_MODULE = "hermes_cli.plugins_manifest"
warnings.filterwarnings("ignore", message=_MAXSPLIT_MSG, category=DeprecationWarning, module=_MAXSPLIT_MODULE)

_plugin_dir = str(Path(__file__).parent.parent.resolve())
if _plugin_dir not in sys.path:
    sys.path.insert(0, _plugin_dir)


def _hermes_agent_available() -> bool:
    """检测 hermes-agent module 是否在 PYTHONPATH (本地真 hermes 装好就 True)."""
    hermes_root = os.environ.get("HERMES_ROOT") or os.path.expanduser("~/.hermes/hermes-agent")
    # 也加到 sys.path 让 hermes 装好的本机能跑
    if os.path.exists(hermes_root) and hermes_root not in sys.path:
        sys.path.insert(0, hermes_root)
    # 真 import 试一下
    try:
        import agent  # noqa: F401
        import run_agent  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        # 8/9: 原来只 catch ImportError。但这个探测的意图是"hermes 能不能用",
        # 而"装了但**跑不起来**"照样是不能用 —— 而且它抛的不是 ImportError。
        #
        # 实撞: PYTHONPATH 指向 hermes、解释器却是 3.10 (hermes 要 3.11+),
        # `import run_agent` 抛 `re.error: multiple repeat` (3.10 的 sre 解析不了
        # 新版正则)。ImportError 接不住 → conftest 自己炸 → **整个测试目录
        # 收集失败**, 连不需要 hermes 的用例一起挂。
        #
        # 探测函数的失败方向只该有一个: 拿不准就返 False (跳过), 绝不把调用方
        # 带崩。
        return False


def pytest_configure(config):
    # 12/06: hermes 上游 hermes_cli/plugins_manifest.py 的 `re.split(..., 1)` 把 maxsplit 按位置传,
    # Python 3.13+ 会提示弃用。代码在 hermes 安装包里, 本机改了也会被下次升级覆盖, 员工机也不会跟着变;
    # 运行时 DeprecationWarning 默认不显示, 员工看不到。所以只在测试里按「消息 + 模块」精确压掉这一条,
    # 别的弃用提示照常显示。hermes 改成 maxsplit=1 以后这行可以删。
    config.addinivalue_line("filterwarnings", f"ignore:{_MAXSPLIT_MSG}:DeprecationWarning:{_MAXSPLIT_MODULE}")


# CI 没装 hermes-agent → 跳 test_patches_present.py (它必须 hermes module)
collect_ignore: list[str] = []
if not _hermes_agent_available():
    collect_ignore.append("test_patches_present.py")
