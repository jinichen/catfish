#!/usr/bin/env bash
# Build, sign, notarize, and staple the complete offline macOS package.
#
# 10/16: 原名 build-sign-notarize-arm64.sh, 只能打 ARM64。x64 那条走的是
# `npm run tauri:build:x64` —— 它只用 sign-app-local.sh 一把 `--deep` 签整个
# .app, 既不给 entitlements 也不公证。结果是 Intel 包从来没公证过 (1.1.8-x64 实测
# `spctl` rejected / 没票据), 员工机上会被 Gatekeeper 拦。现在两个架构共用这一套。
#
# Required environment (本机实际值, 8/5 填实 —— 占位符每次都要重查一遍):
#   SIGNING_IDENTITY="Developer ID Application: dan takaragi (LNCT7279Z6)"
#   NOTARY_PROFILE="catfish-notary"
#
# 这两个值不是机密: Developer ID 印在每个签过名的二进制里, 公开可读;
# NOTARY_PROFILE 只是钥匙串里一条记录的**名字**, 真正的 app-specific password
# 在钥匙串里, 不在这个文件里。所以可以入库。
#
# 忘了值怎么查:
#   security find-identity -v -p codesigning | grep "Developer ID Application"
#   xcrun notarytool history --keychain-profile catfish-notary   # 能跑通就是对的
#
# 首次在新机器上配 notary profile:
#   xcrun notarytool store-credentials catfish-notary \
#     --apple-id <Apple ID> --team-id LNCT7279Z6
#
# Usage:
#   SIGNING_IDENTITY="Developer ID Application: dan takaragi (LNCT7279Z6)" \
#   NOTARY_PROFILE="catfish-notary" \
#   bash scripts/build-sign-notarize-mac.sh [aarch64|x64]   # 不给架构 = aarch64

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# 目标架构。交叉编译的产物在 target/<rust-triple>/release/, 本机架构的在 target/release/
# —— 跟 make-dmg.sh 同一套判断。本机是 arm64, 所以 x64 一定是交叉编译。
ARCH="${1:-aarch64}"
case "$ARCH" in
  aarch64) TARGET_DIR="$APP_ROOT/src-tauri/target/release/bundle/macos"; DMG_TAG="aarch64" ;;
  x64)     TARGET_DIR="$APP_ROOT/src-tauri/target/x86_64-apple-darwin/release/bundle/macos"; DMG_TAG="x64" ;;
  *) echo "✗ 架构只能是 aarch64 或 x64, 收到: $ARCH" >&2; exit 1 ;;
esac
APP_PATH="$TARGET_DIR/Catfish Companion.app"
# 8/8: 版本号从 package.json 读, 不再硬编码。
#
# 原来这里写死 "0.19.0"。而 Companion 版本号是跟 hermes 钉死的 (见
# check_version_sync.sh), 每次 hermes 升级都要 bump —— 硬编码就意味着每次都得
# 记得改这一行, 而它跟 3 处版本号不在一起, 必漏。漏了的表现是打出来的 dmg 文件名
# 还叫旧版本, 分发时没人分得清手里是哪一版。
APP_VERSION="$(grep -E '^[[:space:]]*"version"[[:space:]]*:' "$APP_ROOT/package.json" \
               | head -1 | sed -E 's/.*"version"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/')"
[ -n "$APP_VERSION" ] || { echo "✗ 从 package.json 读不出版本号" >&2; exit 1; }
DMG_PATH="$HOME/Downloads/Catfish-Companion-${APP_VERSION}-${DMG_TAG}.dmg"
WORK_DIR="$(mktemp -d /tmp/catfish-sign.XXXXXX)"

cleanup() {
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

: "${SIGNING_IDENTITY:?请设置 SIGNING_IDENTITY}"
: "${NOTARY_PROFILE:?请设置 NOTARY_PROFILE}"

# ── 签名机制 ────────────────────────────────────────────────────────────────
#
# 8/5 公证日志 (submission c4fa54ba) 把要求说死了: Apple **会解开 tar.gz**,
# 里面每一个 Mach-O 都要满足三条 —— Developer ID 签名 + 安全时间戳 +
# hardened runtime。三个归档全中: cpython 的解释器和 .so、Chromium 整个
# Chrome for Testing.app、hermes-agent 的 node_modules 原生模块。
#
# 下面两件事是这一版的关键, 都不是"多加个 --deep"能解决的。

# ## 1. 运行时 entitlements —— 不给就等于把浏览器和解释器签死
#
# hardened runtime 默认禁掉 JIT、可写可执行内存、加载非同签名的库。而这三个
# 归档里装的恰好全是靠这些吃饭的东西:
#
#   · Chromium 的 V8    —— 没有 allow-jit 直接崩在渲染进程
#   · node / esbuild    —— 同上
#   · cpython           —— ctypes/cffi 要可写可执行内存; venv 里的 .so 由我们
#                          重签, 但 disable-library-validation 能免掉一整类
#                          "库签名不匹配"的加载失败
#
# 也就是说: 只签不给 entitlements, 公证会过, 但**达华点开浏览器就崩** ——
# 又是一个"我们这边全绿, 现场才炸"。宁可现在多想一步。
cat >"$WORK_DIR/runtime.entitlements" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>com.apple.security.cs.allow-jit</key><true/>
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
  <key>com.apple.security.cs.disable-library-validation</key><true/>
  <key>com.apple.security.cs.allow-dyld-environment-variables</key><true/>
</dict>
</plist>
PLIST
ENTITLEMENTS="$WORK_DIR/runtime.entitlements"

# 10/1: codesign --timestamp 要连 Apple 的时间戳服务器 (timestamp.apple.com)。林舟这台
# 机器上实测直连 5 次断 2 次、走系统代理 (Clash 7897) 次次 502 —— 网络时好时坏, 一次
# "The timestamp service is not available." 就让前面几分钟的编译白跑 (那天连跑两次,
# 分别断在 uv 和 catfish-calendar)。只对这一种错误重试, 别的签名错误照常直接失败,
# 免得把真问题当网络问题吞掉。
#
# 同一天第二次跑: 断了 2.5 分钟, 6 次 (5→80 秒) 没扛住。查下来 timestamp.apple.com 解析到
# 198.18.x.x —— Clash TUN 的 fake-ip, "直连"其实也走 Clash; 根治是 Clash 规则里让
# apple.com 走 DIRECT。脚本这边放宽到 10 次、间隔封顶 60 秒, 能扛 ~7 分钟的断网。
CODESIGN_TS_TRIES=10
codesign_ts() {
  local attempt=1 delay=5 err
  while :; do
    if err="$(codesign "$@" 2>&1)"; then
      [[ -n "$err" ]] && printf '%s\n' "$err"
      return 0
    fi
    # 10/3: 同一件事 codesign 有两种说法 —— 连不上是 "service is not available";
    # 连上了但服务器没给回时间戳是 "A timestamp was expected but was not found"
    # (签 lxml/etree.so 时撞到, 原来只认前一种, 直接退出没重试)
    if ! grep -Eq "timestamp service is not available|A timestamp was expected but was not found" <<<"$err" \
        || [[ $attempt -ge $CODESIGN_TS_TRIES ]]; then
      printf '%s\n' "$err" >&2
      if [[ $attempt -ge $CODESIGN_TS_TRIES ]]; then
        echo "❌ 时间戳服务器连了 $attempt 次都不通 (timestamp.apple.com)。" >&2
        echo "   用 Clash TUN 的话: 规则里加 DOMAIN-SUFFIX,apple.com,DIRECT, 再重跑。" >&2
      fi
      return 1
    fi
    echo "   ↻ 时间戳服务器没响应, ${delay}s 后重试 ($attempt/$((CODESIGN_TS_TRIES - 1)))" >&2
    sleep "$delay"
    attempt=$((attempt + 1)); delay=$((delay * 2)); [[ $delay -gt 60 ]] && delay=60
  done
}

sign_one() {
  codesign_ts --force --options runtime --timestamp \
    --entitlements "$ENTITLEMENTS" --sign "$SIGNING_IDENTITY" "$1"
}

# ## 2. 由内向外签, 而且**不用 --deep**
#
# 上一版对 .app 用的是 `codesign --deep`。日志里 Chromium 报的正是
# "The signature of the binary is invalid" —— Apple 自己的文档写明 --deep
# 只适合应急, 不适合分发: 它对嵌套 bundle 套用外层的参数, 顺序也不受控。
# Chromium 是 framework + 4 个 Helper.app 的嵌套结构, 必须先内后外:
#
#   loose 二进制/dylib → Helper.app → framework 的 Versions/<版本> → 外层 .app
#
# 实现上不写死 Chromium 的结构, 只按**路径深度倒序**签 —— 深的一定在浅的
# 里面, 天然就是由内向外。以后换 Chromium 版本、换目录名都不用回来改。
# 三类要签的东西 —— Mach-O 文件、.framework、.app —— 必须**混在一起**按深度
# 排, 不能分三轮各自排。
#
# 反例就在 Chromium 里 (我第一版真写错了):
#   .../CFT.framework/Versions/151/Helpers/Helper (GPU).app
# Helper.app 住在 framework **里面**。先签完所有 framework 再签所有 .app,
# 等于先给 framework 封了口, 再去改它肚子里的东西 —— 封条当场作废。
#
# 合成一条流按深度倒序就自动对了 (数字是 awk -F'/' 的 NF):
#   14  Helper (GPU).app/Contents/MacOS/Helper (GPU)   ← 最里面的可执行文件
#   11  Helper (GPU).app                                ← 再包起来
#    9  CFT.framework/Versions/151                      ← 再外面一层
#    7  Chrome.app/Contents/MacOS/Chrome
#    4  Chrome.app                                      ← 最后封外层

# 先把 Mach-O 清单**一次性**算出来存文件。
#
# 为什么不是对每个文件跑一次 `file`: hermes-agent-bundle 解开是 node_modules,
# 六万条; 每个起一个进程要十几分钟, 而签名和自检各遍历一次就是翻倍。
#
# 为什么也不是 `file -b -f <清单>` 然后按行对齐 —— 8/5 实测当场炸:
#
#     ❌ file 输出 17 行, 文件却有 15 个
#
# 不是文件名带换行, 是 **macOS 的 file 对 universal binary 会打多行**:
# 一行总述 + 每个架构一行。catfish-calendar 正好是 x86_64+arm64 的胖二进制
# (公证日志里它就被报了两个架构), 一个文件占三行, 15 个文件 17 行, 分毫不差。
# 那条行数核对不是白写的 —— 它拦下的正是一次会静默错位的对齐。
#
# 所以改成直接读魔数, 一个 perl 进程扫完整份清单。判定是确定的, 不用解析
# file 的自然语言输出, 也不受 file 版本影响。perl 是 macOS 自带的。
#
# 清单在调用者的 shell 里算 —— 不在 `< <(...)` 子 shell 里。子 shell 里 exit
# 只杀子 shell, 外层 while 读到空输入 = 一个都没签, 然后一路绿到 Apple 那边。
build_macho_list() {
  local root="$1" out="$2"
  find "$root" -type f >"$out.all"
  perl -ne '
    chomp;
    open(my $fh, "<", $_) or next;
    binmode $fh;
    read($fh, my $m, 8) or next;
    close $fh;
    my $h = lc unpack("H*", substr($m, 0, 4));
    # 瘦二进制: 32/64 位, 大小端各一
    if ($h =~ /^(cffaedfe|cefaedfe|feedface|feedfacf)$/) { print "$_\n"; next; }
    # 胖二进制 (universal): cafebabe 跟 Java .class 撞魔数, 用紧跟的
    # nfat_arch 区分 —— Mach-O 的架构数是个位数, Java 的 major_version 从 45 起
    if ($h eq "cafebabe") { my $n = unpack("N", substr($m,4,4)); print "$_\n" if $n >= 1 && $n <= 16; next; }
    if ($h eq "bebafeca") { my $n = unpack("V", substr($m,4,4)); print "$_\n" if $n >= 1 && $n <= 16; next; }
  ' "$out.all" >"$out"
  rm -f "$out.all"
}

emit_signables() {
  local root="$1" macholist="$2"
  # (a) Mach-O 普通文件 (清单已备好)
  cat "$macholist"
  # (b) 版本化 framework: 签的是 Versions/<版本>, 不是 .framework 本身;
  #     有 Versions/Current 软链时 codesign 认 .framework, 直接给它
  while IFS= read -r fw; do
    if [[ -e "$fw/Versions/Current" ]]; then
      printf '%s\n' "$fw"
    else
      for v in "$fw"/Versions/*/; do
        [[ -d "$v" ]] && printf '%s\n' "${v%/}"
      done
    fi
  done < <(find "$root" -type d -name '*.framework')
  # (c) .app bundle
  find "$root" -type d -name '*.app'
}

sign_tree() {
  local root="$1" quiet="${2:-}" n=0
  local macholist="$WORK_DIR/macho.list"
  build_macho_list "$root" "$macholist"
  # awk -F'/' 的 NF 就是路径深度; $0 整行取回, 带空格的路径不会被切开
  # (Chromium 里满地都是 "Google Chrome for Testing Helper (GPU).app")
  while IFS= read -r target; do
    [[ -n "$quiet" ]] || echo "→ 签名 · $target"
    sign_one "$target"
    n=$((n + 1))
  done < <(emit_signables "$root" "$macholist" \
             | awk -F'/' '{print NF"\t"$0}' | sort -rn | cut -f2-)
  echo "   共签 $n 个 (其中 Mach-O 文件 $(wc -l <"$macholist" | tr -d ' ') 个)"
}

# ## 3. 本地自检 —— 用 Apple 的三条标准, 别再等 30 分钟才知道
#
# 这条线上最贵的不是签错, 是**签了以为签上了**。前两次都是本地
# `spctl -a` / `codesign --verify` 一路绿, 提交上去才被驳回 —— 因为那两个命令
# 验的是 App **自己**的签名, 而 Apple 验的是包里**每一个** Mach-O。
#
# 所以这里照着公证日志里那三条报错逐条自检, 一个文件一次 codesign -dvvv:
#   The binary is not signed with a valid Developer ID  → 查 Authority
#   The signature does not include a secure timestamp   → 查 Timestamp=
#   The executable does not have the hardened runtime   → 查 flags 里的 runtime
# 有一个不过就当场退出, 不做 dmg、不提交。
verify_tree() {
  local root="$1" bad=0 checked=0 out
  local macholist="$WORK_DIR/verify.list"
  build_macho_list "$root" "$macholist"
  while IFS= read -r f; do
    checked=$((checked + 1))
    out="$(codesign -dvvv "$f" 2>&1 || true)"
    if ! grep -q "Authority=Developer ID Application" <<<"$out"; then
      echo "   ✗ 没有 Developer ID 签名 · $f"; bad=$((bad + 1)); continue
    fi
    if ! grep -q "^Timestamp=" <<<"$out"; then
      echo "   ✗ 缺安全时间戳 · $f"; bad=$((bad + 1)); continue
    fi
    if ! grep -qi "flags=.*runtime" <<<"$out"; then
      echo "   ✗ 没开 hardened runtime · $f"; bad=$((bad + 1)); continue
    fi
  done <"$macholist"

  # bundle 的封装单独验 —— 上面那圈只看**文件**, 而 .app / .framework 是否
  # 被正确封口是另一回事: 只要签完 bundle 之后又动了它肚子里的东西, 封条就废了,
  # 而每个文件自己的签名依然完好。这正是"由内向外"顺序写错时的表现, 逐文件检查
  # 一个都抓不到。
  local bundle
  while IFS= read -r bundle; do
    if ! codesign --verify --strict "$bundle" >/dev/null 2>&1; then
      echo "   ✗ bundle 封装无效 (八成是签名顺序不对) · $bundle"
      bad=$((bad + 1))
    fi
  done < <(find "$root" \( -name '*.app' -o -name '*.framework' \) -type d)

  if [[ $bad -gt 0 ]]; then
    echo "❌ $bad/$checked 个二进制没签好 —— 提交上去必被驳回, 就地停" >&2
    exit 1
  fi
  echo "   自检通过 · $checked 个 Mach-O 全部满足 Developer ID + 时间戳 + hardened runtime"
}

# ## 4. wheel 里面还有一层 —— .whl 就是 zip, Apple 也会拆
#
# 8/5 第三次驳回。这一轮新加的 hermes-deps-dist.tar.gz 里躺着 4 个没签的
# Mach-O, 全在 wheel **内部** (实地拆开数的, 不是推测):
#
#   greenlet/_greenlet.cpython-311-darwin.so
#   greenlet/tests/_test_extension.cpython-311-darwin.so
#   greenlet/tests/_test_extension_cpp.cpython-311-darwin.so
#   playwright/driver/node          ← 一整个 115MB 的 Node 二进制
#
# 而脚本对这个归档打的是"共签 0 个" —— 因为它只拆 .tar.gz。Apple 连 zip 一起拆,
# 所以它看得见我看不见的东西。这就是本地全绿、提交必挂的原因。
#
# 重打包 wheel 要动两处, 少一处就是新的坑:
#   · RECORD —— wheel 规范里记着每个文件的 sha256 和字节数。签名会改文件,
#     不更新 RECORD 就是发一个自相矛盾的 wheel。装的时候校不校验取决于
#     pip/uv 的实现, 我在 Linux 沙箱里装不了 macOS wheel, **验不了**;
#     那就别赌 —— 直接把 RECORD 改对, 不管谁校验都成立。
#   · 可执行位 —— playwright/driver/node 是 -rwxr-xr-x, 掉了就起不来。
#     实测 unzip → zip 往返保留权限位 (所以不能用 zip -X)。
#
# 只碰真的含 Mach-O 的 wheel。jieba / pyee / typing_extensions 是纯 Python,
# 原样保留、连解压都不解 —— 不动的东西不会坏。
update_wheel_record() {
  local wdir="$1" rec
  rec="$(find "$wdir" -maxdepth 2 -path '*.dist-info/RECORD' | head -1)"
  if [[ -z "$rec" ]]; then
    echo "❌ wheel 里找不到 .dist-info/RECORD: $wdir" >&2
    exit 1
  fi
  perl -e '
    use strict; use warnings;
    use Digest::SHA;
    use MIME::Base64 qw(encode_base64);
    my ($root, $rec) = @ARGV;
    open(my $in, "<", $rec) or die "open $rec: $!";
    my @out;
    while (my $l = <$in>) {
      chomp $l;
      # RECORD 每行是  路径,sha256=<base64url无填充>,字节数
      # RECORD 自己那行是 "....dist-info/RECORD,," (哈希为空), 匹配不上, 原样留下
      if ($l =~ /^(.*),sha256=[A-Za-z0-9_\-]*,\d+$/) {
        my $p = $1;
        my $f = "$root/$p";
        if (-f $f) {
          my $sha = Digest::SHA->new(256);
          $sha->addfile($f);
          my $b = encode_base64($sha->digest, "");
          $b =~ tr{+/}{-_};        # base64 -> base64url
          $b =~ s/=+$//;           # wheel 规范: 去掉填充
          $l = "$p,sha256=$b," . (-s $f);
        }
      }
      push @out, $l;
    }
    close $in;
    open(my $o, ">", $rec) or die "write $rec: $!";
    print $o "$_\n" for @out;
    close $o;
  ' "$wdir" "$rec"
}

# 10/17: 重签过的 wheel 字节变了, 但 hermes 归档里的 catfish-requirements.txt 还记着
# 原来的 sha256, Companion 用 --require-hashes 离线装 → 「python-deps 失败」(1.1.17 本机
# 升级实况: frozenlist 等带 .so 的 wheel 全对不上; 1.1.16 的 dmg 一样, 只是本机 commit
# 没变不重装, 一直没触发)。把旧哈希原地换成新的; 旧哈希本来就不在清单里, 说明清单和
# wheelhouse 对不上, 就地停。
rehash_requirements() {
  local whl="$1" old="$2" new="$3" req
  req="$(dirname "$(dirname "$whl")")/catfish-requirements.txt"
  [[ -f "$req" ]] || return 0
  if ! grep -q "sha256:$old" "$req"; then
    echo "❌ $(basename "$whl") 原哈希不在 $(basename "$req") 里 —— 清单和 wheelhouse 对不上" >&2
    exit 1
  fi
  sed -i '' "s/sha256:$old/sha256:$new/" "$req"
}

# 签完全量再核一遍: 清单里钉了的包, wheelhouse 里那个 wheel 的哈希都得在清单里,
# 否则装 hermes 必败。setuptools / wheel 不在清单里 (只给 editable 安装当构建后端,
# 那一步不校哈希, 见 build_hermes_wheelhouse.py BUILD_BACKEND), 跳过。
verify_requirements_hashes() {
  local root="$1" req wh whl h name bad=0
  while IFS= read -r req; do
    wh="$(dirname "$req")/wheelhouse"
    [[ -d "$wh" ]] || continue
    for whl in "$wh"/*.whl; do
      name="$(basename "$whl" | cut -d- -f1 | tr 'A-Z_.' 'a-z--')"
      tr 'A-Z_.' 'a-z--' <"$req" | grep -q "^$name==" || continue
      h="$(shasum -a 256 "$whl" | cut -c1-64)"
      grep -q "sha256:$h" "$req" || { echo "❌ $(basename "$whl") 的哈希不在 $req" >&2; bad=$((bad + 1)); }
    done
  done < <(find "$root" -maxdepth 3 -name catfish-requirements.txt)
  if [[ $bad -gt 0 ]]; then
    echo "❌ $bad 个 wheel 和离线安装清单对不上 —— 装 hermes 必败, 就地停" >&2
    exit 1
  fi
  return 0
}

sign_wheels() {
  local root="$1" total=0 n whl wdir old_sha new_sha
  local list="$WORK_DIR/whl.macho"
  while IFS= read -r whl; do
    wdir="$WORK_DIR/whl-unpack"
    rm -rf "$wdir"; mkdir -p "$wdir"
    ( cd "$wdir" && unzip -qq -o "$whl" )
    build_macho_list "$wdir" "$list"
    n="$(wc -l <"$list" | tr -d ' ')"
    if [[ "$n" -eq 0 ]]; then
      echo "   · $(basename "$whl") 纯 Python, 原样保留 (不解不打, 不动就不会坏)"
      rm -rf "$wdir"
      continue
    fi
    echo "   · $(basename "$whl") 内含 $n 个 Mach-O, 逐个签名 + 重写 RECORD"
    while IFS= read -r f; do sign_one "$f"; done <"$list"
    verify_tree "$wdir"
    update_wheel_record "$wdir"
    old_sha="$(shasum -a 256 "$whl" | cut -c1-64)"
    rm -f "$whl"
    ( cd "$wdir" && zip -qq -r "$whl" . )   # 不加 -X, 要保住可执行位
    new_sha="$(shasum -a 256 "$whl" | cut -c1-64)"
    rm -rf "$wdir"
    rehash_requirements "$whl" "$old_sha" "$new_sha"
    total=$((total + n))
  done < <(find "$root" -type f -name '*.whl')
  [[ "$total" -gt 0 ]] && echo "   wheel 内共签 $total 个"
  return 0
}

# 解开后的树的内容指纹 (只看文件内容和路径, 不看 mtime / 属主)
tree_digest() {
  ( cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -c1-64 )
}

sign_archive() {
  local archive="$1"
  local name="$(basename "$archive")"
  local unpack="$WORK_DIR/${name%.tar.gz}"
  local repacked="$WORK_DIR/$name"

  echo "→ 解压并签名 · $archive"
  mkdir -p "$unpack"
  tar xzf "$archive" -C "$unpack"
  local before; before="$(tree_digest "$unpack")"
  sign_wheels "$unpack"          # 先处理嵌套的 zip, 再签外层散文件
  sign_tree "$unpack" quiet
  verify_tree "$unpack"
  verify_requirements_hashes "$unpack"

  # 11/25: 里面没有要签的 (邮件 / 微信读取这种纯 Python 组件), 原归档一字不动。
  # 原来一律用系统 tar 重打 —— 根目录条目带当时的时间和本机属主, 同样内容每版字节都不同;
  # 员工机按归档指纹判断「是不是这个安装包里那一份」, 于是每升一版都白重装一次
  # (build-email-resource.sh 的 repro_tar 做到逐字节一样, 在这里被抹掉了)。
  if [[ "$(tree_digest "$unpack")" == "$before" ]]; then
    echo "   · 没有要签的, 原归档不动"
    rm -rf "$unpack"
    return 0
  fi

  # 8/5: 原来先 find 出顶层条目再 `tar czf ... "${entries[@]}"`。两个毛病:
  #   1. macOS 自带 bash 3.2 下, 空数组展开 "${entries[@]}" 在 `set -u` 里直接
  #      "unbound variable" 退出 —— 归档一旦是空的就炸。
  #   2. 以为 `-C "$unpack" .` 打出的结构完全一样。
  # 12/03: 不一样 —— 每个条目多了 `./` 前缀 (`./python/bin/python3`)。Companion 解内嵌 Python 用
  # --strip-components=1, 只剥掉了 `.`, 于是 1.0.122 起的 Mac 正式包在没装过的机器上装不上。
  # 现在按顶层条目名打 (不带 `./`), 和源码里的归档一个结构; 能走到这里说明里面有签过的文件, 不会是空的。
  local entries=()
  while IFS= read -r -d '' entry; do entries+=("${entry#./}"); done \
    < <(cd "$unpack" && find . -mindepth 1 -maxdepth 1 -print0 | LC_ALL=C sort -z)
  tar czf "$repacked" -C "$unpack" "${entries[@]}"
  if tar tzf "$repacked" | grep '^\./' >/dev/null; then  # 不用 -q: pipefail 下 tar 会吃 SIGPIPE
    echo "❌ 重打的 $name 里还有 ./ 开头的条目" >&2
    exit 1
  fi
  cp "$repacked" "$archive"
  rm -rf "$unpack" "$repacked"   # chromium 解开近 1G, 三个归档同时留着会撑爆 /tmp
}

echo "=== 构建完整 $DMG_TAG App ==="
cd "$APP_ROOT"
# 12/03: Rust 会把源码绝对路径 (报错位置) 编进程序, 里面带着打包机的用户目录
# (~/.cargo/registry/..., 仓库路径)。统一换成 "~", 不把打包人的账户名发出去。
# mac target 在 .cargo/config.toml 里没有 rustflags, 用环境变量不会盖掉别的设置。
export RUSTFLAGS="${RUSTFLAGS:+$RUSTFLAGS }--remap-path-prefix=$HOME=~"
npm run tauri:build:clean
# 9/28: 清掉旧版本留下的编译产物 (见脚本头)
if [[ "$ARCH" == x64 ]]; then
  node scripts/prune-rust-target.mjs release x86_64-apple-darwin
else
  node scripts/prune-rust-target.mjs release
fi
# 9/28: 邮件组件资源包每次打包都重建 —— 它不跟前端一起编译, 手动漏跑一次就会
# 打出"前端是新的、邮件组件是旧的"包 (见 scripts/refresh-email-resource.mjs)
node scripts/refresh-email-resource.mjs "$DMG_TAG"
if [[ "$ARCH" == x64 ]]; then
  npx tauri build --bundles app --target x86_64-apple-darwin --config src-tauri/tauri.x64.conf.json
else
  npx tauri build --bundles app --config src-tauri/tauri.aarch64.conf.json
fi

if [[ ! -d "$APP_PATH" ]]; then
  echo "❌ 找不到构建产物：$APP_PATH" >&2
  exit 1
fi

# 打错架构的包签名公证照样会过 (Rosetta 2 透明转译, 没有任何报错), 员工只觉得"慢";
# 企业禁装 Rosetta 则 hermes 直接起不来。所以在签名前先钉死架构 (P3.5.83 的教训)。
bash "$SCRIPT_DIR/verify-app-arch.sh" "$DMG_TAG" "$APP_PATH"

# 12/03: 程序和前端产物里不许有打包机的用户目录 (上面 RUSTFLAGS 的回归守护)
HOME_HITS=$(strings -n 6 "$APP_PATH/Contents/MacOS/"* 2>/dev/null | grep -c "$HOME/" || true)
DIST_HITS=$( (grep -rl "$HOME/" "$APP_ROOT/dist" 2>/dev/null || true) | wc -l | tr -d ' ')  # 没命中时 grep 退 1, pipefail 下会让整个脚本静默退出
if [[ "$HOME_HITS" != 0 || "$DIST_HITS" != 0 ]]; then
  echo "❌ 程序里有 $HOME_HITS 处、前端产物里有 $DIST_HITS 个文件带着打包机用户目录 $HOME" >&2
  exit 1
fi
echo "✓ 程序和前端产物里没有打包机用户目录"

# 8/5: 直接遍历 Contents/Resources 里的 Mach-O。
#
# Apple 公证驳回 (submission 8c3f698a) 的唯一硬错误就是这个:
#   Contents/Resources/catfish-calendar —— The binary is not signed.
#   (x86_64 和 arm64 两个架构各报 3 条: 没签名 / 没安全时间戳 / 没 hardened runtime)
#
# 原来只签 Contents/Resources/resources/mac/, 而 catfish-calendar 在**上一层**,
# 于是从来没被签过 —— 而且构建、签 App、做 dmg、spctl 全部一路绿, 直到提交给
# Apple 才炸。又是一个"本地全过、外部才发现"。
#
# 非 Mach-O (例如 mac 资源里的文本和归档) 自然跳过。
# Windows 资源由 tauri.windows.conf.json 只在 Windows 构建时加入，不能依赖
# 这里的 Mach-O 过滤来掩盖跨平台资源混包。
MAC_RESOURCES="$APP_PATH/Contents/Resources"

echo "=== 签名 App 内直接二进制 ==="
sign_tree "$MAC_RESOURCES"
verify_tree "$MAC_RESOURCES"

# 8/5: 这一段以前**一次都没执行过**。
#
# 原来写死三条路径 `$MAC_RESOURCES/cpython-3.11.15-embed.tar.gz` 等, 但归档的真实
# 位置是 `$MAC_RESOURCES/resources/mac/cpython-3.11.15-embed.tar.gz` —— tauri.
# aarch64.conf.json 里 "resources/mac-aarch64/X": "./resources/mac/X", 目标端多一层
# `resources/mac/`。于是 `if [[ -f ... ]]` 每次都为假, 三个归档全部跳过, 而 for 循环
# 悄无声息地走完 —— 日志里"=== 签名归档内运行时 ==="下面一行都没有, 谁也没看出来。
# 又是一次"检查写了, 但恒假", 跟 catfish-calendar 漏签是同一个病。
#
# 只扫描 resources/mac。Windows 归档属于另一条构建产线，不能在 macOS 签名时
# 解压，也不能把占位文件是否可识别交给签名脚本猜。
MAC_RUNTIME_RESOURCES="$MAC_RESOURCES/resources/mac"
[ -d "$MAC_RUNTIME_RESOURCES" ] || {
  echo "✗ 找不到 macOS runtime 资源目录: $MAC_RUNTIME_RESOURCES" >&2
  exit 1
}

echo "=== 签名归档内运行时 ==="
while IFS= read -r -d '' archive; do
  sign_archive "$archive"
done < <(find "$MAC_RUNTIME_RESOURCES" -type f -name '*.tar.gz' -print0)

# ── 公证 / 钉票据 (10/21 抽出来, App 和 dmg 共用) ─────────────────────

# 提交公证并等结果。notarytool --wait 在审核**不通过** (Invalid) 时退出码也可能是 0,
# 所以看输出里的 status, 不是 Accepted 就把 Apple 的日志打出来并退出。
# 10/22: 公证凭据存在钥匙串里, **屏幕锁着时读不到** (notarytool 报 "No Keychain password item found")。
# 打包要几十分钟, 人一走开屏幕就锁 —— 10/21 23:18、10/22 11:47 两次都是 App 刚公证完、轮到 DMG 时
# 屏幕关了, 整包白打。凭据没丢, 解锁就又能读。所以读不到就等 (最多 2 小时), 不直接判失败。
wait_notary_credentials() {
  local i
  xcrun notarytool history --keychain-profile "$NOTARY_PROFILE" >/dev/null 2>&1 && return 0
  echo "   ⏸ 钥匙串里的公证凭据 ($NOTARY_PROFILE) 读不到 —— 多半是屏幕锁了。解锁这台 Mac 后自动继续 (最多等 2 小时)…"
  for i in $(seq 1 240); do
    sleep 30
    if xcrun notarytool history --keychain-profile "$NOTARY_PROFILE" >/dev/null 2>&1; then
      echo "   ▶ 凭据能读了, 继续公证"
      return 0
    fi
  done
  echo "❌ 等了 2 小时公证凭据仍读不到。解锁后确认: xcrun notarytool history --keychain-profile $NOTARY_PROFILE" >&2
  echo "   真丢了就重存: xcrun notarytool store-credentials $NOTARY_PROFILE --team-id <团队 ID>" >&2
  exit 1
}

notarize_or_die() {
  local target="$1" out sub_id status i
  wait_notary_credentials
  out=$(xcrun notarytool submit "$target" --keychain-profile "$NOTARY_PROFILE" --wait 2>&1) || true
  if echo "$out" | grep -q "No Keychain password item found"; then
    # 提交那一刻刚好锁屏: 还没提交上去, 等解锁后重提一次
    wait_notary_credentials
    out=$(xcrun notarytool submit "$target" --keychain-profile "$NOTARY_PROFILE" --wait 2>&1) || true
  fi
  # 10/22: 连 Apple 时 TLS 握手失败 (NSURLErrorDomain -1200) 发生在上传之前, 没拿到提交 ID,
  # Apple 那边什么都没收到 —— 隔一分钟重新提交, 最多再试 3 次。拿到 ID 的不重提 (见下)。
  for i in 1 2 3; do
    echo "$out" | grep -qE '^ *id:' && break
    echo "$out" | grep -qE 'TLS error|NSURLErrorDomain|connectTimeout|network connection was lost' || break
    echo "   连 Apple 公证服务失败 (还没上传), 60 秒后重新提交 (第 $i/3 次) ——"
    sleep 60
    wait_notary_credentials
    out=$(xcrun notarytool submit "$target" --keychain-profile "$NOTARY_PROFILE" --wait 2>&1) || true
  done
  echo "$out"
  sub_id=$(echo "$out" | awk '/^ *id:/{print $2; exit}')
  status=$(echo "$out" | awk -F': ' '/^ *status:/{s=$2} END{print s}')
  # 10/21: --wait 等结果时网络断一下 (HTTPClientError.connectTimeout) 就退出, 而 Apple
  # 那边其实还在审 (notarytool info 查是 In Progress)。已经拿到提交 ID 的, 按 ID 接着查,
  # 不重新提交。只有 Apple 明确给了结论 (Invalid / Rejected) 才算没通过。
  # 10/22: 连接断在**上传过程中** (拿到 ID 之后 connectTimeout) 时, Apple 那边这个提交永远停在
  # In Progress —— 两次实测 1 小时都不出结果, 重新提交同一个文件 7–12 分钟就过。所以按 ID 查
  # 25 分钟还没结论, 就重提一次 (最多重提 2 次), 新提交照样按 ID 接着查。
  # 10/23: 每次提交 (含重提) 后都看一眼: 拿到 ID 却没有「Successfully uploaded file」= 上传本身断了,
  # Apple 那边永远不会出结论 —— 立即重提。上传完整的才按 ID 查结论 (最多 25 分钟), 还没结论再重提。
  # (10/22 版只检查第一次提交, 重提的那次又断在上传时, 照样空等 25 分钟。)
  local resubmits=0 max_resubmits=4 why
  while [ -n "$sub_id" ] && [ "$status" != "Accepted" ] && [ "$status" != "Invalid" ] && [ "$status" != "Rejected" ]; do
    if ! echo "$out" | grep -q "Successfully uploaded file"; then
      why="上传没传完 (没有 Successfully uploaded file)"
    else
      echo "   等公证结果时连接断了, 按提交 ID $sub_id 接着查 (最多 25 分钟) ——"
      for i in $(seq 1 50); do
        # 12/04: 查的那一下也会断 (TLS -1200); set -e + pipefail 下不兜住整个脚本当场退出, 白打一轮包
        status=$(xcrun notarytool info "$sub_id" --keychain-profile "$NOTARY_PROFILE" 2>/dev/null \
          | awk -F': ' '/^ *status:/{print $2; exit}') || status=""
        case "$status" in
          Accepted|Invalid|Rejected) break ;;
        esac
        sleep 30
      done
      echo "  status: ${status:-查不到}"
      case "$status" in Accepted|Invalid|Rejected) break ;; esac
      why="25 分钟没结论"
    fi
    if [ "$resubmits" -ge "$max_resubmits" ]; then
      break
    fi
    resubmits=$((resubmits + 1))
    echo "   提交 $sub_id $why, 重新提交 (第 $resubmits/$max_resubmits 次) ——"
    wait_notary_credentials
    out=$(xcrun notarytool submit "$target" --keychain-profile "$NOTARY_PROFILE" --wait 2>&1) || true
    echo "$out"
    sub_id=$(echo "$out" | awk '/^ *id:/{print $2; exit}')
    status=$(echo "$out" | awk -F': ' '/^ *status:/{s=$2} END{print s}')
  done
  if [ "$status" != "Accepted" ]; then
    echo "❌ 公证没通过: $target (status: ${status:-未知})" >&2
    [ -n "$sub_id" ] && xcrun notarytool log "$sub_id" --keychain-profile "$NOTARY_PROFILE" >&2 || true
    exit 1
  fi
}

# 钉票据, 带重试 (原来 dmg 那段的逻辑, 说明见下)。
staple_with_retry() {
  local target="$1"
  STAPLE_TRIES=20        # 20 × 60s = 最多等 20 分钟
  STAPLE_OK=0
  for i in $(seq 1 "$STAPLE_TRIES"); do
    if xcrun stapler staple "$target"; then
      STAPLE_OK=1
      break
    fi
    if [[ "$i" -lt "$STAPLE_TRIES" ]]; then
      echo "   票据还没上架 (第 $i/$STAPLE_TRIES 次), 60 秒后重试 ——"
      echo "   审核已经 Accepted, 这只是 Apple 那边 CDN 的时间差, 包没问题"
      sleep 60
    fi
  done
  if [[ "$STAPLE_OK" -ne 1 ]]; then
    echo "❌ 等了 $STAPLE_TRIES 分钟票据仍未上架。$target 本身是好的 (审核 Accepted),"
    echo "   过一会儿单独跑这条即可, **不用重新编译公证**:"
    echo "     xcrun stapler staple \"$target\" && xcrun stapler validate \"$target\"" >&2
    exit 1
  fi
  # staple 自己已经验过一次; 这里再验是去 Apple 查一遍, 网络抖 (TLS -1200, Error 68) 会误报 —— 重试
  for i in 1 2 3; do
    xcrun stapler validate "$target" && return 0
    sleep 20
  done
  echo "❌ $target 钉好了票据, 但复核连续 3 次失败 (多半是连 Apple 的网络问题), 稍后手动: xcrun stapler validate \"$target\"" >&2
  exit 1
}

echo "=== 签名 App ==="
codesign_ts --deep --force --options runtime --timestamp \
  --sign "$SIGNING_IDENTITY" "$APP_PATH"

# 10/1: 主程序要录麦克风 (会议录音改成进程内 cpal 录, 不再起外部 ffmpeg)。
# hardened runtime 下没有 audio-input entitlement, 录到的是静音而且不报错 ——
# `tauri dev` 不签名所以一切正常, 只有正式包会坏。
#
# 只给外层 App 加, 不放进上面那条 --deep: --deep 会把同一组参数套到 Resources 里
# 每个散装二进制 (uv / catfish-calendar) 上, 它们不该拿到麦克风权限。
# 不带 --deep 重签外层 = 只换主程序的签名和 bundle 封条, 里面已签好的不动。
cat >"$WORK_DIR/app.entitlements" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>com.apple.security.device.audio-input</key><true/>
  <key>com.apple.security.device.camera</key><true/>
</dict>
</plist>
PLIST
codesign_ts --force --options runtime --timestamp \
  --entitlements "$WORK_DIR/app.entitlements" \
  --sign "$SIGNING_IDENTITY" "$APP_PATH"
if ! codesign -d --entitlements - "$APP_PATH" 2>/dev/null | grep -q "com.apple.security.device.audio-input"; then
  echo "❌ 主程序没带上 audio-input entitlement, 正式包录音会是静音" >&2
  exit 1
fi
# 11/21 换机直传扫二维码: 没有 camera entitlement, 正式包里 getUserMedia 直接失败 (dev 不签名照样能用, 同上)
if ! codesign -d --entitlements - "$APP_PATH" 2>/dev/null | grep -q "com.apple.security.device.camera"; then
  echo "❌ 主程序没带上 camera entitlement, 换机直传扫不了码" >&2
  exit 1
fi
codesign --verify --deep --strict --verbose=2 "$APP_PATH"
# --deep 会把 Resources 里的二进制重签一遍。它用的是同一组参数 (runtime +
# timestamp), 理论上不会退化 —— 但"理论上"正是前两次栽跟头的地方, 再验一次。
# 这次只剩 uv / catfish-calendar 两个, 几秒钟的事。
verify_tree "$MAC_RESOURCES"

# 10/21: App 本身也要公证 + 钉票据。
#
# 原来只公证、钉 dmg —— dmg 是钉了, 里面的 App 没有。员工把 App 拖进「应用程序」
# 之后, Gatekeeper 检查的是 **App**: 联网时向 Apple 在线查得到公证记录, 照常放行;
# 断网 / 内网够不着 Apple 时查不到, 就报「无法验证开发者」。客户现场多半是后一种。
# (spctl 对 App 报 accepted 也看不出来 —— 它在线查到了; stapler validate 才说没票据。)
#
# 顺序必须是 App 先公证钉好 → 再做 dmg: 钉票据会往 App 里写东西, dmg 要装钉好的那份。
echo "=== App 提交公证 ==="
APP_ZIP="$WORK_DIR/app-notarize.zip"
rm -f "$APP_ZIP"
ditto -c -k --keepParent "$APP_PATH" "$APP_ZIP"
notarize_or_die "$APP_ZIP"
rm -f "$APP_ZIP"
echo "=== App 钉公证票据 ==="
staple_with_retry "$APP_PATH"

echo "=== 制作并签名 DMG ==="
bash "$SCRIPT_DIR/make-dmg.sh" "$DMG_TAG"
codesign_ts --force --timestamp --sign "$SIGNING_IDENTITY" "$DMG_PATH"
codesign --verify --verbose=2 "$DMG_PATH"

echo "=== DMG 提交公证 ==="
notarize_or_die "$DMG_PATH"

# 8/5: 审核 Accepted 之后立刻 staple 会扑空。
#
#     CloudKit query ... failed due to "Record not found"
#     The staple and validate action failed! Error 65.
#
# notarytool --wait 返回的是"**审核**通过", 而 stapler 要去 CloudKit
# (api.apple-cloudkit.com/.../ticket-delivery) 取票据 —— 票据发布到 CDN 比
# 审核完成晚一步。实测签名时间戳 12:07:14, 12:12 查还是 NOT_FOUND。
#
# 这跟包本身无关, 重编译、重公证都没用, 只能等票据上架。所以改成重试。
#
# 达华现场无外网, 这一步**不能跳**: 没装订的话 Gatekeeper 要联网向 Apple
# 查公证记录才放行, 离线机器直接被拦。装订就是把票据钉进 dmg, 让它自己能验。
echo "=== DMG 钉公证票据 ==="
staple_with_retry "$DMG_PATH"

# 10/21: 最后从**成品 dmg 里**验一遍 App 带着票据 —— 不信前面的步骤, 只信交出去的东西。
# 以后谁把 App 公证那段删了 / 顺序弄反了, 这里直接红, 不会再悄悄发出一个 App 没票据的包。
echo "=== 验成品: dmg 里的 App 带票据 ==="
CHECK_MNT="$WORK_DIR/dmg-check"
mkdir -p "$CHECK_MNT"
hdiutil attach -nobrowse -readonly -mountpoint "$CHECK_MNT" "$DMG_PATH" >/dev/null
# 10/22: 刚挂载就验偶尔误报「没票据」(同一个 dmg 手动重挂再验是好的) —— 隔几秒再验, 三次都不过才算
app_ticket_ok=0
for _ in 1 2 3; do
  if xcrun stapler validate "$CHECK_MNT/Catfish Companion.app" >/dev/null 2>&1; then
    app_ticket_ok=1
    break
  fi
  sleep 5
done
if [ "$app_ticket_ok" != 1 ]; then
  hdiutil detach "$CHECK_MNT" >/dev/null 2>&1 || true
  echo "❌ dmg 里的 App 没有公证票据 —— 离线 / 内网的 Mac 打开会报「无法验证开发者」" >&2
  exit 1
fi
hdiutil detach "$CHECK_MNT" >/dev/null 2>&1 || true
echo "   ✓ dmg 和里面的 App 都钉着票据"

echo "✅ 完成：$DMG_PATH"
