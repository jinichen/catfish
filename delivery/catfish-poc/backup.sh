#!/usr/bin/env bash
# 中央端整套备份 (12/29): 数据库 + 登录签名密钥 + 共享技能 / 知识库 / 限额审计 + .env + 证书 + 配置, 打成一个文件。
#
#   bash backup.sh                          现在备份一次
#   bash backup.sh --list                   看有哪些备份
#   bash backup.sh --dir /mnt/nas/catfish   以后每次再存一份到这里 (先把网络盘 / 另一台机器的共享挂上); --dir none 取消
#   bash backup.sh --keep 14                保留最近几份 (默认 7)
#
# 恢复: bash restore.sh <备份文件>
#
# 平时不用手工跑: 装机时已经设好每天夜里自动备份 (Linux 走 crontab, Windows WSL2 走常驻循环, 都是每小时
# 叫一次 --auto, 由它自己判断该不该备)。升级前 setup.sh 也会先备一份。备份时服务照常用。
#
# 备份文件里有 .env (加密主密钥、数据库密码) 和证书私钥 —— 等于整台服务器的钥匙, 只放可信的地方。
# 组件包目录 components/ 不备 (几个 GB, 丢了从门户重新上传即可)。
set -uo pipefail
cd "$(dirname "$0")"
PATH="$PATH:/usr/local/bin:/usr/bin:/bin"     # cron 的 PATH 很短
umask 077
DIR="$PWD"; OUT="$DIR/backups"; CONF="$DIR/backup.conf"; MARK=".catfish-backup-here"

AUTO=0; TAG=""; SET_DIR=""; SET_KEEP=""; LIST=0; HAS_DIR=0
while [ $# -gt 0 ]; do
    case "$1" in
        --auto) AUTO=1 ;;
        --tag)  TAG="${2:-}"; shift ;;
        --dir)  SET_DIR="${2:-}"; HAS_DIR=1; shift ;;
        --keep) SET_KEEP="${2:-}"; shift ;;
        --list) LIST=1 ;;
        *) echo "不认识的参数: $1 (用法见本文件开头)"; exit 2 ;;
    esac
    shift
done

say()  { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }
conf() { [ -f "$CONF" ] && sed -n "s/^$1=//p" "$CONF" | tail -1 | tr -d '\r'; return 0; }
env_of() { sed -n "s/^$1=//p" .env 2>/dev/null | tail -1 | tr -d "\"'\r"; }

# 网络盘地址 (//服务器/共享) 只有 WSL 用得上: 那里没人替我们挂, 自己挂到 /mnt/catfish-backup
real_dir() {
    case "$1" in
        //*)
            local m=/mnt/catfish-backup
            mkdir -p "$m"
            mountpoint -q "$m" 2>/dev/null || mount -t drvfs "${1//\//\\}" "$m" >&2 || return 1
            echo "$m" ;;
        *) echo "$1" ;;
    esac
}

if [ "$HAS_DIR" = 1 ] || [ -n "$SET_KEEP" ]; then
    keep="${SET_KEEP:-$(conf KEEP)}"; keep="${keep:-7}"
    [[ "$keep" =~ ^[1-9][0-9]*$ ]] || { echo "❌ 保留份数要写大于 0 的整数, 现在是「$keep」"; exit 1; }
    dir="$(conf DIR)"
    if [ "$HAS_DIR" = 1 ]; then
        dir="${SET_DIR%/}"; [ "$dir" = none ] && dir=""
        if [ -n "$dir" ]; then
            [[ "$dir" = /* ]] || { echo "❌ 备份目录要写完整路径, 现在是「$dir」"; exit 1; }
            r="$(real_dir "$dir")" && [ -d "$r" ] || { echo "❌ 备份目录不存在: $dir (网络盘先挂上, 目录先建好)"; exit 1; }
            case "$(cd "$r" && pwd -P)/" in "$(pwd -P)/"*) echo "❌ 备份目录不能放在装机目录里面, 那等于没有第二份"; exit 1 ;; esac
            # 留个记号: 以后网络盘没挂上时, 同一个路径只是本机的空目录, 没有这个记号就能认出来
            touch "$r/$MARK" 2>/dev/null || { echo "❌ 当前用户 $(id -un) 写不进 $dir"; exit 1; }
            if [ "$(stat -c %d "$r" 2>/dev/null)" = "$(stat -c %d "$DIR" 2>/dev/null)" ]; then
                echo "  ⚠ $dir 跟中央端在同一块盘上: 盘坏了两份一起没。最好换成另一台机器或网络盘"
            fi
        fi
    fi
    printf 'KEEP=%s\nDIR=%s\n' "$keep" "$dir" > "$CONF"
    echo "  ✓ 备份设置: 保留最近 $keep 份$([ -n "$dir" ] && echo ", 另存一份到 $dir")"
    exit 0
fi

KEEP="$(conf KEEP)"; KEEP="${KEEP:-7}"; COPY="$(conf DIR)"
files() { ls -1 "$1" 2>/dev/null | grep -E '^catfish-.*-[0-9]{8}-[0-9]{6}(-before-[a-z]+)?\.tar\.gz$' || true; }

if [ "$LIST" = 1 ]; then
    echo "本机 ($OUT):"; files "$OUT" | while read -r f; do echo "  $(du -h "$OUT/$f" | cut -f1)  $f"; done
    if [ -n "$COPY" ]; then
        echo "另存 ($COPY):"
        if r="$(real_dir "$COPY")"; then files "$r" | while read -r f; do echo "  $(du -h "$r/$f" | cut -f1)  $f"; done; fi
    fi
    exit 0
fi

[ -f .env ] || { [ "$AUTO" = 1 ] || say "没有 .env (还没装机), 跳过"; exit 0; }
mkdir -p "$OUT" logs; chmod 700 "$OUT"

# 同一时刻只跑一个 (夜里自动的正好撞上手工的)。上次被强行中断留下的锁, 进程已经不在就接管
LOCK="$OUT/.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
    if kill -0 "$(cat "$LOCK/pid" 2>/dev/null || echo 0)" 2>/dev/null && [ -s "$LOCK/pid" ]; then
        [ "$AUTO" = 1 ] && exit 0
        say "❌ 另一个备份 / 恢复正在跑, 等它完了再来"; exit 1
    fi
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT

fail() {
    say "❌ 备份失败: $*"
    echo "$(date '+%Y-%m-%d %H:%M:%S') $*" > "$OUT/上次失败.txt"
    exit 1
}

# 只删自己这台的旧份 (几台服务器可能共用一个网络盘); 升级前 / 恢复前那种另算, 留 3 份
# CATFISH_RESTORING = restore.sh 正要用来恢复的那份, 「恢复前先备一份」时别把它轮换掉
rotate() {   # $1=目录 $2=这台的前缀
    { files "$1" | grep -F "$2-" | grep -v -- '-before-' | sort -r | tail -n +$((KEEP+1))
      files "$1" | grep -F "$2-" | grep -- '-before-' | sort -r | tail -n +4
    } | grep -vxF "${CATFISH_RESTORING:-无}" | while read -r f; do rm -f "$1/$f"; done
}

ISSUER="$(env_of CATFISH_OIDC_ISSUER)"; HOST="${ISSUER#*://}"; HOST="${HOST%%[:/]*}"
PREFIX="catfish-${HOST:-central}"

# 最新那份在第二个地方还没有就补过去 (上次网络盘断了也靠这里补)
copy_out() {
    [ -n "$COPY" ] || return 0
    local f r
    f="$(files "$OUT" | grep -F "$PREFIX-" | sed -E 's/.*-([0-9]{8}-[0-9]{6}).*/\1 &/' | sort | tail -1 | cut -d' ' -f2)"
    [ -n "$f" ] || return 0
    r="$(real_dir "$COPY")" && [ -f "$r/$MARK" ] || fail "本机的备份有了, 但另存的地方 $COPY 没挂上 (里面没有 $MARK)"
    [ -f "$r/$f" ] && return 0
    if ! { cp "$OUT/$f" "$r/.$f.partial" && cmp -s "$OUT/$f" "$r/.$f.partial" && mv "$r/.$f.partial" "$r/$f"; }; then
        rm -f "$r/.$f.partial"; fail "本机的备份有了, 但没能存到 $COPY (满了? 断了?)"
    fi
    rotate "$r" "$PREFIX"
    say "✓ 另存了一份到 $COPY"
}

if [ "$AUTO" = 1 ]; then
    # 日志别无限长
    [ -f logs/backup.log ] && [ "$(wc -c < logs/backup.log)" -gt 1000000 ] && { tail -n 2000 logs/backup.log > logs/.b && cat logs/.b > logs/backup.log; rm -f logs/.b; }
    newest="$(ls -1t "$OUT"/catfish-*.tar.gz 2>/dev/null | head -1)"
    age=99999
    [ -n "$newest" ] && age=$(( ($(date +%s) - $(stat -c %Y "$newest")) / 60 ))
    # 夜里两点那次: 6 小时内没备过就备。别的钟点: 超过 26 小时没备 (半夜关机 / 上次失败) 才补
    if ! { [ "$(date +%H)" = 02 ] && [ "$age" -ge 360 ]; } && [ "$age" -lt 1560 ]; then
        copy_out; rm -f "$OUT/上次失败.txt"; exit 0
    fi
fi

image_of() { docker inspect "$1" --format '{{.Config.Image}}' 2>/dev/null; }
PG_IMAGE="$(image_of catfish-postgres)" || fail "找不到 catfish-postgres 容器 (Docker 没在跑? 中央端没起来?)"
TOOL_IMAGE="$(image_of catfish-identity)" || fail "找不到 catfish-identity 容器"
PROJECT="$(docker inspect catfish-postgres --format '{{ index .Config.Labels "com.docker.compose.project" }}' 2>/dev/null)"
[ "$(docker inspect catfish-postgres --format '{{.State.Running}}')" = true ] || docker start catfish-postgres >/dev/null || fail "数据库没在跑, 也起不来"
for _ in $(seq 60); do docker exec catfish-postgres pg_isready -q -h 127.0.0.1 -U catfish && break; sleep 1; done
DB_BYTES="$(docker exec catfish-postgres psql -h 127.0.0.1 -U catfish -d catfish -tAc 'SELECT pg_database_size(current_database())' 2>&1)"
[[ "$DB_BYTES" =~ ^[0-9]+$ ]] || fail "连不上数据库: $DB_BYTES"

VOLS=()
for v in identity_data gateway_data hubdata wikidata; do
    docker volume inspect "${PROJECT}_$v" >/dev/null 2>&1 && VOLS+=(-v "${PROJECT}_$v:/vol/$v:ro")
done
tool() {
    docker run --rm --user 0:0 --network none -v "$DIR:/work:ro" -v "$DIR/tools:/tools:ro" -v "$OUT:/out" "${VOLS[@]}" \
        "$TOOL_IMAGE" python3 /tools/backup.py "$@"
}
trap 'tool clean >/dev/null 2>&1; rm -rf "$LOCK"' EXIT

NAME="$PREFIX-$(date +%Y%m%d-%H%M%S)${TAG:+-$TAG}.tar.gz"
say "→ 备份中央端 (数据库 $((DB_BYTES / 1048576)) MB)…"
R="$(tool precheck --db-bytes "$DB_BYTES" 2>&1)" || fail "$R"
R="$(docker run --rm --user 0:0 --network container:catfish-postgres -v "$DIR/tools:/tools:ro" -v "$OUT:/out" \
    --entrypoint sh "$PG_IMAGE" /tools/pgwork.sh dump 2>&1)" || fail "导出数据库: $R"
R="$(tool pack --name "$NAME" --version "${TOOL_IMAGE##*:}" --owner "$(id -u):$(id -g)" 2>&1)" || fail "$R"
say "✓ $R"
rotate "$OUT" "$PREFIX"
copy_out
rm -f "$OUT/上次失败.txt"
