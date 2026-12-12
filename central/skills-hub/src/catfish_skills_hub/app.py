"""Skills Hub FastAPI MVP — 五一 sprint 5/2 收尾.

# 端点

  GET  /healthz                                     健康
  GET  /skills?namespace=                           列已发布 skill
  GET  /skills/{namespace}/{name}                   skill 元信息 + 最新版
  GET  /skills/{namespace}/{name}/{version}         指定版本元信息
  GET  /skills/{namespace}/{name}/{version}/files/{path}    下载文件
  POST /skills/{namespace}                          发布新版 (multipart files)
  DELETE /skills/{namespace}/{name}/{version}       删版本 (admin only)
  GET  /audit?limit=                                发布 / 删除审计

# Auth (BL-D2 5/10 改 — Phase 2)

不再自己验 dev_token. Phase 1 是 dev_token MVP, BL-FIX29 把员工 dev_token 通道
关掉之后, 老 require_token 永远 401, hub 跟 catfish 主链路完全断.

新模式: **信任 gateway 反代注入的 X-Catfish-User-Sub / -Dept / -Role header**.

  Companion → gateway /v1/hub/* (OIDC 验)  → skills_hub_proxy 注入 X-Catfish-User-* → hub /skills/*

跟 mcp-registry 同模式 (BL-D3 Phase 1). hub 不直接接受外部 Bearer (只信内网
gateway). 直接 curl hub :8997 不带 X-Catfish 头会被拒.

向后兼容: 老 `CATFISH_HUB_DEV_TOKEN` env 仍保留, 给开发期 curl 测试用 (设了就开
fallback 通道, 没设则只信 X-Catfish-User-Sub header).

# 启动

  $ cd central/skills-hub
  $ pip install -e .
  $ python -m catfish_skills_hub.app
  → http://localhost:8997
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

# BL-D2 Phase 2 (5/10): load .env 在 import storage 之前, 让 CATFISH_DB_URL 等
# 注入 process env. 跟 gateway / mcp-registry 同模式. dotenv optional —
# 没装也能跑, 只是要手动 export.
def _load_dotenv() -> Path | None:
    try:
        from dotenv import load_dotenv  # noqa: PLC0415  懒 import
    except ImportError:
        return None
    for p in [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent.parent / ".env",
    ]:
        if p.exists():
            load_dotenv(p, override=False)
            return p
    return None


_ENV_FILE_LOADED = _load_dotenv()

from . import __version__
from . import storage
from . import skill_review as sr   # 11/08 技能的范围 / 审批 / 试用 (docs/SHARE-GOVERNANCE-PLAN.md)

logger = logging.getLogger("catfish.skills_hub")

app = FastAPI(
    title="Catfish Skills Hub",
    version=__version__,
    description="员工发布 / 拉取 skill 的中央 hub",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Auth (BL-D2 5/10: 信 gateway 反代 X-Catfish-User-* header) ─────


def _decode_header(value: str) -> str:
    """gateway mcp_registry_proxy._safe_header_value 的反向 — 把 percent-encoded
    UTF-8 中文恢复. 跟 mcp-registry app.py 同模式."""
    if not value:
        return ""
    try:
        import urllib.parse as _p
        return _p.unquote(value)
    except Exception:
        return value


def require_user(
    x_catfish_user_sub: str | None = Header(default=None, alias="X-Catfish-User-Sub"),
    x_catfish_user_dept: str | None = Header(default=None, alias="X-Catfish-User-Dept"),
    x_catfish_user_role: str | None = Header(default=None, alias="X-Catfish-User-Role"),
    x_catfish_user_managed: str | None = Header(default=None, alias="X-Catfish-User-Managed-Depts"),
    authorization: str | None = Header(default=None),
) -> dict:
    """信 gateway 注入身份, 或 dev_token fallback (向后兼容).

    返 {sub, dept, role}. published_by 用 sub.
    """
    if x_catfish_user_sub:
        return {
            "sub": _decode_header(x_catfish_user_sub),
            "dept": _decode_header(x_catfish_user_dept or ""),
            "role": _decode_header(x_catfish_user_role or "employee"),
            # 10/18 专家包审核: manager 管哪些部门 (gateway 注入, 逗号分隔, 各段 percent-encoded)
            "managed": [d for d in (_decode_header(x) for x in (x_catfish_user_managed or "").split(",")) if d],
        }
    # 向后兼容: 直 curl 测试时还能用 CATFISH_HUB_DEV_TOKEN 走老路
    expected = os.environ.get("CATFISH_HUB_DEV_TOKEN", "").strip()
    if expected and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token == expected:
            return {"sub": f"hub-dev-{token[:8]}", "dept": "", "role": "admin"}
    raise HTTPException(
        status_code=401,
        detail="未通过 gateway 反代 (缺 X-Catfish-User-Sub) 且 CATFISH_HUB_DEV_TOKEN 未设/不匹配",
    )


def require_admin(user: dict = Depends(require_user)) -> dict:
    """role=admin 或 sysadmin 才能 delete. manager / employee 拒.
    BL-ARCH1 P2 (5/10): sysadmin 继承 admin 权限.
    """
    if user.get("role") not in ("admin", "sysadmin"):
        raise HTTPException(
            status_code=403,
            detail=f"admin only (你是 {user.get('role')})",
        )
    return user


# ── Endpoints ──────────────────────────────────────────────────


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "service": "catfish-skills-hub", "version": __version__}


@app.get("/skills")
async def list_skills_endpoint(namespace: str | None = None, user: dict = Depends(require_user)) -> dict:
    """列已发布 skill (按 ns/name 分组, 各取最新版本). 11/08: 只列你看得见的 (已通过且在范围内 / 自己提交的 / 待你审的), 每条带 review。"""
    skills = sr.annotate_list(user, storage.list_skills(namespace_filter=namespace))
    return {"skills": skills, "count": len(skills)}


# ── 11/08 技能审批: 待我审 / 我提交的 (放在 /skills/{namespace}/{name} 前面, 免得被当成 namespace) ──

@app.get("/skills/review")
async def skills_review_list(user: dict = Depends(require_user)) -> dict:
    """待我审核的技能 (部门主管: 管的部门; admin: 全部)。"""
    return {"skills": sr.pending_for(user)}


@app.get("/skills/mine")
async def skills_mine(user: dict = Depends(require_user)) -> dict:
    return {"skills": sr.mine(user)}


def _visible_or_404(user: dict, namespace: str, name: str, version: str, info: dict | None) -> dict:
    if info is None:
        raise HTTPException(status_code=404, detail=f"skill {namespace}/{name}/{version} 不存在")
    rec = sr.record_for(namespace, name, version, str(info.get("published_by") or ""))
    if not sr.can_see(user, rec):
        raise HTTPException(status_code=403, detail=f"skill {namespace}/{name}/{version} 还没审核通过, 或不是给你部门的")
    return {**info, "review": sr.detail(user, namespace, name, version, str(info.get("published_by") or ""))}


def _latest_visible(user: dict, namespace: str, name: str) -> str | None:
    """最新的、用户看得见的版本 (最新版还在待审时, 普通员工该拿到上一个已通过的)。文件系统两种模式都有。"""
    d = storage._skills_dir() / namespace / name
    if not d.is_dir():
        return None
    for v in storage.sorted_versions(d):
        if sr.can_see(user, sr.record_for(namespace, name, v)):
            return v
    return None


@app.get("/skills/{namespace}/{name}")
async def get_skill_latest(namespace: str, name: str, user: dict = Depends(require_user)) -> dict:
    """获取 skill 最新 (你看得见的) 版本元信息."""
    try:
        ver = _latest_visible(user, namespace, name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if ver is None:
        raise HTTPException(status_code=404, detail=f"skill {namespace}/{name} 不存在, 或还没有你能看的版本")
    return _visible_or_404(user, namespace, name, ver, storage.get_skill(namespace, name, version=ver))


@app.get("/skills/{namespace}/{name}/{version}")
async def get_skill_version(namespace: str, name: str, version: str, user: dict = Depends(require_user)) -> dict:
    """获取 skill 指定版本元信息 + 文件列表 + SKILL.md 全文 (+ review)."""
    try:
        info = storage.get_skill(namespace, name, version=version)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _visible_or_404(user, namespace, name, version, info)


@app.get("/skills/{namespace}/{name}/{version}/files/{file_path:path}")
async def download_skill_file(
    namespace: str, name: str, version: str, file_path: str, user: dict = Depends(require_user),
) -> Response:
    """下载 skill 某个文件 (二进制). file_path 支持子目录 (e.g., 'tests/test_smoke.py'). 11/08: 看不见的版本拿不到文件。"""
    try:
        _visible_or_404(user, namespace, name, version, storage.get_skill(namespace, name, version=version))
        content = storage.download_file(namespace, name, version, file_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if content is None:
        raise HTTPException(
            status_code=404, detail=f"file {file_path} 不存在 in {namespace}/{name}/{version}",
        )
    # Content-Type 简单按后缀推
    ct = "application/octet-stream"
    if file_path.endswith(".md") or file_path.endswith(".txt"):
        ct = "text/plain; charset=utf-8"
    elif file_path.endswith(".py"):
        ct = "text/x-python; charset=utf-8"
    elif file_path.endswith(".json"):
        ct = "application/json"
    elif file_path.endswith(".yaml") or file_path.endswith(".yml"):
        ct = "application/x-yaml; charset=utf-8"
    return Response(content=content, media_type=ct)


@app.post("/skills/{namespace}")
async def publish_skill_endpoint(
    namespace: str,
    files: list[UploadFile],
    scope: str = "department",
    departments: str = "",
    note: str = "",
    user: dict = Depends(require_user),
) -> dict:
    """提交 skill — multipart files. 必须含 SKILL.md.
    11/08: 发了不再直接上架 —— 进待审核 (scope=department 由本部门主管审 / company 由管理员审), 通过才能被别人看到。
    scope / departments (逗号分隔, 部门范围默认提交人自己的部门) / note 走 query 参数 (multipart 正文只放文件)。

    curl -X POST http://localhost:8997/skills/department \\
         -H "Authorization: Bearer dev-token-local" \\
         -F "files=@SKILL.md" \\
         -F "files=@script.py"
    """
    if not files:
        raise HTTPException(status_code=400, detail="files 必填")

    # 读 multipart
    file_map: dict[str, bytes] = {}
    for f in files:
        if not f.filename:
            continue
        # multipart 的 filename 就是相对路径 (foo/bar.py 也支持)
        rel = f.filename.lstrip("/")
        if ".." in rel:
            raise HTTPException(status_code=400, detail=f"file 路径不合法: {rel}")
        file_map[rel] = await f.read()

    if "SKILL.md" not in file_map:
        raise HTTPException(status_code=400, detail="必须含 SKILL.md 文件")
    # 12/12: 单个文件 10 MB、整个技能 20 MB (跟专家包一样; 员工端 skill_publish_files 先按这个筛)
    big = [rel for rel, c in file_map.items() if len(c) > storage.MAX_SKILL_FILE_BYTES]
    if big:
        raise HTTPException(status_code=413, detail=f"单个文件不能超过 {storage.MAX_SKILL_FILE_BYTES // 1024 // 1024} MB: {', '.join(big[:5])}")
    total = sum(len(c) for c in file_map.values())
    if total > storage.MAX_SKILL_TOTAL_BYTES:
        raise HTTPException(status_code=413, detail=f"整个技能 {total / 1024 / 1024:.1f} MB, "
                                                    f"超过 {storage.MAX_SKILL_TOTAL_BYTES // 1024 // 1024} MB 的上限")

    result = storage.publish_skill(namespace, file_map, published_by=user["sub"])
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "publish 失败"))
    info = storage.get_skill(namespace, result["name"], version=result["version"]) or {}
    try:
        review = sr.submit(user, namespace, result["name"], result["version"], info.get("files_sha256") or {},
                           scope=scope, departments=[d for d in departments.split(",") if d.strip()], note=note)
    except ValueError as e:
        storage.delete_skill_version(namespace, result["name"], result["version"], deleted_by=user["sub"], reason="提交参数不对")
        raise HTTPException(status_code=400, detail=str(e))
    who = "管理员" if scope == "company" else "部门主管"
    return {**result, "review": review,
            "summary": f"已提交 {namespace}/{result['name']}/{result['version']} ({len(file_map)} 个文件), 等{who}审核通过后同事才能看到"}


def _review_call(fn, *args):
    try:
        return fn(*args)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@app.post("/skills/{namespace}/{name}/{version}/review")
async def skills_review(namespace: str, name: str, version: str, body: dict, user: dict = Depends(require_user)) -> dict:
    return _review_call(sr.review, user, namespace, name, version, str(body.get("decision") or ""), str(body.get("note") or ""))


@app.post("/skills/{namespace}/{name}/{version}/withdraw")
async def skills_withdraw(namespace: str, name: str, version: str, user: dict = Depends(require_user)) -> dict:
    return _review_call(sr.withdraw, user, namespace, name, version)


@app.get("/skills/{namespace}/{name}/{version}/trial-token")
async def skills_trial_token(namespace: str, name: str, version: str, user: dict = Depends(require_user)) -> dict:
    """审批人「装到我这里试用」: 7 天临时签名 (带 trial), Companion 装成试用身份。"""
    return _review_call(sr.trial_token, user, namespace, name, version)


@app.post("/skills/{namespace}/{name}/{version}/trial-result")
async def skills_trial_result(namespace: str, name: str, version: str, body: dict, user: dict = Depends(require_user)) -> dict:
    return _review_call(sr.trial_result, user, namespace, name, version, body or {})


@app.delete("/skills/{namespace}/{name}/{version}")
async def delete_skill_version_endpoint(
    namespace: str,
    name: str,
    version: str,
    reason: str = "",
    user: dict = Depends(require_admin),
) -> dict:
    """admin 删 skill 版本 (rare, 一般 deprecate 不删)."""
    result = storage.delete_skill_version(
        namespace, name, version, deleted_by=user["sub"], reason=reason,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error", "删除失败"))
    return result


@app.get("/audit")
async def audit_endpoint(
    limit: int = 100,
    user: dict = Depends(require_admin),  # noqa: ARG001
) -> dict:
    """admin 看审计 (倒序最近 N 条)。11/08: 技能 (提交 / 审核 / 试用 / 删除) 和专家包两条线合在一起, 每条带 line。"""
    import json as _json  # noqa: PLC0415
    events = [{"line": e.get("line") or "skill", **e} for e in storage.read_audit(limit=limit)]
    try:
        lines = (experts._root() / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        for ln in lines[-limit:]:
            try:
                events.append({"line": "expert", **_json.loads(ln)})
            except ValueError:
                continue
    except OSError:
        pass
    events.sort(key=lambda e: str(e.get("ts") or ""), reverse=True)
    return {"events": events[:limit], "limit": limit}


# ── 专家包 (10/18, experts.py, docs/EXPERT-PACK-PLAN.md §5) ───────────

from fastapi import File, Form  # noqa: E402

from . import experts  # noqa: E402


def _expert_call(fn, *args):
    try:
        return fn(*args)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except (ValueError, FileExistsError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


# ── 11/14 员工本机已装的技能 / 专家包, 现在什么状态 ─────────────────────────────
# 列表和单版本 GET 对普通员工把「撤回了」「驳回了」「不是你部门的」都返成看不见, Companion 分不清
# 「这个版本被撤回了, 要停用」还是「市场暂时没列」。这里按员工报上来的已装版本逐条回状态。
# 只对「除去审核状态以外这个人本来就看得见」的版本报真实状态, 别的一律 hidden, 不借这个口子
# 探别的部门有什么技能。


def _status_of(rec: dict, visible_if_approved: bool) -> dict:
    if not visible_if_approved:
        return {"status": "hidden"}
    return {"status": rec.get("status") or "approved", "withdrawn_at": rec.get("withdrawn_at"),
            "withdrawn_by": rec.get("withdrawn_by"), "note": rec.get("review_note")}


@app.post("/installed/status")
async def installed_status(payload: dict = Body(default={}), user: dict = Depends(require_user)) -> dict:
    """body: {skills: [{namespace, name, version}], experts: [{id, version}]} (各最多 500 条)。
    每条回 {..., status: approved|pending|withdrawn|rejected|gone|hidden|invalid, latest_version}。
    latest_version = 这个人现在能用的最新版 (没有就 null)。"""
    out_s, out_e = [], []
    for it in (payload.get("skills") or [])[:500]:
        ns, name, ver = str(it.get("namespace") or ""), str(it.get("name") or ""), str(it.get("version") or "")
        base = {"namespace": ns, "name": name, "version": ver}
        try:
            info = storage.get_skill(ns, name, version=ver)
            latest = _latest_visible(user, ns, name)
        except ValueError:
            out_s.append({**base, "status": "invalid", "latest_version": None})
            continue
        if info is None:
            out_s.append({**base, "status": "gone", "latest_version": latest})
            continue
        rec = sr.record_for(ns, name, ver, str(info.get("published_by") or ""))
        out_s.append({**base, **_status_of(rec, sr.can_see(user, {**rec, "status": "approved"})), "latest_version": latest})
    market = {m["id"]: m["version"] for m in experts.market(user)}
    for it in (payload.get("experts") or [])[:500]:
        pid, ver = str(it.get("id") or ""), str(it.get("version") or "")
        base = {"id": pid, "version": ver}
        try:
            meta = experts._load(pid, ver)
        except (ValueError, OSError):
            meta = None
        if meta is None:
            out_e.append({**base, "status": "gone", "latest_version": market.get(pid)})
            continue
        out_e.append({**base, **_status_of(meta, experts.can_see(user, {**meta, "status": "approved"})),
                      "latest_version": market.get(pid)})
    return {"skills": out_s, "experts": out_e}


@app.get("/experts")
async def experts_market(user: dict = Depends(require_user)) -> dict:
    """市场: 每个专家包已上架的最新版 (只列你部门能用的)。"""
    return {"experts": experts.market(user)}


@app.get("/experts/mine")
async def experts_mine(user: dict = Depends(require_user)) -> dict:
    return {"experts": experts.mine(user)}


@app.get("/experts/review")
async def experts_review_list(user: dict = Depends(require_user)) -> dict:
    """待我审核的 (部门 manager: 管的部门; admin: 全部)。"""
    return {"experts": experts.pending_for(user)}


@app.get("/experts/signing-key")
async def experts_signing_key(user: dict = Depends(require_user)) -> dict:  # noqa: ARG001
    return {"alg": "ed25519", "public_key": experts.public_key_b64()}


@app.post("/experts")
async def experts_submit(
    pack: UploadFile = File(...),
    scope: str = Form("department"),
    departments: str = Form("[]"),
    note: str = Form(""),
    user: dict = Depends(require_user),
) -> dict:
    import json as _json  # noqa: PLC0415
    data = await pack.read()
    try:
        depts = _json.loads(departments or "[]")
    except ValueError:
        depts = [d.strip() for d in departments.split(",")]
    return _expert_call(experts.submit, user, data, scope, depts if isinstance(depts, list) else [], note)


@app.get("/experts/{pack_id}/{version}")
async def experts_detail(pack_id: str, version: str, user: dict = Depends(require_user)) -> dict:
    return _expert_call(experts.detail, user, pack_id, version)


@app.post("/experts/{pack_id}/{version}/review")
async def experts_review(pack_id: str, version: str, body: dict, user: dict = Depends(require_user)) -> dict:
    return _expert_call(experts.review, user, pack_id, version, str(body.get("decision") or ""), str(body.get("note") or ""))


@app.post("/experts/{pack_id}/{version}/withdraw")
async def experts_withdraw(pack_id: str, version: str, user: dict = Depends(require_user)) -> dict:
    return _expert_call(experts.withdraw, user, pack_id, version)


@app.get("/experts/{pack_id}/{version}/trial-token")
async def experts_trial_token(pack_id: str, version: str, user: dict = Depends(require_user)) -> dict:
    """11/08 审批人「装到我这里试用」: 7 天临时签名 (带 trial)。"""
    return _expert_call(experts.trial_token, user, pack_id, version)


@app.post("/experts/{pack_id}/{version}/trial-result")
async def experts_trial_result(pack_id: str, version: str, body: dict, user: dict = Depends(require_user)) -> dict:
    return _expert_call(experts.trial_result, user, pack_id, version, body or {})


@app.get("/experts/{pack_id}/{version}/download")
async def experts_download(pack_id: str, version: str, user: dict = Depends(require_user)) -> Response:
    data, meta = _expert_call(experts.download, user, pack_id, version)
    return Response(content=data, media_type="application/gzip", headers={
        "X-Catfish-Sha256": meta.get("sha256") or "",
        "Content-Disposition": f'attachment; filename="{pack_id}-{version}.catfish-expert"',
    })


def run() -> None:
    import uvicorn  # noqa: PLC0415
    port = int(os.environ.get("PORT", "8997"))
    # 5/6 安全 P0 G1: 默认仅本机. 客户内网部署 hub 服务器才显式 HOST=0.0.0.0.
    host = os.environ.get("HOST", "127.0.0.1")
    if host == "0.0.0.0":
        print(
            f"[skills-hub] ⚠️ HOST=0.0.0.0 — hub 暴露到所有网卡, 仅服务器部署用.",
            flush=True,
        )
    print(f"[skills-hub] starting on {host}:{port}", flush=True)
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    run()
