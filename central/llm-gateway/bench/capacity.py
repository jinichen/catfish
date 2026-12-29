"""容量压测: N 个员工同时开着 Companion, 中央端顶不顶得住 (12/29, docs/CENTRAL-SCALING.md)。

跟 locustfile.py 的区别: 那个是 5 个账号猛聊 (每晚跑, 防变慢); 这个按**真实员工端的请求配比**来 ——
大头是后台轮询, 每人一个真的 OIDC token, 用量表里先灌两周历史。请求按时间表发 (开环), 中央慢了也照发,
所以排队会如实体现在延迟里, 不会因为「等上一个回来再发」而看着还行。

    python bench/capacity.py keys --out DIR --users 3000            # 密钥 + token
    python bench/capacity.py jwks --out DIR --port 8998             # 顶替 identity 发公钥
    python bench/capacity.py seed --db URL --users 3000 --days 14   # 建用户 + 灌用量历史
    python bench/capacity.py load --out DIR --users 3000 --profile new --seconds 45
"""
from __future__ import annotations

import argparse
import asyncio
import json
import multiprocessing as mp
import random
import statistics
import time
from pathlib import Path

ISSUER = "http://bench-identity"
MODEL = "catfish-mock-bench"

# 每人每分钟几次。old = 1.3.56 及以前 (开发机网关日志实测配比), new = 1.3.57 起
_R = "/api/room-link/mailbox"
PROFILES: dict[str, dict[str, float]] = {
    "old": {
        "/v1/catalog": 7.4,
        _R: 4.0,
        f"{_R}?kinds=form_invite,form_response,form_remind,form_close": 3.0,
        f"{_R}?kinds=task_invite,task_reply,task_remind,task_cancel": 3.0,
        f"{_R}?kinds=room_invite,room_join,room_msg,room_member,room_leave": 3.0,
        "/v1/mcp/subscribed?status_filter=active": 2.0,
        "/api/quota/me": 0.2,
        "/api/audit/me": 0.2,
    },
    "new": {
        "/v1/catalog": 1.0,
        _R: 2.0,
        f"{_R}/waiting": 3.0,
        "/v1/mcp/subscribed?status_filter=active": 0.5,
        "/api/quota/me": 0.2,
        "/api/audit/me": 0.2,
    },
}


def email(i: int) -> str:
    return f"user{i}@example-corp.cn"


def dept(i: int) -> str:
    return f"部门{i % 20}"


def cmd_keys(a) -> None:
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    (out / "jwks.json").write_text(json.dumps({"keys": [{**jwk, "kid": "bench", "use": "sig", "alg": "RS256"}]}))
    now = int(time.time())
    toks = [jwt.encode({"iss": ISSUER, "aud": "catfish-companion", "sub": email(i), "email": email(i),
                        "department": dept(i), "role": "employee", "iat": now, "exp": now + 86400},
                       pem, algorithm="RS256", headers={"kid": "bench"}) for i in range(a.users)]
    (out / "tokens.json").write_text(json.dumps(toks))
    print(f"{len(toks)} 个 token")


def cmd_jwks(a) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    body = (Path(a.out) / "jwks.json").read_bytes()

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


def cmd_seed(a) -> None:
    import psycopg

    sql = (Path(__file__).parent / "init-identity-schema.sql").read_text(encoding="utf-8")
    with psycopg.connect(a.db, autocommit=True) as c:
        c.execute(sql)
        c.execute("INSERT INTO users (email, password_hash, name, department) "
                  "SELECT 'user' || i || '@example-corp.cn', 'x', '员工' || i, '部门' || (i %% 20) "
                  "FROM generate_series(0, %s) i ON CONFLICT DO NOTHING", (a.users - 1,))
        c.execute("TRUNCATE quota_events")
        now = int(time.time() * 1000)
        # 每人每天 per_day 次模型调用, 时间上打散; 按时间顺序插 (真实的表就是按时间长出来的)
        c.execute("INSERT INTO quota_events (ts_ms, user_email, department, model, tokens_in, tokens_out) "
                  "SELECT %(now)s - g * %(step)s, 'user' || u || '@example-corp.cn', '部门' || (u %% 20), %(m)s, "
                  "20000, 400 FROM (SELECT g, (random() * %(top)s)::int AS u FROM generate_series(%(n)s, 1, -1) g) t",
                  {"now": now, "n": a.users * a.per_day * a.days, "top": a.users - 1, "m": MODEL,
                   "step": 86_400_000 / (a.users * a.per_day)})
        c.execute("VACUUM ANALYZE quota_events")
        n = c.execute("SELECT count(*), pg_size_pretty(pg_total_relation_size('quota_events')) FROM quota_events").fetchone()
    print(f"用量历史 {n[0]} 行, {n[1]}")


def _body() -> bytes:
    """一次真实的 hermes 请求约 100 KB: 长 system、几十个工具、一段历史。"""
    para = "这是一段员工和小鲶之间的工作内容, 有表格、有数字 12,345.67, 也有 English words. "
    msgs: list[dict] = [{"role": "system", "content": para * 150}]
    for i in range(12):
        msgs.append({"role": "user" if i % 2 == 0 else "assistant", "content": para * 20})
    msgs.append({"role": "user", "content": "把上面的整理成周报"})
    tools = [{"type": "function", "function": {
        "name": f"tool_{i}", "description": para * 3,
        "parameters": {"type": "object", "properties": {f"arg_{j}": {"type": "string", "description": "参数说明 " * 6}
                                                        for j in range(6)}}}} for i in range(40)]
    return json.dumps({"model": MODEL, "messages": msgs, "tools": tools, "stream": True}, ensure_ascii=False).encode()


async def _drive(a, idx: int, tokens: list[str]) -> dict:
    import aiohttp

    lat: dict[str, list[float]] = {}
    err: dict[str, int] = {}
    ttft: list[float] = []
    gaps: list[float] = []
    body = _body()
    rng = random.Random(idx)
    tasks: set[asyncio.Task] = set()

    async def one(s, path: str, tok: str, t_plan: float) -> None:
        name = path.split("?")[0] + (" [按种类]" if "kinds=" in path else "")
        h = {"Authorization": f"Bearer {tok}"}
        try:
            if path == "chat":
                async with s.post(a.host + "/v1/chat/completions", data=body,
                                  headers={**h, "Content-Type": "application/json"}) as r:
                    if r.status != 200:
                        raise RuntimeError(f"{r.status} {(await r.text())[:200]}")
                    last, n = None, 0
                    async for line in r.content:
                        if not line.startswith(b"data:"):
                            continue
                        now = time.monotonic()
                        n += 1
                        if last is None:
                            ttft.append(now - t_plan)
                        else:
                            gaps.append(now - last)
                        last = now
                    if n < 5:
                        raise RuntimeError(f"只收到 {n} 块")
            else:
                async with s.get(a.host + path, headers=h) as r:
                    await r.read()
                    if r.status != 200:
                        raise RuntimeError(str(r.status))
            lat.setdefault(name, []).append(time.monotonic() - t_plan)
        except Exception as e:  # noqa: BLE001
            k = f"{name}: {type(e).__name__} {str(e)[:160]}"
            err[k] = err.get(k, 0) + 1

    rates = {**PROFILES[a.profile], "chat": a.chat}
    paths, weights = list(rates), list(rates.values())
    per_s = sum(weights) * len(tokens) / 60
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0), timeout=timeout) as s:
        start = time.monotonic()
        t = start
        late = 0.0
        while True:
            t += rng.expovariate(per_s)
            if t - start > a.seconds:
                break
            d = t - time.monotonic()
            if d > 0:
                await asyncio.sleep(d)
            else:
                late = max(late, -d)
            task = asyncio.create_task(one(s, rng.choices(paths, weights)[0], rng.choice(tokens), t))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        while tasks:
            await asyncio.wait(set(tasks), timeout=65)
    return {"lat": lat, "err": err, "ttft": ttft, "gaps": gaps, "late": late}


def _worker(a, idx, tokens, q) -> None:
    q.put(asyncio.run(_drive(a, idx, tokens)))


def _q(v: list[float]) -> str:
    if not v:
        return "-"
    v = sorted(v)
    return " / ".join(f"{v[min(len(v) - 1, int(len(v) * p))] * 1000:.0f}" for p in (0.5, 0.95, 0.99))


def cmd_load(a) -> None:
    tokens = json.loads((Path(a.out) / "tokens.json").read_text())[: a.users]
    q: mp.Queue = mp.Queue()
    ps = [mp.Process(target=_worker, args=(a, i, tokens[i::a.procs], q)) for i in range(a.procs)]
    for p in ps:
        p.start()
    res = [q.get() for _ in ps]
    for p in ps:
        p.join()
    lat: dict[str, list[float]] = {}
    err: dict[str, int] = {}
    for r in res:
        for k, v in r["lat"].items():
            lat.setdefault(k, []).extend(v)
        for k, n in r["err"].items():
            err[k] = err.get(k, 0) + n
    ttft = [x for r in res for x in r["ttft"]]
    gaps = [x for r in res for x in r["gaps"]]
    ok, bad = sum(map(len, lat.values())), sum(err.values())
    print(f"{a.users} 人 · 员工端 {a.profile} · {a.seconds}s · {(ok + bad) / a.seconds:.0f} 次/秒 · "
          f"失败 {bad} ({bad / max(1, ok + bad):.2%}) · 压测端自己最多迟发 {max(r['late'] for r in res) * 1000:.0f} ms")
    print("毫秒 p50 / p95 / p99")
    for k in sorted(lat):
        if k != "chat":
            print(f"  {k:<44}{len(lat[k]):>7} 次  {_q(lat[k])}")
    print(f"  {'对话 出第一个字':<40}{len(ttft):>7} 次  {_q(ttft)}")
    print(f"  {'对话 字与字之间':<40}{len(gaps):>7} 次  {_q(gaps)}  平均 {statistics.fmean(gaps) * 1000 if gaps else 0:.0f}")
    for k, n in sorted(err.items(), key=lambda x: -x[1])[:6]:
        print(f"  ✗ {n} × {k}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("keys", cmd_keys), ("jwks", cmd_jwks), ("seed", cmd_seed), ("load", cmd_load)):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        p.add_argument("--users", type=int, default=1000)
        p.add_argument("--out", default="bench/.capacity")
        p.add_argument("--port", type=int, default=8998)
        p.add_argument("--db", default="")
        p.add_argument("--days", type=int, default=14)
        p.add_argument("--per-day", type=int, default=80, help="每人每天几次模型调用 (含后台)")
        p.add_argument("--host", default="http://127.0.0.1:8999")
        p.add_argument("--profile", choices=sorted(PROFILES), default="new")
        p.add_argument("--chat", type=float, default=0.5, help="每人每分钟几次模型调用 (含后台)")
        p.add_argument("--seconds", type=int, default=45)
        p.add_argument("--procs", type=int, default=2)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
