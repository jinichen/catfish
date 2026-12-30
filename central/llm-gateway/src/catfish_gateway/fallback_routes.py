"""失败切换的接口 (12/31)。

管理员 (sysadmin):
  PUT  /api/admin/model-fallback        {"enabled": bool}  总开关
  POST /api/admin/model-fallback-test   {"name","tier","mode","chain"}  真的问一遍每个备用模型
  GET  /api/admin/model-switches        最近的切换记录
员工:
  GET  /api/me/model-switch?session=<会话号,…>&within_s=<这一轮用了多久>   这一轮换过模型没有
"""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request

from . import model_store, model_switches, pg_sync
from .auth import X_CATFISH_USER_HEADER, User, get_current_user, resolve_effective_user_email
from .chat_switch import parse_sessions
from .config import get_config, invalidate_config
from .fallback import MAX_BACKUPS, Needs, cannot_serve, pair_problem, switch_enabled
from .fallback_reasons import LABELS

_TEST_TIMEOUT_S = 45


def _admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "sysadmin":
        raise HTTPException(status_code=403, detail=f"role={user.role} 不能管理失败切换 (sysadmin only)")
    return user


def _shown(config: Any, name: str) -> str:
    m = config.get_model(name)
    return m.display_name if m else name


async def _ask(backup: Any, email: str, department: str) -> dict[str, Any]:
    """真的发一句话过去。花的 token 记在点按钮的管理员名下, 不扣配额。"""
    import litellm  # noqa: PLC0415

    from . import quota  # noqa: PLC0415
    from .errors import friendly_upstream_error  # noqa: PLC0415
    from .llm_params import _build_litellm_params  # noqa: PLC0415

    params = _build_litellm_params(
        {"messages": [{"role": "user", "content": "回复两个字: 收到"}], "max_tokens": 64, "stream": False}, backup)
    started = time.monotonic()
    try:
        resp = await asyncio.wait_for(litellm.acompletion(**params), _TEST_TIMEOUT_S)
    except TimeoutError:
        return {"ok": False, "problem": f"{_TEST_TIMEOUT_S} 秒没回应"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "problem": friendly_upstream_error(str(e), model=backup.name)[:300]}
    usage = getattr(resp, "usage", None)
    if usage and model_store.is_enabled():
        pg_sync.run_soon(lambda: quota.record_usage(
            user_email=email, department=department, model=backup.name,
            tokens_in=getattr(usage, "prompt_tokens", 0) or 0,
            tokens_out=getattr(usage, "completion_tokens", 0) or 0, background=True))
    return {"ok": True, "ms": round((time.monotonic() - started) * 1000)}


def register_fallback_routes(app: FastAPI) -> None:
    @app.put("/api/admin/model-fallback")
    async def set_enabled(body: dict[str, Any], _user: User = Depends(_admin)) -> dict[str, Any]:
        on = body.get("enabled")
        if not isinstance(on, bool):
            raise HTTPException(400, detail='body 需要 {"enabled": true 或 false}')
        if not model_store.is_enabled():
            raise HTTPException(503, detail="模型配置库未启用 (未配置 CATFISH_DB_URL), 无法修改。")
        try:
            await pg_sync.run(model_store.set_auto_fallback, on)
        except Exception as e:
            raise HTTPException(500, detail=f"保存失败: {e}") from e
        invalidate_config()
        return {"ok": True, "enabled": on}

    @app.post("/api/admin/model-fallback-test")
    async def test_backups(body: dict[str, Any], user: User = Depends(_admin)) -> dict[str, Any]:
        chain = body.get("chain")
        if not isinstance(chain, list) or not chain or not all(isinstance(n, str) for n in chain):
            raise HTTPException(400, detail="先加一个备用模型再测试。")
        config = get_config()
        primary: Any = SimpleNamespace(
            name=str(body.get("name") or ""), tier=str(body.get("tier") or "private"),
            mode=str(body.get("mode") or "chat"))

        async def one(name: str) -> dict[str, Any]:
            backup = config.get_model(name)
            problem = pair_problem(primary, backup, name) or cannot_serve(backup, Needs())  # type: ignore[arg-type]
            result = {"ok": False, "problem": problem} if problem else await _ask(backup, user.sub, user.department)
            return {"model": name, **result}

        return {"ok": True, "results": await asyncio.gather(*(one(n) for n in chain[:MAX_BACKUPS]))}

    @app.get("/api/admin/model-switches")
    async def switches(limit: int = Query(50, ge=1, le=200), _user: User = Depends(_admin)) -> dict[str, Any]:
        rows = await pg_sync.run(model_switches.recent, limit)
        return {"ok": True, "switches": [{**r, "reason_label": LABELS.get(r["reason"], r["reason"])} for r in rows]}

    @app.get("/api/me/model-switch")
    async def my_switch(
        request: Request, session: str = Query("", max_length=1200), within_s: float = Query(600, gt=0, le=86400),
        user: User = Depends(get_current_user),
    ) -> dict[str, Any]:
        email = resolve_effective_user_email(user, request.headers.get(X_CATFISH_USER_HEADER))
        config = get_config()
        if not switch_enabled(config):   # 每轮对话都会来问一次, 没开就不碰库
            return {"switch": None}
        row = await pg_sync.run(model_switches.last_for, email, parse_sessions(session), within_s)
        if not row:
            return {"switch": None}
        return {"switch": {
            "from": _shown(config, row["from_model"]), "to": _shown(config, row["to_model"]),
            "reason": LABELS.get(row["reason"], row["reason"]),
        }}
