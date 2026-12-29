#!/usr/bin/env python3
"""装机时按人数和机器配置选「试用 / 标准」模式 (tools/sizing.py + envgen.py + setup.sh 的提问)。

守四件事:
  1. 任何机器、任何人数算出来的参数都装得起来 —— CPU 上限不超过机器核数 (超了 docker 直接拒绝起容器),
     数据库连接数够所有进程用满, 内存加起来不超过机器。
  2. 机器不够要说清楚差多少, 不悄悄装。
  3. 重跑 / 升级不动现场的参数, 明确给了人数才重算。
  4. 问的那一句: 回车确认、换人数重算、n 退出、写错重写; 没有终端时不问、不卡住。

跑法: python3 test_sizing.py   (不需要 docker)
"""
from __future__ import annotations

import os
import pty
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tools"))
import sizing as z  # noqa: E402

ENVGEN = HERE / "tools" / "envgen.py"


def mb(v: str) -> int:
    return int(v[:-2]) if v.endswith("MB") else int(v[:-1]) * 1024


class Plans(unittest.TestCase):
    def test_every_plan_can_start(self):
        for cores in (1, 2, 3, 4, 6, 8, 16, 32, 64):
            for mem in (3.7, 7.6, 15.4, 31, 62, 250):
                for people in (1, 50, 51, 300, 800, 2000, 9000):
                    m = z.Machine(cores, mem, 500)
                    p = z.plan(m, people)
                    v = p.values
                    where = f"{cores} 核 {mem} GB {people} 人: {v}"
                    self.assertLessEqual(float(v["GATEWAY_CPUS"]), cores, where)
                    gw, idw = int(v["GATEWAY_WORKERS"]), int(v["IDENTITY_WORKERS"])
                    need = gw * (int(v["CATFISH_DB_THREADS"]) + 13) + idw * 10 + 20
                    self.assertGreaterEqual(int(v["PG_MAX_CONNECTIONS"]), need, where)
                    # 一个进程实测 0.3 GB, 上限至少给到每个 0.6 GB
                    self.assertGreaterEqual(mb(v["GATEWAY_MEMORY"]), gw * 600, where)
                    if mem > 7:
                        used = mb(v["GATEWAY_MEMORY"]) + mb(v["PG_SHARED_BUFFERS"])
                        self.assertLess(used, mem * 1024 * 0.75, where)

    def test_mode_follows_people(self):
        m = z.Machine(16, 31, 500)
        self.assertEqual(z.plan(m, 50).mode, z.TRIAL)
        self.assertEqual(z.plan(m, 51).mode, z.STANDARD)
        self.assertEqual(z.plan(m, None, "", True).mode, z.TRIAL)
        self.assertEqual(z.plan(m, 30, z.STANDARD).mode, z.STANDARD)
        self.assertEqual(z.plan(m, 800).short, [])

    def test_shortage_says_how_much(self):
        p = z.plan(z.Machine(4, 7.6, 300), 1500)
        text = "\n".join(p.short)
        self.assertIn("还差 4 核", text)
        self.assertIn("还差 8 GB", text)
        self.assertIn("还不支持", "\n".join(z.plan(z.Machine(64, 250, 9000), 5000).short))
        # 量出来不够的配置, 补到建议的数就该够了
        for people in (51, 500, 1000, 1500, 2000):
            for c, g in ((2, 3.7), (4, 7.6), (8, 15.4)):
                for s in z.plan(z.Machine(c, g, 999), people).short:
                    need = int(re.search(r"至少 (\d+)", s).group(1))
                    fixed = z._capacity_by_cores(need) if "CPU" in s else z._capacity_by_mem(need)
                    self.assertGreaterEqual(fixed, people, s)

    def test_people_text(self):
        for raw, n in (("300", 300), (" 300人 ", 300), ("约1,000", 1000), ("约 800 人", 800), ("", None)):
            self.assertEqual(z.parse_people(raw), n, raw)
        for bad in ("0", "很多", "-5", "3.5", "300-500"):
            with self.assertRaises(ValueError, msg=bad):
                z.parse_people(bad)


class EnvFile(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        shutil.copy(HERE / ".env.example", self.dir)

    def gen(self, *args: str, ip: str = "10.0.0.1") -> str:
        r = subprocess.run(
            [sys.executable, str(ENVGEN), "--dir", str(self.dir), "--server-ip", ip, "--https", "1", *args],
            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def env(self) -> dict[str, str]:
        lines = (self.dir / ".env").read_text().splitlines()
        return dict(ln.split("=", 1) for ln in lines if re.match(r"[A-Z_]+=", ln))

    def test_new_install_writes_everything(self):
        self.gen("--people", "300")
        e = self.env()
        self.assertEqual((e[z.MODE_KEY], e[z.PEOPLE_KEY]), ("standard", "300"))
        for k in z.VALUE_KEYS:
            self.assertTrue(e.get(k), k)

    def test_local_is_trial(self):
        self.gen(ip="127.0.0.1")
        self.assertEqual(self.env()[z.MODE_KEY], "trial")

    def test_rerun_and_upgrade_keep_hand_tuned(self):
        self.gen("--people", "300")
        f = self.dir / ".env"
        f.write_text(f.read_text().replace("GATEWAY_WORKERS=", "GATEWAY_WORKERS=1").replace(
            "PG_SHARED_BUFFERS=", "PG_SHARED_BUFFERS=1"))
        before = {k: self.env()[k] for k in z.KEYS}
        for up in ("0", "1"):
            self.gen("--upgrade", up)
            self.assertEqual({k: self.env()[k] for k in z.KEYS}, before, f"upgrade={up}")

    def test_old_install_upgrade_adds_nothing(self):
        # 老现场的 .env 没有这些键: 升级后 compose 用默认值, 跟升级前一样
        self.gen("--people", "300")
        f = self.dir / ".env"
        f.write_text("".join(
            ln for ln in f.read_text().splitlines(True)
            if ln.split("=")[0] not in z.KEYS or ln.startswith(("GATEWAY_WORKERS", "IDENTITY_WORKERS"))))
        self.gen("--upgrade", "1")
        self.assertEqual({k for k in z.KEYS if k in self.env()}, {"GATEWAY_WORKERS", "IDENTITY_WORKERS"})
        self.gen("--upgrade", "1", "--people", "20")
        self.assertEqual(self.env()[z.MODE_KEY], "trial")

    def test_explicit_workers_win(self):
        self.gen("--people", "300", "--gateway-workers", "7")
        self.assertEqual(self.env()["GATEWAY_WORKERS"], "7")

    def test_bad_people_touches_nothing(self):
        r = subprocess.run([sys.executable, str(ENVGEN), "--dir", str(self.dir), "--server-ip", "10.0.0.1",
                            "--https", "1", "--people", "很多"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.dir / ".env").exists())

    def test_compose_reads_every_key(self):
        for f in (HERE / "docker-compose.yml", HERE / "../../central/docker-compose.yml"):
            if f.exists():
                text = f.read_text()
                for k in z.VALUE_KEYS:
                    self.assertIn("${" + k + ":-", text, f"{f}: {k}")

    def test_hint_only_when_useful(self):
        big = z.Machine(16, 31, 500)
        self.assertIn("PEOPLE=", z.hint(big, "1", ""))
        self.assertEqual(z.hint(big, "4", "800"), "")
        self.assertEqual(z.hint(z.Machine(4, 7.6, 100), "2", ""), "")
        self.assertIn("不够", z.hint(z.Machine(4, 7.6, 100), "2", "1500"))


class Asking(unittest.TestCase):
    """setup.sh 里提问的那一段, 配真终端 (pty) 跑; run_tool 换成宿主机 python + 固定的机器。"""

    def ask(self, typed: str | None, **env: str) -> str:
        src = (HERE / "setup.sh").read_text()
        block = src.split("# >>> ask_people", 1)[1].split("\n", 1)[1].split("# <<< ask_people", 1)[0]
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        fake = Path(d) / "fake.py"
        fake.write_text(
            f"import sys; sys.path.insert(0, {str(HERE / 'tools')!r}); import sizing\n"
            "sizing.detect = lambda: sizing.Machine(4, 7.6, 100)\nsys.exit(sizing.main())\n")
        script = Path(d) / "s.sh"
        script.write_text(
            "set -euo pipefail\n"
            'REGEN_ENV_ONLY=0; LOCAL_ONLY="${LOCAL_ONLY:-0}"; PEOPLE="${PEOPLE:-}"; DEPLOY_MODE="${DEPLOY_MODE:-}"\n'
            f'run_tool() {{ shift; "{sys.executable}" "{fake}" "$@"; }}\n{block}\necho "RESULT=$PEOPLE"\n')
        full = {**os.environ, **env}
        if typed is None:
            r = subprocess.run(["bash", str(script)], cwd=d, env=full, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=20)
            return r.stdout
        master, slave = pty.openpty()
        os.write(master, typed.encode())
        r = subprocess.run(["bash", str(script)], cwd=d, env=full, stdin=slave,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20)
        os.close(slave)
        os.close(master)
        return r.stdout

    def test_enter_enter(self):
        self.assertIn("RESULT=200", self.ask("\n\n"))

    def test_change_number(self):
        out = self.ask("1500\n400\n\n")
        self.assertIn("还差 4 核", out)
        self.assertIn("RESULT=400", out)

    def test_wrong_then_right(self):
        out = self.ask("很多\n300\n\n")
        self.assertIn("人数写得不对", out)
        self.assertIn("RESULT=300", out)

    def test_quit(self):
        self.assertNotIn("RESULT", self.ask("300\nn\n"))

    def test_never_asks_without_terminal_or_with_params(self):
        self.assertEqual(self.ask(None).strip(), "RESULT=")
        self.assertEqual(self.ask("", PEOPLE="300").strip(), "RESULT=300")
        self.assertEqual(self.ask("", LOCAL_ONLY="1").strip(), "RESULT=")


if __name__ == "__main__":
    unittest.main()
