#!/usr/bin/env python3
"""生成 / 升级装机目录里的 .env —— setup.sh 和 setup.ps1 共用这一份实现。

# 为什么要有这个文件

Windows 需要一个原生装机脚本 (客户包里没有源码, deploy.ps1 去 build 必然
失败; 而 setup.sh 依赖 openssl / sed / grep 这些 Windows 上没有的东西)。

直觉做法是把 setup.sh 翻译一份 PowerShell。**不这么干**, 因为下面这些不变量
一旦两份实现之一漏掉, 症状都是"装完看起来正常, 过一阵才发现完了":

  · 重跑装机换掉 PG_PASSWORD  → 连不上已有的库, 四个服务全挂, 报错只在
                                容器日志里, 装机脚本一路绿
  · 重跑装机换掉 CATFISH_SECRET_KEY → 服务照常起, 但库里所有供应商 API key
                                全部解不开, 且**旧密文无法恢复**
  · 覆盖在先、保护在后 → 那句"已有值·保持不变"永远走不到 (8/1 和 8/4
                         各踩过一次, 同一个形状)

这些判断只写一遍。两个平台的脚本都调这里, 没有第二份可以跑偏。

# 怎么调

优先在容器里跑 (identity 镜像自带 python3, 宿主机不用装任何东西):

    docker run --rm -v <装机目录>:/work -v <tools 目录>:/tools:ro \\
        catfish-identity:<tag> python3 /tools/envgen.py --dir /work ...

宿主机有 python3 时也能直接跑 —— test_setup_env.sh 走的就是这条, 这样
CI 里不需要 docker 也能验这份逻辑。

退出码: 0 = 成功 / 1 = 失败 (且已经把原因和修法打出来)
"""
from __future__ import annotations

import argparse
import base64
import os
import re
import secrets
import sys
import time
from pathlib import Path

# 同目录的 publichosts.py: 当脚本跑时本来就在 sys.path[0]; 被别处按路径 import (测试) 时补上
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import sizing
from publichosts import PublicHostError, domains, normalize, origin, parse_list

#: 各服务自己的数据库密码 (12/29)。丢了重新生成也能用 (起服务时 dbroles.sh 按 .env 重设), 但 DMZ 中转站那边填着一份。
SERVICE_PG_KEYS = ("PG_PW_IDENTITY", "PG_PW_GATEWAY", "PG_PW_MCP", "PG_PW_WIKI", "PG_PW_RELAY")

# 跨装机必须原样保留的值。换掉任何一个都会出事, 见文件顶部。
PERSISTENT = ("PG_PASSWORD", *SERVICE_PG_KEYS, "JWT_SIGNING_KEY", "CATFISH_SECRET_KEY", "COMPOSE_PROJECT_NAME")

#: compose 项目名的默认值。**必须钉死**, 不能让 compose 用目录名 —— 见 main 里那段。
DEFAULT_PROJECT_NAME = "catfish"


def read_value(text: str, key: str) -> str:
    """取 .env 里某个 key 的值。取不到返回空串。

    只认行首的 `KEY=`, 注释掉的 (`# KEY=`) 不算 —— 这正是我们想要的:
    被注释的字段应该走"没有值"的分支。
    """
    m = re.search(rf"^{re.escape(key)}=(.*)$", text, flags=re.MULTILINE)
    return m.group(1).strip() if m else ""


def set_value(text: str, key: str, value: str) -> str:
    """替换或追加 `KEY=value`。

    用正则替换而不是 sed —— 顺带绕开了 sed 的两个老问题: GNU/BSD 的 -i
    参数不兼容, 以及值里含 `|` `&` `\\` 时要转义 (转漏了就是 `unterminated
    's' command`, 现场看到的只有这一句, 完全指不到是哪个字段)。
    """
    pattern = rf"^{re.escape(key)}=.*$"
    if re.search(pattern, text, flags=re.MULTILINE):
        return re.sub(pattern, f"{key}={value}", text, count=1, flags=re.MULTILINE)
    sep = "" if text.endswith("\n") else "\n"
    return f"{text}{sep}{key}={value}\n"


def del_value(text: str, key: str) -> str:
    """删掉 `KEY=...` 那一行 (没有就原样)。"""
    return re.sub(rf"^{re.escape(key)}=.*\n?", "", text, flags=re.MULTILINE)


#: PUBLIC_HOST 派生出来的几项 —— 没配 PUBLIC_HOST 时一项都不写 (IP-only 的 .env 跟以前一模一样)
PUBLIC_KEYS = ("CATFISH_PUBLIC_HOSTS", "CATFISH_IDENTITY_ISSUERS", "CATFISH_OIDC_ISSUERS")


def write_secret(path: Path, text: str) -> None:
    """写 .env / 它的备份: 里面有加密主密钥和数据库密码, 只许属主读 (12/29)。

    新文件从第一个字节起就是 600; 老文件 (以前装的是 644) 顺手收紧。属主不是当前用户时
    chmod 会失败 —— 说清楚怎么收, 不拦装机。
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    tighten(path)


def tighten(path: Path) -> bool:
    """收成 600。返回是否真的改了。"""
    if path.stat().st_mode & 0o077 == 0:
        return False
    try:
        path.chmod(0o600)
        # Windows 盘挂进来的目录改不了权限也不报错 —— 那边由 setup.ps1 用 icacls 收
        return path.stat().st_mode & 0o077 == 0
    except OSError:
        print(f"  ⚠ {path.name} 别人也能读, 当前用户改不了权限 —— 用它的属主或 root 跑: chmod 600 {path.name}")
        return False


def rand_hex(n: int) -> str:
    return secrets.token_hex(n)


def rand_fernet() -> str:
    """32 字节随机的 url-safe base64 —— Fernet key 的格式。"""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def recover_from_backups(work: Path) -> dict[str, str]:
    """.env 没了但 .env.bak.* 还在时, 把持久化密钥捞回来。

    场景: 装机目录被清过 / 重新解包到别处 / 误删 .env, 而 pgdata 命名卷还在。
    postgres 的密码只在**首次建库**时写入, 新生成的随机密码连不上已有的库。

    ⚠ 只在备份里 PG_PASSWORD **只有一个不同值**时才自动沿用。有多个说明这个
    目录的历史复杂, 猜错会静默连错库 —— 那种情况必须人来判断, 所以只列出
    候选让人选, 不替人决定。
    """
    baks = sorted(work.glob(".env.bak.*"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not baks:
        return {}

    candidates = set()
    for b in baks:
        v = read_value(b.read_text(errors="replace"), "PG_PASSWORD")
        if v:
            candidates.add(v)

    if len(candidates) > 1:
        print(f"→ .env 不存在 · 备份里有 {len(candidates)} 个不同的 PG_PASSWORD · 不自动猜")
        print("  (猜错会连错库, 而且报错只在容器日志里。确认后手工写进 .env:)")
        for c in sorted(candidates):
            print(f"       PG_PASSWORD={c}")
        return {}
    if not candidates:
        return {}

    latest = baks[0].read_text(errors="replace")
    found = {k: read_value(latest, k) for k in PERSISTENT}
    found["PG_PASSWORD"] = candidates.pop()
    found = {k: v for k, v in found.items() if v}
    print(f"→ .env 不存在, 但从 {baks[0].name} 找回了: {', '.join(sorted(found))}")
    print("  (装机目录被清过? 这些值必须跟 pgdata 卷里的库一致, 否则服务全连不上)")
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description="生成/升级 .env")
    ap.add_argument("--dir", required=True, type=Path, help="装机目录 (含 .env.example)")
    ap.add_argument("--server-ip", required=True)
    ap.add_argument("--https", required=True, choices=["0", "1"])
    ap.add_argument("--https-port", default="443")
    ap.add_argument("--upgrade", default="0", choices=["0", "1"])
    ap.add_argument("--gateway-workers", default="")
    ap.add_argument("--identity-workers", default="")
    ap.add_argument("--people", default="", help="大概多少人用; 空 = 沿用 .env, 新装按默认")
    ap.add_argument("--mode", default="", help="trial (试用) / standard (标准); 空 = 按人数自动")
    ap.add_argument("--identity-url", default="", help="显式指定的 CATFISH_IDENTITY_URL")
    ap.add_argument(
        "--public-host", default="",
        help="对外地址 (域名 / 公网 IP, 可带对外端口), 逗号分隔。空 = 沿用 .env 里的 "
             "CATFISH_PUBLIC_HOSTS; none = 去掉。见 publichosts.py",
    )
    ap.add_argument(
        "--project-name", default="",
        help="宿主机上**已经在跑**的 catfish 容器所属的 compose 项目名 (wrapper 用 "
             "docker inspect 读 com.docker.compose.project 标签得到, 没容器就留空)。"
             "升级时用它保证新容器接上老的卷。",
    )
    ap.add_argument(
        "--pg-volume", default="",
        help="宿主机上已存在的 pgdata 卷名 (由 wrapper 查 docker volume ls 得到, "
             "没有就留空)。有卷但捞不到旧密码时会拒绝继续 —— 见 main 里那段。",
    )
    args = ap.parse_args()

    work: Path = args.dir
    env_path, example = work / ".env", work / ".env.example"
    env_exists = env_path.exists()
    # PUBLIC_HOST 先校验 —— 写错了在动 .env 之前就停, 不留半截配置
    want_public = args.public_host.strip()
    if want_public and want_public.lower() != "none":
        try:
            parse_list(want_public)
        except PublicHostError as e:
            print(f"❌ {e}")
            return 1
    try:
        want_people, want_mode = sizing.parse_people(args.people), sizing.parse_mode(args.mode)
    except ValueError as e:
        print(f"❌ {e}")
        return 1

    # ── 1. 先把旧值捞出来, 再动 .env ─────────────────────────
    #
    # 顺序是这段代码的全部要害。8/1 和 8/4 那两次事故都是"覆盖在先、保护在
    # 后": 保护逻辑读的是 cp 之后的 .env, 而那时候值已经被 .env.example 的
    # 空值盖掉了, 于是每次重跑都判空、都重新生成, 那句"已有值·保持不变"
    # 永远走不到。
    old: dict[str, str] = {}
    old_identity_url = ""
    old_public_hosts = ""
    old_sizing: dict[str, str] = {}
    # 12/29: 以前装的 .env 和历次备份都是别人可读的, 重跑 / 升级时一起收紧
    loose = [p.name for p in sorted([*work.glob(".env.bak.*"), env_path]) if p.is_file() and tighten(p)]
    if loose:
        print(f"→ 收紧权限 (只有属主能读): {', '.join(loose)}")
    if env_path.exists():
        stamp = int(time.time())
        write_secret(work / f".env.bak.{stamp}", env_path.read_text(errors="replace"))
        print(f"→ .env 已存在 · 备份到 .env.bak.{stamp}")
        cur = env_path.read_text(errors="replace")
        old = {k: read_value(cur, k) for k in PERSISTENT}
        old = {k: v for k, v in old.items() if v}
        old_identity_url = read_value(cur, "CATFISH_IDENTITY_URL")
        old_public_hosts = read_value(cur, "CATFISH_PUBLIC_HOSTS")
        old_sizing = {k: v for k in sizing.KEYS if (v := read_value(cur, k))}
    else:
        old = recover_from_backups(work)

    # ── 2. 底稿 ──────────────────────────────────────────────
    if args.upgrade == "1":
        if not env_path.exists():
            print("❌ UPGRADE=1 但目录里没有 .env · 拒绝按新装流程生成配置")
            print("   请回到原安装目录, 或确认旧 .env 已备份后再升级")
            return 1
        print("→ UPGRADE=1 · 保留现有 .env, 不从 .env.example 覆盖")
        text = env_path.read_text(errors="replace")
    else:
        if not example.exists():
            print(f"❌ 找不到 {example} · 请确认在装机目录里跑")
            return 1
        text = example.read_text(errors="replace")

    # ── 3. 把旧密钥写回去, 然后只补"确实还空着"的 ──────────────
    for k, v in old.items():
        text = set_value(text, k, v)

    # ── compose 项目名: 钉死, 且升级时必须等于老容器的 ────────────────
    #
    # compose 的网络和卷都带项目名前缀 (<项目>_pgdata), 而项目名默认 = 目录名。
    # 9/23 现场升级: 包目录从 catfish-<客户名>-0715 改成了 catfish-poc (9/22 去客户
    # 名那次), 于是 compose 认为这是一个**新项目** —— 新建了 5 个空卷和一个新网络,
    # 准备在一个空库上把网关起起来。是 container_name 撞名 (catfish-postgres 已
    # 存在) 把它拦住的, 纯属侥幸: 换个没钉 container_name 的服务就直接跑在空库上了。
    #
    # 所以项目名进 .env (COMPOSE_PROJECT_NAME, compose 自己会读), 从此跟目录名无关:
    #   · 新装: 写 "catfish"
    #   · 升级: .env 里有就沿用 (PERSISTENT); .env 里没有 (老包装的) → 用 wrapper
    #     从现有容器标签读到的那个
    #   · 两边都有但不一样 → 这是真冲突, 停下来说清楚, 不猜
    running = args.project_name.strip()
    in_env = read_value(text, "COMPOSE_PROJECT_NAME")
    if in_env and running and in_env != running:
        print("")
        print(f"❌ compose 项目名对不上: .env 里是 {in_env!r}, 但正在跑的容器属于 {running!r}。")
        print("   继续的话会新建一套空的卷和网络, 服务起在空库上。")
        print("   先搞清楚哪套是你要的: docker volume ls | grep pgdata")
        print("   要接上正在跑的那套 → 把 .env 里 COMPOSE_PROJECT_NAME 改成它, 重跑。")
        return 1
    project = in_env or running or DEFAULT_PROJECT_NAME
    src = ".env" if in_env else ("现有容器" if running else "默认")
    text = set_value(text, "COMPOSE_PROJECT_NAME", project)
    print(f"→ compose 项目名: {project} (来源: {src}) · 卷和网络都挂在它下面, 跟目录名无关")

    generated: list[str] = []
    if not read_value(text, "PG_PASSWORD"):
        # fail-loud: 库卷还在却没有可沿用的密码 → 生成新的必然连不上。
        #
        # postgres 的 POSTGRES_PASSWORD **只在数据目录为空(首次 initdb)时生效**,
        # 已有的库照旧认旧密码。不拦的话脚本一路绿灯装完, 而 identity /
        # gateway / skills-hub / wiki-hub 四个服务全部连库认证失败, 报错只在
        # 容器日志里 —— IT 从装机输出上完全看不出是密码被换了。
        if args.pg_volume:
            print("")
            print(f"❌ 检测到既有数据库卷: {args.pg_volume}")
            print("   但 .env 和 .env.bak.* 里都没有可沿用的 PG_PASSWORD。")
            print("")
            print("   现在生成新密码连不上已有的库, 所以这里停下, 不往下装。")
            print("")
            print("   二选一:")
            print("     A. 保数据 — 从备份找回旧密码, 写进 .env 后重跑装机:")
            print("          grep -h '^PG_PASSWORD=' .env.bak.* | sort -u")
            print("        (Windows PowerShell:")
            print("          Select-String '^PG_PASSWORD=' .env.bak.* | ForEach-Object { $_.Line } | Sort-Object -Unique)")
            print("     B. 清库重来 — 删卷后重跑 (⚠ 库内数据全丢):")
            print("          docker compose down -v")
            print("")
            return 1
        text = set_value(text, "PG_PASSWORD", rand_hex(16))
        generated.append("PG_PASSWORD")
    for key in SERVICE_PG_KEYS:
        if not read_value(text, key):
            text = set_value(text, key, rand_hex(16))
            generated.append(key)
    if not read_value(text, "JWT_SIGNING_KEY"):
        text = set_value(text, "JWT_SIGNING_KEY", rand_hex(32))
        generated.append("JWT_SIGNING_KEY")
    if not read_value(text, "CATFISH_SECRET_KEY"):
        text = set_value(text, "CATFISH_SECRET_KEY", rand_fernet())
        generated.append("CATFISH_SECRET_KEY")

    # ── 4. 部署派生配置 —— 新装和升级都要写 ────────────────────
    #
    # 这些跟着 IP / HTTPS 模式走, 不是秘密, 每次都按当前参数刷新。
    # 升级时现场可能换了 IP 或从 HTTP 切到 HTTPS, 不刷新的话 OIDC 的 issuer
    # 会对不上, 表现为登录验签失败。
    # ⚠ HTTP 和 HTTPS 两种模式下, issuer 和 CORS origin **不是同一个地址**。
    #
    #   HTTPS: 443 由 web 容器自己扛, 前端和 OIDC 都走同一个入口
    #          → issuer = cors = https://IP  (非 443 端口时带上端口)
    #   HTTP:  没有统一入口, identity 和 web 各自暴露自己的端口
    #          → issuer = http://IP:8998   (identity)
    #            cors   = http://IP:5173   (web 开发端口)
    #
    # 9/22 重构时这里一度写成两者都等于 http://IP —— HTTPS 路径看不出问题
    # (那时两者本来就相同), 但 HTTP 模式下 issuer 指向一个没有 OIDC 的端口,
    # 登录会直接挂。而当时的 20 条回归测试**全是 HTTPS**, 没兜住。
    # 现在两种模式都有测试 (test_setup_env.sh 里的 HTTP 段)。
    port = (args.https_port or "443").strip() or "443"
    if args.https == "1":
        base = f"https://{args.server_ip}" + ("" if port == "443" else f":{port}")
        issuer_url, web_url = base, base
    else:
        issuer_url = f"http://{args.server_ip}:8998"
        web_url = f"http://{args.server_ip}:5173"

    # ── 11/08 PUBLIC_HOST: IP 之外的对外地址 (域名 / 公网映射) ────────────
    #
    # 主地址 (上面的 issuer_url, 内网 IP) 一个字都不变 —— CATFISH_OIDC_ISSUER /
    # CATFISH_IDENTITY_ISSUER 照旧是它, renew-cert / verify-login / 老镜像都只认它。
    # 对外地址**另外**写进 *_ISSUERS 列表 (主地址在前), identity 按请求来源挑,
    # 网关全部都认, 门户按 window.location 挑。CORS 来源 = 全部地址。
    # 没传就沿用 .env 里的 (升级 / 重跑不会把域名丢掉); none = 去掉。
    if want_public.lower() == "none":
        public_raw = ""
    else:
        public_raw = want_public or old_public_hosts or read_value(text, "CATFISH_PUBLIC_HOSTS")
    try:
        public = parse_list(public_raw)
    except PublicHostError as e:  # .env 里被手改坏了
        print(f"❌ .env 里的 CATFISH_PUBLIC_HOSTS 不对: {e}")
        print("   改 .env 或者重跑时显式写 PUBLIC_HOST=... (PUBLIC_HOST=none 去掉)")
        return 1
    if public and args.https != "1":
        print("❌ 配了 PUBLIC_HOST (域名 / 公网地址) 就必须走 HTTPS:")
        print("   浏览器只在 https 下给登录用的加密功能, 外网 http 登录也不安全。")
        print("   去掉 ENABLE_HTTPS=0 重跑 (默认就是 HTTPS), 或者 PUBLIC_HOST=none 不要域名。")
        return 1
    public_origins: list[str] = []
    for host, p in public:
        o = origin(host, p, int(port))
        if o != issuer_url and o not in public_origins:
            public_origins.append(o)

    text = set_value(text, "CATFISH_OIDC_ISSUER", issuer_url)
    text = set_value(text, "CATFISH_IDENTITY_ISSUER", issuer_url)
    text = set_value(text, "CATFISH_IDENTITY_CORS_ORIGINS", ",".join([web_url] + public_origins))
    if public:
        all_issuers = ",".join([issuer_url] + public_origins)
        text = set_value(text, "CATFISH_PUBLIC_HOSTS", normalize(public))
        text = set_value(text, "CATFISH_IDENTITY_ISSUERS", all_issuers)
        text = set_value(text, "CATFISH_OIDC_ISSUERS", all_issuers)
    else:
        for k in PUBLIC_KEYS:
            text = del_value(text, k)
    text = set_value(text, "CATFISH_ENABLE_HTTPS", args.https)
    text = set_value(text, "CATFISH_HTTPS_PORT", port)

    # ── 规模参数 (12/29): 人数 / 模式 → 进程数、内存、数据库参数, 算法在 sizing.py ──────────
    #   · 现场已有 .env: 一个都不动 (含手工调过的; 不是 UPGRADE 的重跑也一样 —— 以前会被模板冲回 1),
    #     只在明显有更合适的配法时说一句
    #   · 新装, 或者这次明确给了人数 / 模式: 按机器重算
    #   · 单独给了 GATEWAY_WORKERS / IDENTITY_WORKERS: 永远以它为准 (在下面最后写)
    machine = sizing.detect()
    if env_exists and want_people is None and not want_mode:
        for k, v in old_sizing.items():
            text = set_value(text, k, v)
        note = sizing.hint(machine, old_sizing.get("GATEWAY_WORKERS", "4"), old_sizing.get(sizing.PEOPLE_KEY, ""))
        if note and not args.gateway_workers:
            print(note)
    else:
        local = args.server_ip.startswith("127.")
        chosen = sizing.plan(machine, want_people, want_mode, local)
        new = {sizing.MODE_KEY: chosen.mode, sizing.PEOPLE_KEY: str(chosen.people), **chosen.values}
        for k, v in new.items():
            text = set_value(text, k, v)
        changed = [f"{k} {old_sizing[k]} → {v}" for k, v in new.items() if old_sizing.get(k, v) != v]
        print(sizing.describe(machine, chosen))
        if changed:
            print(f"  改了: {', '.join(changed)}")
    if args.gateway_workers:
        text = set_value(text, "GATEWAY_WORKERS", args.gateway_workers)
    if args.identity_workers:
        text = set_value(text, "IDENTITY_WORKERS", args.identity_workers)

    # CATFISH_IDENTITY_URL: 显式传入 > 现场原值 > 容器内默认。
    # 现场可能把它改成了别的 (比如走反代), 升级不该把那种改动冲掉。
    if args.identity_url:
        text = set_value(text, "CATFISH_IDENTITY_URL", args.identity_url)
    elif old_identity_url:
        text = set_value(text, "CATFISH_IDENTITY_URL", old_identity_url)
    else:
        text = set_value(text, "CATFISH_IDENTITY_URL", "http://identity:8998")

    # 占位符必须全部replace掉 —— 留一个 <server-ip> 在里面, 服务起得来但
    # 登录跳转会指到一个不存在的地址, 而且报错是浏览器给的, 不在我们日志里。
    text = text.replace("<server-ip>", args.server_ip)

    write_secret(env_path, text)

    # ── 5. 回读核对 ──────────────────────────────────────────
    #
    # 不信刚才 write_text 的返回。这一步几毫秒, 换的是"装完才发现 .env 少了
    # 一个字段"不会发生 —— 那种问题在现场要靠翻容器日志才查得出来。
    back = env_path.read_text()
    missing = [k for k in PERSISTENT if not read_value(back, k)]
    if missing:
        print(f"❌ 回读核对失败: 写完之后这些字段还是空的: {', '.join(missing)}")
        return 1
    if "<server-ip>" in back:
        print("❌ 回读核对失败: .env 里还留着 <server-ip> 占位符")
        return 1
    for k, v in old.items():
        if read_value(back, k) != v:
            print(f"❌ 回读核对失败: {k} 跟重跑之前不一样了 —— 这会导致服务连不上已有数据")
            return 1

    if generated:
        print(f"→ 新生成: {', '.join(generated)}")
    kept = sorted(set(old) - set(generated))
    if kept:
        print(f"→ 保持不变 (改了会出事): {', '.join(kept)}")
    print(f"→ .env 已写入 · issuer {issuer_url} · 前端 {web_url}")
    if public_origins:
        print(f"→ 对外地址 (PUBLIC_HOST): {', '.join(public_origins)}")
        print("  这些地址跟内网 IP 同时能登录; 每个都是一个 OIDC issuer, 已写进 identity / 网关 / 门户")
        if domains(public):
            print(f"  域名: {', '.join(domains(public))}")
    elif want_public.lower() == "none" and old_public_hosts:
        print(f"→ PUBLIC_HOST=none · 去掉了对外地址 ({old_public_hosts}), 只剩内网 IP")
    return 0


if __name__ == "__main__":
    sys.exit(main())
