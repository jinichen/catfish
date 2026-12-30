"""12/31 — 失败切换: 总开关进库 (默认关) + 触发条件换成六类原因 + 切换记录表。

总开关原来在 models.yaml (出厂是开的) 或环境变量里, 管理员在门户上看不见也关不掉。升级后一律先关,
要用的在门户「模型」页打开。

触发条件原来是状态码 + 关键词, 门户只显示得出状态码。换算表在 catfish_gateway/fallback_reasons.py,
这里抄一份 (迁移不跟着代码变)。备用模型的顺序不动。

Revision ID: 20261231_026
Revises: 20261229_025
Create Date: 2026-12-31
"""
from __future__ import annotations

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20261231_026"
down_revision: Union[str, None] = "20261229_025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ORDER = ("rate_limit", "balance", "upstream", "connection", "timeout", "content")
_OLD = {
    "429": "rate_limit", "rate limit": "rate_limit", "402": "balance", "free tier": "balance",
    "insufficient balance": "balance", "500": "upstream", "502": "upstream", "503": "upstream",
    "upstream error": "upstream", "connection error": "connection", "connection refused": "connection",
    "504": "timeout", "408": "timeout", "timeout": "timeout", "content inspection": "content",
}
_BACK = {
    "rate_limit": [429, "rate limit"], "balance": ["free tier", "insufficient balance"],
    "upstream": [502, 503, "upstream error"], "connection": ["connection error", "connection refused"],
    "timeout": [504, "timeout"], "content": ["content inspection"],
}


def _rewrite(convert) -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        "SELECT name, payload->'fallback' FROM gateway_models WHERE jsonb_typeof(payload->'fallback') = 'object'"
    )).fetchall()
    for name, fb in rows:
        fb = json.loads(fb) if isinstance(fb, str) else fb
        bind.execute(
            sa.text("UPDATE gateway_models SET payload = jsonb_set(payload, '{fallback}', CAST(:fb AS jsonb)) "
                    "WHERE name = :name"),
            {"fb": json.dumps(convert(fb), ensure_ascii=False), "name": name},
        )
    bind.execute(sa.text("UPDATE gateway_config_meta SET revision = revision + 1 WHERE id = 1"))


def upgrade() -> None:
    op.execute("ALTER TABLE gateway_config_meta ADD COLUMN IF NOT EXISTS auto_fallback BOOLEAN NOT NULL DEFAULT false")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS model_switches (
            id         BIGSERIAL PRIMARY KEY,
            ts         TIMESTAMPTZ NOT NULL DEFAULT now(),
            user_email TEXT NOT NULL,
            source     TEXT NOT NULL DEFAULT '',
            sessions   TEXT[] NOT NULL DEFAULT '{}',
            from_model TEXT NOT NULL,
            to_model   TEXT NOT NULL DEFAULT '',
            reason     TEXT NOT NULL,
            steps      JSONB NOT NULL DEFAULT '[]'
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_model_switches_ts ON model_switches (ts)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_model_switches_user_ts ON model_switches (user_email, ts)")

    def new(fb: dict) -> dict:
        got = {_OLD.get(str(v).strip().lower(), str(v)) for v in fb.get("on_errors") or []}
        return {"chain": fb.get("chain") or [], "on_errors": [r for r in _ORDER if r in got]}

    _rewrite(new)


def downgrade() -> None:
    def old(fb: dict) -> dict:
        return {"chain": fb.get("chain") or [], "max_hops": 2,
                "on_errors": [x for r in fb.get("on_errors") or [] for x in _BACK.get(r, [])]}

    _rewrite(old)
    op.execute("DROP TABLE IF EXISTS model_switches")
    op.execute("ALTER TABLE gateway_config_meta DROP COLUMN IF EXISTS auto_fallback")
