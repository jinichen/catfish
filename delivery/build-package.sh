#!/usr/bin/env bash
# 打 catfish POC 交付包 —— 双架构, 且**打不出坏包**。
#
# ── 为什么要有这个脚本 ──────────────────────────────────────────────
#
# 7/30 复盘: 手上那个 20260729 的包, 装完连续踩三个坑, 每一个的修复都比包新:
#
#   1. gateway → identity 反代走 127.0.0.1  → 「系统管理」页 502
#      (容器里 127.0.0.1 是 gateway 自己; 修复 0937bb5 · 7/29 19:20)
#   2. gateway → mcp/hub/wiki 上游同样问题  → 同上
#   3. web 镜像里 catfish-logo.svg 是 600   → 顶栏 logo 403 坏图
#      (构建机 umask 077 带进去的; 修复在 central/web/Dockerfile:45)
#
# 三个的共同点: **装完之前一切正常**。容器全 healthy、登录正常、聊天正常,
# 只有点开特定页面才看得见。而打包环节没有任何一步会发现它们。
#
# 更糟的是打包流程本身也在漂:
#   - central/rebuild-full-image-tars.sh 是 7/17 为某次特定修复写的, 写死旧路径
#   - central/DEPLOYMENT-MANUAL.md:123 的 docker save 清单写着 gateway:0.1.0
#   - **而 docker-compose.yml 里是 0.1.1**
#   照文档打包会把旧版 gateway 装进新包, 且全程无报错。
#
# 所以这个脚本的设计原则只有一条: **凡是能在打包时验的, 就在打包时验;
# 验不过就不许打出包。** 不把"大概没问题"交出去。
#
# ── 用法 ────────────────────────────────────────────────────────────
#
#   bash delivery/build-package.sh both      # 两个架构都打 (交付用)
#   bash delivery/build-package.sh amd64
#   bash delivery/build-package.sh arm64
#
# 产出: ~/Downloads/catfish-poc-FULL-<arch>-<中央版本号 例 20261108-05ca4886>.tar.gz
#
# 前提: Docker 在跑; Apple Silicon 上打 amd64 靠 buildx + QEMU, 会慢很多
#       (十几分钟到半小时, 取决于机器), 属正常。

set -uo pipefail

TARGET="${1:-}"
case "$TARGET" in
    amd64|arm64) ARCHES="$TARGET" ;;
    both)        ARCHES="amd64 arm64" ;;
    *)
        echo "❌ 用法: bash delivery/build-package.sh <amd64|arm64|both>"
        exit 1
        ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
CENTRAL="$REPO/central"
TEMPLATE="$SCRIPT_DIR/catfish-poc"          # 交付目录模板 (配置 / setup.sh / 文档)
COMPOSE="$TEMPLATE/docker-compose.yml"
OUT_DIR="${OUT_DIR:-$HOME/Downloads}"
DATE="$(date +%Y%m%d)"
# 11/08 林舟: 包名只带日期, 同一天打两次同名覆盖, 装错版本分不清 —— 文件名带中央版本号 (本身以日期开头, 例 20261108-05ca4886)
STAMP="$(tr -d '[:space:]' < "$CENTRAL/VERSION" 2>/dev/null || true)"; STAMP="${STAMP:-$DATE}"

# ── 版本戳 (10/17 补回来) ────────────────────────────────────────────
# 包里的 BUILD-INFO.txt 是「客户装的到底是哪一版」的唯一凭据。7/20 的老脚本会写它, 换成这个脚本后
# 没人再写, 每次打包都把仓库里 9/23 那份旧文件原样带进去 (arch=arm64 / git_sha=146cac6) —— amd64 包也写着 arm64。
# 启动时就抓, 对得上 docker 读构建上下文的时间点。delivery_hash 只看 central/ + delivery/ 两棵树 (edge/ 改了不影响这个包)。
_git() { git -C "$REPO" "$@" 2>/dev/null; }
GIT_SHA=$(_git rev-parse --short HEAD || echo unknown)
DELIVERY_HASH="$(_git rev-parse HEAD:central | cut -c1-8)-$(_git rev-parse HEAD:delivery | cut -c1-8)"
GIT_DIRTY=$(_git status --porcelain -- central delivery || true)
# 12/29: 只改了装机脚本 (delivery/) 时中央版本号不变, 新包会跟上一个同名 —— 外层包名再带 4 位 delivery 的哈希。
# 里面的镜像包仍按 STAMP: 它只由镜像内容决定, setup 脚本按这个名字挑。
PKG_STAMP="$STAMP-${DELIVERY_HASH#*-}"; PKG_STAMP="${PKG_STAMP%????}"

echo "═══════════════════════════════════════════════════════"
echo "  catfish POC 交付包 · $DATE · 架构: $ARCHES"
echo "═══════════════════════════════════════════════════════"

# ── 0. 前置检查 ─────────────────────────────────────────────────────
if ! docker version >/dev/null 2>&1; then
    echo "❌ docker 不可用 —— 先启动 Docker Desktop / dockerd"
    exit 1
fi
if ! docker buildx version >/dev/null 2>&1; then
    echo "❌ 没有 docker buildx —— 跨架构构建必须要它"
    echo "   Docker Desktop 自带; Linux 上装 docker-buildx-plugin"
    exit 1
fi
if [ ! -f "$COMPOSE" ]; then
    echo "❌ 找不到 $COMPOSE"
    exit 1
fi
# 10/20: 包里的 setup.ps1 / deploy.ps1 带中文, 没 BOM 的话客户机 (Windows PowerShell 5.1,
# 按 GBK 读) 上会乱码甚至吞行。打包机上的 pwsh / bash 看不出来, 在这里拦。
bash "$REPO/scripts/check_ps1_bom.sh" || exit 1

# ── 1. 从 docker-compose.yml 读服务清单 ─────────────────────────────
#
# **不写死版本号。** 文档里那份清单已经漂成 gateway:0.1.0 而实际是 0.1.1,
# 照着打就会把旧镜像装进新包。compose 是装机时真正用的那份, 以它为准。
#
# 输出两组:
#   BUILD_LIST  "服务名|镜像tag|构建源目录"  —— 要 build 的 catfish 镜像
#   PULL_LIST   "镜像tag"                    —— 第三方镜像 (postgres 等)
echo ""
echo "── 从 docker-compose.yml 解析镜像清单 ──"
BUILD_LIST=""
PULL_LIST=""
cur_svc=""; cur_ctx=""      # set -u 下必须先初始化 (postgres 是第一个服务且没有 context)
while IFS= read -r line; do
    case "$line" in
        SVC=*)   cur_svc="${line#SVC=}"; cur_ctx="" ;;
        CTX=*)   cur_ctx="$(basename "${line#CTX=}")" ;;
        IMG=*)   cur_img="${line#IMG=}"
                 # 有 context 且 central 下确有该源码目录 → 自己 build; 否则 → 拉
                 if [ -n "$cur_ctx" ] && [ -d "$CENTRAL/$cur_ctx" ]; then
                     BUILD_LIST="$BUILD_LIST$cur_svc|$cur_img|$cur_ctx"$'\n'
                 else
                     case $'\n'"$PULL_LIST" in *$'\n'"$cur_img"$'\n'*) ;; *) PULL_LIST="$PULL_LIST$cur_img"$'\n' ;; esac
                 fi
                 cur_ctx="" ;;
    esac
done < <(awk '
    /^  [a-z][a-z0-9-]*:$/ { svc=$1; sub(/:$/,"",svc); print "SVC=" svc; ctx=""; next }
    /^      context:/      { print "CTX=" $2; next }
    /^    image:/          { print "IMG=" $2; next }
' "$COMPOSE")

# awk 是先看到 context 再看到 image (compose 里 build 段在 image 之前),
# 所以上面的状态机靠 cur_ctx 判断"这个 image 是自己 build 的还是拉的"。
BUILD_COUNT=$(printf '%s' "$BUILD_LIST" | grep -c . || true)
PULL_COUNT=$(printf '%s' "$PULL_LIST" | grep -c . || true)
if [ "$BUILD_COUNT" -eq 0 ]; then
    echo "❌ 从 compose 里没解析出任何要 build 的镜像 —— 解析逻辑跟 compose 格式对不上了"
    echo "   检查 $COMPOSE 的缩进是否变过"
    exit 1
fi
echo "  要构建 ($BUILD_COUNT):"
printf '%s' "$BUILD_LIST" | while IFS='|' read -r svc img ctx; do
    [ -n "$svc" ] && printf "    %-14s %-28s ← central/%s\n" "$svc" "$img" "$ctx"
done
echo "  要拉取 ($PULL_COUNT):"
printf '%s' "$PULL_LIST" | while read -r img; do
    [ -n "$img" ] && echo "    $img"
done

# 构建源必须都在
MISSING=""
printf '%s' "$BUILD_LIST" | while IFS='|' read -r svc img ctx; do
    [ -n "$ctx" ] && [ ! -f "$CENTRAL/$ctx/Dockerfile" ] && echo "$ctx"
done > /tmp/.pkg-missing-$$
MISSING="$(cat /tmp/.pkg-missing-$$; rm -f /tmp/.pkg-missing-$$)"
if [ -n "$MISSING" ]; then
    echo "❌ 这些构建源缺 Dockerfile: $MISSING"
    exit 1
fi

# ── 2. 交付目录内容的静态检查 (跟架构无关, 只做一次) ────────────────
#
# 这几项是 7/30 现场踩出来的。它们都是**配置文件**里的值, 装机后要到点开
# 特定页面才看得见 —— 所以在这里钉死, 错了就不许打包。
echo ""
echo "── 交付配置检查 ──"
CFG_FAIL=0

# (a) gateway → identity 反代。bundled stack 的默认值是 Docker DNS, 但允许
#     现场通过 CATFISH_IDENTITY_URL 覆盖成外部 Identity 地址。
if grep -qE '^[[:space:]]*CATFISH_IDENTITY_URL:[[:space:]]*(http://identity:8998|\$\{CATFISH_IDENTITY_URL:-http://identity:8998\})[[:space:]]*$' "$COMPOSE"; then
    echo "  ✓ CATFISH_IDENTITY_URL → runtime configurable (default identity:8998)"
else
    echo "  ❌ docker-compose.yml 缺可运行时覆盖的 CATFISH_IDENTITY_URL"
    echo "     (default 应为 http://identity:8998; 外部 Identity 可在运行时覆盖)"
    CFG_FAIL=1
fi

# (a2) setup.sh 的 sed 只能改有效配置行。若模板把这些行写成注释,
# 装机脚本会显示"生成"但 compose 实际仍回退到 host.docker.internal/127.0.0.1.
for key in CATFISH_OIDC_ISSUER CATFISH_IDENTITY_ISSUER \
           CATFISH_IDENTITY_CORS_ORIGINS CATFISH_ENABLE_HTTPS \
           CATFISH_HTTPS_PORT; do
    if grep -qE "^${key}=" "$TEMPLATE/.env.example"; then
        echo "  ✓ .env.example → $key 有效字段"
    else
        echo "  ❌ .env.example 缺有效字段: $key"
        echo "     (不能只有注释, 否则 setup.sh 无法写入实际部署配置)"
        CFG_FAIL=1
    fi
done

# (b) mcp / hub / wiki 三个上游。只能从 yaml 读, 且**必须是挂载进去的那份** ——
#     config-overlay/ 没有任何东西读它 (7/30 查实), 改错文件等于没改。
GW_YAML="$TEMPLATE/llm-gateway/config/models.yaml"
if [ ! -f "$GW_YAML" ]; then
    echo "  ❌ 找不到 $GW_YAML"
    CFG_FAIL=1
else
    for pair in "mcp_registry|mcp-registry:8996" "skills_hub|skills-hub:8997" "wiki_hub|wiki-hub:8994"; do
        key="${pair%%|*}"; want="${pair#*|}"
        got=$(awk -v k="^$key:" '$0 ~ k {f=1; next} f && /upstream_url:/ {print $2; exit} f && /^[a-z]/ {exit}' "$GW_YAML")
        if [ "$got" = "http://$want" ]; then
            echo "  ✓ $key → $want"
        else
            echo "  ❌ $key 的 upstream_url = ${got:-<空>} · 应为 http://$want"
            echo "     (写 127.0.0.1 的话容器里指向 gateway 自己 → 502)"
            CFG_FAIL=1
        fi
    done
fi

if [ "$CFG_FAIL" = "1" ]; then
    echo ""
    echo "❌ 交付配置有问题 —— 不打包。修完再跑。"
    exit 1
fi

# ── 3. 逐架构构建 ───────────────────────────────────────────────────
#
# ⚠ 两个架构**必须串行做完整流程**, 不能先 build 两个架构再一起 save。
#   同一个 tag 在本地只能存一份, 后 build 的会覆盖先 build 的 ——
#   这跟 7/30 companion 打包时 chromium 装错架构是同一类错误 (共享状态 +
#   看目录名不看内容)。所以每个架构: build → 验架构 → save → 打包, 走完再下一个。
for ARCH in $ARCHES; do
    echo ""
    echo "═══ $ARCH ═══"
    PLATFORM="linux/$ARCH"

    echo "→ 构建 $BUILD_COUNT 个镜像 ($PLATFORM)"
    printf '%s' "$BUILD_LIST" | while IFS='|' read -r svc img ctx; do
        [ -z "$svc" ] && continue
        echo "  · $img"
        # 10/6: 输出全进日志, 没缓存时 (第一次打 arm64) 一个镜像能静默 20+ 分钟,
        # 看着像卡死。后台跑 + 每 30 秒报一次"在做哪一步", 日志路径也打出来。
        LOG=/tmp/.pkg-build-$$.log
        echo "    (详细日志: tail -f $LOG)"
        docker buildx build --platform "$PLATFORM" --load \
             -t "$img" "$CENTRAL/$ctx" >"$LOG" 2>&1 &
        BPID=$!
        T0=$(date +%s)
        while kill -0 "$BPID" 2>/dev/null; do
            sleep 30
            kill -0 "$BPID" 2>/dev/null || break
            step=$(grep -E '^#[0-9]+ \[' "$LOG" 2>/dev/null | tail -1 | cut -c1-90)
            echo "    … $(( $(date +%s) - T0 ))s  ${step:-准备中}"
        done
        if ! wait "$BPID"; then
            echo "    ❌ 构建失败, 末 20 行:"
            tail -20 /tmp/.pkg-build-$$.log | sed 's/^/      /'
            rm -f /tmp/.pkg-build-$$.log
            exit 1
        fi
    done || exit 1
    rm -f /tmp/.pkg-build-$$.log

    echo "→ 拉取第三方镜像 ($PLATFORM)"
    printf '%s' "$PULL_LIST" | while read -r img; do
        [ -z "$img" ] && continue
        echo "  · $img"
        # 9/30: 重试 3 次。docker 拉镜像走的是 Docker Desktop 自己的代理链
        # (http.docker.internal:3128 → 系统代理), 偶发一次 EOF 就让整个打包
        # 白跑 —— 那次手动重拉一次就好了。重试解决不了的 (真断网 / 镜像名错)
        # 三次后照样失败, 并把最后一次的报错打出来。
        pulled=0
        for attempt in 1 2 3; do
            if pull_err=$(docker pull --platform "$PLATFORM" -q "$img" 2>&1 >/dev/null); then
                pulled=1; break
            fi
            echo "    ↻ 第 $attempt 次失败: $(printf '%s' "$pull_err" | tail -1)"
            [ "$attempt" -lt 3 ] && sleep $((attempt * 5))
        done
        [ "$pulled" = 1 ] || {
            echo "    ❌ 拉取失败: $img (重试 3 次)"
            echo "       docker 拉镜像不走终端里的 HTTPS_PROXY, 走 Docker Desktop 的代理设置;"
            echo "       先单独试: docker pull --platform $PLATFORM $img"
            exit 1; }
    done || exit 1

    # ── 验架构 ──────────────────────────────────────────────────────
    #
    # 只信镜像里实际记的 Architecture, 不信"我传了 --platform 所以应该对"。
    # 7/30 那次 chromium 就是"命令看着对、产物是另一个架构", 而且是因为
    # 工具在用另一套规则判断平台。这里直接问镜像自己。
    echo "→ 核对镜像架构"
    ALL_IMGS="$(printf '%s%s' "$BUILD_LIST" "$PULL_LIST" | awk -F'|' 'NF{print (NF>1?$2:$1)}')"
    ARCH_FAIL=0
    for img in $ALL_IMGS; do
        actual="$(docker image inspect "$img" --format '{{.Architecture}}' 2>/dev/null || echo '<读不出>')"
        if [ "$actual" != "$ARCH" ]; then
            echo "  ❌ $img → $actual (期望 $ARCH)"
            ARCH_FAIL=1
        fi
    done
    if [ "$ARCH_FAIL" = "1" ]; then
        echo ""
        echo "❌ 有镜像架构不符 —— 这个包不能发。"
        echo "   多半是 buildx 没真正按 --platform 走, 或本地同 tag 的旧镜像没被覆盖。"
        exit 1
    fi
    echo "  ✓ 全部 $ARCH"

    # ── 验镜像内部 ──────────────────────────────────────────────────
    #
    # logo 权限: dist/ 里 assets/*.js 是容器内 build 出来的 (644), 而
    # catfish-logo.svg 来自 public/, COPY 时**保留宿主机权限位** —— 构建机
    # umask 077 就是 600, nginx 非 root 读不了 → 403 坏图。
    # git 只记 644/755, 所以全新 clone 复现不了, 只有特定构建机会出。
    # central/web/Dockerfile:45 的 `chmod -R a+rX` 是修复, 这里验它真生效了。
    echo "→ 核对镜像内部"
    WEB_IMG="$(printf '%s' "$BUILD_LIST" | awk -F'|' '$1=="web"{print $2}')"
    if [ -n "$WEB_IMG" ]; then
        perm="$(docker run --rm --entrypoint sh "$WEB_IMG" -c \
                'stat -c "%a" /usr/share/nginx/html/catfish-logo.svg 2>/dev/null' 2>/dev/null || echo "")"
        if [ -z "$perm" ]; then
            echo "  ❌ web 镜像里没有 catfish-logo.svg —— 顶栏会是坏图"
            exit 1
        fi
        # 末位 (other) 必须有读权限
        case "$perm" in
            *4|*5|*6|*7) echo "  ✓ catfish-logo.svg 权限 $perm (nginx 读得到)" ;;
            *)
                echo "  ❌ catfish-logo.svg 权限 $perm —— nginx 非 root 用户读不了 → 403 坏图"
                echo "     central/web/Dockerfile 里应有: RUN chmod -R a+rX /usr/share/nginx/html"
                exit 1
                ;;
        esac
    fi

    # ── save + 组装 ────────────────────────────────────────────────
    STAGE="/tmp/catfish-pkg-$ARCH-$$"
    rm -rf "$STAGE"
    mkdir -p "$STAGE/delivery"
    # 交付目录 = 模板的副本, 但不带模板里可能残留的旧镜像
    cp -R "$TEMPLATE" "$STAGE/delivery/catfish-poc"
    rm -rf "$STAGE/delivery/catfish-poc/images"
    mkdir -p "$STAGE/delivery/catfish-poc/images"
    # 装机时生成的东西不该跟着包走 (会覆盖客户现场的值)
    rm -f "$STAGE/delivery/catfish-poc/.env" \
          "$STAGE/delivery/catfish-poc/.env.bak."* \
          "$STAGE/delivery/catfish-poc/users.yaml" \
          "$STAGE/delivery/catfish-poc/clients.yaml"

    # 12/29: 在模板目录里试装留下的备份 —— 里面有主密钥, 绝不能进包
    rm -rf "$STAGE/delivery/catfish-poc/backups" "$STAGE/delivery/catfish-poc/logs" "$STAGE/delivery/catfish-poc/backup.conf"

    # 10/20: Windows 一键装机 (不需要 Docker Desktop): windows/ 里放装机脚本 + WSL 发行版根文件系统 + WSL 离线 MSI。
    # 只进 amd64 包 —— Windows 客户机都是 x64; arm64 包是给 Linux ARM 服务器的。
    # 根文件系统按 delivery/wsl/rootfs/ 的内容哈希缓存, 没改就不重建 (amd64 在 Apple Silicon 上走 QEMU, 要几分钟)。
    WINDIR="$STAGE/delivery/catfish-poc/windows"
    if [ "$ARCH" = "amd64" ]; then
        WSL_SRC="$SCRIPT_DIR/wsl"
        RF_HASH=$(cd "$WSL_SRC/rootfs" && find . -type f -print0 | sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -c1-12)
        RF_CACHE="${CATFISH_WSL_CACHE:-$HOME/.cache/catfish-wsl}/rootfs-$RF_HASH"
        if [ ! -s "$RF_CACHE/catfish-wsl-rootfs-amd64.tar.gz" ]; then
            echo "→ 构建 WSL 发行版根文件系统 (rootfs $RF_HASH, 首次要几分钟)"
            bash "$WSL_SRC/build-rootfs.sh" amd64 "$RF_CACHE" || { echo "❌ WSL 根文件系统构建失败"; exit 1; }
        else
            echo "→ WSL 根文件系统用缓存 (rootfs $RF_HASH)"
        fi
        cp "$RF_CACHE/catfish-wsl-rootfs-amd64.tar.gz" "$WINDIR/"
        bash "$WSL_SRC/fetch-wsl-msi.sh" "$WINDIR" || { echo "❌ WSL MSI 获取失败"; exit 1; }
        echo "rootfs=$RF_HASH" > "$WINDIR/wsl-rootfs-version.txt"
    else
        rm -rf "$WINDIR"
    fi
    # 10/21: Linux 服务器离线装 Docker (setup.sh 发现没有 Docker 时调 linux/install-docker.sh)。
    # 两个架构都带, 二进制按包的架构取 (amd64 = x86_64 服务器, arm64 = 鲲鹏 / 飞腾 等)。
    bash "$SCRIPT_DIR/linux-docker/fetch-docker.sh" "$ARCH" "$STAGE/delivery/catfish-poc/linux" \
        || { echo "❌ Linux 离线 Docker 获取失败"; exit 1; }
    rm -f "$STAGE/delivery/catfish-poc/linux/.gitignore"   # 仓库用的, 不给客户
    # Windows PowerShell 5.1 (Win10/11/Server 2022 默认) 读不带 BOM 的 UTF-8 脚本会按 GBK 解码, 中文全乱、脚本跑不起来
    for ps in $(find "$STAGE/delivery/catfish-poc" -name '*.ps1'); do
        if [ "$(head -c3 "$ps" | xxd -p)" != "efbbbf" ]; then
            echo "  ❌ $(basename "$ps") 不是带 BOM 的 UTF-8 (Windows PowerShell 5.1 会读乱)"; exit 1
        fi
    done
    rm -rf "$STAGE/delivery/catfish-poc/certs"
    # 9/12 林舟: 文档不进包。docs/ 整个目录 + 各级 *.md (README / INSTALL / SOP /
    # config 说明) 全去掉; 装机手册在仓库 delivery/catfish-poc/ 里, 给客户 IT 单独发。
    # 留下的只有脚本、compose、配置模板、镜像, 以及 BUILD-INFO.txt (溯源, 不是文档)。
    rm -rf "$STAGE/delivery/catfish-poc/docs"
    find "$STAGE/delivery/catfish-poc" -name "*.md" -delete
    find "$STAGE" -name ".DS_Store" -delete 2>/dev/null || true
    # 12/08: 许可证随包走 (1.3.4 起 BSL 1.1)。POC 包会发给还没签合同的客户, 包里得看得到
    # 「可以内部用、不许拿去对外商用」的条款。NOTICE 存成 .txt —— 上面的规矩是 .md 一律不进包。
    cp "$REPO/LICENSE" "$STAGE/delivery/catfish-poc/LICENSE"
    cp "$REPO/NOTICE.md" "$STAGE/delivery/catfish-poc/NOTICE.txt"

    {
        echo "arch=$ARCH"
        echo "date=$DATE"
        echo "git_sha=$GIT_SHA"
        echo "central_version=$(cat "$CENTRAL/VERSION" 2>/dev/null || echo 未知)"
        echo "delivery_hash=$DELIVERY_HASH"
        echo "git_dirty=$([ -n "$GIT_DIRTY" ] && echo yes || echo no)"
        echo "built_at=$(date '+%Y-%m-%d %H:%M:%S %Z')"
        echo "built_on=$(uname -sm)"
        # 11/08: 装机脚本没传 IMAGE_TAR 时按这一行挑 images/ 里的包 (新包解压覆盖这个文件, 旧包残留也不会挑错)
        echo "image_tar=catfish-poc-central-$ARCH-$STAMP.tar.gz"
    } > "$STAGE/delivery/catfish-poc/BUILD-INFO.txt"
    [ -n "$GIT_DIRTY" ] && echo "  ⚠ central/ 或 delivery/ 有未提交改动, git_sha=$GIT_SHA 描述不全这个包"

    IMG_TAR="$STAGE/delivery/catfish-poc/images/catfish-poc-central-$ARCH-$STAMP.tar.gz"
    echo "→ docker save → $(basename "$IMG_TAR")"
    # shellcheck disable=SC2086
    docker save $ALL_IMGS | gzip -1 > "$IMG_TAR" || { echo "❌ save 失败"; exit 1; }
    echo "  ✓ $(du -h "$IMG_TAR" | cut -f1)"

    # 10/20: 包里文件一律人人可读 (目录可进)。构建机 umask 077 / 本地文件是 600 时 (例 llm-gateway/config/models.yaml),
    # 客户用 root 解包会原样保留 600 + 构建机的 uid, 挂进容器后 catfish (uid 1000) 读不了, gateway 起不来。
    # Docker Desktop (Windows/macOS) 不管挂载文件的权限, 所以一直没暴露; Linux / WSL2 上必现。
    # 包里没有密钥 (.env / 证书 / 密码都在装机时现场生成), 放开读权限没有泄露问题。
    chmod -R a+rX "$STAGE/delivery"

    OUT="$OUT_DIR/catfish-poc-FULL-$ARCH-$PKG_STAMP.tar.gz"
    mkdir -p "$OUT_DIR"
    echo "→ 打包 → $OUT"
    # 10/21: macOS 的 bsdtar 会把扩展属性 (com.apple.provenance / quarantine) 写进包, 客户 Linux 上
    # GNU tar 解包时每个文件刷一行 "Ignoring unknown extended header keyword" —— 不影响解包, 但 IT 看着像包坏了。
    TAR_FLAGS=""
    tar --version 2>/dev/null | grep -q bsdtar && TAR_FLAGS="--no-xattrs --no-mac-metadata"
    # shellcheck disable=SC2086
    COPYFILE_DISABLE=1 tar $TAR_FLAGS -czf "$OUT" -C "$STAGE" delivery || { echo "❌ tar 失败"; exit 1; }

    # ── 验产物 ──────────────────────────────────────────────────────
    #
    # 按 INSTALL.md 的解压步骤反推: 解开后必须是 delivery/catfish-poc/,
    # 客户才能照文档 `cd delivery/catfish-poc/`。结构错了现场会卡在第二步。
    # 9/22: setup.ps1 和 tools/ 也必须在包里。
    #   · setup.ps1 漏了 → Windows 客户没有装机脚本 (deploy.ps1 会去 build,
    #     而包里没源码, 必然失败)。这正是 9/22 之前的状态。
    #   · tools/*.py 漏了 → 两个 wrapper 都调不到共享逻辑, 装机第一步就断。
    #     它们是 .py 不是 .md, 不会被上面那条 `find -name "*.md" -delete` 删掉,
    #     但结构校验必须钉住, 否则哪天改了排除规则没人会发现。
    for must in "delivery/catfish-poc/setup.sh" \
                "delivery/catfish-poc/setup.ps1" \
                "delivery/catfish-poc/tools/envgen.py" \
                "delivery/catfish-poc/tools/sizing.py" \
                "delivery/catfish-poc/tools/seedgen.py" \
                "delivery/catfish-poc/tools/certgen.py" \
                "delivery/catfish-poc/tools/certcheck.py" \
                "delivery/catfish-poc/tools/publichosts.py" \
                "delivery/catfish-poc/renew-cert.sh" \
                "delivery/catfish-poc/renew-cert.ps1" \
                "delivery/catfish-poc/backup.sh" \
                "delivery/catfish-poc/backup.ps1" \
                "delivery/catfish-poc/restore.sh" \
                "delivery/catfish-poc/restore.ps1" \
                "delivery/catfish-poc/tools/backup.py" \
                "delivery/catfish-poc/tools/pgwork.sh" \
                "delivery/catfish-poc/tools/dbroles.sh" \
                "delivery/catfish-poc/tools/build_component_manifest.py" \
                "delivery/catfish-poc/docker-compose.yml" \
                "delivery/catfish-poc/LICENSE" \
                "delivery/catfish-poc/NOTICE.txt" \
                "delivery/catfish-poc/docker-compose.https.yml" \
                "delivery/catfish-poc/docker-compose.http-redirect.yml" \
                "delivery/catfish-poc/llm-gateway/config/models.yaml" \
                "delivery/catfish-poc/identity-server/config/clients.yaml.example" \
                "delivery/catfish-poc/images/catfish-poc-central-$ARCH-$STAMP.tar.gz" \
                "delivery/catfish-poc/linux/install-docker.sh" \
                "delivery/catfish-poc/linux/docker.tgz" \
                "delivery/catfish-poc/linux/docker-compose" \
                "delivery/catfish-poc/linux/docker-version.txt" \
                $( [ "$ARCH" = "amd64" ] && echo "delivery/catfish-poc/windows/setup-wsl.ps1 delivery/catfish-poc/windows/catfish-wsl-boot.ps1 delivery/catfish-poc/windows/catfish-wsl-rootfs-amd64.tar.gz delivery/catfish-poc/windows/wsl.x64.msi" ); do
        if ! tar tzf "$OUT" | grep -qx "$must"; then
            echo "  ❌ 包里缺 $must"
            exit 1
        fi
    done
    # 反向核对: 文档没混进去 (9/12)
    if tar tzf "$OUT" | grep -qE '\.md$|/docs/'; then
        echo "  ❌ 包里混进了文档:"
        tar tzf "$OUT" | grep -E '\.md$|/docs/' | sed 's/^/      /'
        exit 1
    fi
    # 10/20: 不许有「只有属主能读」的文件进包 (见上面 chmod 的说明)
    unreadable=$(tar tvzf "$OUT" | awk '$1 !~ /^l/ && substr($1,8,1) != "r" {print $NF}' | head -5)
    if [ -n "$unreadable" ]; then
        echo "  ❌ 包里有别人读不了的文件 (容器用户会读不了):"; echo "$unreadable" | sed 's/^/      /'; exit 1
    fi
    echo "  ✓ 结构核对通过 · $(du -h "$OUT" | cut -f1)"
    rm -rf "$STAGE"
done

echo ""
echo "═══════════════════════════════════════════════════════"
echo "✅ 完成"
ls -lh "$OUT_DIR"/catfish-poc-FULL-*-"$PKG_STAMP".tar.gz 2>/dev/null | sed 's/^/   /'
echo ""
echo "客户侧装机 (手册在仓库 delivery/catfish-poc/INSTALL.md, 不随包走):"
echo "    tar xzf catfish-poc-FULL-<arch>-$PKG_STAMP.tar.gz"
echo "    cd delivery/catfish-poc/"
echo "    SERVER_IP=<服务器内网IP> ENABLE_HTTPS=1 bash setup.sh"
echo ""
echo "⚠ 给包之前先确认对方机器架构 —— x86_64 服务器用 amd64,"
echo "  鲲鹏/飞腾/Graviton/Apple Silicon 用 arm64。选错装不起来。"
