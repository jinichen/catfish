#!/bin/sh
# 备份 / 恢复里数据库那一段 (12/29) —— backup.sh / restore.sh 和 .ps1 共用。
#
# 在 postgres 镜像的一次性容器里跑, 网络接在 catfish-postgres 上 (--network container:catfish-postgres),
# 所以走 127.0.0.1, 不需要密码; pg_dump 跟服务器一定同一个大版本 (拿别的版本导会直接失败)。
#
#   dump     整库导出到 /out/.work/db.dump, 再完整读一遍确认没坏
#   load     把 /out/.work/db.dump 装进**另一个**库 catfish_restoring —— 装坏了现有的库一点没动
#   swap     catfish → catfish_old, catfish_restoring → catfish (先断开所有连接)
#   unswap   换回去 (恢复到一半失败时用)
#   drop-old 删掉 catfish_old
set -eu
W=/out/.work
umask 077
export PGHOST=127.0.0.1 PGUSER=catfish PGCONNECT_TIMEOUT=10 PGOPTIONS="-c client_min_messages=warning"
sql() { psql -X -q -v ON_ERROR_STOP=1 -d "${DB:-postgres}" -tAc "$1"; }
has() { [ "$(sql "SELECT count(*) FROM pg_database WHERE datname='$1'")" = 1 ]; }
kick() { sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='$1' AND pid<>pg_backend_pid()" >/dev/null; }

case "$1" in
dump)
    pg_dump -Fc -f "$W/db.dump" catfish
    # 只看目录 (-l) 发现不了数据段坏掉, 所以整份解一遍
    pg_restore -f /dev/null "$W/db.dump"
    pg_restore -l "$W/db.dump" | grep -c ' TABLE DATA ' > "$W/tables" || true
    [ "$(cat "$W/tables")" -gt 0 ] || { echo "❌ 导出的数据库里一张表都没有"; exit 1; }
    ;;
load)
    sql "DROP DATABASE IF EXISTS catfish_restoring WITH (FORCE)"
    # 先全部归 catfish、不带授权: 备份那台可能是老版本。换上以后起服务时 dbroles.sh 会分给各服务
    sql "CREATE DATABASE catfish_restoring OWNER catfish TEMPLATE template0"
    if ! pg_restore --exit-on-error --no-owner --no-acl -d catfish_restoring "$W/db.dump"; then
        sql "DROP DATABASE IF EXISTS catfish_restoring WITH (FORCE)" || true
        echo "❌ 备份里的数据库装不进去 (原因见上), 现有的库没动"; exit 1
    fi
    got=$(DB=catfish_restoring sql "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE c.relkind='r' AND n.nspname NOT IN ('pg_catalog','information_schema')")
    want=$(cat "$W/tables")
    [ "$got" = "$want" ] || { echo "❌ 装进去 $got 张表, 备份里是 $want 张, 现有的库没动"; exit 1; }
    DB=catfish_restoring sql "ANALYZE"
    echo "  ✓ 数据库装好了 ($got 张表), 还没换上"
    ;;
swap)
    has catfish_restoring || { echo "❌ 没有装好的 catfish_restoring"; exit 1; }
    sql "DROP DATABASE IF EXISTS catfish_old WITH (FORCE)"
    if has catfish; then kick catfish; sql "ALTER DATABASE catfish RENAME TO catfish_old"; fi
    kick catfish_restoring
    sql "ALTER DATABASE catfish_restoring RENAME TO catfish"
    ;;
unswap)
    if has catfish_old; then
        if has catfish; then sql "DROP DATABASE catfish WITH (FORCE)"; fi
        kick catfish_old
        sql "ALTER DATABASE catfish_old RENAME TO catfish"
    fi
    ;;
drop-old)
    sql "DROP DATABASE IF EXISTS catfish_old WITH (FORCE)"
    sql "DROP DATABASE IF EXISTS catfish_restoring WITH (FORCE)"
    ;;
*) echo "不认识: $1"; exit 2 ;;
esac
