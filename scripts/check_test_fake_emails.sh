#!/usr/bin/env bash
#
# 测试代码里的邮箱地址只用虚构域名。
#
# 12/09 林舟: 仓库是公开的, 测试照常上传, 但测试里不放任何真实数据。
#
# 为什么要自动检查:
#   测试里写个 alice@icloud.com / linzhou@qq.com 看着无害, 可这些是真的邮箱服务商,
#   地址可能真有人在用 —— 公开仓库里看着就像拿真数据做了测试。12/09 扫出来的那批里
#   还混着一个像真人的 gmail 地址。写测试时顺手一敲就进来了, review 看不出来, 只能靠机器扫。
#
# 怎么写才对:
#   qq.com → qq.example, gmail.com → gmail.example, 公司 → example-corp.cn / example.com。
#   邮件地址的格式、大小写、域名比较这些逻辑, 用虚构域名一样测得到。
#
# 扫哪里: 测试文件 (tests/ 目录、*.test.ts(x)、test_*.py) 和 Rust 源文件
#   (Rust 的单测写在源文件的 mod tests 里)。
#
# 退出码: 0 = 干净 / 1 = 命中
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# 常见的真实公共邮箱服务商。要加新的往这里加。
PROVIDERS='qq\.com|foxmail\.com|163\.com|126\.com|yeah\.net|139\.com|189\.cn|sina\.com|sina\.cn|sohu\.com|aliyun\.com|icloud\.com|me\.com|mac\.com|gmail\.com|googlemail\.com|outlook\.com|hotmail\.com|live\.com|msn\.com|yahoo\.com|proton\.me|protonmail\.com'

hits="$(git ls-files -z \
  | grep -zE '(^|/)(tests?|__tests__)/|\.test\.(ts|tsx|js)$|(^|/)test_[^/]*\.py$|_test\.py$|\.rs$' \
  | xargs -0 grep -nHiE "[A-Za-z0-9._%+-]+@(${PROVIDERS})([^A-Za-z0-9.-]|$)" 2>/dev/null || true)"

if [ -n "$hits" ]; then
  echo "✗ 测试代码里有真实邮箱服务商的地址 —— 换成虚构域名 (qq.example / gmail.example / example.com):"
  echo "$hits" | sed 's/^/    /'
  exit 1
fi
echo "✓ 测试代码里的邮箱地址都是虚构域名"
