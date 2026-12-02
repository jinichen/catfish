#!/usr/bin/env bash
# 把 catfish 的 SOUL.md 接管 ~/.hermes/SOUL.md，让 Hermes 加载鲶鱼/小鲶身份。
#
# 安全设计：
#   - 如果 ~/.hermes/SOUL.md 已存在且不是我们的软链 -> 备份成 SOUL.md.before-catfish
#   - 用软链而不是复制：catfish 仓库改 SOUL.md 立刻生效，方便迭代
#   - 幂等：重复跑只会刷新软链不会重复备份
#
# 卸载：bash uninstall.sh
#   会删软链；如果有 SOUL.md.before-catfish 备份会还原

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOUL_SRC="$SCRIPT_DIR/SOUL.md"
SOUL_DST="$HOME/.hermes/SOUL.md"
BACKUP="$HOME/.hermes/SOUL.md.before-catfish"

# 5/13 拆分: 客户特定段独立文件 (CATFISH_CUSTOMER env 决定 gateway 注入哪份)
# 默认空 (跟 Companion / 中央 10/31 起一致): 没设 CATFISH_CUSTOMER 就不装客户段.
# 客户 SOUL 由中央下发, 仓库里不带; 本地调试要装就把 SOUL_<客户>.md 放本目录再设 env.
# bash 3.2 (mac 默认) 不支持 ${VAR^^}, 用 tr 大写
CUSTOMER="${CATFISH_CUSTOMER:-}"
CUSTOMER_UPPER="$(echo "$CUSTOMER" | tr '[:lower:]' '[:upper:]')"
SOUL_CUSTOMER_SRC="$SCRIPT_DIR/SOUL_${CUSTOMER_UPPER}.md"   # 例 SOUL_ACME.md
SOUL_CUSTOMER_DST="$HOME/.hermes/SOUL_${CUSTOMER_UPPER}.md"

GREEN='\033[32m'; YELLOW='\033[33m'; RESET='\033[0m'
ok()   { echo -e "    ${GREEN}OK${RESET} $*"; }
warn() { echo -e "    ${YELLOW}警告${RESET} $*"; }

echo "=== Catfish identity (SOUL.md) installer ==="

if [ ! -f "$SOUL_SRC" ]; then
    echo "源文件不存在：$SOUL_SRC"
    exit 1
fi

mkdir -p "$(dirname "$SOUL_DST")"

# 备份现有 SOUL.md（仅当不是我们的软链时）
# 5/13 重构: 不再 exit 0, 让客户特定 SOUL 也跑到 (老 install 在 SOUL.md 已是软链时
# 直接 exit, 客户 SOUL 永远装不上). 改成"主 SOUL 已是最新就跳过软链, 但流程继续".
SOUL_NEEDS_LINK=1
if [ -L "$SOUL_DST" ]; then
    target="$(readlink "$SOUL_DST")"
    if [ "$target" = "$SOUL_SRC" ]; then
        ok "$SOUL_DST 已是最新软链 (跳过)"
        SOUL_NEEDS_LINK=0
    else
        # 是其他软链，删掉准备替换
        rm "$SOUL_DST"
    fi
elif [ -f "$SOUL_DST" ]; then
    if [ ! -f "$BACKUP" ]; then
        cp "$SOUL_DST" "$BACKUP"
        ok "已备份原 SOUL.md → $BACKUP"
    else
        warn "$BACKUP 已存在，不覆盖（保留你最早一次的原始 SOUL.md）"
    fi
    rm "$SOUL_DST"
fi

if [ "$SOUL_NEEDS_LINK" = "1" ]; then
    ln -s "$SOUL_SRC" "$SOUL_DST"
    ok "$SOUL_DST → $SOUL_SRC"
fi

# 5/13: 同步装客户特定 SOUL (例 CATFISH_CUSTOMER=acme 装 SOUL_ACME.md); 没设客户就跳过
if [ -z "$CUSTOMER" ]; then
    ok "没设 CATFISH_CUSTOMER, 不装客户特定 SOUL"
elif [ -f "$SOUL_CUSTOMER_SRC" ]; then
    if [ -L "$SOUL_CUSTOMER_DST" ] && [ "$(readlink "$SOUL_CUSTOMER_DST")" = "$SOUL_CUSTOMER_SRC" ]; then
        ok "客户特定 SOUL 已是最新软链 ($CUSTOMER)"
    else
        rm -f "$SOUL_CUSTOMER_DST"
        ln -s "$SOUL_CUSTOMER_SRC" "$SOUL_CUSTOMER_DST"
        ok "$SOUL_CUSTOMER_DST → $SOUL_CUSTOMER_SRC (客户=$CUSTOMER)"
    fi
else
    warn "客户特定 SOUL 不存在: $SOUL_CUSTOMER_SRC (CATFISH_CUSTOMER=$CUSTOMER), 跳过"
fi

# 5/13 BL-SOUL-SCENARIO P2: 装场景子 SOUL (gateway 按 tool 候选自动注入)
# 现有 2 个: SOUL_BROWSER (浏览器自动化), SOUL_EXECUTE_CODE (sandbox 红线).
# 后续加新场景 (SOUL_SECRET / SOUL_SKILL) 加到这个数组就行.
for SCENARIO_NAME in SOUL_BROWSER SOUL_EXECUTE_CODE; do
    SCENARIO_SRC="$SCRIPT_DIR/${SCENARIO_NAME}.md"
    SCENARIO_DST="$HOME/.hermes/${SCENARIO_NAME}.md"
    if [ ! -f "$SCENARIO_SRC" ]; then
        warn "$SCENARIO_NAME 源文件不存在: $SCENARIO_SRC, 跳过"
        continue
    fi
    if [ -L "$SCENARIO_DST" ] && [ "$(readlink "$SCENARIO_DST")" = "$SCENARIO_SRC" ]; then
        ok "$SCENARIO_NAME 已是最新软链"
    else
        rm -f "$SCENARIO_DST"
        ln -s "$SCENARIO_SRC" "$SCENARIO_DST"
        ok "$SCENARIO_DST → $SCENARIO_SRC"
    fi
done

# heredoc 里混中文 + $var 在某些 bash 版本下会踩 set -u 的 Unicode 边界 bug，
# 临时关掉 -u，EOF 后恢复。
set +u
cat <<EOF

=== 装好了 ===

下一步：
    SOUL.md 是每条消息现读的，不用重启 hermes
    在 hermes 里发：你是谁？
    看回复是不是以"我是小鲶"开头

预期：
    回复以"我是小鲶"开头，不再出现 "Hermes" / "Nous Research" / "AI 助手"
    语气直接、不堆套话、跟你像同事讨论

不满意改 SOUL.md：
    编辑 ${SOUL_SRC}（catfish 仓库内，软链立即生效）
    下一条消息就用新 SOUL

卸载：
    bash $SCRIPT_DIR/uninstall.sh
EOF
set -u
