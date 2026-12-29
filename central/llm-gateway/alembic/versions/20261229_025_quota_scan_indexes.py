"""12/29 — 用量表换索引 (docs/CENTRAL-SCALING.md): 查配额不再把一整天全公司的记录扫一遍。

原来的索引都是 (ts_ms, 谁), 时间在前: 查「这个人今天用了多少」要把今天**所有人**的索引项走一遍再挑出他的。
每次对话查两次 (1 分钟 / 1 天), 人越多每个人都越慢。换成 (谁, ts_ms): 直接落到这个人的那一段。
部门 / 模型的日合计行数多, 把 tokens 带进索引 (INCLUDE), 不回表。

管理页的全员汇总按时间段扫, 留一条只有 ts_ms 的。

Revision ID: 20261229_025
Revises: 20261121_024
Create Date: 2026-12-29
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = "20261229_025"
down_revision: Union[str, None] = "20261121_024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS idx_quota_user_ts ON quota_events (user_email, ts_ms)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_quota_dept_ts ON quota_events (department, ts_ms)"
        " INCLUDE (tokens_in, tokens_out, background)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_quota_model_ts ON quota_events (model, ts_ms)"
        " INCLUDE (tokens_in, tokens_out, background)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_quota_ts ON quota_events (ts_ms)")
    for old in ("idx_quota_ts_user", "idx_quota_ts_model", "idx_quota_ts_dept"):
        op.execute(f"DROP INDEX IF EXISTS {old}")

    op.execute("CREATE INDEX IF NOT EXISTS idx_audit_user_ts ON gateway_audit (user_email, ts_ms)")
    op.execute("DROP INDEX IF EXISTS idx_audit_ts_user")


def downgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS idx_audit_ts_user ON gateway_audit (ts_ms, user_email)")
    op.execute("DROP INDEX IF EXISTS idx_audit_user_ts")
    op.execute("CREATE INDEX IF NOT EXISTS idx_quota_ts_user ON quota_events (ts_ms, user_email)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_quota_ts_model ON quota_events (ts_ms, model)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_quota_ts_dept ON quota_events (ts_ms, department)")
    for new in ("idx_quota_user_ts", "idx_quota_dept_ts", "idx_quota_model_ts", "idx_quota_ts"):
        op.execute(f"DROP INDEX IF EXISTS {new}")
