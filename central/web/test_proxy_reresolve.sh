#!/usr/bin/env bash
# 门户转发 (1/2 现场: 服务器重启后门户能开, 登录和接口全 502)。
# 服务器重启 / 容器重建后, identity 和 gateway 的容器地址会变; nginx 以前只在启动时查一次,
# 一直往旧地址转。这里真起容器, 把两个服务的地址换掉, 看门户不重启能不能自己跟上。
# 跑法: bash central/web/test_proxy_reresolve.sh           (要 docker; 用 nginx:1.27-alpine + 仓库里的配置)
#       WEB_IMAGE=catfish-web:<标签> bash …/test_proxy_reresolve.sh   (测打好的镜像, 用镜像自带的配置)
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
BASE=nginx:1.27-alpine
IMG="${WEB_IMAGE:-$BASE}"
T="ctr$$"; NET="$T-net"
PASS=0; FAIL=0
ok()  { echo "  ✓ $1"; PASS=$((PASS+1)); }
bad() { echo "  ✗ $1"; FAIL=$((FAIL+1)); }
cleanup() { docker rm -f "$T-web" "$T-gateway" "$T-identity" "$T-old1" "$T-old2" >/dev/null 2>&1; docker network rm "$NET" >/dev/null 2>&1; }
trap cleanup EXIT

svc() {   # $1 = 名字, $2 = 端口: 只会报自己名字的假服务
    docker run -d --name "$T-$1" --network "$NET" --network-alias "$1" --entrypoint sh "$IMG" -c \
        "printf 'server { listen $2; location / { default_type text/plain; return 200 \"$1 \$request_uri \$http_host\"; } }' > /tmp/s.conf; rm -f /etc/nginx/conf.d/*; cp /tmp/s.conf /etc/nginx/conf.d/; exec nginx -g 'daemon off;'" >/dev/null
}
ip()  { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$T-$1"; }
get() { docker exec "$T-web" wget -qO- -T 5 "http://127.0.0.1$1" 2>&1 | head -1; }
wait_for() {   # $1 = 路径, $2 = 期望开头, $3 = 最多几秒
    local i; for i in $(seq 1 "$3"); do case "$(get "$1")" in "$2"*) return 0 ;; esac; sleep 1; done; return 1
}

docker network create "$NET" >/dev/null || exit 1
svc gateway 8999; svc identity 8998
MOUNT=()
[ -z "${WEB_IMAGE:-}" ] && MOUNT=(-v "$PWD/nginx.docker.conf:/etc/nginx/conf.d/default.conf:ro" -v "$PWD/catfish-locations.conf:/etc/nginx/catfish-locations.conf:ro")
docker run -d --name "$T-web" --network "$NET" ${MOUNT[@]+"${MOUNT[@]}"} "$IMG" >/dev/null

echo "── 平时 ──"
wait_for /healthz ok 15 && ok "门户起来了" || { bad "门户没起来"; docker logs --tail 20 "$T-web"; }
wait_for "/api/me?x=1" "gateway /api/me?x=1" 10 && ok "接口转到网关, 路径和参数原样" || bad "接口不通: $(get '/api/me?x=1')"
wait_for /token "identity /token" 10 && ok "登录转到登录服务" || bad "登录不通: $(get /token)"

echo "── 两个服务的地址变了, 门户不重启 ──"
G1=$(ip gateway); I1=$(ip identity)
docker rm -f "$T-gateway" "$T-identity" >/dev/null
svc old1 1; svc old2 1   # 占住两个旧地址, 跟现场一样: 旧地址上是别的容器, 拒绝连接
svc identity 8998; svc gateway 8999
echo "  网关 $G1 → $(ip gateway) · 登录服务 $I1 → $(ip identity)"
[ "$G1" != "$(ip gateway)" ] && [ "$I1" != "$(ip identity)" ] || bad "地址没换成, 这次测不出来"
wait_for /api/me "gateway /api/me" 20 && ok "接口自己恢复" || bad "接口还是不通: $(get /api/me)"
wait_for /authorize "identity /authorize" 20 && ok "登录自己恢复" || bad "登录还是不通: $(get /authorize)"

echo "── 门户比另外两个先起来 (服务器重启时先后不定) ──"
docker rm -f "$T-gateway" "$T-identity" "$T-web" >/dev/null
# --dns 127.0.0.1 = 外部 DNS 不通 (断网机房): 查不到的名字回「失败」, 不是「没有」, nginx 走另一条重试路
docker run -d --name "$T-web" --network "$NET" --dns 127.0.0.1 ${MOUNT[@]+"${MOUNT[@]}"} "$IMG" >/dev/null
wait_for /healthz ok 10 && ok "门户照样起得来" || bad "门户起不来: $(docker logs --tail 2 "$T-web" 2>&1)"
sleep 3
svc gateway 8999; svc identity 8998
wait_for /api/me "gateway /api/me" 12 && ok "网关起来后接口就通" || bad "接口不通: $(get /api/me)"
wait_for /token "identity /token" 20 && ok "登录服务起来后登录就通" || bad "登录不通: $(get /token)"

echo ""
echo "通过 $PASS · 失败 $FAIL"
[ "$FAIL" -eq 0 ] || exit 1
