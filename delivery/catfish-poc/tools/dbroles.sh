#!/bin/sh
# 每个服务一个数据库账号 (12/29) —— compose 里的 db-init 每次 up 都跑一遍, 跑完就退出; 重复跑没有副作用。
#
# 以前所有服务共用 catfish, 而它是超级管理员: 任何一个服务有漏洞, 就等于整个库 (用户表、密码哈希、审计)
# 都丢了, 还能借 COPY ... PROGRAM 在数据库容器里执行命令。现在 catfish 只给建账号和备份恢复用。
#
#   catfish_identity / _gateway / _mcp / _wiki   只管自己的表 (是属主, 自己跑表结构升级)
#   catfish_gateway                              另外只读 users 的几列 (部门 / 角色), 看不到密码哈希
#   catfish_relay                                DMZ 手机中转站用, 只有两张登记表
#
# 新装时表还没建, 「看别人的表」那几条授权要等表建好 —— 所以装机脚本等服务起来后再跑一次。
# 加了新表: 表是服务自己建的, 归属自然对; 但恢复备份时全部先归 catfish, 要靠下面 TABLES_* 分回去 ——
# 漏写的话 test_dbroles.py 会红。
set -eu
export PGCONNECT_TIMEOUT=10 PGOPTIONS="-c client_min_messages=warning -c lock_timeout=60s"

TABLES_identity="users users_audit departments registry_agents alembic_version_identity"
TABLES_gateway="advisories device_transfer device_transfer_chunks egress_anchor gateway_audit gateway_config_meta
    gateway_models gateway_providers media_jobs mobile_pair model_switches org_policy quota_events relay_connection
    room_link_blob_chunks room_link_blobs room_link_keys room_link_mailbox tool_archives alembic_version_gateway"
TABLES_mcp="mcp_audit mcp_subscriptions alembic_version_mcp_registry"
TABLES_wiki="wiki_audit wiki_documents alembic_version_wiki_hub"

for v in PG_PW_IDENTITY PG_PW_GATEWAY PG_PW_MCP PG_PW_WIKI PG_PW_RELAY; do
    eval "[ -n \"\${$v:-}\" ]" || { echo "❌ .env 里没有 $v —— 用装机脚本装 / 升级, 它会生成"; exit 1; }
done

{
cat <<'SQL'
\set ON_ERROR_STOP 1
\getenv pw_identity PG_PW_IDENTITY
\getenv pw_gateway PG_PW_GATEWAY
\getenv pw_mcp PG_PW_MCP
\getenv pw_wiki PG_PW_WIKI
\getenv pw_relay PG_PW_RELAY
BEGIN;
-- 两个 db-init 同时跑时排队
SELECT pg_advisory_xact_lock(20261229) \g /dev/null
SQL
for s in identity gateway mcp wiki relay; do
    cat <<SQL
SELECT 'CREATE ROLE catfish_$s' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'catfish_$s') \gexec
ALTER ROLE catfish_$s LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'pw_$s';
SQL
done
cat <<'SQL'
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', datname) FROM pg_database
    WHERE datname IN (current_database(), 'postgres', 'template1') \gexec
SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO catfish_identity, catfish_gateway, catfish_mcp, catfish_wiki', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO catfish_relay', current_database()) \gexec
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO catfish_identity, catfish_gateway, catfish_mcp, catfish_wiki;
GRANT USAGE ON SCHEMA public TO catfish_relay;
-- 大家同在 public 里: 不许建函数, 免得一个服务放个同名函数让别的服务替它执行
REVOKE USAGE ON LANGUAGE sql, plpgsql FROM PUBLIC;
SQL
for s in identity gateway mcp wiki; do
    eval "ts=\$TABLES_$s"
    for t in $ts; do
        echo "SELECT 'ALTER TABLE public.$t OWNER TO catfish_$s' FROM pg_tables WHERE schemaname = 'public' AND tablename = '$t' AND tableowner <> 'catfish_$s' \\gexec"
    done
done
cat <<'SQL'
-- 跨服务只有这一处: 网关的 /api/me 要显示员工的部门和角色
SELECT 'GRANT SELECT (email, department, role, managed_departments, must_change_password, deleted_at) ON public.users TO catfish_gateway'
    WHERE to_regclass('public.users') IS NOT NULL \gexec
SELECT format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.%I TO catfish_relay', t)
    FROM unnest(ARRAY['mobile_pair', 'relay_connection']) t WHERE to_regclass('public.' || t) IS NOT NULL \gexec
SELECT format('GRANT USAGE ON SEQUENCE %s TO catfish_relay', pg_get_serial_sequence('public.relay_connection', 'id'))
    WHERE to_regclass('public.relay_connection') IS NOT NULL \gexec
COMMIT;
SELECT '  ⚠ 这张表不知道归哪个服务, 只有管理员能用: ' || tablename FROM pg_tables
    WHERE schemaname = 'public' AND tableowner = current_user AND tablename NOT IN ('skills_audit', 'skills_versions', 'alembic_version_skills_hub');
SQL
} | psql -X -q -At
echo "✓ 各服务的数据库账号就绪"
