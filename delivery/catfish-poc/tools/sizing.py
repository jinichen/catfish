#!/usr/bin/env python3
"""按「大概多少人用」+ 这台机器的配置, 算出中央端该用哪种模式、每个参数填多少。

setup.sh / setup.ps1 先跑它给装机的人看结果, 确认后 envgen.py 再调同一个 plan() 写进 .env ——
两个平台、「看到的」和「写进去的」都只有这一份算法。

跑在 identity 容器里: os.cpu_count / /proc/meminfo 看到的是 **Docker 那边真正能用的** 配置
(Linux = 整台机器; Docker Desktop / WSL2 = 分给虚拟机的那部分), 正好是要按它来算的数。

# 两种模式

  trial    试用: 只在本机用, 或几十个人。省内存, 各服务一个进程。
  standard 标准: 几百到两千人, 一台机器。进程数 / 内存 / 数据库参数按人数和机器来。

更大的规模要好几台机器一起跑, 现在没有, 所以这里不会选它, 只会说明「超过这个数一台机器不合适」。

# 数字怎么来的

12/29 压测 (central/llm-gateway/bench/capacity.py): 4 个网关进程 + PostgreSQL 在一台 10 核 Mac 上,
3000 人同时在线、每人两分钟说一句话, 0 失败, 首字 p95 42 毫秒; 单进程 1000 人宽松、2000 人吃紧。
服务器单核一般只有那台 Mac 的一半, 再留一倍余量给早高峰: 一个进程按 400 人, 留 2 核给数据库和登录,
其余每核按 250 人。说明见 docs/CENTRAL-SCALING.md。

退出码: 0 = 够用 / 3 = 这台机器撑不住这么多人 (还是给出能装的参数, 由装机的人决定) / 1 = 参数写错
"""
from __future__ import annotations

import argparse
import math
import os
import re
import shutil
import sys
from dataclasses import dataclass, field

TRIAL, STANDARD = "trial", "standard"
NAMES = {TRIAL: "试用", STANDARD: "标准"}
ALIASES = {
    "trial": TRIAL, "t": TRIAL, "试用": TRIAL,
    "standard": STANDARD, "s": STANDARD, "标准": STANDARD,
}

#: 这么多人以内用试用模式
TRIAL_MAX = 50
#: 一台机器最多建议到这么多人 (再多: 一台机器坏了影响面太大, 而且没有余量)
STANDARD_MAX = 2000
#: 无人值守又没说多少人时按这个数
DEFAULT_PEOPLE = 200

PEOPLE_PER_WORKER = 400
PEOPLE_PER_CORE = 250
#: 留给 PostgreSQL / 登录服务 / 系统的核
RESERVED_CORES = 2

#: 一个网关进程最多占几个数据库连接 = CATFISH_DB_THREADS + 1 (主线程) + 10 (asyncpg 池) + 2 (LISTEN)
GATEWAY_CONNS_EXTRA = 13
IDENTITY_CONNS = 10
#: skills-hub / wiki-hub / mcp-registry / alembic / 人工连上去查
OTHER_CONNS = 40


@dataclass
class Machine:
    cores: int
    mem_gb: float
    disk_free_gb: float


@dataclass
class Plan:
    mode: str
    people: int
    capacity: int
    values: dict[str, str]
    #: 差什么 —— 非空 = 撑不住
    short: list[str] = field(default_factory=list)


def detect(path: str = "/") -> Machine:
    try:
        mem = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
    except (ValueError, OSError, AttributeError):
        mem = 0.0
    return Machine(os.cpu_count() or 1, mem, shutil.disk_usage(path).free / 1024**3)


def parse_people(raw: str) -> int | None:
    """「300」「300人」「约 1,000」都认; 空 = None; 认不出 / 是 0 抛 ValueError。"""
    raw = raw.strip()
    if not raw:
        return None
    m = re.fullmatch(r"(?:大?约|大概)?\s*(\d[\d,]*)\s*(?:人|个人|个)?", raw)
    n = int(m.group(1).replace(",", "")) if m else 0
    if not 1 <= n <= 1_000_000:
        raise ValueError(f"人数写得不对: {raw!r} (写一个数字, 例如 300)")
    return n


def parse_mode(raw: str) -> str:
    raw = raw.strip().lower()
    if raw and raw not in ALIASES:
        raise ValueError(f"模式写得不对: {raw!r} (trial = 试用, standard = 标准)")
    return ALIASES.get(raw, "")


# 「8 GB」的机器系统里只看得到 7.6 左右, 所以每一档都放宽一点
def _capacity_by_mem(gb: float) -> int:
    for need, people in ((14.5, STANDARD_MAX), (11, 1000), (7, 500), (3.5, TRIAL_MAX)):
        if gb >= need:
            return people
    return 0


def _capacity_by_cores(cores: int) -> int:
    if cores < 2:
        return 0
    if cores < 4:
        return TRIAL_MAX
    return min(STANDARD_MAX, (cores - RESERVED_CORES) * PEOPLE_PER_CORE)


def disk_need_gb(people: int) -> int:
    """镜像 + 数据库一年的用量记录 (一千人一天约 10 万条) + 上传的文件。"""
    return 20 + math.ceil(people * 0.04)


def capacity(m: Machine) -> int:
    return min(_capacity_by_cores(m.cores), _capacity_by_mem(m.mem_gb))


def _shortage(m: Machine, people: int) -> list[str]:
    out = []
    target = min(people, STANDARD_MAX)
    if people > STANDARD_MAX:
        out.append(f"{people} 人超出了一台机器的建议上限 ({STANDARD_MAX} 人), 要多台机器一起跑, 现在的安装包还不支持")
    if _capacity_by_cores(m.cores) < target:
        need = next(c for c in (2, 4, 6, 8, 10, 12, 16) if _capacity_by_cores(c) >= target)
        out.append(f"CPU {m.cores} 核, {target} 人建议至少 {need} 核, 还差 {need - m.cores} 核")
    if _capacity_by_mem(m.mem_gb) < target:
        need = next(g for g in (4, 8, 12, 16) if _capacity_by_mem(g) >= target)
        out.append(f"内存 {m.mem_gb:.0f} GB, {target} 人建议至少 {need} GB, 还差 {max(1, round(need - m.mem_gb))} GB")
    if m.disk_free_gb < disk_need_gb(target):
        out.append(f"磁盘剩余 {m.disk_free_gb:.0f} GB, {target} 人用一年建议留 {disk_need_gb(target)} GB")
    return out


def plan(m: Machine, people: int | None = None, mode: str = "", local_only: bool = False) -> Plan:
    cap = capacity(m)
    if people is None:
        if local_only or mode == TRIAL:
            people = 1 if local_only else TRIAL_MAX
        else:
            people = min(DEFAULT_PEOPLE, max(cap, TRIAL_MAX))
    if not mode:
        mode = TRIAL if people <= TRIAL_MAX else STANDARD

    short = _shortage(m, people)
    if mode == TRIAL:
        if people > TRIAL_MAX:
            short.append(f"试用模式只适合 {TRIAL_MAX} 人以内, {people} 人请用标准模式")
        gw, idw, threads = 1, 1, 4
        cpus, mem = min(2, m.cores), 2
        shared, cache, work, maint = 128, 1024, 4, 64
    else:
        # 核数和内存都够才加进程 (7 月有台小机器硬开 4 个进程, 内存不够起不来)
        spare = max(2, min(m.cores - RESERVED_CORES, int(m.mem_gb // 2)))
        gw = max(2, min(math.ceil(people / PEOPLE_PER_WORKER) + 1, spare, 8))
        idw = max(2, min(4, m.cores // 4)) if people > 500 else 2
        threads = 8
        cpus = min(m.cores, gw + 1)
        # 压测时一个进程约 0.3 GB; 给 1 GB 是留给大附件。不超过机器的一半。
        mem = max(2, min(gw, int(m.mem_gb // 2)))
        mb = m.mem_gb * 1024
        shared = max(256, min(4096, int(mb * 0.2) // 128 * 128))
        cache = max(1024, int(mb * 0.5) // 256 * 256)
        work, maint = 8 if mb < 15000 else 16, 128 if mb < 15000 else 256

    conns = gw * (threads + GATEWAY_CONNS_EXTRA) + idw * IDENTITY_CONNS + OTHER_CONNS
    values = {
        "GATEWAY_WORKERS": str(gw),
        "IDENTITY_WORKERS": str(idw),
        "GATEWAY_CPUS": f"{float(cpus):.1f}",
        "GATEWAY_MEMORY": f"{mem}G",
        "CATFISH_DB_THREADS": str(threads),
        "PG_MAX_CONNECTIONS": str(max(100, math.ceil(conns / 50) * 50)),
        "PG_SHARED_BUFFERS": f"{shared}MB",
        "PG_EFFECTIVE_CACHE_SIZE": f"{cache}MB",
        "PG_WORK_MEM": f"{work}MB",
        "PG_MAINTENANCE_WORK_MEM": f"{maint}MB",
    }
    return Plan(mode, people, cap, values, short)


#: envgen 写进 .env 的全部键 (模式、人数 + 上面算出来的)
MODE_KEY, PEOPLE_KEY = "CATFISH_DEPLOY_MODE", "CATFISH_DEPLOY_PEOPLE"
VALUE_KEYS = tuple(plan(Machine(4, 8, 100)).values)
KEYS = (MODE_KEY, PEOPLE_KEY, *VALUE_KEYS)


def describe(m: Machine, p: Plan) -> str:
    v = p.values
    fits = f"预计能支撑 {p.capacity} 人左右" if p.capacity else "低于最低要求 (2 核 / 4 GB)"
    lines = [
        f"→ 检测到 {m.cores} 核 / {m.mem_gb:.0f} GB 内存 / 磁盘剩余 {m.disk_free_gb:.0f} GB, {fits}",
        f"→ {p.people} 人, {'建议' if not p.short else '按'}「{NAMES[p.mode]}」模式: "
        f"网关 {v['GATEWAY_WORKERS']} 个进程 (最多用 {v['GATEWAY_CPUS']} 核 / {v['GATEWAY_MEMORY']}), "
        f"登录 {v['IDENTITY_WORKERS']} 个进程, 数据库缓存 {v['PG_SHARED_BUFFERS']}",
    ]
    if p.short:
        lines.append(f"⚠ 这台机器给 {p.people} 人用不够:")
        lines += [f"    · {s}" for s in p.short]
        lines.append("  也能装上 (参数已按这台机器收小), 但人多时会慢, 建议先加配置或减少人数。")
    return "\n".join(lines)


def hint(m: Machine, workers: str, people: str) -> str:
    """升级 / 重跑时: 现场的参数一个不动, 只在明显有更合适的配法时说一句。"""
    try:
        now, want = int(workers), parse_people(people)
    except ValueError:
        return ""
    cap = capacity(m)
    if want is None:
        fits = max(TRIAL_MAX, now * PEOPLE_PER_WORKER)
        if cap <= fits:
            return ""
        return (f"  ⓘ 现在网关是 {now} 个进程, 大约够 {fits} 人; 这台机器能支撑 {cap} 人左右。\n"
                "    人多的话带上人数重跑一次, 参数会自动算好, 例: PEOPLE=300 (Windows: -People 300)")
    best = plan(m, want)
    if best.short:
        return "  ⚠ 这台机器给 {} 人用不够: {}".format(want, "; ".join(best.short))
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="按人数和机器配置算中央端的模式和参数")
    ap.add_argument("--people", default="")
    ap.add_argument("--mode", default="")
    ap.add_argument("--local-only", default="0", choices=["0", "1"])
    ap.add_argument("--dir", default="", help="不用; 跟别的工具统一调法")
    a = ap.parse_args()
    try:
        people, mode = parse_people(a.people), parse_mode(a.mode)
    except ValueError as e:
        print(f"❌ {e}")
        return 1
    m = detect()
    p = plan(m, people, mode, a.local_only == "1")
    print(describe(m, p))
    return 3 if p.short else 0


if __name__ == "__main__":
    sys.exit(main())
