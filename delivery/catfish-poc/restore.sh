#!/usr/bin/env bash
# 从备份恢复中央端 (12/29)。备份是 backup.sh 打的那个 .tar.gz。
#
#   bash restore.sh                 列出有哪些备份
#   bash restore.sh <备份文件>      恢复 (会先问一次; 现在的数据会先自动备一份)
#   bash restore.sh <备份文件> --yes    不问, 脚本里用
#
# 换一台机器恢复: 先在新机器上照常装好 (bash setup.sh, 版本不低于备份那台), 再跑这条。新机器的 IP、
# 数据库密码、规模参数用新机器自己的; 账号、数据、加密主密钥、登录密钥、内部 CA 用备份里的 ——
# 所以员工的账号密码和接入码都不变 (IP 变了的话门户地址要重发)。
#
# 顺序: 核对备份 → 现在的先备一份 → 数据库装进另一个库 (此时服务还在用旧的) → 停服务 → 换文件、换库 →
# 用 setup.sh 起来并检查。停服务之前任何一步失败, 现场都没动过。
#   NO_SAFETY_BACKUP=1   现在的数据已经坏了、备不出来时, 跳过「先备一份」
set -uo pipefail
cd "$(dirname "$0")"
PATH="$PATH:/usr/local/bin:/usr/bin:/bin"
DIR="$PWD"; OUT="$DIR/backups"; SRC=""; YES=0
for a in "$@"; do case "$a" in --yes) YES=1 ;; -*) echo "不认识的参数: $a"; exit 2 ;; *) SRC="$a" ;; esac; done
die() { echo ""; echo "❌ $*"; exit 1; }
env_of() { sed -n "s/^$1=//p" .env 2>/dev/null | tail -1 | tr -d "\"'\r"; }

if [ -z "$SRC" ]; then bash backup.sh --list; echo ""; echo "恢复: bash restore.sh <上面某个文件的完整路径>"; exit 0; fi
[ -f "$SRC" ] || { [ -f "$OUT/$SRC" ] && SRC="$OUT/$SRC"; }
[ -f "$SRC" ] || die "找不到备份文件: $SRC"
[ -r "$SRC" ] || die "当前用户 $(id -un) 读不了 $SRC"
SRC="$(cd "$(dirname "$SRC")" && pwd)/$(basename "$SRC")"
[ -f .env ] || die "这台机器还没装中央端 (没有 .env)。先 bash setup.sh 装好, 再恢复"

TOOL_IMAGE="$(docker inspect catfish-identity --format '{{.Config.Image}}' 2>/dev/null)" || die "找不到 catfish-identity 容器, 先 bash setup.sh 把中央端装起来"
PG_IMAGE="$(docker inspect catfish-postgres --format '{{.Config.Image}}' 2>/dev/null)" || die "找不到 catfish-postgres 容器, 先 bash setup.sh 把中央端装起来"
PROJECT="$(docker inspect catfish-postgres --format '{{ index .Config.Labels "com.docker.compose.project" }}')"
VERSION="${TOOL_IMAGE##*:}"
ISSUER="$(env_of CATFISH_OIDC_ISSUER)"; IP="${ISSUER#*://}"; IP="${IP%%[:/]*}"
[ -n "$IP" ] || die ".env 里没有 CATFISH_OIDC_ISSUER, 不知道这台的地址"
mkdir -p "$OUT"; chmod 700 "$OUT"

VOLS=()
for v in identity_data gateway_data hubdata wikidata; do VOLS+=(-v "${PROJECT}_$v:/vol/$v"); done
tool() {
    docker run --rm --user 0:0 --network none -v "$DIR:/work" -v "$DIR/tools:/tools:ro" -v "$OUT:/out" "${VOLS[@]}" \
        -v "$SRC:/restore.tar.gz:ro" "$TOOL_IMAGE" python3 /tools/backup.py "$@" --in /restore.tar.gz --version "$VERSION"
}
pg() {
    docker run --rm --user 0:0 --network container:catfish-postgres -v "$DIR/tools:/tools:ro" -v "$OUT:/out" \
        --entrypoint sh "$PG_IMAGE" /tools/pgwork.sh "$1"
}

echo "→ 核对备份 $(basename "$SRC")…"
tool check || die "这个备份不能用, 什么都没动"
echo ""
echo "  恢复后, 这台中央端 (https/http 地址 $ISSUER) 的账号、数据、配置都变回备份那时的样子;"
echo "  备份之后产生的数据不会保留 (现在的会先自动备一份)。期间服务停几分钟。"
if [ "$YES" != 1 ]; then
    read -rp "  确认恢复? 输入 yes: " ans || true
    [ "${ans:-}" = yes ] || { echo "  没有恢复, 什么都没动"; exit 1; }
fi

[ "$(docker inspect catfish-postgres --format '{{.State.Running}}')" = true ] || docker start catfish-postgres >/dev/null || die "数据库起不来"
for _ in $(seq 60); do docker exec catfish-postgres pg_isready -q -h 127.0.0.1 -U catfish && break; sleep 1; done

SAFETY=""
if [ "${NO_SAFETY_BACKUP:-0}" = 1 ]; then
    echo "→ NO_SAFETY_BACKUP=1 · 不备份现在的数据"
else
    CATFISH_RESTORING="$(basename "$SRC")" bash backup.sh --tag before-restore || die "现在的数据没备成 (原因见上), 恢复停在这里, 什么都没动。
   确定现在的数据不要了: NO_SAFETY_BACKUP=1 bash restore.sh \"$SRC\""
    SAFETY="$(ls -1t "$OUT"/*-before-restore.tar.gz | head -1)"
fi

# 恢复期间别让夜里的自动备份插进来
LOCK="$OUT/.lock"
if ! mkdir "$LOCK" 2>/dev/null && [ -s "$LOCK/pid" ] && kill -0 "$(cat "$LOCK/pid")" 2>/dev/null; then
    die "有个备份正在跑, 等它完了再来。什么都没动"
fi
echo $$ > "$LOCK/pid"
trap 'tool clean >/dev/null 2>&1; rm -rf "$LOCK"' EXIT

echo "→ 数据库装到旁边 (服务还在用现在的)…"
tool extract-db || die "备份里的数据库取不出来, 什么都没动"
pg load || die "恢复停在这里, 现场没动"

APPS="$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service" | while read -r c; do
    [ "$(docker inspect "$c" --format '{{.Name}}')" = /catfish-postgres ] || echo "$c"; done)"
echo "→ 停服务, 换上备份里的文件和数据库…"
# shellcheck disable=SC2086
[ -z "$APPS" ] || docker stop $APPS >/dev/null
back() {   # 换到一半失败: 库换回去、服务起回来
    pg unswap; pg drop-old
    # shellcheck disable=SC2086
    [ -z "$APPS" ] || docker start $APPS >/dev/null
}
pg swap || { back; die "数据库没换成, 已换回原来的, 服务已起回来"; }
tool unpack || { back; die "文件没换成 (原因见上), 数据库已换回原来的, 服务已起回来"; }
tool clean

echo "→ 起服务并检查 (setup.sh)…"
LOCAL=0; case "$IP" in 127.*) LOCAL=1 ;; esac
CATFISH_IN_RESTORE=1 UPGRADE=1 SKIP_IMAGE_LOAD=1 SERVER_IP="$IP" LOCAL_ONLY="$LOCAL" ENABLE_HTTPS="$(env_of CATFISH_ENABLE_HTTPS)" \
    bash setup.sh </dev/null || die "数据已经换成备份里的, 但服务没起好 (原因见上)。修好后重跑 UPGRADE=1 SERVER_IP=$IP bash setup.sh${SAFETY:+
   要退回恢复之前: bash restore.sh \"$SAFETY\"}"
# 起来了但登录 / 网关不通的话 setup.sh 只打一行红字、退出码还是 0, 这里要认真判一次
for c in catfish-identity catfish-gateway; do
    ok=0
    for _ in $(seq 60); do [ "$(docker inspect "$c" --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}')" = healthy ] && { ok=1; break; }; sleep 3; done
    [ "$ok" = 1 ] || die "$c 没有恢复正常: docker logs --tail 50 $c${SAFETY:+
   要退回恢复之前: bash restore.sh \"$SAFETY\"}"
done
pg drop-old || echo "  ⚠ 换下来的旧库 catfish_old 没删掉, 不影响使用"
echo ""
echo "✓ 恢复完成, 登录和网关都正常。账号密码是备份那时的 (不是上面打的默认密码)。"
[ -z "$SAFETY" ] || echo "  恢复之前的数据在 $SAFETY, 要退回去: bash restore.sh \"$SAFETY\""
