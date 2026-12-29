#!/usr/bin/env python3
"""每个服务一个数据库账号 (tools/dbroles.sh) —— 真 PostgreSQL、各服务真的建表脚本。

    CATFISH_TEST_PG_URL=postgresql://<超级管理员>:<密码>@localhost:5432/<任意库> python3 test_dbroles.py

自己建临时库, 跑完删掉 (账号是整个数据库服务器共用的, 所以只能对着测试用的服务器跑)。
各服务的 alembic 默认用当前 python; 分开的虚拟环境用 PY_IDENTITY / PY_GATEWAY / PY_MCP / PY_WIKI 指定。
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
CENTRAL = HERE.parents[1] / "central"
ADMIN = urlsplit(os.environ.get("CATFISH_TEST_PG_URL", ""))
SVC = {"identity": "identity-server", "gateway": "llm-gateway", "mcp": "mcp-registry", "wiki": "wiki-hub"}
PW = {s: f"pw-{s}-1" for s in (*SVC, "relay")}
DB = "catfish_roles_test"
SKILLS = {"skills_audit", "skills_versions", "alembic_version_skills_hub"}


def psql(sql, user=None, db=DB):
    env = {**os.environ, "PGHOST": ADMIN.hostname, "PGPORT": str(ADMIN.port or 5432), "PGDATABASE": db,
           "PGUSER": f"catfish_{user}" if user else ADMIN.username, "PGPASSWORD": PW[user] if user else ADMIN.password or ""}
    r = subprocess.run(["psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-c", sql], env=env, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def ok(sql, user=None, db=DB):
    rc, out = psql(sql, user, db)
    assert rc == 0, f"{user}: {sql}\n{out}"
    return out


def roles(**over):
    env = {**os.environ, "PGHOST": ADMIN.hostname, "PGPORT": str(ADMIN.port or 5432), "PGDATABASE": DB,
           "PGUSER": ADMIN.username, "PGPASSWORD": ADMIN.password or "", **{f"PG_PW_{k.upper()}": v for k, v in PW.items()}, **over}
    r = subprocess.run(["sh", str(HERE / "tools/dbroles.sh")], env=env, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def migrate(svc, as_admin=False):
    cred = f"{ADMIN.username}:{ADMIN.password or ''}" if as_admin else f"catfish_{svc}:{PW[svc]}"
    env = {**os.environ, "CATFISH_DB_URL": f"postgresql://{cred}@{ADMIN.hostname}:{ADMIN.port or 5432}/{DB}", "PYTHONPATH": "src"}
    r = subprocess.run([os.environ.get(f"PY_{svc.upper()}", sys.executable), "-m", "alembic", "upgrade", "head"],
                       cwd=CENTRAL / SVC[svc], env=env, capture_output=True, text=True)
    assert r.returncode == 0, f"{svc} 建表失败:\n{r.stdout}{r.stderr}"


def owners():
    return dict(l.split("|") for l in ok("select tablename, tableowner from pg_tables where schemaname='public'").splitlines())


class Base(unittest.TestCase):
    def setUp(self):
        ok(f"drop database if exists {DB} with (force)", db="postgres")
        ok(f"create database {DB}", db="postgres")
        self.addCleanup(lambda: psql(f"drop database if exists {DB} with (force)", db="postgres"))

    def denied(self, user, sql, why="permission denied"):
        rc, out = psql(sql, user)
        self.assertNotEqual(rc, 0, f"{user} 不该能跑: {sql}\n{out}")
        self.assertIn(why, out)

    def isolated(self):
        own = owners()
        for t, o in own.items():
            self.assertTrue(o.startswith("catfish_"), f"{t} 不属于任何服务 —— 加进 dbroles.sh 的 TABLES_*")
        for t, o in own.items():
            for s in SVC:
                if o == f"catfish_{s}":
                    ok(f"select count(*) from {t}", s)
                elif (s, t) == ("gateway", "users"):
                    self.denied(s, "select * from users")
                else:
                    self.denied(s, f"select * from {t}")
                    self.denied(s, f"delete from {t}")
            if t not in ("mobile_pair", "relay_connection"):
                self.denied("relay", f"select * from {t}")
        # 网关只看得到部门 / 角色那几列, 且只能看
        ok("select department, role, managed_departments, must_change_password from users where email='a' and deleted_at is null", "gateway")
        self.denied("gateway", "select password_hash from users")
        self.denied("gateway", "update users set role='admin'")
        # 中转站: 两张表能用 (含自增编号), 不能建表
        ok("insert into relay_connection (sub, device_id, role, device_name) values ('t','d','pc','n') returning id", "relay")
        ok("delete from relay_connection where sub='t'; select 1 from mobile_pair", "relay")
        self.denied("relay", "create table x(a int)")
        for s in PW:
            self.denied(s, "copy (select 1) to program 'id'")
            self.denied(s, "create role hacker superuser")
            self.denied(s, "select pg_read_file('/etc/passwd')")
            self.assertEqual(ok("select rolsuper or rolcreatedb or rolcreaterole or rolbypassrls from pg_roles where rolname=current_user", s), "f")
            self.assertNotEqual(psql("select 1", s, db="postgres")[0], 0)
        self.denied("wiki", "create function f() returns int language sql as 'select 1'")


class Test(Base):
    def test_新装(self):
        rc, out = roles()
        self.assertEqual(rc, 0, out)
        for s in SVC:
            migrate(s)
        rc, out = roles()      # 装机脚本等服务起来后再跑的那次
        self.assertEqual(rc, 0, out)
        self.assertNotIn("⚠", out)
        self.isolated()

    def test_老版本升级_再升级表结构(self):
        for s in SVC:
            migrate(s, as_admin=True)
        ok("insert into relay_connection (sub, device_id, role, device_name) values ('old','d','pc','n')")
        rc, out = roles()
        self.assertEqual(rc, 0, out)
        self.assertNotIn("⚠", out)
        self.isolated()
        self.assertEqual(ok("select count(*) from relay_connection where sub='old'", "gateway"), "1")
        for s in SVC:
            migrate(s)
            t = next(t for t, o in owners().items() if o == f"catfish_{s}" and not t.startswith("alembic"))
            ok(f"alter table {t} add column zz int; create index on {t}(zz); create table new_{s}(id serial primary key)", s)
        self.assertEqual(roles()[0], 0)
        self.assertEqual(owners()["new_wiki"], "catfish_wiki")

    def test_换密码_缺密码_不认识的表(self):
        self.assertEqual(roles()[0], 0)
        PW["wiki"], old = "p'w\"$x 2", PW["wiki"]
        self.addCleanup(PW.__setitem__, "wiki", old)
        self.assertEqual(roles()[0], 0)
        ok("select 1", "wiki")
        rc, out = roles(PG_PW_MCP="")
        self.assertNotEqual(rc, 0)
        self.assertIn("PG_PW_MCP", out)
        ok("create table it_own(a int)")
        rc, out = roles()
        self.assertEqual(rc, 0)
        self.assertIn("it_own", out)
        rc, out = roles(PGPASSWORD="bad", PGDATABASE="no_such_db")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("就绪", out)


if __name__ == "__main__":
    if not ADMIN.hostname:
        sys.exit("要设 CATFISH_TEST_PG_URL (这里不许悄悄跳过)")
    unittest.main(verbosity=2)
