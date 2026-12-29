#!/usr/bin/env bash
# Catfish 中央服务一键装机脚本
#
# 用途:
#   客户 IT 拿到 delivery tar 后 · 一条命令完成:
#     1. 探测 server IP (或指定)
#     2. 从 .env.example 生成 .env · 自动替换 <server-ip>
#     3. 装 image tar (若未装)
#     4. 生成自签 cert (若走 HTTPS · 可选)
#     5. docker compose up · verify
#
# 用法:
#   # 自动探测 IP · 默认走 HTTPS (交付/生产推荐)
#   bash setup.sh
#
#   # 明确选择 HTTP (仅本机/测试, 裸 IP 浏览器会卡 PKCE)
#   SERVER_IP=192.168.100.50 ENABLE_HTTPS=0 bash setup.sh
#
#   # 显式指定 IP + 自签 cert (推荐 · 生产 POC 走 HTTPS)
#   SERVER_IP=192.168.100.50 ENABLE_HTTPS=1 bash setup.sh
#
#   # 只给这台机器自己用 (客户端也装在这台, 例: 演示 / 单机试用) —— 地址用 127.0.0.1
#   LOCAL_ONLY=1 bash setup.sh
#
#   # 只重生成 .env (不动 docker · 已装好想改 IP 时用)
#   REGEN_ENV_ONLY=1 SERVER_IP=192.168.100.50 bash setup.sh
#
#   # 升级镜像 (保留现有 .env / 数据 / 证书, 不从 .env.example 覆盖)
#   UPGRADE=1 IMAGE_TAR=./images/catfish-poc-central-amd64-<date>.tar.gz \
#     SERVER_IP=192.168.100.50 ENABLE_HTTPS=1 bash setup.sh
#
#   # IP + 域名同时用 (11/08): 内网照旧 https://<IP>, 另外 https://<域名> 也能登录
#   SERVER_IP=192.168.100.50 PUBLIC_HOST=catfish.example.com bash setup.sh
#
#   # 域名用正式证书 (公网 CA 签的, 浏览器 / 手机不用装任何东西); IP 仍用内部证书
#   SERVER_IP=192.168.100.50 PUBLIC_HOST=catfish.example.com \
#     TLS_CERT=/root/ssl/fullchain.pem TLS_KEY=/root/ssl/privkey.pem bash setup.sh
#
#   # 内网服务器 + 公网映射 (NAT): 公网 203.0.113.7:8443 → 内网 192.168.100.50:443
#   SERVER_IP=192.168.100.50 PUBLIC_HOST=203.0.113.7:8443,catfish.example.com bash setup.sh
#
#   # 大概多少人用 (12/29): 不写的话新装时会问一句; 写了就不问, 适合无人值守
#   PEOPLE=300 SERVER_IP=192.168.100.50 bash setup.sh
#
#   PEOPLE: 按人数和这台机器的核数 / 内存自动选「试用」(50 人以内) 或「标准」模式, 进程数、内存、
#     数据库参数都算好写进 .env (算法 tools/sizing.py)。机器不够会说差多少, 不拦装机。
#     升级 / 重跑不写就原样保留现场的参数 (含手工调过的); 写了就按新人数重算。
#   DEPLOY_MODE=trial|standard: 不按人数, 直接指定模式。
#
#   # 每天的自动备份另存一份到网络盘 / 另一台机器的共享 (12/29; 先挂上再装), 保留最近 14 份
#   BACKUP_DIR=/mnt/nas/catfish BACKUP_KEEP=14 SERVER_IP=192.168.100.50 bash setup.sh
#
#   BACKUP_DIR / BACKUP_KEEP: 每天夜里自动备份 (backup.sh), 不写也备, 存在装机目录的 backups/, 留 7 份。
#     写了就记进 backup.conf, 以后升级不用再写; BACKUP_DIR=none 取消另存。恢复用 restore.sh。
#     升级前会自动先备一份, 备不成就停下; 确定不要这一步: SKIP_BACKUP=1。
#
#   PUBLIC_HOST: 逗号分隔, 每项 域名或公网 IP [:外面实际打开的 https 端口, 默认同内部端口]。
#     写进 .env (CATFISH_PUBLIC_HOSTS), 以后重跑 / UPGRADE=1 不写就沿用; PUBLIC_HOST=none 去掉。
#   TLS_CERT / TLS_KEY: 只给域名用 (公网 CA 不给 IP 签证书); 校验后拷到 certs/official/,
#     以后升级沿用, 换证书就带上新的 TLS_CERT / TLS_KEY 再跑一次。自动续期只管内部证书。
#
# 前置:
#   - Ubuntu 22.04+ / CentOS 8+ / 麒麟 / 统信 · x86_64 或 arm64 (包要对上架构)
#   - Docker 24+ + docker compose plugin —— 没有的话用 root 跑本脚本会先离线装好
#     (包里 linux/install-docker.sh, 10/21); 不用 root 跑会提示 sudo bash linux/install-docker.sh
#   - 4 vCPU / 8GB RAM / 100GB disk (推荐)
#   - 内网可访问 (不需公网)
#
# 装完验证 (脚本尾自动跑):
#   - identity discovery 返新 issuer
#   - gateway /healthz 200
#   - web /config.js 含本机 IP
#   - identity 两 worker 的签名 kid 一致
#   - HTTPS 模式额外验 web:443 的 OIDC 反代
#
# ── HTTP vs HTTPS 怎么选 ──────────────────────────
#
#   裸 IP + HTTP  → 员工浏览器会**卡在"加载中…"且不报错**.
#                   前端 oidc-client 走 PKCE 要 crypto.subtle, 浏览器只在
#                   安全上下文 (https 或 localhost/127.0.0.1) 才提供它.
#                   绕法是每台机器加 chrome://flags 的
#                   unsafely-treat-insecure-origin-as-secure —— Safari 没这个 flag.
#
#   ENABLE_HTTPS=1 → web 容器额外监听 443 (自签证书, SAN 含服务器 IP).
#                   员工首次访问点一次"继续前往"即可; 规模化建议 IT 把
#                   certs/cert.pem 推到员工机器信任库, 一次导入永久免警告.
#
#   注 · 443 由 **web 容器自己扛**, 不再有独立的 nginx 服务.

set -euo pipefail

# ── 参数 · env 可 override ──────────────────────────────
SERVER_IP="${SERVER_IP:-}"
ENABLE_HTTPS="${ENABLE_HTTPS:-}"
REGEN_ENV_ONLY="${REGEN_ENV_ONLY:-0}"
UPGRADE="${UPGRADE:-0}"
LOCAL_ONLY="${LOCAL_ONLY:-0}"   # 1 = 单机模式: 服务器 IP 用 127.0.0.1, 别的电脑连不上
IMAGE_TAR="${IMAGE_TAR:-}"   # 若未装 image · 指到 image tar 路径
GATEWAY_WORKERS="${GATEWAY_WORKERS:-}"
IDENTITY_WORKERS="${IDENTITY_WORKERS:-}"
PEOPLE="${PEOPLE:-}"             # 12/29 大概多少人用 (见文件头); 空 = 新装时问, 升级时不动
DEPLOY_MODE="${DEPLOY_MODE:-}"   # trial (试用) / standard (标准); 空 = 按人数自动
PUBLIC_HOST="${PUBLIC_HOST:-}"   # 11/08 域名 / 公网映射 (见文件头); 空 = 沿用 .env, none = 去掉
TLS_CERT="${TLS_CERT:-}"         # 11/08 域名的正式证书 (fullchain PEM), 跟 TLS_KEY 成对
TLS_KEY="${TLS_KEY:-}"
BACKUP_DIR="${BACKUP_DIR:-}"     # 12/29 每天的备份另存到哪 (见文件头); 空 = 沿用 backup.conf, none = 不另存
BACKUP_KEEP="${BACKUP_KEEP:-}"   # 保留最近几份; 空 = 沿用, 默认 7

# ── 参数写法: 环境变量必须在命令**前面** ──────────────────
#
# 9/22 现场撞到: `bash setup.sh SERVER_IP=127.0.0.1`。
# shell 把 `SERVER_IP=127.0.0.1` 当成位置参数传给脚本, 而不是环境变量 ——
# 脚本原样忽略, 然后去自动探测 IP, 报了个跟真实原因完全无关的错。
#
# 这个错法很自然 (很多命令行工具确实收 key=value 参数), 而且静默忽略的
# 代价不只是这一次: 它会让人以为自己指定过了。所以认出来当场拦。
for _arg in "$@"; do
    case "$_arg" in
        *=*)
            _k="${_arg%%=*}"
            echo "❌ 参数写法不对: $_arg"
            echo ""
            echo "   环境变量要写在命令**前面**, 不是后面:"
            echo "       $_arg bash setup.sh          ← 对"
            echo "       bash setup.sh $_arg          ← 错 (被当成位置参数忽略)"
            echo ""
            echo "   写在后面的话 shell 不会把它设成环境变量, 脚本收不到,"
            echo "   然后会以\"你没指定\"继续往下走 —— 报的错跟真实原因无关。"
            [ "$_k" = "SERVER_IP" ] && echo "   (顺带: 127.0.0.1 只有这台机器自己能访问; 真要单机用写 LOCAL_ONLY=1)"
            echo ""
            exit 1
            ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── Linux 上没有 Docker: 用包里带的离线安装 (10/21) ─────────────────
#
# 国央企服务器多半不通外网, 内网软件源里不一定有 docker-ce (麒麟 / 统信可能只有 podman)。
# 交付包的 linux/ 里带了 Docker 官方静态包 + compose 插件, 见 linux/install-docker.sh。
# Windows 那边对应的是 setup.ps1 自动转 windows/setup-wsl.ps1。
#
# REGEN_ENV_ONLY=1 不碰 docker (CI / 开发机跑 .env 回归测试用), macOS 是开发机试跑 (Docker Desktop),
# 都不走这段。
if [ "$REGEN_ENV_ONLY" != "1" ] && [ "$(uname -s)" = "Linux" ]; then
    _need_docker=""
    command -v docker >/dev/null 2>&1 || _need_docker="Docker"
    if [ -z "$_need_docker" ] && ! docker compose version >/dev/null 2>&1; then
        _need_docker="docker compose 插件"
    fi
    if [ -n "$_need_docker" ]; then
        _linux_docker="$SCRIPT_DIR/linux/install-docker.sh"
        if [ ! -f "$_linux_docker" ]; then
            echo "❌ 这台机器没有 $_need_docker, 交付包里也没有 linux/install-docker.sh"
            echo "   用完整的交付包 (catfish-poc-FULL-<arch>-*.tar.gz), 或者先自己装好 Docker 24+ 和 compose 插件。"
            exit 1
        fi
        if [ "$(id -u)" = "0" ]; then
            echo "→ 这台机器没有 $_need_docker, 用交付包里带的离线安装 (linux/install-docker.sh)"
            bash "$_linux_docker" || exit 1
        else
            echo "❌ 这台机器没有 $_need_docker。交付包里带了离线安装, 要 root 权限:"
            echo ""
            echo "       sudo bash linux/install-docker.sh"
            echo ""
            echo "   装完再重跑 setup.sh (或者直接用 sudo 跑 setup.sh, 会自动先装 Docker)。"
            exit 1
        fi
    fi
    if ! docker info >/dev/null 2>&1; then
        if [ -S /run/docker.sock ] && [ "$(id -u)" != "0" ] && ! id -nG | grep -qw docker; then
            echo "❌ 当前用户 $(id -un) 没有权限用 Docker (不在 docker 组里)"
            echo "   二选一: 用 sudo 跑 setup.sh; 或 sudo usermod -aG docker $(id -un) 后重新登录再跑。"
        else
            echo "❌ Docker 引擎没在跑"
            echo "   sudo systemctl enable --now docker   然后重跑。起不来的话看: journalctl -u docker --no-pager | tail -50"
        fi
        exit 1
    fi
fi

# ── 镜像 tag 的唯一来源 = docker-compose.yml ──────────────────────
# 9/12: 以前 tag 在这个脚本里写死两处 (identity 生成 admin hash / 关键镜像清单),
# gateway 0.1.0→0.1.1 那次只改了 compose, 这里没跟 —— 就是 build-package.sh 头部
# 复盘说的漂移。build-package.sh 也是从 compose 读 tag, 现在三边只剩一个源头。
# 9/22: 先确认文件在。不查的话 grep 会直接把
#     grep: /path/docker-compose.yml: No such file or directory
# 甩给现场 —— 那行字既不说明该干什么, 也不像是我们的脚本报的。
# (setup.ps1 那边一直有这个检查, 是 sh 这边漏了。)
#
# 最常见的成因是**把补丁包解到了空目录**: 补丁只带 setup.sh / setup.ps1 /
# tools/, 完整交付包才有 compose、.env.example 和 images/。
if [ ! -f "$SCRIPT_DIR/docker-compose.yml" ]; then
    echo "❌ 这个目录里没有 docker-compose.yml: $SCRIPT_DIR"
    echo ""
    if [ -d "$SCRIPT_DIR/tools" ] && [ ! -d "$SCRIPT_DIR/images" ]; then
        echo "   看目录内容, 这里只有装机脚本补丁, 没有完整交付包。"
        echo "   补丁是**覆盖**用的, 要解到已经装过的目录上, 不是单独解一份。"
        echo ""
        echo "   正确顺序:"
        echo "     1. 先解完整包:  tar xzf catfish-poc-FULL-<arch>-<date>.tar.gz"
        echo "     2. 再解补丁到同一层: tar xzf catfish-setup-patch-<date>.tar.gz"
        echo "     3. cd delivery/catfish-poc && bash setup.sh"
    else
        echo "   请在解包后的 delivery/catfish-poc/ 目录里运行。"
        echo "   那个目录里应该同时有 docker-compose.yml / .env.example / images/。"
    fi
    echo ""
    exit 1
fi

compose_images() {
    grep -E '^[[:space:]]+image:[[:space:]]+[^[:space:]]+' "$SCRIPT_DIR/docker-compose.yml" \
        | awk '{print $2}'
}

# >>> pick_image_tar (11/08; test_setup_env.sh 直接取这一段来测)
# 没传 IMAGE_TAR 时挑 images/ 里哪个包:
#   1. 这个包的 BUILD-INFO.txt 写着 image_tar= (新包解压会覆盖它, 所以永远是这次的包)
#   2. 老包没写: 本机架构 (x86_64 → amd64, aarch64/arm64 → arm64) 里文件名日期最新的
#   3. 都对不上: 所有包里日期最新的 (总比按字母排第一的最旧那个强)
pick_image_tar() {
    local dir="$1" want="" arch="" f
    if [ -f "$dir/BUILD-INFO.txt" ]; then
        want=$(grep -E '^image_tar=' "$dir/BUILD-INFO.txt" 2>/dev/null | tail -1 | cut -d= -f2- || true)
        if [ -n "$want" ] && [ -f "$dir/images/$want" ]; then
            echo "$dir/images/$want"; return 0
        fi
    fi
    case "$(uname -m 2>/dev/null)" in
        x86_64|amd64) arch=amd64 ;;
        aarch64|arm64) arch=arm64 ;;
    esac
    if [ -n "$arch" ]; then
        f=$(ls "$dir/images/"catfish-poc-central-"$arch"-*.tar.gz 2>/dev/null | sort -r | head -1 || true)
        if [ -n "$f" ]; then echo "$f"; return 0; fi
    fi
    ls "$dir/images/"*.tar.gz 2>/dev/null | sort -r | head -1 || true
}   # set -euo pipefail 下: 一个都没有时不能让 ls 的失败把整个脚本带走
# <<< pick_image_tar

IDENTITY_IMAGE="$(compose_images | grep '^catfish-identity:' | head -1)"
if [ -z "$IDENTITY_IMAGE" ]; then
    echo "❌ docker-compose.yml 里找不到 catfish-identity 的 image 行"
    exit 1
fi
cd "$SCRIPT_DIR"

# 11/08 正式证书: 先查参数齐不齐、文件在不在 —— 证书内容 (跟域名对不对得上 / 过没过期) 等镜像
# load 好以后用 tools/certcheck.py 查 (跟 certgen 一样跑在 identity 镜像里)。
if [ -n "$TLS_CERT$TLS_KEY" ]; then
    if [ -z "$TLS_CERT" ] || [ -z "$TLS_KEY" ]; then
        echo "❌ TLS_CERT 和 TLS_KEY 要一起给 (证书 + 私钥), 现在只给了一个"
        exit 1
    fi
    for _f in "$TLS_CERT" "$TLS_KEY"; do
        if [ ! -f "$_f" ]; then
            echo "❌ 找不到文件: $_f"
            echo "   TLS_CERT = 证书 (fullchain, PEM), TLS_KEY = 私钥 (PEM, 不带密码), 写绝对路径最稳"
            exit 1
        fi
    done
    TLS_CERT="$(cd "$(dirname "$TLS_CERT")" && pwd)/$(basename "$TLS_CERT")"
    TLS_KEY="$(cd "$(dirname "$TLS_KEY")" && pwd)/$(basename "$TLS_KEY")"
fi

if [ "$UPGRADE" = "1" ] && [ ! -f .env ]; then
    echo "❌ UPGRADE=1 但当前目录没有 .env · 拒绝按新装流程生成配置"
    echo "   请回到原安装目录, 或确认旧 .env 已备份后再升级"
    exit 1
fi

# 升级命令未显式传 ENABLE_HTTPS 时, 沿用现场 .env 的模式, 避免 HTTPS
# 部署被无意切回 HTTP. 老包没有模式字段时, 有证书按 HTTPS, 否则升级保守走 HTTP;
# 新装没有 .env 时默认 HTTPS, 避免交付门户因 HTTP 裸 IP 卡在加载中.
if [ -z "$ENABLE_HTTPS" ] && [ -f .env ]; then
    ENABLE_HTTPS=$(grep -E '^CATFISH_ENABLE_HTTPS=' .env | head -1 | cut -d= -f2- || true)
fi
if [ -z "$ENABLE_HTTPS" ]; then
    if [ "$UPGRADE" = "1" ] && [ -s certs/cert.pem ] && [ -s certs/key.pem ]; then
        ENABLE_HTTPS=1
    elif [ "$UPGRADE" = "1" ]; then
        ENABLE_HTTPS=0
    else
        ENABLE_HTTPS=1
    fi
fi

# 升级时沿用现场自定义 HTTPS 端口; 新装默认 443.
if [ -z "${CATFISH_HTTPS_PORT:-}" ] && [ -f .env ]; then
    CATFISH_HTTPS_PORT=$(grep -E '^CATFISH_HTTPS_PORT=' .env | head -1 | cut -d= -f2- || true)
fi

# ── sed -i 的 GNU / BSD 差异 ────────────────────────────────
#
# BSD sed (macOS) 的 -i **必须**带备份后缀参数, GNU sed 不带。于是 GNU 写法
#     sed -i -e "s|a|b|" f
# 在 mac 上被解析成: -i 的后缀 = "-e", 脚本 = "s|a|b|", 输入文件 = "-e" 和 "f"
# → `sed: -e: No such file or directory`  (8/4 林舟在 mac 上试跑踩到)
#
# 脚本头写的是 Ubuntu/CentOS, 客户现场确实是 Linux —— 但交付前在本机试跑是常态,
# 在这里绊一跤纯属浪费。而且 set -e 会让脚本停在半路: .env 已经被 .env.example
# 覆盖、真密钥只剩在 .env.bak.* 里, 现场看到的是"装到一半没了", 很吓人。
if sed --version >/dev/null 2>&1; then
    sed_i() { sed -i "$@"; }        # GNU
else
    sed_i() { sed -i '' "$@"; }     # BSD / macOS
fi

# 替换或追加 .env 字段。只给部署派生参数使用, 不碰密码/API key.
set_env_value() {
    local key="$1"
    local value="$2"
    local escaped
    escaped=$(printf '%s' "$value" | sed 's/[&|\\]/\\&/g')
    if grep -qE "^${key}=" .env; then
        sed_i "s|^${key}=.*|${key}=${escaped}|" .env
    else
        printf '\n%s=%s\n' "$key" "$value" >> .env
    fi
}

# ── 随机密钥的来源 ─────────────────────────────────────────
#
# 9/22 改。原来是:
#     openssl rand -hex 16 2>/dev/null || head -c 32 /dev/urandom | base64 | ...
# 旁边还写着一句 "openssl 装了 docker 的机器上都有"。
#
# 那句话在 Linux / macOS 上成立, 在 **Windows 上不成立** —— Windows 既没有
# openssl 也没有 /dev/urandom。这正是 Windows 一直没法照着装的原因之一
# (另一个是 deploy.ps1 去跑 docker compose build, 而客户包里没有源码)。
#
# 现在优先用**我们自己镜像里的 python**: Docker 本来就是硬前提, 镜像在
# 上一步 (2.pre) 已经 load 过, 所以这条路在三个平台上完全一样 ——
# setup.ps1 里也是同一行命令。
#
# 后面两级是给开发机 / REGEN_ENV_ONLY 用的 (那时没 load 镜像)。
# **降级会出声**: 不响的降级最后总会变成"为什么它在我这儿不一样"。
_RAND_SOURCE=""
_pick_rand_source() {
    [ -n "$_RAND_SOURCE" ] && return 0
    if docker image inspect "$IDENTITY_IMAGE" >/dev/null 2>&1; then
        _RAND_SOURCE="container"
    elif command -v openssl >/dev/null 2>&1; then
        _RAND_SOURCE="openssl"
        # ⚠ 这些提示必须走 stderr。rand_hex / rand_fernet 都是在 $(...) 里调用的,
        #   往 stdout 打一个字都会被当成密钥值捕获 —— 实测现象是
        #   `sed: -e expression #1, char 93: unterminated 's' command`,
        #   因为密钥变成了多行。错得很隐蔽: 提示文字看着无害。
        echo "  ⓘ 随机数走宿主机 openssl —— 镜像还没 load。" >&2
        echo "    正常装机路径会先 load 镜像再生成密钥, 走容器里的 python。" >&2
    elif [ -r /dev/urandom ]; then
        _RAND_SOURCE="urandom"
        echo "  ⚠ 宿主机没有 openssl, 退到 /dev/urandom。" >&2
    else
        echo "❌ 找不到可用的随机数来源 (容器 / openssl / /dev/urandom 都不可用)。" >&2
        echo "   密钥必须是真随机 —— 这里不给\"凑合能跑\"的兜底值, 因为那种值" >&2
        echo "   会一路装完、绿灯通过, 然后成为所有客户共用的同一把钥匙。" >&2
        exit 1
    fi
    return 0
}

# $1 = 字节数; 输出 2*N 个 hex 字符
rand_hex() {
    _pick_rand_source
    case "$_RAND_SOURCE" in
        container) docker run --rm "$IDENTITY_IMAGE" python3 -c \
                     'import secrets,sys; print(secrets.token_hex(int(sys.argv[1])))' "$1" ;;
        openssl)   openssl rand -hex "$1" ;;
        urandom)   od -An -tx1 -N "$1" /dev/urandom | tr -d ' \n'; echo ;;
    esac
}

# Fernet key = 32 字节随机的 url-safe base64。CATFISH_SECRET_KEY 用。
rand_fernet() {
    _pick_rand_source
    case "$_RAND_SOURCE" in
        container) docker run --rm "$IDENTITY_IMAGE" python3 -c \
                     'import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())' ;;
        openssl)   openssl rand -base64 32 | tr '+/' '-_' ;;
        urandom)   head -c 32 /dev/urandom | base64 | tr '+/' '-_' ;;
    esac
}

echo "═══════════════════════════════════════════════════════"
echo "  Catfish 中央服务一键装机"
echo "═══════════════════════════════════════════════════════"

# ── 1. 探测 / 确认 server IP ─────────────────────────────
# 10/28: 单机模式 (中央和客户端在同一台机器) 不探测, 直接用 127.0.0.1。证书本来就带 127.0.0.1,
# 容器之间验 token 走 compose 内网 (CATFISH_OIDC_JWKS_URI), 不回连这个地址。
if [ "$LOCAL_ONLY" = "1" ] && [ -z "$SERVER_IP" ]; then
    SERVER_IP=127.0.0.1
fi
if [ -z "$SERVER_IP" ]; then
    # 探测: 取第一条非 loopback / 非 docker 的 IPv4
    # ⚠ 结尾那个 `|| true` 不是装饰。
    #
    # grep 没匹配到任何东西时返回 1, 而 `set -euo pipefail` 会让整条管道的
    # 失败**直接杀掉脚本** —— 于是下面那句"无法自动探测 server IP"的提示,
    # 恰恰在它该出现的那种情况下永远打不出来, 现场看到的是脚本印完标题
    # 就没声了。
    #
    # 9/22 实测确认 (WSL 里 hostname -I 返回 172.29.x.x, 被下面的排除规则
    # 全部滤掉 → grep 返回 1 → 静默退出, 一个字都不打)。
    SERVER_IP=$(hostname -I 2>/dev/null | tr ' ' '\n' | \
        grep -vE '^(127\.|172\.1[7-9]\.|172\.2[0-9]\.|172\.3[0-1]\.|169\.254\.)' | \
        head -1 || true)
    if [ -z "$SERVER_IP" ]; then
        echo "❌ 无法自动探测 server IP"
        echo ""
        # WSL 要单独说。WSL2 虚拟机的 IP 通常落在 172.16-172.31, 正好被上面
        # 那条"排除 Docker NAT 网段"的规则滤掉 —— 但**就算探到也是错的**:
        # Docker Desktop 把端口发布在 Windows 宿主机上, 员工连的是 Windows
        # 的局域网 IP, 不是 WSL 虚拟机的。填了 WSL 的 IP 会装完就绿, 然后
        # 除了这台机器谁也连不上。
        if grep -qiE 'microsoft|wsl' /proc/sys/kernel/osrelease 2>/dev/null; then
            echo "   检测到这里是 WSL。"
            echo ""
            echo "   ⚠ WSL 虚拟机自己的 IP **不能**用 —— Docker Desktop 把端口发布在"
            echo "     Windows 宿主机上, 员工要连的是 Windows 那边的局域网 IP。"
            echo "     填了 WSL 的 IP, 装完会全绿, 但除了这台机器谁也访问不了。"
            echo ""
            echo "   取 Windows 侧的局域网 IP (在 WSL 里就能跑):"
            echo "       ipconfig.exe | grep -A4 -iE 'ethernet|wi-?fi' | grep -i 'IPv4'"
            echo ""
            echo "   然后:"
            echo "       SERVER_IP=<上面那个 IP> bash setup.sh"
        else
            echo "   请显式指定 (注意写在命令前面):"
            echo "       SERVER_IP=192.168.x.x bash setup.sh"
            echo ""
            echo "   本机有哪些地址:"
            (hostname -I 2>/dev/null | tr ' ' '\n' | grep -v '^$' | sed 's/^/       /') || true
        fi
        echo ""
        exit 1
    fi
    echo "→ 自动探测 server IP: $SERVER_IP"
    read -rp "  确认? (y/n · 回车 = y): " confirm
    if [ "${confirm:-y}" != "y" ] && [ "${confirm:-y}" != "Y" ]; then
        echo "  请显式指定: SERVER_IP=192.168.x.x bash setup.sh"
        exit 1
    fi
else
    echo "→ 使用指定 IP: $SERVER_IP"
fi
# 10/22: 填 127.0.0.1 证书和登录地址都签给它, 员工电脑上 127.0.0.1 是员工自己的电脑, 全连不上
# 单机模式明确要的就是这个, 只放行 127.x (0.0.0.0 / 169.254 / localhost 单机也不对)
case "$SERVER_IP" in
    127.*)
        if [ "$LOCAL_ONLY" = "1" ]; then
            echo "⚠ 单机模式: 只有这台机器自己能用 (客户端也要装在这台), 别的电脑连不上"
        else
            echo "❌ SERVER_IP=$SERVER_IP 只有这台机器自己能访问, 员工电脑连不上"
            echo "   填服务器的局域网 IP (ip -4 addr / hostname -I 能看到), 例: SERVER_IP=192.168.1.20"
            echo "   或者不写 SERVER_IP, 脚本会自动探测并让你确认"
            echo "   真的只在这台机器上用 (客户端也装在这台): LOCAL_ONLY=1 bash setup.sh"
            exit 1
        fi ;;
    0.0.0.0|169.254.*|localhost)
        echo "❌ SERVER_IP=$SERVER_IP 不能用: 填服务器的局域网 IP, 例: SERVER_IP=192.168.1.20"
        echo "   只在这台机器上用的话: LOCAL_ONLY=1 bash setup.sh (自动用 127.0.0.1)"
        exit 1 ;;
esac

# ── 2.pre · 先装 image, 再写任何配置 ───────────────────────
#
# 9/22 从「步骤 4」挪到这里。两个原因:
#
#  1. 缺镜像应该在**写任何配置之前**就报。原来的顺序是先生成 .env、
#     users.yaml、证书, 走到第 4 步才发现 tar 不在 —— 现场看到的是
#     "装到一半停了", 得先搞清楚哪些文件已经被改过才敢重来。
#
#  2. 镜像 load 完之后, 后面生成密钥就能借容器里的 python 干活, 不再
#     依赖宿主机有没有 openssl / /dev/urandom。这是 Windows 能照着装的
#     前提 —— 见下面 rand_hex 那段。
#
# REGEN_ENV_ONLY=1 只重写 .env, 不该为此等几分钟 load, 所以跳过。
if [ "$REGEN_ENV_ONLY" = "1" ]; then
    echo "→ REGEN_ENV_ONLY=1 · 跳过 image load"
else
    # ── 3.9 · 备份 (12/29) ─────────────────────────────────
    # 备份设置先核对 (写错了在动任何东西之前就停); 已经装过的, 升级 / 重跑前先整套备一份 ——
    # 这时用的还是正在跑的旧容器, 新镜像还没装。restore.sh 调过来时它自己已经备过了。
    if [ -n "$BACKUP_DIR$BACKUP_KEEP" ]; then
        _ba=(); [ -n "$BACKUP_DIR" ] && _ba+=(--dir "$BACKUP_DIR"); [ -n "$BACKUP_KEEP" ] && _ba+=(--keep "$BACKUP_KEEP")
        bash "$SCRIPT_DIR/backup.sh" "${_ba[@]}" || exit 1
    fi
    if [ "${CATFISH_IN_RESTORE:-0}" != "1" ] && [ -f "$SCRIPT_DIR/.env" ] && docker inspect catfish-postgres >/dev/null 2>&1; then
        if [ "${SKIP_BACKUP:-0}" = "1" ]; then
            echo "→ SKIP_BACKUP=1 · 升级前不备份"
        else
            echo "→ 先把现在的整套数据备一份, 再动"
            if ! bash "$SCRIPT_DIR/backup.sh" --tag before-upgrade; then
                echo ""
                echo "❌ 没备成 (原因见上), 停在这里 —— 正在跑的服务没动。"
                echo "   修好再重跑; 确定不备份也要继续: 命令前面加 SKIP_BACKUP=1"
                exit 1
            fi
        fi
    fi

    # ── 4. 装 image tar (若指定 / 若 images/ 里有) ──────────
    # 11/08 林舟「每次升级都会因为 images 下面还有老的 gz 残留出错」: 新包解压到旧目录上, images/ 里
    # 同时躺着 1106 / 1107 / 1108 几个包。原来 `ls images/*.tar.gz | head -1` 按文件名挑第一个 = 日期最旧的,
    # 装进去的是旧镜像, 后面「本地缺 image」报错。挑法见 pick_image_tar; 装好核对过后把别的旧包删掉 (4.6)。

    # IMAGE_TAR 未传 · 自动探 images/*.tar.gz.
    # 用户命令 `\ ` 续行错时 · IMAGE_TAR 没进 env · 老版直接 skip load · 后面 docker
    # compose up 去 docker.io pull · 内网挂. 现在自动探 · 兜底更稳.
    if [ -z "$IMAGE_TAR" ]; then
        AUTO_TAR=$(pick_image_tar "$SCRIPT_DIR")
        if [ -n "$AUTO_TAR" ]; then
            echo "→ 自动发现 image tar: $(basename "$AUTO_TAR") (IMAGE_TAR 未传 · 兜底)"
            IMAGE_TAR="$AUTO_TAR"
        fi
    fi

    if [ -n "$IMAGE_TAR" ]; then
        if [ ! -f "$IMAGE_TAR" ]; then
            echo "❌ IMAGE_TAR=$IMAGE_TAR 找不到"
            exit 1
        fi
        # ── 无条件 load ─────────────────
        #
        # 老逻辑: `docker image inspect catfish-gateway:<tag>` 成功就 skip load.
        # 判据只看**tag 在不在**, 不看是不是同一个镜像 —— 而升级场景恰恰是
        # "新 image tar + 完全相同的 tag". 结果:
        #   IT 拿新包重装 → 脚本 skip load → 跑的还是旧镜像 → 一路绿灯装完.
        #
        # 实测: 测试机 down -v + 删目录后用新包重装, 6 个 image ID 跟
        # 三小时前那批一模一样, 新构建的修复一个都没进去, 而 verify 全绿.
        # 这种"假绿灯"比报错危险得多 —— 报错至少会叫住人.
        #
        # 改成无条件 load. load 本身是幂等的 (层已存在就秒过), 代价是重装时多等
        # 几分钟解压校验; 拿几分钟换"包里是什么就跑什么", 值.
        # 真要跳过 (比如同一天反复调 .env), 显式 SKIP_IMAGE_LOAD=1.
        if [ "${SKIP_IMAGE_LOAD:-0}" = "1" ]; then
            echo "→ SKIP_IMAGE_LOAD=1 · 跳过 load"
            echo "  ⚠ 本地镜像可能不是包里那份 · 只在明确知道两者一致时才用这个开关"
        else
            echo "→ load image tar: $IMAGE_TAR (~5-15 min)"
            BEFORE_IDS=$(docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' 2>/dev/null \
                         | grep -E '^catfish' | sort || true)
            if [[ "$IMAGE_TAR" =~ \.gz$ ]]; then
                gunzip -c "$IMAGE_TAR" | docker load
            else
                docker load < "$IMAGE_TAR"
            fi
            echo "  ✓ 装完"

            # 把 load 前后的 image ID 差异打出来 —— 让"到底换没换"这件事可见,
            # 不用 IT 自己去比对.
            AFTER_IDS=$(docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' 2>/dev/null \
                        | grep -E '^catfish' | sort || true)
            if [ "$BEFORE_IDS" = "$AFTER_IDS" ]; then
                echo "  · image ID 无变化 (本地原本就是包里这份)"
            else
                echo "  · image ID 有更新:"
                diff <(echo "$BEFORE_IDS") <(echo "$AFTER_IDS") \
                    | grep -E '^[<>]' | sed 's/^</      旧 /; s/^>/      新 /' || true
            fi
        fi
        echo "  现有 image:"
        docker images | grep -E "catfish|postgres:16-alpine" | sed 's/^/    /'
    fi

    # ── 4.5 · verify 关键 image 本地存 (fail loud · 别让 docker compose 去 pull 挂) ──
    MISSING_IMG=""
    # 清单从 compose 读 (含 postgres:16-alpine), 不再手抄。
    for img in $(compose_images); do
        if ! docker image inspect "$img" >/dev/null 2>&1; then
            MISSING_IMG="$MISSING_IMG $img"
        fi
    done
    if [ -n "$MISSING_IMG" ]; then
        echo ""
        echo "❌ 本地缺 image ·$MISSING_IMG"
        echo "   fix · 指定 IMAGE_TAR 或放 tar 到 images/ 目录:"
        echo "     IMAGE_TAR=./images/catfish-poc-central-<arch>-<date>.tar.gz bash setup.sh"
        echo "   (内网机不能连 docker.io · 必须本地 load)"
        exit 1
    fi

    # ── 4.6 · 镜像核对过了: images/ 里别的旧镜像包删掉 (11/08) ──
    # 新包解压到旧目录上会留下以前的包 (每个约 1G), 下次自动挑又可能挑错。只删我们自己命名的
    # catfish-poc-central-*.tar.gz, 这次装的那个留着; 别的文件不碰。
    if [ -n "$IMAGE_TAR" ] && [ "${SKIP_IMAGE_LOAD:-0}" != "1" ]; then
        KEEP_TAR="$(cd "$(dirname "$IMAGE_TAR")" && pwd)/$(basename "$IMAGE_TAR")"
        for old in "$SCRIPT_DIR/images/"catfish-poc-central-*.tar.gz; do
            [ -f "$old" ] || continue
            [ "$(cd "$(dirname "$old")" && pwd)/$(basename "$old")" = "$KEEP_TAR" ] && continue
            size=$(du -h "$old" 2>/dev/null | cut -f1)
            if rm -f "$old"; then echo "→ 删掉旧镜像包 $(basename "$old") (${size:-?}, 这次装的是 $(basename "$IMAGE_TAR"))"; fi
        done
    fi

fi

# ── 对外地址 —— 后面端口检查和验证都要用 ──────────────────
#
# ⚠ 这几行必须跟 tools/envgen.py 里那段**算法一致**。写两遍是因为:
#   envgen 要把它们写进 .env, 而这个脚本后面要拿它们去探健康。
#   (给 envgen 加一个"把算好的值吐回来"的出口也行, 但那样每个 wrapper
#    都要解析它的输出 —— 反而多一处会跑偏的地方。)
#
# HTTP 和 HTTPS 下 issuer 和前端**不是同一个地址**:
#   HTTPS: 443 由 web 容器自己扛, 两者同一个入口
#   HTTP:  identity 和 web 各暴露各的端口 (8998 / 5173)
# 9/22 重构时一度把 HTTP 模式也写成同一个地址, HTTPS 路径看不出来,
# 而当时的回归测试全是 HTTPS。现在两种模式都有测试。
HTTPS_PORT="${CATFISH_HTTPS_PORT:-443}"
if [ "$ENABLE_HTTPS" = "1" ]; then
    if [ "$HTTPS_PORT" = "443" ]; then
        ISSUER_URL="https://$SERVER_IP"
    else
        ISSUER_URL="https://$SERVER_IP:$HTTPS_PORT"
    fi
    WEB_URL="$ISSUER_URL"
else
    ISSUER_URL="http://$SERVER_IP:8998"
    WEB_URL="http://$SERVER_IP:5173"
fi

# ── 2. 生成 / 升级 .env ───────────────────────────────────
#
# 9/22: 这里原来是 235 行 bash —— 捞旧密钥、备份、cp 模板、写回、判空生成、
# 刷派生配置。整段搬进 tools/envgen.py, **setup.ps1 调的是同一个文件**。
#
# 为什么不把它翻译一份 PowerShell: 这段代码的价值全在几条不变量上, 而每条
# 都是踩出来的 ——
#
#   · 先捞旧值再覆盖 (8/1 和 8/4 各踩一次: 保护逻辑写在 cp 之后, 于是
#     "已有值·保持不变"那个分支**重跑时永远走不到")
#   · PG_PASSWORD 换了 → 连不上已有的库, 四个服务全挂, 报错只在容器日志里
#   · CATFISH_SECRET_KEY 换了 → 服务照常起, 但库里所有供应商 API key 全部
#     解不开, 且旧密文无法恢复
#
# 两份实现里漏掉任何一条, 症状都是"装完看起来正常"。所以只留一份。
#
# 跑法: 优先容器 (镜像在 2.pre 已 load, 宿主机不用装 python), 宿主机有
# python3 时直接跑 —— test_setup_env.sh 走的是后一条, CI 里不需要 docker。
TOOL_WORK=/work
docker image inspect "$IDENTITY_IMAGE" >/dev/null 2>&1 || TOOL_WORK="$SCRIPT_DIR"
run_tool() {   # $1 = tools/ 下的脚本, 其余 = 它的参数 (装机目录写 "$TOOL_WORK")
    local _t="$1"; shift
    if [ "$TOOL_WORK" = "/work" ]; then
        docker run --rm \
            --user "$(id -u):$(id -g)" \
            -v "$SCRIPT_DIR:/work" \
            -v "$SCRIPT_DIR/tools:/tools:ro" \
            "$IDENTITY_IMAGE" \
            python3 "/tools/$_t" "$@"
    elif command -v python3 >/dev/null 2>&1; then
        echo "  ⓘ 镜像还没 load, 用宿主机的 python3 跑 $_t" >&2
        python3 "$SCRIPT_DIR/tools/$_t" "$@"
    else
        echo "❌ 既没有 load 好的 catfish-identity 镜像, 宿主机也没有 python3。"
        echo "   .env 生成需要其中之一。正常装机路径会先 load 镜像 (见 2.pre),"
        echo "   所以走到这里多半是 image tar 没放进 images/ 目录。"
        return 1
    fi
}

# >>> ask_people (test_sizing.py 直接取这一段来测)
# ── 大概多少人用 (12/29) ──────────────────────────────────
# 只有**新装 + 有人坐在终端前 + 没写 PEOPLE / DEPLOY_MODE** 才问, 就这一个问题。
# 先把算出来的结果给人看, 回车确认, 或者换个人数重新算。单机模式不用问, 就是试用。
if [ ! -f .env ] && [ "$REGEN_ENV_ONLY" != "1" ] && [ "$LOCAL_ONLY" != "1" ] \
    && [ -z "$PEOPLE$DEPLOY_MODE" ] && [ -t 0 ]; then
    echo ""
    read -rp "→ 大概多少人用? (写个数字, 例如 300 · 回车 = 200): " PEOPLE || true
    PEOPLE="${PEOPLE:-200}"
    while :; do
        _rc=0
        run_tool sizing.py --people "$PEOPLE" --mode "$DEPLOY_MODE" --local-only "$LOCAL_ONLY" || _rc=$?
        case "$_rc" in
            0) _ask="  回车 = 就这样装 · 换个人数直接写数字 · n = 先不装: " ;;
            3) _ask="  回车 = 仍然装在这台 · 换个人数直接写数字 · n = 先不装: " ;;
            *) _ask="  重新写一个人数 (n = 先不装): " ;;
        esac
        _ans=""
        read -rp "$_ask" _ans || true
        case "$_ans" in
            n|N) echo "  没有改动任何配置, 准备好再跑一次 setup.sh"; exit 1 ;;
            "")  if [ "$_rc" = 0 ] || [ "$_rc" = 3 ]; then break; else PEOPLE=200; fi ;;
            *)   PEOPLE="$_ans" ;;
        esac
    done
fi
# <<< ask_people

ENVGEN_ARGS=(
    --server-ip "$SERVER_IP"
    --https "$ENABLE_HTTPS"
    --https-port "${CATFISH_HTTPS_PORT:-443}"
    --upgrade "$UPGRADE"
    --gateway-workers "${GATEWAY_WORKERS:-}"
    --identity-workers "${IDENTITY_WORKERS:-}"
    --identity-url "${CATFISH_IDENTITY_URL:-}"
    --public-host "$PUBLIC_HOST"
    --people "$PEOPLE"
    --mode "$DEPLOY_MODE"
)

# 正在跑的 catfish 容器属于哪个 compose 项目 —— 升级时新容器必须接上它的卷。
# 9/23 现场: 包目录改名后 compose 当成新项目, 新建了 5 个空卷 (见 envgen 里那段)。
# 判断在 envgen 里, 这边只负责把标签读出来。
EXISTING_PROJECT=$(docker inspect catfish-postgres \
    --format '{{ index .Config.Labels "com.docker.compose.project" }}' 2>/dev/null || true)
ENVGEN_ARGS+=(--project-name "${EXISTING_PROJECT:-}")

# 既有 pgdata 卷 —— 查卷要 docker, 所以在这边查; **判断**在 envgen 里,
# 免得两个平台各写一遍"有卷但没密码该怎么办"。
# 有现成项目名就只认它的卷; 没有才退回"任何 _pgdata" (老包装的、容器已停的情况)。
if [ -n "${EXISTING_PROJECT:-}" ]; then
    PG_VOL=$(docker volume ls -q 2>/dev/null | grep -Fx "${EXISTING_PROJECT}_pgdata" || true)
else
    PG_VOL=$(docker volume ls -q 2>/dev/null | grep -E '_pgdata$' | head -1 || true)
fi
[ -n "$PG_VOL" ] && ENVGEN_ARGS+=(--pg-volume "$PG_VOL")

run_tool envgen.py --dir "$TOOL_WORK" "${ENVGEN_ARGS[@]}"

# .env 里的项目名导出给后面所有 docker compose 调用。compose 自己也会读 .env,
# 但显式导出一遍: 这样"用哪套卷"这个决定只有一个来源, 不依赖 compose 的读法。
COMPOSE_PROJECT_NAME=$(grep -E '^COMPOSE_PROJECT_NAME=' .env | head -1 | cut -d= -f2- || true)
[ -n "$COMPOSE_PROJECT_NAME" ] || { echo "❌ .env 里没有 COMPOSE_PROJECT_NAME (envgen 应该写了)"; exit 1; }
export COMPOSE_PROJECT_NAME

# 11/08 对外地址 (域名 / 公网映射) —— envgen 校验 + 规范化过的, 以 .env 为准 (PUBLIC_HOST 没传时是沿用的)
PUBLIC_HOSTS=$(grep -E '^CATFISH_PUBLIC_HOSTS=' .env | head -1 | cut -d= -f2- || true)
# 有字母 = 有域名 (纯数字点 = 公网 IP)。正式证书只管域名。
PUBLIC_HAS_DOMAIN=0
case "$PUBLIC_HOSTS" in *[a-z]*) PUBLIC_HAS_DOMAIN=1 ;; esac

# 每行 "主机 对外端口 地址" (地址 = https://主机[:端口], 443 不写)。端口没写 = 跟内部 HTTPS 端口一样。
public_entries() {
    [ -n "$PUBLIC_HOSTS" ] || return 0
    local _e _h _p
    local IFS=','
    for _e in $PUBLIC_HOSTS; do
        [ -n "$_e" ] || continue
        _h="${_e%%:*}"; _p="$HTTPS_PORT"
        case "$_e" in *:*) _p="${_e##*:}" ;; esac
        if [ "$_p" = "443" ]; then echo "$_h $_p https://$_h"; else echo "$_h $_p https://$_h:$_p"; fi
    done
}

# ── 若只重生 .env · 到此为止 ───────────────────────────
if [ "$REGEN_ENV_ONLY" = "1" ]; then
    echo ""
    [ -n "$TLS_CERT" ] && echo "  ⓘ REGEN_ENV_ONLY=1 不处理 TLS_CERT / TLS_KEY (证书要装机时校验、拷贝), 完整跑一次 setup.sh"
    echo "✓ .env 已重生 · REGEN_ENV_ONLY=1 模式退出"
    echo "  下一步 · 重启涉及服务:"
    echo "    docker compose up -d --force-recreate identity gateway web"
    exit 0
fi

# ── 2.5 · identity 的 users.yaml / clients.yaml ───────────
#
# 9/22 搬进 tools/seedgen.py, setup.ps1 调同一个文件。原来这里是两段 bash,
# 其中 users.yaml 那段还带一个硬编码的 bcrypt hash 兜底 —— 镜像没 load 时
# 用它, 并把密码强制回 catfish_2026。那个兜底现在不需要了: 2.pre 已经保证
# 镜像在位, 走不到"没镜像"的情况; 而留着一个所有客户共用的 hash 本身就是
# 个隐患。
ADMIN_PW="${ADMIN_PASSWORD:-catfish_2026}"
if ! docker run --rm \
        --user "$(id -u):$(id -g)" \
        -v "$SCRIPT_DIR:/work" \
        -v "$SCRIPT_DIR/tools:/tools:ro" \
        "$IDENTITY_IMAGE" \
        python3 /tools/seedgen.py --dir /work --admin-password "$ADMIN_PW"; then
    echo "❌ identity 种子配置生成失败 (详情见上)"
    exit 1
fi

# 10/20: root 跑 setup 时, 上面生成的 users.yaml 等属主是 root、权限 600 (含密码 hash, 故意不放开读),
# 而 identity / gateway 容器以 catfish (uid 1000) 读挂载进去的 config —— 读不了就起不来。
# 普通 Ubuntu 上第一个用户恰好是 uid 1000, 所以非 root 装一直正常; root 装 (含 Windows 的 WSL2 路径) 必现。
# 跟下面 components/ 同一个处理: root 跑就把容器要读的两个 config 目录交给 uid 1000。
if [ "$(id -u)" = "0" ]; then
  chown -R 1000:1000 identity-server/config llm-gateway/config
elif [ "$(id -u)" != "1000" ]; then
  echo "  ⚠ 当前用户 uid=$(id -u) 不是 1000: identity / gateway 容器 (uid 1000) 可能读不了 config 里 600 的文件;"
  echo "    用 root 跑一次: chown -R 1000:1000 $(pwd)/identity-server/config $(pwd)/llm-gateway/config"
fi

# 12/29: 私钥和密码 hash 本来就是 600, 但 11 月前后的 Windows WSL2 升级会把装机目录整个放开读 —— 收回来
for _f in certs/ca-key.pem certs/key.pem certs/official/privkey.pem identity-server/config/users.yaml; do
    [ -f "$_f" ] && { chmod 600 "$_f" 2>/dev/null || echo "  ⚠ $_f 权限收不紧 (属主不是 $(id -un))"; }
done

# ── 3. HTTPS 自签 cert (若 ENABLE_HTTPS=1) ────────────────
#
# 9/22: 原来这里是 130 行 openssl 命令 (建 CA、签 CSR、拼 fullchain、再用
# openssl x509/verify 做三项自检)。整段搬进 tools/certgen.py, 跑在 identity
# 镜像里。
#
# 为什么搬:
#
#   · Windows 没有 openssl —— 这是中央端一直没法在 Windows 上照着装的原因之一。
#     certgen.py 用的是 identity 的直接依赖 cryptography, 一定在镜像里,
#     三个平台调用方式一模一样 (setup.ps1 里是同一行)。
#   · openssl < 1.1.1 不支持 -addext, 现场撞到过; 新写法没有这个变量。
#   · "要不要重签" 的判断 (SAN 对不对 / 快到期没有 / CA 存不存在) 原来散在
#     shell 的 if 里, 现在跟生成逻辑待在一起, 不用在两种语言里各写一遍。
#
# 证书体系没变: CA 十年只建一次 (重建会让员工机器上已装的 ca.pem 全失效),
# 服务器证书 397 天 (Apple 的上限是 398, 超了连装进信任库都会被拒)。
# 自检也没少 —— certgen.py 写完会**独立回读**核对签发关系、SAN、fullchain 顺序。
#
# Docker 会自己造 certs 目录 (Linux 上属主 root), 留下野目录. 先建好省事.
# HTTP 模式下目录是空的, web 容器的 41-catfish-ssl.sh 检测不到证书会降级只跑 :80.
mkdir -p certs
# 10/1: 组件分发目录 (web 容器只读挂载到 /components/, 见 compose web.volumes)。
# 同上, 让 Docker 自己造的话 Linux 上属主是 root, IT 往里拷组件包还得 sudo。
mkdir -p components
# 10/3: 门户上传组件包时 gateway 容器 (uid 1000) 要能写这个目录。root 跑 setup 时目录属主是 root,
# 不改的话上传报"组件目录不可写"。
if [ "$(id -u)" = "0" ]; then
  chown 1000:1000 components
elif [ "$(id -u)" != "1000" ]; then
  echo "  ⚠ components/ 属主不是 uid 1000, 门户上传组件包会失败; 用 root 跑: chown 1000:1000 $(pwd)/components"
fi
# ── 3a. 正式证书 (11/08, 域名用) ───────────────────────────
# 先于 certgen: certgen 收尾写 cert-info.json (门户「服务状态」的证书到期), 要把正式证书也算进去。
# 新给的 TLS_CERT: 校验通过才拷进 certs/official/, 不过就停 (什么都没改)。
# 没给但 certs/official/ 里已经有 (以前装的): 按现在的域名再核对一遍 —— 换了域名而证书没覆盖,
#   nginx 会把那张证书发给新域名, 浏览器报错; 停下来说清楚。过期只提醒 (停下装机修不好它)。
# renew-cert.sh 永远不碰 certs/official/。
run_certcheck() {   # $1 $2 = 宿主机上的证书 / 私钥; 其余 = certcheck 的参数
    local _c="$1" _k="$2"; shift 2
    docker run --rm \
        --user "$(id -u):$(id -g)" \
        -v "$_c:/in/fullchain.pem:ro" \
        -v "$_k:/in/privkey.pem:ro" \
        -v "$SCRIPT_DIR/certs:/certs" \
        -v "$SCRIPT_DIR/tools:/tools:ro" \
        "$IDENTITY_IMAGE" \
        python3 /tools/certcheck.py --cert /in/fullchain.pem --key /in/privkey.pem \
            --public-hosts "$PUBLIC_HOSTS" "$@"
}
if [ -n "$TLS_CERT" ]; then
    if [ "$ENABLE_HTTPS" != "1" ]; then
        echo "❌ 给了 TLS_CERT 但没开 HTTPS —— 去掉 ENABLE_HTTPS=0 重跑"
        exit 1
    fi
    echo "→ 正式证书: 校验 $TLS_CERT"
    if ! run_certcheck "$TLS_CERT" "$TLS_KEY" --out /certs; then
        echo "❌ 正式证书没装上 (原因见上), 装机停在这里 —— 正在跑的服务没动"
        exit 1
    fi
elif [ "$ENABLE_HTTPS" = "1" ] && [ -s certs/official/fullchain.pem ] && [ -s certs/official/privkey.pem ]; then
    if [ "$PUBLIC_HAS_DOMAIN" = "1" ]; then
        echo "→ 正式证书: 沿用 certs/official/ (核对跟现在的域名对得上)"
        if ! run_certcheck "$SCRIPT_DIR/certs/official/fullchain.pem" "$SCRIPT_DIR/certs/official/privkey.pem" --existing; then
            exit 1
        fi
    else
        echo "  ⓘ certs/official/ 里有正式证书, 但现在没配域名 (PUBLIC_HOST) —— 不启用。不要了可以删掉这个目录"
    fi
fi

if [ "$ENABLE_HTTPS" = "1" ]; then
    echo "→ 证书 (SAN 含 $SERVER_IP${PUBLIC_HOSTS:+ + $PUBLIC_HOSTS})"
    # --user: 让产物属主是当前用户, 否则 Linux 上会变成镜像里的 uid 1000,
    # 下次非 root 的运维想动 certs/ 会 permission denied。
    # Windows/macOS 的 Docker Desktop 自己处理属主, 那边不传这个参数 (见 setup.ps1)。
    if ! docker run --rm \
            --user "$(id -u):$(id -g)" \
            -v "$SCRIPT_DIR/certs:/certs" \
            -v "$SCRIPT_DIR/tools:/tools:ro" \
            "$IDENTITY_IMAGE" \
            python3 /tools/certgen.py --ip "$SERVER_IP" --out /certs --public-hosts "$PUBLIC_HOSTS"; then
        echo "❌ 证书生成失败 (详情见上)"
        exit 1
    fi
fi

# ── 5. docker compose up ──────────────────────────────
# 用 --force-recreate 强重建 container · 让新 .env
# 里的 GATEWAY_WORKERS / CATFISH_OIDC_ISSUER / CATFISH_IDENTITY_CORS_ORIGINS 立即生效.
# `docker compose up -d` 不加 --force-recreate 时 · 若 container 已存 · 只 restart ·
# env 是创 container 时读的 · 老值不换 · IT 反复怀疑 "为啥 workers 还是 4 / CORS 还挂".
#
# nginx 服务已从 compose 删除, 443 收进 web 容器自己扛,
# 所以这里不再需要按模式挑服务, 一律全量起.
# HTTPS 与否由 web 段的 CATFISH_ENABLE_HTTPS env 控制 (下面 export).
#
# 443 端口映射挪进 docker-compose.https.yml.
# 起初写死在主 compose 里 → HTTP 模式也去抢宿主机 443 → 测试机上 443 被占,
# web 容器直接起不来 (bind: address already in use), 连累 HTTP 模式一起挂.
# Compose 没有条件 ports 语法, 用 override 文件叠加是标准解法.
COMPOSE_FILES=(-f docker-compose.yml)
if [ "$ENABLE_HTTPS" = "1" ]; then
    COMPOSE_FILES+=(-f docker-compose.https.yml)
    # 起之前先探一下端口, 免得等到 compose 报底层 bind 错误才知道.
    #
    # v2: 第一版只查"端口有没有人听", 结果**把我们
    # 自己正在跑的 web 容器也当成占用者拦下来了** —— 服务运行中重跑 setup.sh
    # (正常的升级/换证书路径) 必被自己误拦. 而那种情况恰恰不用拦:
    # `docker compose up --force-recreate` 本来就会先释放旧容器的端口再重绑.
    #
    # 所以先问 Docker "443 是不是我们自己的 catfish-web 在发布", 是则放行;
    # 只有**别人**占着才 fail-loud.
    if command -v ss >/dev/null 2>&1 && ss -tln 2>/dev/null | grep -qE ":$HTTPS_PORT\b"; then
        OURS=$(docker ps --filter "name=catfish-web" --format '{{.Ports}}' 2>/dev/null \
               | grep -c ":${HTTPS_PORT}->" || true)
        if [ "$OURS" -ge 1 ]; then
            echo "→ $HTTPS_PORT 由现有 catfish-web 容器占用 · force-recreate 会自动接管"
        else
            echo ""
            echo "❌ 宿主机 $HTTPS_PORT 端口已被**其它程序**占用 · web 容器会起不来"
            echo "   查是谁占着:  sudo ss -tlnp | grep ':$HTTPS_PORT'"
            echo "   二选一:"
            echo "     A. 停掉占用方 (若是不需要的 nginx/apache):"
            echo "          sudo systemctl stop nginx    # 或 apache2, 按上面查到的"
            echo "     B. 换端口重跑 (员工则访问 https://$SERVER_IP:8443):"
            echo "          CATFISH_HTTPS_PORT=8443 ENABLE_HTTPS=1 SERVER_IP=$SERVER_IP bash setup.sh"
            echo ""
            exit 1
        fi
    fi

    # 11/08 林舟「80 端口也做个跳转到 HTTPS」: 员工敲 IP 走 80, 原来没映射看着像服务挂了。
    # 80 常被别的程序占着 —— 被**别人**占就不开跳转、说一句, 不拦装机 (跳转是方便, 不值得让门户起不来);
    # 我们自己的 web 占着 (重跑 / 升级) 照常接管。.env 里 CATFISH_HTTP_REDIRECT_PORT 可改端口, =0 不要跳转。
    REDIRECT_PORT="${CATFISH_HTTP_REDIRECT_PORT:-$(grep -E '^CATFISH_HTTP_REDIRECT_PORT=' .env 2>/dev/null | tail -1 | cut -d= -f2 || true)}"
    REDIRECT_PORT="${REDIRECT_PORT:-80}"
    REDIRECT_ON=0
    if [ "$REDIRECT_PORT" = "0" ]; then
        echo "→ CATFISH_HTTP_REDIRECT_PORT=0 · 不做 http → https 跳转"
    elif command -v ss >/dev/null 2>&1 && ss -tln 2>/dev/null | grep -qE ":$REDIRECT_PORT\b" \
         && [ "$(docker ps --filter "name=catfish-web" --format '{{.Ports}}' 2>/dev/null | grep -c ":${REDIRECT_PORT}->" || true)" -lt 1 ]; then
        echo "→ 宿主机 $REDIRECT_PORT 端口被别的程序占着 · 不做 http → https 跳转 (门户照常, 员工用 https://$SERVER_IP 打开)"
        echo "  要跳转: 停掉占用方 (sudo ss -tlnp | grep ':$REDIRECT_PORT' 看是谁) 后重跑, 或 .env 里 CATFISH_HTTP_REDIRECT_PORT=其它端口"
    else
        COMPOSE_FILES+=(-f docker-compose.http-redirect.yml)
        export CATFISH_HTTP_REDIRECT_PORT="$REDIRECT_PORT"
        REDIRECT_ON=1
    fi
fi

echo ""
echo "→ docker compose up --force-recreate ..."
if ! docker compose "${COMPOSE_FILES[@]}" up -d --force-recreate; then
    # 12/29: 各服务等 db-init 建好数据库账号才起; 它失败时 compose 只说一句 didn't complete, 原因在它的日志里
    echo ""; echo "❌ 没起来。数据库账号那一步 (catfish-db-init) 的输出:"
    docker logs --tail 20 catfish-db-init 2>&1 | sed 's/^/    /' || true
    exit 1
fi

# ── 6. verify ─────────────────────────────────────────
echo ""
# 屏幕上就是 "identity discovery: _" 光标停着 —— 当时误以为
# 脚本在等他输入什么东西. 加超时后失败几秒内就明确报错.
CURL_T=(--connect-timeout 3 --max-time 8)
# HTTPS 模式走自签证书, curl 默认会拒 —— 加 -k 跳过校验.
# 这里只验"服务通不通", 证书信任是员工浏览器侧的事.
[ "$ENABLE_HTTPS" = "1" ] && CURL_T+=(-k)

# ── 等服务就绪 ─────────────────────────
#
# 老写法是 `sleep 30` 然后一次性 curl. 实测在 8 GB / 无外网的机器上,
# gateway 要先撞一次 LiteLLM cost map 拉取超时才继续启动, 30 秒根本不够 ——
# 于是脚本把"还没起来"报成"❌ 挂", 服务其实几十秒后自己就好了.
#
# 假警报比不报还糟: 客户 IT 被训练成看见红字就忽略, 真出事时也不当回事.
# 改成轮询, 就绪即返回, 超时才报错并给出实际等了多久.
wait_ready() {
    local name="$1" url="$2" max="${3:-180}"
    local t=0
    printf "  等 %s 就绪 " "$name"
    while [ "$t" -lt "$max" ]; do
        if curl "${CURL_T[@]}" -sf "$url" > /dev/null 2>&1; then
            echo " ✓ ${t}s"
            return 0
        fi
        printf "."
        sleep 3
        t=$((t + 3))
    done
    echo " ✗ 超时 ${max}s"
    return 1
}

echo ""
wait_ready "identity" "$ISSUER_URL/.well-known/openid-configuration" 180 || true
wait_ready "gateway"  "http://$SERVER_IP:8999/healthz"                  180 || true
# 新装时表是服务刚建的, 「网关能看员工部门」这类授权要等表在了才给得上 —— 再跑一次
if ! docker start -a catfish-db-init | sed 's/^/  /'; then
    echo "  ❌ 数据库授权没做完 (原因见上) · 修好后重跑本脚本"
fi

echo ""
echo "── verify ──"

# ── curl 必须带超时 ──────────────────
# 早期版本的问题: 这四个 curl 都没有 --connect-timeout / --max-time. 服务没起来时
# curl 会一路等到系统默认 TCP 超时(可能几分钟); 而上面是 `echo -n` 不换行,

echo -n "  identity discovery: "
if curl "${CURL_T[@]}" -sf "$ISSUER_URL/.well-known/openid-configuration" -H "Origin: $WEB_URL" > /dev/null 2>&1; then
    curl "${CURL_T[@]}" -s "$ISSUER_URL/.well-known/openid-configuration" | grep -oE '"issuer":"[^"]+"' | head -1
else
    echo "❌ 挂 · 看 docker logs catfish-identity"
fi

echo -n "  gateway healthz:    "
if curl "${CURL_T[@]}" -sf "http://$SERVER_IP:8999/healthz" > /dev/null 2>&1; then
    echo "✓ 200"
else
    echo "❌ 挂 · 看 docker logs catfish-gateway"
fi

echo -n "  web /config.js:     "
if curl "${CURL_T[@]}" -sf "$WEB_URL/config.js" 2>/dev/null | grep -q "$SERVER_IP"; then
    echo "✓ oidcIssuer 含 $SERVER_IP"
else
    echo "⚠ 待查 · 看 docker exec catfish-web cat /usr/share/nginx/html/config.js"
fi

# ── gateway 到其它容器的反代 (P3.5.84 · 7/29 现场) ──────────────
#
# gateway 把这几类请求转发给同网内的别的容器. 它们的上游地址默认写的是
# 127.0.0.1 —— 开发机上四个服务同机, 这个默认恰好对; 容器里 127.0.0.1 是
# gateway 自己, 于是全部 502.
#
# 为什么必须单独验: 这条链路挂了**不影响登录、不影响聊天、门户照常打开**,
# 只有中央门户的「系统管理」页会显示 "不可达". 7/29 现场装完才被人点开发现,
# 而错误的默认值从第一版就在, 只是没人验过。
#
# 这里用 401 也算通: 没带 token 时上游返 401 说明**网络这一跳是通的**,
# 正是我们要验的那件事; 502 才是连不上。
echo -n "  内部服务反代:      "
PROXY_FAIL=""
for probe in "mcp:/v1/mcp/registry" "hub:/v1/hub/healthz" "wiki:/v1/wiki/healthz"; do
    name="${probe%%:*}"; path="${probe#*:}"
    code=$(curl "${CURL_T[@]}" -s -o /dev/null -w '%{http_code}' \
           "http://$SERVER_IP:8999$path" 2>/dev/null || echo 000)
    case "$code" in
        502|000) PROXY_FAIL="$PROXY_FAIL $name($code)" ;;
    esac
done
if [ -z "$PROXY_FAIL" ]; then
    echo "✓ mcp / hub / wiki 三跳都通"
else
    echo "❌ 连不上:$PROXY_FAIL"
    echo "     gateway 到这些容器的上游地址配错了 (多半还是 127.0.0.1)."
    echo "     查 llm-gateway/config/models.yaml 末尾的 mcp_registry /"
    echo "     skills_hub / wiki_hub 段, upstream_url 必须是 compose 服务名"
    echo "     (http://mcp-registry:8996 这种), 不能是 127.0.0.1."
fi

# HTTPS 模式下 OIDC 走 web 容器 443 的精确路径反代 —— 单独验一次,
# 因为这条链路(浏览器 → web:443 → identity:8998)跟上面直连 8998 不是一回事.
if [ "$ENABLE_HTTPS" = "1" ]; then
    echo -n "  HTTPS OIDC 反代:    "
    if curl "${CURL_T[@]}" -sf "https://$SERVER_IP/.well-known/openid-configuration" \
         | grep -q '"issuer"'; then
        echo "✓ https://$SERVER_IP/.well-known/openid-configuration 通"
    else
        echo "❌ 挂 · docker compose logs web | grep catfish-web-ssl"
    fi
    if [ "${REDIRECT_ON:-0}" = "1" ]; then
        echo -n "  http → https 跳转:  "
        GOT=$(curl "${CURL_T[@]}" -s -o /dev/null -w '%{http_code} %{redirect_url}' "http://$SERVER_IP:$REDIRECT_PORT/" 2>/dev/null || true)
        case "$GOT" in
            301\ https://*) echo "✓ http://$SERVER_IP$([ "$REDIRECT_PORT" = "80" ] || echo ":$REDIRECT_PORT") → ${GOT#301 }" ;;
            *) echo "⚠ 没跳 (得到「${GOT:-连不上}」) · docker compose logs web | grep catfish-web-ssl · 门户本身不受影响" ;;
        esac
    fi
fi

# ── 11/08 对外地址 (PUBLIC_HOST: 域名 / 公网映射) ─────────────────
# 在服务器上**模拟外面的请求**: 连的是本机 (--connect-to), 但 SNI / Host 跟外面打开时一模一样
# (公网映射换了端口的, Host 带对外端口)。所以 DNS 没配、端口映射没做, 这里也验得了 ——
# 验的是「请求真到了这台服务器, 它认不认这个地址」: issuer 对不对、给的哪张证书。
# 外面到这台服务器那一段 (DNS / 防火墙 / 映射) 服务器自己验不了, 下面打印要找网管做的事。
PUBLIC_TODO=""
if [ "$ENABLE_HTTPS" = "1" ] && [ -n "$PUBLIC_HOSTS" ]; then
    echo "  对外地址 (在服务器上模拟外面的请求, 不依赖 DNS / 映射):"
    HAS_OFFICIAL=0
    [ "$PUBLIC_HAS_DOMAIN" = "1" ] && [ -s certs/official/fullchain.pem ] && HAS_OFFICIAL=1
    while read -r h ep url; do
        [ -n "$h" ] || continue
        hosthdr="$h"; [ "$ep" = "443" ] || hosthdr="$h:$ep"
        # --noproxy: 服务器上设了 https_proxy 的话, 这些 (还没解析 / 公网) 名字会被送去代理, 验的就不是本机了
        CT=(--noproxy '*' --connect-to "$h:$HTTPS_PORT:$SERVER_IP:$HTTPS_PORT" -H "Host: $hosthdr")
        GOT_ISS=$(curl "${CURL_T[@]}" -s "${CT[@]}" "https://$h:$HTTPS_PORT/.well-known/openid-configuration" 2>/dev/null \
                  | grep -oE '"issuer":"[^"]+"' | head -1 | cut -d'"' -f4 || true)
        if [ "$GOT_ISS" = "$url" ]; then
            echo "    ✓ $url · 登录地址 (issuer) 对"
        else
            echo "    ❌ $url · issuer 是「${GOT_ISS:-拿不到}」, 应为 $url —— docker compose logs identity web | tail -50"
        fi
        if [ "${REDIRECT_ON:-0}" = "1" ]; then
            GOT=$(curl "${CURL_T[@]}" --noproxy '*' -s -o /dev/null -w '%{http_code} %{redirect_url}' -H "Host: $h" \
                  "http://$SERVER_IP:$REDIRECT_PORT/" 2>/dev/null || true)
            if [ "$GOT" = "301 $url/" ]; then
                echo "      ✓ http://$h → $url"
            else
                echo "      ⚠ http://$h 没跳到 $url (得到「${GOT:-连不上}」) · 门户本身不受影响"
            fi
        fi
        CERT_ISSUER=$(curl "${CURL_T[@]}" -sv -o /dev/null "${CT[@]}" "https://$h:$HTTPS_PORT/healthz" 2>&1 \
                      | grep -iE '^\*[[:space:]]+issuer:' | head -1 | sed -E 's/^\*[[:space:]]+issuer:[[:space:]]*//' || true)
        want_official=0
        case "$h" in *[a-z]*) [ "$HAS_OFFICIAL" = "1" ] && want_official=1 ;; esac
        if [ -z "$CERT_ISSUER" ]; then
            echo "      ⚠ 看不出给的是哪张证书 (curl 没打出签发者)"
        elif echo "$CERT_ISSUER" | grep -q 'Catfish Internal CA'; then
            if [ "$want_official" = "1" ]; then
                echo "      ❌ 给的是内部证书, 应该是正式证书 —— docker compose logs web | grep catfish-web-ssl"
            else
                echo "      · 证书: 内部 CA 签的 (员工用接入码装一次内部 CA; 浏览器首次点「继续前往」)"
            fi
        else
            if [ "$want_official" = "1" ]; then
                if curl --connect-timeout 3 --max-time 8 -s -o /dev/null "${CT[@]}" "https://$h:$HTTPS_PORT/healthz" 2>/dev/null; then
                    echo "      ✓ 证书: 正式证书 ($CERT_ISSUER), 服务器自己的信任库也认 —— 员工什么都不用装"
                else
                    echo "      ⚠ 证书: 正式证书 ($CERT_ISSUER), 但服务器自己的信任库验不过 (服务器 CA 库太旧, 或缺中间证书)"
                    echo "        从外网用手机浏览器打开 $url 确认没有证书警告"
                fi
            else
                echo "      ⚠ 证书签发者是「$CERT_ISSUER」, 不是内部 CA —— 端口上是不是别的程序?"
            fi
        fi
        case "$h" in
            *[a-z]*)
                PUBLIC_TODO="$PUBLIC_TODO
    · 域名 $h: 内网 DNS 把它解析到 $SERVER_IP (内网员工用域名时直连这台)"
                PUBLIC_TODO="$PUBLIC_TODO
      外网要用: 公网 DNS 指到公网出口地址, 出口把 $ep 端口映射到 $SERVER_IP:$HTTPS_PORT"
                ;;
            *)
                PUBLIC_TODO="$PUBLIC_TODO
    · 在防火墙 / 路由器上把 公网 $h:$ep 映射到 $SERVER_IP:$HTTPS_PORT;"
                PUBLIC_TODO="$PUBLIC_TODO
      映射好以后从外网打开 $url/.well-known/openid-configuration 应该看到 issuer 是 $url"
                ;;
        esac
        case "$h" in *[a-z]*)
                PUBLIC_TODO="$PUBLIC_TODO
      配好以后从外网打开 $url/.well-known/openid-configuration 应该看到 issuer 是 $url" ;;
        esac
    done < <(public_entries)
fi

# ── identity 签名密钥唯一性 ──
#
# 两个 worker 若各生成一把 RSA, JWT 验签会约 50% 失败, 表现为"登录时好时坏".
#
# ⚠ 不能靠 grep 日志里的 kid=:
#   logging.basicConfig 只在 app.py main() 里调, 而 uvicorn 多 worker 是
#   spawn 子进程重新 import, 不走 main() → 子进程没有 logging handler →
#   catfish_identity 的 logger.info 根本进不了 docker logs.
#   拿一条不可能出现的日志做验收 = 假绿灯 / 假红灯.
#
# 改成直接查文件: 修复的核心保证就是"无论几个 worker, 只落一把 private.pem,
# 且不留 .tmp 残file". 这个是确定性的, 不依赖日志.
echo -n "  identity 签名密钥:  "
KEYDIR=/home/catfish/.catfish/identity-server/keys
KEYLS=$(docker compose "${COMPOSE_FILES[@]}" exec -T identity ls -1 "$KEYDIR" 2>/dev/null || true)
if [ -z "$KEYLS" ]; then
    echo "⚠ 读不到 $KEYDIR · 手工查 docker compose exec identity ls -la $KEYDIR"
elif echo "$KEYLS" | grep -q '\.tmp\.'; then
    echo "❌ 有 .tmp 残file · 生成过程被打断:"
    echo "$KEYLS" | sed 's/^/      /'
elif [ "$(echo "$KEYLS" | grep -c '^private\.pem$')" = "1" ] \
  && [ "$(echo "$KEYLS" | grep -c '^public\.pem$')" = "1" ]; then
    echo "✓ 单一密钥对 · 无竞态残留"
else
    echo "❌ 密钥目录异常:"
    echo "$KEYLS" | sed 's/^/      /'
fi

# ── 上游 LLM key 空值显眼提示 ────────────────────
# key 空时全部服务照常起 · healthz 全绿, 直到员工发第一条聊天消息才报
# 「上游 LLM Provider 鉴权挂了」(gateway errors.py) —— 现场极易误判成
# 聊天功能坏了. 不 hard fail: 仅门户/离线演示场景允许无 key 装机.
if ! grep -qE '^DASHSCOPE_API_KEY=[^[:space:]]+' .env 2>/dev/null; then
    echo ""
    echo "⚠⚠ DASHSCOPE_API_KEY 是空的 —— 门户/登录不受影响, 但聊天会在"
    echo "   员工发第一条消息时报「上游 LLM Provider 鉴权挂了」."
    echo "   要演示聊天: 编辑 .env 填 DASHSCOPE_API_KEY=sk-... 然后:"
    echo "     docker compose up -d --force-recreate gateway"
fi

# ── 服务器证书自动续期 (10/22) ─────────────────────
# 证书 397 天到期, 原来靠人记得重跑 setup.sh。renew-cert.sh 每天检查, 剩不到 30 天自动重签 + 让
# nginx 重新加载 (CA 不变, 员工电脑不用动)。Linux 写进当前用户的 crontab; WSL 里没有 cron,
# 由 Windows 端开机任务 (catfish-wsl-boot.ps1) 每天调。重跑 setup.sh 只会替换我们那两行。
CERT_AUTO_RENEW=""
if [ "$ENABLE_HTTPS" = "1" ]; then
    mkdir -p logs
    if grep -qiE 'microsoft|wsl' /proc/sys/kernel/osrelease 2>/dev/null; then
        CERT_AUTO_RENEW="wsl"
    elif command -v crontab >/dev/null 2>&1; then
        _renew="cd \"$SCRIPT_DIR\" && bash renew-cert.sh >> \"$SCRIPT_DIR/logs/cert-renew.log\" 2>&1"
        # 先把现有的读出来 (去掉我们自己那两行) 再整份装回 —— 别人的定时任务原样保留
        _cron_keep="$(crontab -l 2>/dev/null | grep -v '# catfish-cert-renew' || true)"
        if { [ -n "$_cron_keep" ] && printf '%s\n' "$_cron_keep"
             echo "17 3 * * * $_renew # catfish-cert-renew"
             echo "@reboot sleep 180 && $_renew # catfish-cert-renew"
           } | crontab - 2>/dev/null; then
            CERT_AUTO_RENEW="cron"
        fi
    fi
fi

# ── 每天自动备份 (12/29) ──────────────────────────
# 跟 HTTPS 无关, 一律设。每小时叫一次 backup.sh --auto, 该不该备由它判断 (夜里两点备; 半夜关机 / 上次失败
# 就白天补), 所以不用管机器什么时候开着。WSL 里由常驻循环叫 (catfish-wsl-boot.ps1)。
BACKUP_ON=""
mkdir -p logs
if grep -qiE 'microsoft|wsl' /proc/sys/kernel/osrelease 2>/dev/null; then
    BACKUP_ON="wsl"
elif command -v crontab >/dev/null 2>&1; then
    _cron_keep="$(crontab -l 2>/dev/null | grep -v '# catfish-backup' || true)"
    if { [ -n "$_cron_keep" ] && printf '%s\n' "$_cron_keep"
         echo "7 * * * * cd \"$SCRIPT_DIR\" && bash backup.sh --auto >> \"$SCRIPT_DIR/logs/backup.log\" 2>&1 # catfish-backup"
       } | crontab - 2>/dev/null; then
        BACKUP_ON="cron"
    fi
fi
# 新装的当场备一次: 磁盘、权限、网络盘有问题现在就看见, 不等到要恢复那天。升级的前面已经备过了
BACKUP_OK=1
if [ "${CATFISH_IN_RESTORE:-0}" != "1" ] && ! ls backups/catfish-*.tar.gz >/dev/null 2>&1; then
    echo ""
    echo "── 第一次备份 ──"
    bash backup.sh || BACKUP_OK=0
fi

echo ""
echo "═══════════════════════════════════════════════════════"
echo "  装机完毕 · 员工浏览器打:"
echo "    $WEB_URL"
if [ -n "$PUBLIC_HOSTS" ] && [ "$ENABLE_HTTPS" = "1" ]; then
    while read -r _h _p _u; do [ -n "$_u" ] && echo "    $_u   (域名 / 外网)"; done < <(public_entries)
fi
echo ""
echo "  默认 sysadmin: admin@catfish.com / catfish_2026"
echo "  ★ 首次登录后立刻改密"
echo ""
if [ "$ENABLE_HTTPS" = "1" ]; then
    echo "  🔒 已启用 HTTPS (web 容器 443 · 自签证书)"
    echo "     首次访问浏览器会提示证书不受信 · 点「高级 → 继续前往」即可."
    if [ "${REDIRECT_ON:-0}" = "1" ]; then
        echo "     直接敲 http://$SERVER_IP$([ "${REDIRECT_PORT:-80}" = "80" ] || echo ":$REDIRECT_PORT") 也行, 会自动跳到 https."
    fi
    echo "     点过之后就是安全上下文, crypto.subtle 可用, 登录正常."
    echo ""
    # 10/14: 桌面端改成「门户地址 + 接入码」, 不用再一台台发 ca.pem 文件。
    # 桌面端走 Rust reqwest, 不认浏览器那次「继续前往」—— 不装证书的现场表现是
    # 「浏览器打得开、面板说连不上」, 极易误判成网络问题。
    PAIRING_CODE="$(cat certs/pairing-code.txt 2>/dev/null || echo '(没生成, 看上面证书那步的输出)')"
    # 接入链接: 落地页走 http (微信里点得开, 不撞自签证书警告), 页面上一点就拉起 Companion
    # 10/21: 必须带 || true。.env.example 里没有 CATFISH_HTTP_PORT, 新装的 .env 里也就没有 →
    # grep 返 1, 脚本开着 set -e + pipefail, 在这里静默退出: 接入码没打出来、INSTALLED-BUILD.txt
    # 没写, setup.sh 退出码 1 (Windows 的 setup-wsl.ps1 据此报「setup.sh 失败」)。10/14 起就这样。
    HTTP_PORT="$(grep -E '^CATFISH_HTTP_PORT=' .env 2>/dev/null | tail -1 | cut -d= -f2 || true)"
    HTTP_PORT="${HTTP_PORT:-5173}"
    WEB_ENC="$(printf '%s' "$WEB_URL" | sed 's#:#%3A#g; s#/#%2F#g')"
    echo "     ★ 员工接入 (Companion 桌面端): 把下面这段发给员工 (群消息即可, 不用传文件):"
    echo "         接入链接  http://$SERVER_IP:$HTTP_PORT/connect.html?web=$WEB_ENC&code=$PAIRING_CODE"
    echo "         门户地址  $WEB_URL"
    echo "         接入码    $PAIRING_CODE"
    echo "       员工装好 Companion 后点接入链接 →「打开鲶鱼 Companion」→ 确认, 自动取证书并核对接入码."
    echo "       也可以在 Companion「服务器配置」手填门户地址 + 接入码. 门户「用户」页能一键复制这段."
    echo "       接入码是内部 CA 的指纹, CA 十年不变, 接入码也不变."
    echo ""
    echo "       浏览器: 把 certs/ca.pem (内部 CA, **不是** cert.pem) 推进系统信任库"
    echo "               (域控组策略 / Jamf / Intune), 一次导入永久免警告;"
    echo "               不推的话每台每个浏览器都要手点一次「继续前往」."
    echo ""
    # 11/08 域名 / 公网映射: 外面只够得着门户这一个 https 端口 (8999 / 8998 没开出去),
    # 所以链接里网关 / 认证 (gw / id) 都写门户地址, Companion 走门户的反代。
    if [ -n "$PUBLIC_HOSTS" ]; then
        echo "     ★ 用域名 / 在公司外面的员工, 发这段 (上面那段是内网 IP 的):"
        while read -r _h _p _u; do
            [ -n "$_u" ] || continue
            _enc="$(printf '%s' "$_u" | sed 's#:#%3A#g; s#/#%2F#g')"
            echo "         门户地址  $_u"
            echo "         接入链接  $_u/connect.html?web=$_enc&gw=$_enc&id=$_enc&code=$PAIRING_CODE"
        done < <(public_entries)
        echo "         接入码    $PAIRING_CODE  (跟内网同一个)"
        if [ "$PUBLIC_HAS_DOMAIN" = "1" ] && [ -s certs/official/fullchain.pem ]; then
            echo "       域名用的是正式证书: 浏览器 / 手机不用装任何东西; 接入码带着也无害。"
        fi
        echo "       手机在外面: 浏览器打开 <上面的门户地址>/m"
        echo ""
        echo "     ★ 要找网管 / 防火墙做的 (服务器自己验不了这一段):"
        echo "$PUBLIC_TODO"
        echo ""
        echo "     ⚠ 整个门户开到公网 = 登录页也在公网上: 优先用域名 + 正式证书, 能限来源 IP 就限;"
        echo "       只想让手机在外面用, 可以只开手机中转 (INSTALL.md「中转站单独放 DMZ」)。"
        echo ""
    fi
    if [ -n "$CERT_AUTO_RENEW" ]; then
        echo "     ✓ 服务器证书 397 天到期, 已设自动续期: 每天检查, 剩不到 30 天自动重签并换上"
        echo "       (CA 不变, 接入码不变, 员工那边什么都不用动)。记录: logs/cert-renew.log"
    else
        echo "     ⚠ 服务器证书 397 天到期, 自动续期没设上 (这台机器没有 crontab)."
        echo "       到期前在**服务器上**重跑 bash setup.sh (或 bash renew-cert.sh) 即可自动重签 ——"
        echo "       CA 不变, 接入码不变, 员工那边什么都不用动."
    fi
    echo "       (为什么不签 10 年: macOS/iOS 对 TLS 服务器证书有 398 天上限,"
    echo "        超了直接拒连, 且跟证书受不受信任无关.)"
else
    echo "  ⚠ 走 HTTP · 员工浏览器用**裸 IP**访问时前端会卡在「加载中…」"
    echo "     原因: oidc-client 的 PKCE 要 crypto.subtle, 浏览器只在安全上下文"
    echo "           (https 或 localhost/127.0.0.1) 才提供它."
    echo "     两条出路:"
    echo "       A. 重跑装机开 HTTPS (推荐):  ENABLE_HTTPS=1 bash setup.sh"
    echo "       B. 每台机器加 chrome://flags 的"
    echo "          unsafely-treat-insecure-origin-as-secure (Safari 无此 flag)"
fi

echo ""
_copy="$(sed -n 's/^DIR=//p' backup.conf 2>/dev/null || true)"
if [ -n "$BACKUP_ON" ] && [ "$BACKUP_OK" = "1" ]; then
    echo "  ✓ 每天夜里自动备份 (数据库 + 登录密钥 + 配置), 存在 $SCRIPT_DIR/backups/。记录: logs/backup.log"
elif [ "$BACKUP_OK" = "1" ]; then
    echo "  ⚠ 自动备份没设上 (这台机器没有 crontab)。装上 cron 后重跑, 或自己定时跑: bash $SCRIPT_DIR/backup.sh"
else
    echo "  ❌ 第一次备份没成 (原因见上面「第一次备份」)。修好后跑 bash backup.sh 确认"
fi
if [ -n "$_copy" ]; then
    echo "    另存一份到 $_copy"
else
    echo "  ⚠ 备份只在这台机器上, 盘坏了会一起丢。挂个网络盘 / 另一台机器的共享, 然后: bash backup.sh --dir <那个目录>"
fi
echo "    恢复: bash restore.sh   (备份文件里有加密主密钥, 只放可信的地方)"

# ── 7. 记下"这次装的到底是哪一版" ──────────────────────────
#
# 9/22 加。六个镜像的 tag 从 9/12 起一直是 0.1.2, 每次交付都一样 —— 于是
# `docker images` 看不出装的是哪一版, 出了问题第一句"你装的哪个包"就答不上来。
#
# 9/22 之后 tag 也带上了身份 (日期 + 源码内容哈希, 由 scripts/central_version.sh
# 算出来, 不是人填的), 所以 docker images 那一列已经能区分了。
#
# 但 digest 仍然记 —— tag 是**构建时**贴上去的标签, digest 是镜像内容本身。
# 两者对不上的情况真实存在: 有人手工 docker tag 过, 或者 load 了一个别处
# 打的同名包。报障时认 digest 不会错。
#
# 写成文件而不是只打屏幕: 装完半个月后来查的人不会有当时的终端。
{
    echo "# Catfish 中央端装机记录 —— setup.sh 自动生成, 请勿手改"
    echo "installed_at=$(date '+%Y-%m-%d %H:%M:%S %z')"
    echo "server_ip=$SERVER_IP"
    echo "https=$ENABLE_HTTPS"
    [ -n "$PUBLIC_HOSTS" ] && echo "public_hosts=$PUBLIC_HOSTS"
    [ -s certs/official/fullchain.pem ] && [ "$PUBLIC_HAS_DOMAIN" = "1" ] && echo "official_cert=certs/official/fullchain.pem"
    if [ -f BUILD-INFO.txt ]; then
        echo "# ↓ 来自交付包的 BUILD-INFO.txt"
        sed 's/^/package_/' BUILD-INFO.txt
    fi
    echo "# ↓ 每个服务实际跑的镜像 (tag 可能重名, image_id 不会)"
    for img in $(compose_images); do
        id=$(docker image inspect "$img" --format '{{.Id}}' 2>/dev/null || echo "<查不到>")
        created=$(docker image inspect "$img" --format '{{.Created}}' 2>/dev/null || echo "?")
        echo "image=$img id=${id#sha256:} created=$created"
    done
} > INSTALLED-BUILD.txt 2>/dev/null || true

echo ""
echo "── 这次装的是哪一版 ──"
echo "  已写入 INSTALLED-BUILD.txt (报障时把这个文件发给我们)"
for img in $(compose_images); do
    id=$(docker image inspect "$img" --format '{{.Id}}' 2>/dev/null | cut -c8-19 || echo "??")
    printf '    %-34s %s\n' "$img" "$id"
done
echo "  ⚠ tag 相同不代表镜像相同 —— 认上面那串 id, 不是认 tag。"

# ── 8. 删旧镜像 (9/23) ────────────────────────────────────
#
# 不做回滚 (9/22 林舟定的), 所以旧 tag 留着只占盘: 六个镜像一套 ~1.2G,
# 升三次就是 5G 的死重, 而现场机器往往就 40G。之前靠人手 docker rmi,
# 也就是没人删。
#
# 只删 catfish-* 且 tag 不在本次 compose 里的; postgres 之类不碰。
# 放在 verify 全绿、INSTALLED-BUILD 写完之后 —— 装到一半失败时旧镜像还在,
# 至少还能靠它把旧版本起回来。
# rmi 失败 (还有停掉的旧容器引着它) 只报不停。
echo ""
echo "── 清理旧镜像 ──"
KEEP="$(compose_images | grep '^catfish-' | sort)"
REMOVED=0
for img in $(docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep '^catfish-' | sort); do
    if echo "$KEEP" | grep -Fxq "$img"; then continue; fi
    if docker rmi "$img" >/dev/null 2>&1; then
        echo "  已删 $img"; REMOVED=$((REMOVED+1))
    else
        echo "  ⚠ 删不掉 $img (还有容器引着它? docker ps -a | grep 看看)"
    fi
done
[ "$REMOVED" -eq 0 ] && echo "  没有旧镜像要删"
docker image prune -f >/dev/null 2>&1 || true   # 顺手清掉悬空层

echo "═══════════════════════════════════════════════════════"
