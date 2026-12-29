#!/usr/bin/env python3
"""每天自动备份 / 恢复 (12/29): tools/backup.py + backup.sh + envgen 收紧权限。不需要 docker。

真的装一套、备份、弄坏、恢复, 是发版前在一次性容器里手工演练的; 这里守容易悄悄坏掉的那些规矩:
  1. 打出来的包能原样还原 (中文名、权限、正在写的 sqlite); 坏包、被改过的包、更新版本的包当场拒绝。
  2. 换机器恢复: 数据库密码 / 地址 / 规模参数留这台的, 加密主密钥用备份的。
  3. 还原失败时现场一个字节都没动。
  4. 自动备份什么时候跑、保留几份、网络盘没挂上要报错而不是写到本机空目录里。
  5. .env 和历次 .env.bak.* 只有属主能读。

跑法: python3 test_backup.py
"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tools"))
import backup as b  # noqa: E402

V = "20261229-aaaaaaaa"
ENV_OLD = ("PG_PASSWORD=old\nPG_PW_GATEWAY=gw-old\nCATFISH_SECRET_KEY=KEY-OLD=\nJWT_SIGNING_KEY=J1\nCATFISH_OIDC_ISSUER=https://10.0.0.1\n"
           "GATEWAY_WORKERS=4\nDASHSCOPE_API_KEY=k1\n# 注释=1\n")
ENV_NEW = ("PG_PASSWORD=new\nPG_PW_GATEWAY=gw-new\nCATFISH_SECRET_KEY=KEY-NEW=\nJWT_SIGNING_KEY=J2\nCATFISH_OIDC_ISSUER=https://10.0.0.2\n"
           "GATEWAY_WORKERS=1\nDASHSCOPE_API_KEY=\n")


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


class Files(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t, True)

    def site(self, name: str, env: str) -> tuple[Path, Path, Path]:
        root = self.t / name
        work, vol, out = root / "work", root / "vol", root / "out"
        for d in (*[vol / v for v in b.VOLUMES], work / "certs", work / "identity-server/config",
                  work / "llm-gateway/config", out / ".work"):
            d.mkdir(parents=True)
        (work / ".env").write_text(env)
        (work / "certs/ca.pem").write_text(f"CA-{name}")
        (work / "llm-gateway/config/models.yaml").write_text(f"models-{name}")
        (vol / "wikidata/中文 目录").mkdir()
        (vol / "wikidata/中文 目录/甲.md").write_text(f"知识-{name}")
        key = vol / "identity_data/private.pem"
        key.write_text(f"KEY-{name}")
        key.chmod(0o600)
        (out / ".work/db.dump").write_bytes(b"DUMP" + name.encode())
        (out / ".work/tables").write_text("3\n")
        return work, vol, out

    def pack(self, s, version=V) -> Path:
        with contextlib.redirect_stdout(io.StringIO()):
            b.pack(s[0], s[1], s[2], "catfish-x-20261229-020000.tar.gz", version, "")
        return s[2] / "catfish-x-20261229-020000.tar.gz"

    def unpack(self, path, s, version=V):
        with contextlib.redirect_stdout(io.StringIO()):
            b.unpack(path, s[0], s[1], version)

    def snapshot(self, s):
        return {str(p.relative_to(s[0].parent)): p.read_bytes() for r in s[:2] for p in r.rglob("*") if p.is_file()}

    def test_round_trip(self):
        old, new = self.site("old", ENV_OLD), self.site("new", ENV_NEW)
        db = sqlite3.connect(old[1] / "identity_data/t.db")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("create table t(x)")
        db.executemany("insert into t values(?)", [(i,) for i in range(500)])
        db.commit()             # 连接不关: 数据还在 -wal 里, 直接拷 .db 会丢
        path = self.pack(old)
        db.close()
        self.assertEqual(mode(path), 0o600)
        (new[1] / "wikidata/只有现场有.md").write_text("x")
        self.unpack(path, new)
        self.assertEqual((new[1] / "wikidata/中文 目录/甲.md").read_text(), "知识-old")
        self.assertFalse((new[1] / "wikidata/只有现场有.md").exists())
        self.assertEqual(mode(new[1] / "identity_data/private.pem"), 0o600)
        got = sqlite3.connect(new[1] / "identity_data/t.db")
        self.assertEqual(got.execute("select count(*) from t").fetchone(), (500,))
        got.close()
        self.assertEqual((new[0] / "certs/ca.pem").read_text(), "CA-old")
        env = (new[0] / ".env").read_text()
        for line in ("PG_PASSWORD=new", "PG_PW_GATEWAY=gw-new", "CATFISH_SECRET_KEY=KEY-OLD=", "JWT_SIGNING_KEY=J1", "GATEWAY_WORKERS=1",
                     "CATFISH_OIDC_ISSUER=https://10.0.0.2", "DASHSCOPE_API_KEY=k1"):
            self.assertIn(line + "\n", env)
        self.assertEqual({mode(p) for p in new[0].glob(".env*")}, {0o600})
        self.assertFalse([p for p in self.t.rglob(".catfish-restore*")])

    def test_config_of_other_version_is_kept(self):
        old, new = self.site("old", ENV_OLD), self.site("new", ENV_NEW)
        self.unpack(self.pack(old), new, "20270101-bbbbbbbb")
        self.assertEqual((new[0] / "llm-gateway/config/models.yaml").read_text(), "models-new")

    def test_refuses_and_leaves_site_alone(self):
        old, new = self.site("old", ENV_OLD), self.site("new", ENV_NEW)
        good = self.pack(old)
        before = self.snapshot(new)
        cut = self.t / "cut.tar.gz"
        cut.write_bytes(good.read_bytes()[:-200])
        evil = self.t / "evil.tar.gz"           # 清单之外多塞了一个文件
        with tarfile.open(good) as src, tarfile.open(evil, "w:gz") as dst:
            for m in src:
                dst.addfile(m, src.extractfile(m) if m.isfile() else None)
            extra = tarfile.TarInfo("volumes/hubdata/../../x")
            extra.size = 1
            dst.addfile(extra, io.BytesIO(b"x"))
        for path, version in ((cut, V), (evil, V), (good, "20261101-cccccccc")):
            with self.assertRaises(b.BackupError):
                self.unpack(path, new, version)
        self.assertEqual(self.snapshot(new), before)

    def test_failure_while_extracting_leaves_site_alone(self):
        old, new = self.site("old", ENV_OLD), self.site("new", ENV_NEW)
        path, before, real = self.pack(old), self.snapshot(new), b.extract_tree

        def full(p, prefix, *a):
            if prefix == "config/certs":
                raise OSError(28, "No space left on device")
            real(p, prefix, *a)
        b.extract_tree = full
        self.addCleanup(setattr, b, "extract_tree", real)
        with self.assertRaises(OSError):
            self.unpack(path, new)
        self.assertEqual(self.snapshot(new), before)

    def test_no_secret_key_is_an_error(self):
        s = self.site("old", ENV_OLD.replace("CATFISH_SECRET_KEY=KEY-OLD=", "CATFISH_SECRET_KEY="))
        with self.assertRaisesRegex(b.BackupError, "CATFISH_SECRET_KEY"):
            self.pack(s)

    def test_not_enough_disk(self):
        s = self.site("old", ENV_OLD)
        with self.assertRaisesRegex(b.BackupError, "磁盘不够"):
            b.precheck(s[1], s[2], 10 ** 18)


class EnvPermissions(unittest.TestCase):
    def test_env_and_old_backups_become_private(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            shutil.copy(HERE / ".env.example", w / ".env.example")
            run = lambda *a: subprocess.run(  # noqa: E731
                [sys.executable, HERE / "tools/envgen.py", "--dir", w, "--server-ip", "10.0.0.1", "--https", "1", *a],
                capture_output=True, text=True, check=True).stdout
            os.umask(0o022)
            run()
            self.assertEqual(mode(w / ".env"), 0o600)
            # 以前装的: 都是 644
            (w / ".env").chmod(0o644)
            (w / ".env.bak.1").write_text((w / ".env").read_text())
            (w / ".env.bak.1").chmod(0o644)
            self.assertIn("收紧权限", run("--upgrade", "1"))
            files = sorted(w.glob(".env.bak.*")) + [w / ".env"]
            self.assertEqual(len(files), 3)
            self.assertEqual({mode(p) for p in files}, {0o600})
            self.assertNotIn("收紧权限", run("--upgrade", "1"))


DOCKER = r'''#!/usr/bin/env bash
echo "$*" >> "$CALLS"
case "$*" in
  *inspect*Running*) echo true ;;
  *inspect*project*) echo catfish ;;
  *inspect*Image*) echo catfish-identity:20261229-aaaaaaaa ;;
  *pg_database_size*) echo 1000 ;;
  *"pgwork.sh dump"*) [ -z "${DUMP_FAIL:-}" ] || { echo "boom"; exit 1; } ;;
  *" pack "*) a="$*"; n="${a#*--name }"; echo data > backups/"${n%% *}"; echo "备份好了" ;;
esac
'''


@unittest.skipUnless(sys.platform == "linux", "backup.sh 只在 Linux / WSL 上跑 (GNU stat)")
class Shell(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t, True)
        self.d, self.nas, bin_ = self.t / "my app", self.t / "nas", self.t / "bin"
        for x in (self.d, self.nas, bin_):
            x.mkdir()
        shutil.copy(HERE / "backup.sh", self.d)
        (self.d / ".env").write_text("CATFISH_OIDC_ISSUER=https://10.0.0.8:8443\n")
        (bin_ / "docker").write_text(DOCKER)
        # 假的「几点」: 只改 date +%H
        (bin_ / "date").write_text('#!/usr/bin/env bash\n[ "$*" = "+%H" ] && { echo "${HOUR:-14}"; exit; }\nexec /usr/bin/date "$@"\n')
        for x in bin_.iterdir():
            x.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "CALLS": str(self.t / "calls")}

    def run_(self, *args, **env):
        r = subprocess.run(["bash", str(self.d / "backup.sh"), *args], capture_output=True, text=True,
                           env={**self.env, **env}, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def have(self, where=None):
        return sorted(p.name for p in (where or self.d / "backups").glob("*.tar.gz"))

    def put(self, stamp, hours=0, tag="", where=None, host="10.0.0.8"):
        d = where or self.d / "backups"
        d.mkdir(exist_ok=True)
        p = d / f"catfish-{host}-{stamp}{tag}.tar.gz"
        p.write_text("x")
        t = time.time() - hours * 3600
        os.utime(p, (t, t))
        return p.name

    def test_auto_decides_when(self):
        for hour, age, runs in (("14", 5, False), ("14", 25, False), ("14", 27, True), ("02", 5, False), ("02", 10, True)):
            with self.subTest(hour=hour, age=age):
                shutil.rmtree(self.d / "backups", True)
                self.put("20261228-020000", age)
                rc, out = self.run_("--auto", HOUR=hour)
                self.assertEqual((rc, len(self.have())), (0, 2 if runs else 1), out)
                if not runs:
                    self.assertEqual(out, "")

    def test_rotation_keeps_other_servers_and_file_being_restored(self):
        self.assertEqual(self.run_("--dir", str(self.nas), "--keep", "2")[0], 0)
        other = self.put("20200101-000000", where=self.nas, host="10.0.0.9")
        for i in range(1, 5):
            self.put(f"2026120{i}-020000")
            self.put(f"2026120{i}-030000", tag="-before-upgrade")
        restoring = "catfish-10.0.0.8-20261201-020000.tar.gz"
        rc, out = self.run_(CATFISH_RESTORING=restoring)
        self.assertEqual(rc, 0, out)
        names = self.have()
        self.assertIn(restoring, names)
        self.assertEqual(len([n for n in names if "before" in n]), 3)
        self.assertEqual(len([n for n in names if "before" not in n]), 3)   # 2 份 + 正要恢复的
        self.assertIn(other, self.have(self.nas))
        self.assertEqual(len(self.have(self.nas)), 2)

    def test_unmounted_share_is_loud_then_catches_up(self):
        self.run_("--dir", str(self.nas))
        (self.nas / ".catfish-backup-here").rename(self.t / "mark")
        rc, out = self.run_()
        self.assertEqual(rc, 1)
        self.assertIn("没挂上", out)
        self.assertEqual((len(self.have()), self.have(self.nas)), (1, []))
        self.assertTrue((self.d / "backups/上次失败.txt").exists())
        (self.t / "mark").rename(self.nas / ".catfish-backup-here")
        self.assertEqual(self.run_("--auto")[0], 0)
        self.assertEqual(self.have(self.nas), self.have())
        self.assertFalse((self.d / "backups/上次失败.txt").exists())

    def test_bad_settings(self):
        for args in (["--dir", "relative"], ["--dir", str(self.t / "nope")], ["--dir", str(self.d)], ["--keep", "0"]):
            self.assertEqual(self.run_(*args)[0], 1, args)
        self.assertFalse((self.d / "backup.conf").exists())

    def test_dump_failure(self):
        rc, out = self.run_(DUMP_FAIL="1")
        self.assertEqual((rc, self.have()), (1, []))
        self.assertIn("boom", out)
        self.assertFalse((self.d / "backups/.lock").exists())
        self.assertIn("backup.py clean", (self.t / "calls").read_text())


if __name__ == "__main__":
    unittest.main()
