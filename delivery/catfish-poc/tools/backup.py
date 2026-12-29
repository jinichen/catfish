#!/usr/bin/env python3
"""中央端整套备份 / 恢复的打包、核对、还原 (12/29) —— backup.sh / restore.sh 和 .ps1 共用。

跑在 catfish-identity 镜像里 (root, 因为卷里的文件是 uid 1000 的 600)。数据库那一段在
postgres 镜像里跑 (tools/pgwork.sh), 这里只管文件。

一个备份 = 一个 .tar.gz, 里面:

    db.dump                  pg_dump -Fc 的整库
    volumes/<卷>/...         identity_data (登录签名密钥) / gateway_data (限额、审计) / hubdata / wikidata
    config/...               .env, certs/ (含内部 CA), identity-server/config, llm-gateway/config
    manifest.json            版本、时间、每个文件的 sha256 —— 最后写, 没有它 = 没打完

# 几条不变量

  · 没核对过的备份不算备份: 打完从头读一遍对 sha256, 过了才改成正式文件名。
  · .env 里的 CATFISH_SECRET_KEY 必须跟库一起备: 少了它, 库里所有供应商 API key 都解不开。
  · 还原先把所有文件放到旁边 (.catfish-restore-new), 全放好了才换进去; 中途失败现场没动。
  · 还原 .env 是**合并**不是覆盖: 跟这台机器绑定的 (数据库密码 / IP / 端口 / 规模参数) 留现场的,
    否则换台机器恢复会连不上库。

退出码: 0 = 成功 / 1 = 失败 (原因打在屏幕上)
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import sizing
from envgen import SERVICE_PG_KEYS, read_value, set_value

VOLUMES = ("identity_data", "gateway_data", "hubdata", "wikidata")
CONFIGS = (".env", "certs", "identity-server/config", "llm-gateway/config")
#: 跟这台机器绑定的 .env 项 —— 恢复时留现场的
KEEP_CURRENT = {
    "PG_PASSWORD", *SERVICE_PG_KEYS, "PG_BIND", "COMPOSE_PROJECT_NAME", "CATFISH_OIDC_ISSUER", "CATFISH_IDENTITY_ISSUER",
    "CATFISH_IDENTITY_CORS_ORIGINS", "CATFISH_PUBLIC_HOSTS", "CATFISH_IDENTITY_ISSUERS",
    "CATFISH_OIDC_ISSUERS", "CATFISH_ENABLE_HTTPS", "CATFISH_HTTPS_PORT", "CATFISH_HTTP_PORT",
    "CATFISH_HTTP_REDIRECT_PORT", "CATFISH_COMPONENTS_DIR", *sizing.KEYS,
}
NEW, OLD = ".catfish-restore-new", ".catfish-restore-old"
SQLITE_MAGIC = b"SQLite format 3\x00"
GB = 1024 ** 3


class BackupError(Exception):
    pass


def human(n: float) -> str:
    return f"{n / GB:.1f} GB" if n >= GB else f"{n / 1024 ** 2:.1f} MB"


def tree_size(root: Path) -> int:
    total = 0
    for d, _, files in os.walk(root):
        for f in files:
            try:
                total += os.lstat(os.path.join(d, f)).st_size
            except OSError:
                pass
    return total


# ── 空间 ─────────────────────────────────────────────────────

def precheck(vol: Path, out: Path, db_bytes: int) -> None:
    """备份跟正在跑的数据库多半同一块盘, 写满会把数据库一起拖垮 —— 不够就不开始。"""
    last = max((p.stat().st_size for p in out.glob("catfish-*.tar.gz")), default=0)
    # 库的导出要先落一份再打进包里, 所以算两份; 有上一次的就按上一次的实际大小估
    est = int(last * 2.2) if last else (db_bytes + tree_size(vol)) * 2
    free = shutil.disk_usage(out).free
    if free < est + GB:
        raise BackupError(f"磁盘不够: 备份大约要 {human(est)}, 另外要给系统留 1 GB, 现在只剩 {human(free)}。"
                          "腾出空间, 或把保留份数调小 (backup.sh --keep 3)")


# ── 打包 ─────────────────────────────────────────────────────

def sqlite_copy(src: Path, dst: Path) -> bool:
    """正在写的 sqlite 直接拷可能是半截的, 用它自己的在线备份。不是 sqlite / 读不了 → False, 走普通拷贝。"""
    try:
        with open(src, "rb") as f:
            if f.read(16) != SQLITE_MAGIC:
                return False
        a = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=20)
        try:
            b = sqlite3.connect(dst)
            try:
                a.backup(b)
            finally:
                b.close()
        finally:
            a.close()
        return True
    except (OSError, sqlite3.Error):
        return False


class Packer:
    def __init__(self, tar: tarfile.TarFile, tmp: Path):
        self.tar, self.tmp = tar, tmp
        self.sums: dict[str, str] = {}

    def add_file(self, src: Path, name: str) -> None:
        """先拷一份再进包: 审计日志这类一直在长的文件, 边读边打会跟 tar 头里的长度对不上。"""
        spool = self.tmp / "spool"
        try:
            info = self.tar.gettarinfo(str(src), arcname=name)
            if not sqlite_copy(src, spool):
                shutil.copyfile(src, spool)
        except FileNotFoundError:
            return      # 列目录之后被服务自己删掉的临时文件
        info.type, info.linkname = tarfile.REGTYPE, ""   # 硬链接也按普通文件存
        info.size = spool.stat().st_size
        h = hashlib.sha256()
        with open(spool, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
            f.seek(0)
            self.tar.addfile(info, f)
        self.sums[name] = h.hexdigest()
        spool.unlink()

    def add_tree(self, root: Path, name: str) -> None:
        self.tar.add(root, arcname=name, recursive=False)
        for entry in sorted(root.iterdir()):
            sub = f"{name}/{entry.name}"
            if entry.name in (NEW, OLD):
                continue
            if entry.is_symlink():
                self.tar.add(entry, arcname=sub, recursive=False)
            elif entry.is_dir():
                self.add_tree(entry, sub)
            elif entry.is_file():
                # -wal / -shm 的内容已经并进 sqlite 的在线备份里了, 单独带上反而会让库读错
                base = next((entry.name[:-len(s)] for s in ("-wal", "-shm", "-journal")
                             if entry.name.endswith(s)), None)
                if base and is_sqlite(entry.with_name(base)):
                    continue
                self.add_file(entry, sub)


def is_sqlite(p: Path) -> bool:
    try:
        with open(p, "rb") as f:
            return f.read(16) == SQLITE_MAGIC
    except OSError:
        return False


def pack(work: Path, vol: Path, out: Path, name: str, version: str, owner: str) -> None:
    staging = out / ".work"
    dump = staging / "db.dump"
    if not dump.is_file() or not dump.stat().st_size:
        raise BackupError("数据库没导出来 (db.dump 不存在或是空的)")
    env = work / ".env"
    if not env.is_file() or not read_value(env.read_text(errors="replace"), "CATFISH_SECRET_KEY"):
        raise BackupError(".env 不存在, 或里面没有 CATFISH_SECRET_KEY —— 没有它, 恢复后供应商的 API key 解不开")
    partial = staging / f"{name}.partial"
    os.umask(0o077)
    with tarfile.open(partial, "w:gz", compresslevel=1, format=tarfile.PAX_FORMAT) as tar:
        p = Packer(tar, staging)
        p.add_file(dump, "db.dump")
        got = [v for v in VOLUMES if (vol / v).is_dir()]
        for v in got:
            p.add_tree(vol / v, f"volumes/{v}")
        for c in CONFIGS:
            src = work / c
            if src.is_dir():
                p.add_tree(src, f"config/{c}")
            elif src.is_file():
                p.add_file(src, f"config/{c}")
        manifest = {
            "format": 1, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "version": version, "issuer": read_value(env.read_text(errors="replace"), "CATFISH_OIDC_ISSUER"),
            "tables": int((staging / "tables").read_text().strip() or 0), "volumes": got, "sha256": p.sums,
        }
        data = json.dumps(manifest, ensure_ascii=False, indent=1).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
        tar.addfile(info, io.BytesIO(data))
    verify(partial)
    with open(partial, "rb") as f:
        os.fsync(f.fileno())
    final = out / name
    os.chmod(partial, 0o600)
    if owner:
        uid, _, gid = owner.partition(":")
        os.chown(partial, int(uid), int(gid))
    os.replace(partial, final)
    print(f"备份好了并核对过: {name} ({human(final.stat().st_size)}, 数据库 {manifest['tables']} 张表, "
          f"{len(p.sums)} 个文件)")


# ── 核对 ─────────────────────────────────────────────────────

def verify(path: Path) -> dict:
    """从头到尾读一遍, 逐个对 sha256。截断 / 坏块 / 少文件都在这里现形。"""
    sums: dict[str, str] = {}
    manifest = None
    try:
        with tarfile.open(path, "r:gz") as tar:
            for m in tar:
                if not m.isfile():
                    continue
                f = tar.extractfile(m)
                if m.name == "manifest.json":
                    manifest = json.loads(f.read())
                    continue
                h = hashlib.sha256()
                while chunk := f.read(1 << 20):
                    h.update(chunk)
                sums[m.name] = h.hexdigest()
    except (tarfile.TarError, OSError, EOFError, ValueError) as e:
        raise BackupError(f"备份文件是坏的或没拷完: {e}") from None
    if not manifest or manifest.get("format") != 1:
        raise BackupError("这不是完整的 Catfish 备份 (没有清单, 或是更新的格式)")
    if sums != manifest["sha256"]:
        bad = sorted(k for k in set(sums) | set(manifest["sha256"]) if sums.get(k) != manifest["sha256"].get(k))
        raise BackupError(f"备份内容跟清单对不上: {', '.join(bad[:5])}")
    return manifest


# ── 还原 ─────────────────────────────────────────────────────

def version_day(v: str) -> int:
    head = v.split("-")[0]
    return int(head) if head.isdigit() else 0


def check(path: Path, current: str) -> dict:
    m = verify(path)
    if version_day(m["version"]) > version_day(current):
        raise BackupError(f"备份来自更新的版本 ({m['version']}), 这台装的是 {current} —— 先把中央端升级到那一版或更新再恢复")
    return m


def merge_env(current: str, backup: str) -> str:
    text = current
    for line in backup.splitlines():
        key, eq, value = line.partition("=")
        if eq and key and not key.startswith("#") and key.strip() == key and key not in KEEP_CURRENT:
            text = set_value(text, key, value.strip())
    return text


def safe_members(tar: tarfile.TarFile, prefix: str):
    """prefix 下的成员, 名字去掉 prefix。拒绝跳出目录的路径 (备份可能在网络盘上被人动过)。"""
    for m in tar:
        if m.name != prefix and not m.name.startswith(prefix + "/"):
            continue
        rel = m.name[len(prefix):].lstrip("/")
        if ".." in PurePosixPath(rel).parts or m.isdev() or m.islnk():
            raise BackupError(f"备份里有不该有的条目: {m.name}")
        yield m, rel


def extract_tree(path: Path, prefix: str, dest: Path, owner: tuple[int, int] | None = None) -> None:
    """解到 dest, 权限原样; 属主原样, 给了 owner 就一律归它。目录的最后再设, 免得只读目录写不进去。"""
    dest.mkdir(parents=True, mode=0o700)
    dirs = []
    with tarfile.open(path, "r:gz") as tar:
        for m, rel in safe_members(tar, prefix):
            target = dest / rel if rel else dest
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                dirs.append((target, m))
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if m.issym():
                os.symlink(m.linkname, target)
                if os.geteuid() == 0:
                    os.lchown(target, *(owner or (m.uid, m.gid)))
                continue
            if not m.isfile():
                continue
            with open(target, "wb") as f:
                shutil.copyfileobj(tar.extractfile(m), f)
            give(target, m, owner)
    for target, m in reversed(dirs):
        give(target, m, owner)


def give(target: Path, m: tarfile.TarInfo, owner: tuple[int, int] | None) -> None:
    if os.geteuid() == 0:
        os.chown(target, *(owner or (m.uid, m.gid)))
    os.chmod(target, m.mode & 0o7777)
    os.utime(target, (m.mtime, m.mtime))


def remove(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    elif p.exists() or p.is_symlink():
        p.unlink()


def swap_contents(root: Path) -> None:
    """root 里现有的挪进 .old, .new 里的挪出来。root 本身是挂载点, 不能整个改名。"""
    old, new = root / OLD, root / NEW
    old.mkdir(mode=0o700)
    for e in list(root.iterdir()):
        if e.name not in (OLD, NEW):
            os.rename(e, old / e.name)
    for e in list(new.iterdir()):
        os.rename(e, root / e.name)
    st = new.stat()
    os.chmod(root, st.st_mode & 0o7777)
    if os.geteuid() == 0:
        os.chown(root, st.st_uid, st.st_gid)
    shutil.rmtree(new)
    shutil.rmtree(old)


def extract_db(path: Path, out: Path) -> None:
    staging = out / ".work"
    with tarfile.open(path, "r:gz") as tar, open(staging / "db.dump", "wb") as f:
        shutil.copyfileobj(tar.extractfile("db.dump"), f)


def unpack(path: Path, work: Path, vol: Path, current: str) -> None:
    m = check(path, current)
    roots = []
    for v in m["volumes"]:
        if not (vol / v).is_dir():
            raise BackupError(f"没挂上 {v} 卷")
        roots.append((f"volumes/{v}", vol / v))
    names = m["sha256"]
    if any(n.startswith("config/certs/") for n in names):
        roots.append(("config/certs", work / "certs"))
    roots.append(("config/identity-server/config", work / "identity-server/config"))
    same = m["version"] == current
    if same:
        roots.append(("config/llm-gateway/config", work / "llm-gateway/config"))
    else:
        print(f"  · llm-gateway/config 留现在这版自带的 (备份是 {m['version']} 的, 旧配置套新版本可能对不上)")
    for _, root in roots:           # 上次恢复中断留下的
        root.mkdir(parents=True, exist_ok=True)
        if (root / OLD).exists():
            raise BackupError(f"{root.name} 里有上次恢复换到一半留下的 {OLD}, 里面是那时的原数据 —— 先联系交付方, 别删")
        remove(root / NEW)
    try:
        for prefix, root in roots:
            # 卷里的属主是容器用户 (uid 1000), 哪台都一样, 原样。装机目录里的归**这台**的装机用户:
            # 照搬老机器的 uid, 换台机器后装机用户读不了自己的证书私钥, 服务起不来
            here = root.stat()
            extract_tree(path, prefix, root / NEW, None if prefix.startswith("volumes/") else (here.st_uid, here.st_gid))
        with tarfile.open(path, "r:gz") as tar:
            backup_env = tar.extractfile("config/.env").read().decode(errors="replace")
    except (OSError, KeyError, BackupError):
        for _, root in roots:
            remove(root / NEW)
        raise
    # 到这里新文件全放好了, 才开始动现场的
    for _, root in roots:
        swap_contents(root)
    env = work / ".env"
    text = env.read_text(errors="replace")
    st = env.stat()
    for p, body in ((work / f".env.bak.{int(time.time())}", text), (env, merge_env(text, backup_env))):
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(body)
        os.chmod(p, 0o600)
        if os.geteuid() == 0:
            os.chown(p, st.st_uid, st.st_gid)
    was, now = read_value(backup_env, "CATFISH_PUBLIC_HOSTS"), read_value(text, "CATFISH_PUBLIC_HOSTS")
    if was and was != now:
        print(f"  ⓘ 备份那台配过对外地址 {was}, 这台是「{now or '没配'}」。要沿用: PUBLIC_HOST={was} UPGRADE=1 重跑装机脚本")
    print("  ✓ 登录密钥、共享文件、证书、配置都换成备份里的了")


def main() -> int:
    ap = argparse.ArgumentParser(description="中央端备份 / 恢复 (文件部分)")
    ap.add_argument("cmd", choices=["precheck", "pack", "check", "extract-db", "unpack", "clean"])
    ap.add_argument("--work", type=Path, default=Path("/work"))
    ap.add_argument("--vol", type=Path, default=Path("/vol"))
    ap.add_argument("--out", type=Path, default=Path("/out"))
    ap.add_argument("--in", dest="src", type=Path, help="要核对 / 恢复的备份文件")
    ap.add_argument("--name", default="")
    ap.add_argument("--version", default="", help="正在跑的中央端版本 (镜像 tag)")
    ap.add_argument("--db-bytes", type=int, default=0)
    ap.add_argument("--owner", default="", help="uid:gid, 备份文件交给谁 (Windows 不传)")
    a = ap.parse_args()
    staging = a.out / ".work"
    try:
        if a.cmd == "precheck":
            remove(staging)
            staging.mkdir(mode=0o700)
            precheck(a.vol, a.out, a.db_bytes)
        elif a.cmd == "pack":
            pack(a.work, a.vol, a.out, a.name, a.version, a.owner)
        elif a.cmd == "check":
            m = check(a.src, a.version)
            print(f"  备份时间 {m['created_at']} (UTC) · 版本 {m['version']} · 来自 {m['issuer']} · 数据库 {m['tables']} 张表")
        elif a.cmd == "extract-db":
            remove(staging)
            staging.mkdir(mode=0o700)
            m = check(a.src, a.version)
            extract_db(a.src, a.out)
            (staging / "tables").write_text(str(m["tables"]))
        elif a.cmd == "unpack":
            unpack(a.src, a.work, a.vol, a.version)
        else:
            remove(staging)
    except (BackupError, OSError) as e:
        print(f"❌ {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
