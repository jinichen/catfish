"""Foxmail 读不到时, 这台电脑的人到底还用不用它 (12/26)。

装过 Foxmail、后来改用别的客户端的人, 目录还在, 而 macOS 不让鲶鱼读它 (没给完全磁盘访问权限) ——
于是每次搜邮件都带一句「Foxmail 的邮件没查成」。不用它的人不该看到; 真在用的人必须看到, 不然会把
「没查成」当成「没有」。读不到它的数据就看不了账号, 只能看程序: 开着, 或者 30 天内打开过, 就算在用。
判断不出来时当作在用 (宁可多说一句)。
"""
from __future__ import annotations

import logging
import subprocess
import time
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_DAYS = 30


def _app_path() -> Path | None:
    for base in (Path("/Applications"), Path.home() / "Applications"):
        if (base / "Foxmail.app").exists():
            return base / "Foxmail.app"
    return None


def _run(*cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=False)


def recently_used(days: int = _DAYS) -> bool:
    try:
        if _run("pgrep", "-x", "Foxmail").returncode != 1:   # 0 = 开着; 其它 = pgrep 自己出错
            return True
        app = _app_path()
        if app is None:
            return False                                     # 程序已经卸了, 只剩数据目录
        out = _run("mdls", "-raw", "-name", "kMDItemLastUsedDate", str(app)).stdout.strip()
        opened = datetime.strptime(out, "%Y-%m-%d %H:%M:%S %z").timestamp()
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        logger.debug("看不出 Foxmail 最近用没用过 (当作在用): %s", e)
        return True
    return time.time() - opened < days * 86400


def unreadable(profiles_dir: Path) -> bool:
    try:
        next(iter(profiles_dir.iterdir()), None)
    except PermissionError:
        return True
    except OSError:
        return False
    return False
