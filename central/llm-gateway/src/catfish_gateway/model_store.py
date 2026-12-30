"""模型配置的库存储 (7/30).

## 这一层解决什么

在这之前, 模型只能改 models.yaml 再重启 gateway。而 models.yaml 在容器里是
**只读挂载**, 所以"在界面上改模型参数"这条路根本不存在。

## yaml 和库是什么关系

    models.yaml   出厂默认 / 种子。交付包里带的那份, 决定客户装完开箱有哪些模型。
    库            运行时事实源。一旦播种过, 读配置只看库。

首次启动时用 yaml 里的播种一次 (见 seed_from_yaml)。之后 yaml 不再参与模型列表 ——
否则升级包换了 yaml 会把客户现场的改动冲掉。

10/21: 「只播一次」原来没做到 —— 每次启动都按 ON CONFLICT DO NOTHING 补齐, 删掉的模型
(和跟着它被重建的供应商) 每次升级都回来。现在靠 gateway_config_meta.seeded_at 记
「播种过了」(迁移 20261021_012), 播过就不再碰。

**顶层字段 (三个 hub 的地址等) 仍然只从 yaml 读**, 不进库。它们是部署形态而不是
业务配置, 改它们本来就该伴随一次发布。失败切换总开关是例外: 12/31 起在库里
(gateway_config_meta.auto_fallback), 管理员在门户上开关。

## 为什么用 psycopg 同步而不是 asyncpg

get_config() 是同步函数, 16 个调用点遍布同步/异步两种上下文。要走 asyncpg
就得把这 16 处全改成 async, 牵动面太大。quota.py 已有 psycopg 同步的先例
(每个 LLM 请求一次 INSERT 都扛得住), 配置读取是低频且有 TTL 缓存挡着,
同步完全够用。

## 没配 PG 怎么办

返 None, 上层退回纯 yaml。这条路只给单测和本机 dev 用 —— 生产的
docker-compose 一定配了 CATFISH_DB_URL。跟 quota 的 fail-loud 政策略有不同:
quota 不配就抛, 是因为配额数据丢了没法补; 而模型配置在 yaml 里本来就有一份
完整的, 退回去仍然能正常服务, 抛异常反而让本机 dev 跑不起来。
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


def _conninfo() -> str:
    return os.environ.get("CATFISH_DB_URL", "").strip()


def is_enabled() -> bool:
    """配了 PG 才启用库存储. 没配 → 上层退回纯 yaml."""
    return bool(_conninfo())


def _conn():
    """借一条同步连接 (pg_sync 复用), 用 with."""
    from . import pg_sync  # noqa: PLC0415

    return pg_sync.connect(_conninfo())


def revision() -> int | None:
    """当前配置代次. 库不可用返 None.

    这是缓存是否要重新加载的**唯一依据**, 所以必须单调递增 ——
    见 migration 20260730_007 里为什么不用 max(updated_at)。
    """
    if not is_enabled():
        return None
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT revision FROM gateway_config_meta WHERE id = 1")
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception:
        # 库临时不可用不该让整个配置读取炸掉 —— 上层会沿用上一份缓存。
        # 但要留日志: 静默降级到 yaml 会让人以为改动没保存。
        logger.exception("读配置代次失败 (库不可用?), 上层将沿用缓存/yaml")
        return None


def auto_fallback() -> bool:
    """失败切换总开关。读不到 (库不通 / 迁移还没跑) 当关: 不确定的时候不替员工换模型。"""
    if not is_enabled():
        return False
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT auto_fallback FROM gateway_config_meta WHERE id = 1")
            row = cur.fetchone()
            return bool(row and row[0])
    except Exception:
        logger.exception("读失败切换总开关失败, 当关处理")
        return False


def set_auto_fallback(on: bool) -> None:
    if not is_enabled():
        raise RuntimeError("未配置 CATFISH_DB_URL, 模型配置不可写")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE gateway_config_meta SET auto_fallback = %s WHERE id = 1", (on,))
        _bump_revision(cur)
        conn.commit()


def read_models() -> list[dict[str, Any]] | None:
    """库里的模型列表 (已按展示顺序排好).

    返回:
        None      库没启用 / 不可用 → 上层用 yaml
        []        库通但没有任何模型 → 还没播种
        [ ... ]   正常
    """
    if not is_enabled():
        return None
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT payload FROM gateway_models ORDER BY sort_order, name"
            )
            return [r[0] for r in cur.fetchall()]
    except Exception:
        logger.exception("读模型配置失败 (库不可用?), 上层将沿用缓存/yaml")
        return None


def seed_from_yaml(models: list[dict[str, Any]]) -> int:
    """把 yaml 里的出厂模型播种进库 —— **整个库的生命周期里只播一次**.

    ## 只播一次 (10/21)

    原来每次启动都跑, 规则是"库里没有同名的就插"。删掉的模型库里没有了, 于是每次
    重启 / 升级都被当成"缺失的出厂模型"插回来 (插回来的是自带端点的老形态, 随后
    migrate_models_to_providers 又把删掉的供应商建回来)。林舟 10/21: 每次升级中央端,
    删掉的供应商和模型又回来了。

    现在看 gateway_config_meta.seeded_at: 有值 = 播过了, 直接返 0; 为空才播, 播完写上。
    不用"表是空的"判断 —— 客户把模型全删了也是空的, 那时灌回去是同一个 bug。
    已在跑的现场由迁移 20261021_012 补标 (库里有任何模型或供应商就算播过)。

    并发安全 —— 4 个 worker 启动时会同时跑这个: 先 `SELECT … FOR UPDATE` 锁住那一行,
    第一个播完写上 seeded_at 并提交, 后面的拿到锁时已经看得见, 直接返回。

    ## 播种不能带进来第二个 default

    models.yaml 里 catfish-private-main 是 `default: true`。如果库里已经有
    别的模型挂着默认 (例如删掉 main 之后自动接任的那个), 而 main 后来又被
    重新加回来, 播种会**照 yaml 原样插入**, 于是库里出现两个 default。

    default 必须全局唯一 —— Config.default_model() 返回的是列表里第一个
    default=True 的, 两个的话就取决于排序, 员工下次开聊用哪个模型不可预测。
    7/30 林舟库里就撞出了这个状态 (main 和 vision 同时挂着「默认」)。

    规则: 播种是"补齐缺失的出厂模型", **不该改变当前的默认**。库里已经有
    默认了, 就把要插入的那些的 default 去掉。

    返回真正插进去的条数 (0 表示已经播过了)。
    """
    if not is_enabled() or not models:
        return 0
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT seeded_at FROM gateway_config_meta WHERE id = 1 FOR UPDATE")
            marker = cur.fetchone()
            if marker is None or marker[0] is not None:
                # 播过了 (或者 meta 行不在 —— 007 迁移会插它, 不在说明库不对, 更不该往里灌)
                conn.commit()
                return 0
            # 9/23: default 是**按 mode** 唯一的 (对话一个、向量一个), 所以查的
            # 是"库里哪些 mode 已经有默认了", 只把那些 mode 的种子去掉 default。
            cur.execute(
                "SELECT DISTINCT COALESCE(payload->>'mode', 'chat') FROM gateway_models "
                "WHERE (payload->>'default')::boolean IS TRUE"
            )
            modes_with_default = {r[0] for r in cur.fetchall()}
            models = [
                {**m, "default": False}
                if m.get("default") and (m.get("mode") or "chat") in modes_with_default
                else m
                for m in models
            ]
            n = 0
            for i, m in enumerate(models):
                cur.execute(
                    """
                    INSERT INTO gateway_models (name, payload, sort_order, updated_by)
                    VALUES (%s, %s::jsonb, %s, 'seed:models.yaml')
                    ON CONFLICT (name) DO NOTHING
                    """,
                    (m["name"], json.dumps(m, ensure_ascii=False), i),
                )
                n += cur.rowcount
            cur.execute("UPDATE gateway_config_meta SET seeded_at = now() WHERE id = 1")
            if n:
                _bump_revision(cur)
            conn.commit()
            return n
    except Exception:
        logger.exception("播种模型配置失败")
        return 0


def _bump_revision(cur) -> None:
    """代次 +1. 必须跟数据改动在**同一个事务**里 ——
    分开的话会出现"数据已改、代次没变"的窗口, 那期间所有 worker 都不会重新
    加载, 表现成"保存成功但不生效"。"""
    cur.execute(
        "UPDATE gateway_config_meta SET revision = revision + 1 WHERE id = 1"
    )


def enforce_single_default() -> list[str]:
    """每个 mode 里有多个 default 时, 只留 sort_order 最靠前的那个. 返回被清掉的模型名.

    光在播种时防住不够 —— 已经撞出两个 default 的库需要修回来, 而这个状态
    从界面上看是"两行都挂着「默认」徽章", 不点进去不会有人意识到它意味着
    "员工用哪个模型取决于排序"。

    9/23: 按 mode 分组 —— 一个对话默认 + 一个向量默认是正常状态, 不能互相清。

    幂等。每次启动跑一次。
    """
    if not is_enabled():
        return []
    cleared: list[str] = []
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT name, payload FROM gateway_models "
                "WHERE (payload->>'default')::boolean IS TRUE "
                "ORDER BY sort_order, name"
            )
            seen_modes: set[str] = set()
            for name, payload in cur.fetchall():
                mode = payload.get("mode") or "chat"
                if mode not in seen_modes:
                    seen_modes.add(mode)  # 这个 mode 的第一个, 留
                    continue
                cur.execute(
                    "UPDATE gateway_models SET payload = %s::jsonb, "
                    "updated_by = 'migrate:single-default', updated_at = now() "
                    "WHERE name = %s",
                    (json.dumps({**payload, "default": False}, ensure_ascii=False), name),
                )
                cleared.append(name)
            if not cleared:
                return []
            _bump_revision(cur)
            conn.commit()
    except Exception:
        logger.exception("清理多余的 default 失败, 库里可能仍有多个默认模型")
        return []
    return cleared


def restore_env_placeholders(
    raw_models: list[dict[str, Any]],
) -> tuple[list[str], dict[str, str]]:
    """把库里被烤死的 env 值换回 ${VAR} 占位符.

    返回 (改动了的模型名, 换不回但存疑的 {模型名: 说明})。第二项必须报出来 ——
    见 config.restore_placeholders 里的说明: 这个 bug 的发现路径恰恰会让
    "对不上"成为常态, 静默跳过等于把问题埋回去。

    ## 为什么需要这一步

    7/30 把模型搬进库时, 播种用的是**插值之后**的 config.models, 于是
    `${INTERNAL_LLM_BASE_QWEN_VISION}` 变成了库里的字面量
    `http://10.10.40.102:32730/openapi/<uuid>/v1`。已经跑起来的部署库里
    存的就是这份, 光改播种代码救不了它们 —— ON CONFLICT DO NOTHING
    不会覆盖已有行。

    这个函数在每次启动时跑, 幂等: 换回之后再跑就不匹配了, 不会重复动。

    **只在库里的值正好等于插值结果时才改。** 客户后来在界面上手填过别的
    地址的话对不上, 原样保留 —— 那是人的选择, 不该被"修复"掉。
    """
    if not is_enabled() or not raw_models:
        return []
    from .config import restore_placeholders  # noqa: PLC0415  (避免循环导入)

    by_name = {m["name"]: m for m in raw_models if isinstance(m.get("name"), str)}
    changed: list[str] = []
    suspicious: dict[str, str] = {}
    try:
        # ORDER BY name: 4 个 worker 启动时会同时跑这段, 固定顺序取行能免掉
        # 两个事务交叉互锁的可能 (表很小时 seq scan 顺序本就一致, 但不该靠这个)。
        with _conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT name, payload FROM gateway_models ORDER BY name")
            rows = cur.fetchall()
            for name, payload in rows:
                raw = by_name.get(name)
                if raw is None:
                    continue  # 客户自己新建的模型, yaml 里没有, 不碰
                fixed, note = restore_placeholders(payload, raw)
                if note:
                    suspicious[name] = note
                if fixed == payload:
                    continue
                cur.execute(
                    "UPDATE gateway_models SET payload = %s::jsonb, "
                    "updated_by = 'migrate:restore-env-placeholders', updated_at = now() "
                    "WHERE name = %s",
                    (json.dumps(fixed, ensure_ascii=False), name),
                )
                changed.append(name)
            if changed:
                _bump_revision(cur)
            conn.commit()
    except Exception:
        # 回迁失败不该拦住启动 —— 此时服务仍能用 (只是 .env 改动不生效),
        # 但必须留日志, 否则表现成"改了 .env 没反应"而无从查起。
        logger.exception("回迁 env 占位符失败, 库里可能仍是烤死的值")
        return [], {}
    return changed, suspicious


def upsert_model(name: str, payload: dict[str, Any], by: str) -> None:
    """新增或覆盖一个模型. payload 必须是已经过 ModelConfig 校验的 dict."""
    if not is_enabled():
        raise RuntimeError("未配置 CATFISH_DB_URL, 模型配置不可写")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO gateway_models (name, payload, updated_by, updated_at)
            VALUES (%s, %s::jsonb, %s, now())
            ON CONFLICT (name) DO UPDATE
              SET payload = EXCLUDED.payload,
                  updated_by = EXCLUDED.updated_by,
                  updated_at = now()
            """,
            (name, json.dumps(payload, ensure_ascii=False), by),
        )
        _bump_revision(cur)
        conn.commit()


def delete_model(name: str, by: str) -> bool:
    """删一个模型. 返回是否真的删掉了 (False = 本来就不存在)."""
    if not is_enabled():
        raise RuntimeError("未配置 CATFISH_DB_URL, 模型配置不可写")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM gateway_models WHERE name = %s", (name,))
        deleted = cur.rowcount > 0
        if deleted:
            _bump_revision(cur)
        conn.commit()
        return deleted


def set_order(names: list[str], by: str) -> None:
    """按给定顺序重排. 不在列表里的保持原样排在后面."""
    if not is_enabled():
        raise RuntimeError("未配置 CATFISH_DB_URL, 模型配置不可写")
    with _conn() as conn, conn.cursor() as cur:
        for i, n in enumerate(names):
            cur.execute(
                "UPDATE gateway_models SET sort_order = %s, updated_by = %s, "
                "updated_at = now() WHERE name = %s",
                (i, by, n),
            )
        _bump_revision(cur)
        conn.commit()
