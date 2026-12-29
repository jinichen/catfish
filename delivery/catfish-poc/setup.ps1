<#
.SYNOPSIS
    Catfish 中央服务一键装机 —— Windows 原生

.DESCRIPTION
    setup.sh 的 Windows 版, 步骤和判据完全一致。

    ⚠ 这**不是** central/deploy.ps1。那个脚本跑 `docker compose build --pull`,
      在客户机器上必然失败 —— 交付包里只有镜像和配置, 没有源码, 而且 --pull
      会去 docker.io 拉 postgres/nginx, 内网直接挂。deploy.ps1 是给**我们自己
      有源码的机器**用的, 从来不该进交付包。

    ── 两份实现怎么保证不跑偏 ──────────────────────────────────

    没有"两份实现"。真正容易出错的三段逻辑都在 tools/ 下的 Python 里, 这个
    脚本和 setup.sh 调的是同一个文件:

        tools/envgen.py    生成/升级 .env (密钥保留、备份、派生配置)
        tools/seedgen.py   identity 的 users.yaml / clients.yaml
        tools/certgen.py   自签证书体系 (CA 十年 + 服务器证书 397 天)

    它们跑在 catfish-identity 镜像里 —— Docker 本来就是硬前提, 所以宿主机
    不需要 openssl / python / sed。这正是 Windows 装不了的老原因:
    setup.sh 靠 openssl 和 /dev/urandom, Windows 两个都没有。

    这个脚本自己只干平台相关的事: 探 IP、load 镜像、起 compose、验健康。

.PARAMETER ServerIp
    服务器 IP。不传则自动探测并让你确认。

.PARAMETER EnableHttps
    1 = web 容器额外监听 443 (默认) · 0 = 只跑 HTTP。
    ⚠ 裸 IP + HTTP 时员工浏览器会**卡在"加载中…"且不报错** —— 前端 PKCE
      要 crypto.subtle, 浏览器只在安全上下文提供它。所以默认 HTTPS。

.PARAMETER LocalOnly
    1 = 单机模式: 服务器 IP 用 127.0.0.1, 只有这台电脑自己能用 (客户端也装在这台, 演示 / 单机试用)。

.PARAMETER Upgrade
    1 = 升级 (保留现有 .env / 数据 / 证书, 不从 .env.example 覆盖)

.PARAMETER ImageTar
    镜像 tar 路径。不传则自动找 images\*.tar.gz。

.PARAMETER RegenEnvOnly
    1 = 只重生成 .env 就退出, 不碰 docker。改 IP 时用。

.PARAMETER People
    12/29 大概多少人用。按人数和这台机器的配置自动选「试用」(50 人以内) 或「标准」模式, 参数算好写进 .env。
    不写: 新装时会问一句; 升级 / 重跑原样保留现场的参数。写了: 不问, 按这个人数重算。

.PARAMETER DeployMode
    trial = 试用 · standard = 标准。不写 = 按人数自动。

.PARAMETER BackupDir
    12/29 每天的自动备份另存到哪 (D:\backup 或 \\服务器\共享)。不写也备, 存在装机目录的 backups\。
    写了就记进 backup.conf, 以后不用再写; none = 不另存。恢复用 restore.ps1。

.PARAMETER BackupKeep
    保留最近几份, 默认 7。

.PARAMETER SkipBackup
    1 = 升级前不先备份 (默认会备, 备不成就停下)。

.PARAMETER PublicHost
    11/08 IP + 域名同时用: IP 之外的对外地址, 逗号分隔, 每项 域名或公网 IP [:外面实际打开的 https 端口]。
    例 catfish.example.com  /  203.0.113.7:8443,catfish.example.com (公网映射换了端口时写对外端口)。
    内网员工照旧用 https://<IP>。写进 .env, 以后重跑 / 升级不写就沿用; none = 去掉。必须 HTTPS。

.PARAMETER TlsCert
    域名的正式证书 (fullchain, PEM), 跟 -TlsKey 成对。校验通过后拷到 certs\official\, 以后升级沿用。
    只给域名用 (公网 CA 不给 IP 签证书, IP 仍走内部证书)。自动续期不碰它, 换证书就带新的再跑一次。

.PARAMETER TlsKey
    正式证书的私钥 (PEM, 不带密码)。

.EXAMPLE
    # 首次装机 (自动探 IP, 默认 HTTPS)
    powershell -ExecutionPolicy Bypass -File .\setup.ps1

.EXAMPLE
    # 指定 IP
    powershell -ExecutionPolicy Bypass -File .\setup.ps1 -ServerIp 192.168.100.50

.EXAMPLE
    # IP + 域名, 域名用正式证书
    powershell -ExecutionPolicy Bypass -File .\setup.ps1 -ServerIp 192.168.100.50 `
        -PublicHost catfish.example.com -TlsCert C:\ssl\fullchain.pem -TlsKey C:\ssl\privkey.pem

.EXAMPLE
    # 升级
    powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Upgrade 1 `
        -ImageTar .\images\catfish-poc-central-amd64-20260922.tar.gz

.NOTES
    前置: Docker Desktop (WSL2 后端) 装好**并且引擎在跑** —— 装了 ≠ 起了。
    提示"禁止运行脚本"时用: powershell -ExecutionPolicy Bypass -File .\setup.ps1
#>
[CmdletBinding()]
param(
    [string]$ServerIp = $env:SERVER_IP,
    [ValidateSet('', '0', '1')][string]$EnableHttps = $env:ENABLE_HTTPS,
    [ValidateSet('0', '1')][string]$Upgrade = $(if ($env:UPGRADE) { $env:UPGRADE } else { '0' }),
    [ValidateSet('0', '1')][string]$LocalOnly = $(if ($env:LOCAL_ONLY) { $env:LOCAL_ONLY } else { '0' }),
    [string]$ImageTar = $env:IMAGE_TAR,
    [ValidateSet('0', '1')][string]$RegenEnvOnly = $(if ($env:REGEN_ENV_ONLY) { $env:REGEN_ENV_ONLY } else { '0' }),
    [string]$HttpsPort = $env:CATFISH_HTTPS_PORT,
    [string]$GatewayWorkers = $env:GATEWAY_WORKERS,
    [string]$IdentityWorkers = $env:IDENTITY_WORKERS,
    [string]$People = $env:PEOPLE,
    [ValidateSet('', 'trial', 'standard')][string]$DeployMode = $env:DEPLOY_MODE,
    [string]$PublicHost = $env:PUBLIC_HOST,
    [string]$TlsCert = $env:TLS_CERT,
    [string]$TlsKey = $env:TLS_KEY,
    [string]$BackupDir = $env:BACKUP_DIR,
    [string]$BackupKeep = $env:BACKUP_KEEP,
    [ValidateSet('0', '1')][string]$SkipBackup = $(if ($env:SKIP_BACKUP) { $env:SKIP_BACKUP } else { '0' }),
    [string]$AdminPassword = $(if ($env:ADMIN_PASSWORD) { $env:ADMIN_PASSWORD } else { 'catfish_2026' }),
    [ValidateSet('0', '1')][string]$SkipImageLoad = $(if ($env:SKIP_IMAGE_LOAD) { $env:SKIP_IMAGE_LOAD } else { '0' })
)

$ErrorActionPreference = 'Stop'
# PowerShell 默认把 stderr 当错误。docker 往 stderr 打进度是正常的, 不拦。
$PSNativeCommandUseErrorActionPreference = $false
# PowerShell 7.3+ 才认 $PSNativeCommandUseErrorActionPreference; Windows 自带的 powershell 是 5.1,
# 那里只要外部命令往 stderr 写了字、而 stderr 又被重定向 (2>$null / 2>&1 / *>), 在 'Stop' 下就直接
# 抛错退出 —— 10/22 Win11 现场: 收件箱版 wsl.exe --version 打了一句「需要更新」, 装机脚本当场崩在
# 第一个检测上。外部命令一律包在这里跑: 只在这一条命令期间不把 stderr 当错误, $LASTEXITCODE 照常。
function Invoke-Native { param([scriptblock]$Cmd) $ErrorActionPreference = 'Continue'; & $Cmd }


function Say     { param($m) Write-Host $m }
function SayOk   { param($m) Write-Host "  ✓ $m" -ForegroundColor Green }
function SayWarn { param($m) Write-Host "  ⚠ $m" -ForegroundColor Yellow }
# 只留当前账户 / 管理员 / 系统能访问 (12/29): .env 和备份里有加密主密钥, Windows 上默认同机的普通账户都能读。
# 用 SID 不用名字 —— 中文 / 英文系统的组名不一样。收不紧只提醒, 不拦装机。
function Lock-Path {
    param([string]$Path)
    if (-not (Test-Path $Path)) { return }
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $f = if (Test-Path $Path -PathType Container) { '(OI)(CI)F' } else { 'F' }
    Invoke-Native { icacls.exe $Path /inheritance:r /grant:r "*${me}:$f" "*S-1-5-32-544:$f" "*S-1-5-18:$f" 2>&1 } | Out-Null
    if ($LASTEXITCODE -ne 0) { SayWarn "$Path 的权限没收紧 (同机其他账户可能能读), 手工: 右键 → 属性 → 安全" }
}
function Die {
    param($m, [string[]]$hints = @())
    Write-Host ""
    Write-Host "❌ $m" -ForegroundColor Red
    foreach ($h in $hints) { Write-Host "   $h" }
    Write-Host ""
    exit 1
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

# docker -v 的宿主侧路径统一用正斜杠。`C:\dir:/work` 里前面那个冒号是盘符,
# 后面那个是分隔符, docker 的解析器对反斜杠形式**在有空格的路径上会出错**。
# 正斜杠 Docker Desktop 一样认, 而且没有这个歧义。
$MountDir = $ScriptDir -replace '\\', '/'

Say "═══════════════════════════════════════════════════════"
Say "  Catfish 中央服务一键装机 (Windows)"
Say "═══════════════════════════════════════════════════════"

# ── 0. 宿主机体检 ─────────────────────────────────────────
# 装了 Docker Desktop ≠ 引擎在跑。分开报, 否则后面每条 docker 命令都会以
# 一种看不懂的方式失败。
# 10/20: 没装 Docker 就走 WSL2 路径 (windows\setup-wsl.ps1): 用 Windows 自带的 WSL2 + 包里带的
# Linux/Docker 引擎, 不用装 Docker Desktop (大公司要买订阅)。跟 Linux 服务器跑同一个 setup.sh。
$WslSetup = Join-Path $ScriptDir 'windows\setup-wsl.ps1'
function Use-WslPath {
    $fw = @{ EnableHttps = $(if ($EnableHttps) { $EnableHttps } else { '1' }); Upgrade = $Upgrade; LocalOnly = $LocalOnly; AdminPassword = $AdminPassword }
    if ($ServerIp) { $fw.ServerIp = $ServerIp }
    # 11/08 域名 / 正式证书原样转过去 (setup-wsl.ps1 把证书路径换算成 WSL 里的路径)
    if ($PublicHost) { $fw.PublicHost = $PublicHost }
    if ($People) { $fw.People = $People }
    if ($DeployMode) { $fw.DeployMode = $DeployMode }
    if ($TlsCert) { $fw.TlsCert = $TlsCert }
    if ($TlsKey) { $fw.TlsKey = $TlsKey }
    if ($BackupDir) { $fw.BackupDir = $BackupDir }
    if ($BackupKeep) { $fw.BackupKeep = $BackupKeep }
    if ($SkipBackup -eq '1') { $fw.SkipBackup = '1' }
    & $WslSetup @fw
    exit $LASTEXITCODE
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    if (Test-Path $WslSetup) {
        Say "→ 这台机器没有 Docker, 改用 Windows 自带的 WSL2 安装 (不需要 Docker Desktop)"
        Use-WslPath
    }
    Die "找不到 docker 命令, 包里也没有 windows\setup-wsl.ps1" @(
        "要么用完整的 amd64 交付包 (带 WSL2 安装), 要么装 Docker Desktop for Windows:",
        "  https://www.docker.com/products/docker-desktop/"
    )
}
Invoke-Native { docker info 2>&1 } | Out-Null
if ($LASTEXITCODE -ne 0) {
    $hints = @(
        "开始菜单启动 Docker Desktop, 等托盘图标变成稳定状态 (不再转) 再重跑。",
        "装了但没启动是最常见的一种 —— docker 命令在, 但连不上引擎。")
    if (Test-Path $WslSetup) {
        $hints += @("", "或者不用 Docker Desktop, 走 Windows 自带的 WSL2 安装:",
                    "  powershell -ExecutionPolicy Bypass -File .\windows\setup-wsl.ps1")
    }
    Die "Docker 引擎没在跑" $hints
}
Invoke-Native { docker compose version 2>&1 } | Out-Null
if ($LASTEXITCODE -ne 0) {
    Die "docker compose v2 不可用" @(
        "必须是 plugin 形式的 compose v2 (Docker Desktop 4.x 自带),",
        "老的独立 docker-compose.exe v1 不行。"
    )
}
SayOk "docker + compose 就绪"

# ── 镜像 tag 的唯一来源 = docker-compose.yml ──────────────
# 跟 setup.sh 同一条规则: tag 只写在 compose 里, 脚本从那儿读。
# 三边 (compose / setup.sh / setup.ps1 / build-package.sh) 只剩一个源头。
$ComposePath = Join-Path $ScriptDir 'docker-compose.yml'
if (-not (Test-Path $ComposePath)) { Die "找不到 docker-compose.yml · 请在装机目录里跑" }

$ComposeImages = Select-String -Path $ComposePath -Pattern '^\s+image:\s+(\S+)' |
    ForEach-Object { $_.Matches[0].Groups[1].Value } | Select-Object -Unique
$IdentityImage = $ComposeImages | Where-Object { $_ -like 'catfish-identity:*' } | Select-Object -First 1
if (-not $IdentityImage) { Die "docker-compose.yml 里找不到 catfish-identity 的 image 行" }

# ── 参数解析 ──────────────────────────────────────────────
$EnvPath = Join-Path $ScriptDir '.env'

# 11/08 正式证书: 先查参数齐不齐、文件在不在; 内容 (跟域名对不对得上 / 过没过期) 后面用
# tools/certcheck.py 在 identity 镜像里查 —— 跟 setup.sh 同一份。
if ($TlsCert -or $TlsKey) {
    if (-not ($TlsCert -and $TlsKey)) { Die "-TlsCert 和 -TlsKey 要一起给 (证书 + 私钥), 现在只给了一个" }
    foreach ($f in @($TlsCert, $TlsKey)) {
        if (-not (Test-Path $f -PathType Leaf)) {
            Die "找不到文件: $f" @("-TlsCert = 证书 (fullchain, PEM), -TlsKey = 私钥 (PEM, 不带密码), 写完整路径最稳")
        }
    }
    $TlsCert = (Resolve-Path $TlsCert).Path
    $TlsKey = (Resolve-Path $TlsKey).Path
}

if ($Upgrade -eq '1' -and -not (Test-Path $EnvPath)) {
    Die "Upgrade 1 但当前目录没有 .env · 拒绝按新装流程生成配置" @(
        "请回到原安装目录, 或确认旧 .env 已备份后再升级。"
    )
}

function Get-EnvValue {
    param([string]$Key)
    if (-not (Test-Path $EnvPath)) { return '' }
    $m = Select-String -Path $EnvPath -Pattern "^$Key=(.*)$" | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value.Trim() }
    return ''
}

# 升级时未显式指定就沿用现场的模式, 避免 HTTPS 部署被无意切回 HTTP。
if (-not $EnableHttps) { $EnableHttps = Get-EnvValue 'CATFISH_ENABLE_HTTPS' }
if (-not $EnableHttps) {
    if ($Upgrade -eq '1') {
        $certOk = (Test-Path "$ScriptDir\certs\cert.pem") -and (Test-Path "$ScriptDir\certs\key.pem")
        $EnableHttps = if ($certOk) { '1' } else { '0' }
    } else {
        $EnableHttps = '1'
    }
}
if (-not $HttpsPort) { $HttpsPort = Get-EnvValue 'CATFISH_HTTPS_PORT' }
if (-not $HttpsPort) { $HttpsPort = '443' }

# ── 1. 探测 / 确认 server IP ──────────────────────────────
# 10/28: 单机模式 (中央和客户端在同一台电脑) 不探测, 直接用 127.0.0.1 —— 跟 setup.sh 同一规则
if ($LocalOnly -eq '1' -and -not $ServerIp) { $ServerIp = '127.0.0.1' }
if (-not $ServerIp) {
    # 排掉 loopback / APIPA / Docker 自己的 NAT 网段 —— 跟 setup.sh 同一组规则。
    # WSL 和 Hyper-V 的虚拟网卡在 Windows 上很常见, 选中它们的话员工连不上。
    $cand = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object {
            $_.IPAddress -notmatch '^(127\.|169\.254\.|172\.1[7-9]\.|172\.2[0-9]\.|172\.3[0-1]\.)' -and
            $_.InterfaceAlias -notmatch 'Loopback|WSL|vEthernet|Hyper-V'
        } |
        Sort-Object -Property SkipAsSource, InterfaceMetric |
        Select-Object -ExpandProperty IPAddress

    if (-not $cand) {
        Die "无法自动探测 server IP" @("显式指定: .\setup.ps1 -ServerIp 192.168.x.x")
    }
    if ($cand -is [array] -and $cand.Count -gt 1) {
        Say "→ 探测到多个 IP, 选一个员工能访问到的:"
        for ($i = 0; $i -lt $cand.Count; $i++) { Say "    [$i] $($cand[$i])" }
        $pick = Read-Host "  序号 (回车 = 0)"
        if (-not $pick) { $pick = '0' }
        $ServerIp = $cand[[int]$pick]
    } else {
        $ServerIp = @($cand)[0]
        Say "→ 自动探测 server IP: $ServerIp"
        $confirm = Read-Host "  确认? (y/n · 回车 = y)"
        if ($confirm -and $confirm -notmatch '^[yY]$') {
            Die "请显式指定" @(".\setup.ps1 -ServerIp 192.168.x.x")
        }
    }
} else {
    Say "→ 使用指定 IP: $ServerIp"
}
# 10/22: 填 127.0.0.1 证书和登录地址都签给它, 员工电脑上 127.0.0.1 是员工自己的电脑, 全连不上
if ($ServerIp -match '^127\.' -and $LocalOnly -eq '1') {
    SayWarn "单机模式: 只有这台电脑自己能用 (客户端也要装在这台), 别的电脑连不上"
} elseif ($ServerIp -match '^(127\.|0\.0\.0\.0$|169\.254\.)|^localhost$') {
    Die "-ServerIp $ServerIp 只有这台电脑自己能访问, 员工电脑连不上" @(
        "填这台电脑的局域网 IP (命令行跑 ipconfig, 看「IPv4 地址」), 例: -ServerIp 192.168.1.20",
        "或者不写 -ServerIp, 脚本会自动探测并让你确认",
        "真的只在这台电脑上用 (客户端也装在这台): .\setup.ps1 -LocalOnly 1")
}

# ── 2.pre · 先装 image, 再写任何配置 ──────────────────────
#
# 顺序跟 setup.sh 一致, 两个原因:
#  1. 缺镜像该在写任何配置**之前**就报 —— 否则现场看到的是"装到一半停了",
#     得先搞清楚哪些文件已经被改过才敢重来。
#  2. 镜像在位之后, 后面三个 tools/*.py 才能在容器里跑 —— 那是 Windows
#     不需要 openssl / python 的前提。
if ($RegenEnvOnly -eq '1') {
    Say "→ RegenEnvOnly 1 · 跳过 image load"
} else {
    # ── 1.9 · 备份 (12/29, 同 setup.sh): 设置写错了先停; 装过的先整套备一份再动 ──
    if ($BackupDir -or $BackupKeep) {
        $ba = @{}; if ($BackupDir) { $ba.Dir = $BackupDir }; if ($BackupKeep) { $ba.Keep = $BackupKeep }
        & (Join-Path $ScriptDir 'backup.ps1') @ba
        if ($LASTEXITCODE -ne 0) { exit 1 }
    }
    Invoke-Native { docker inspect catfish-postgres 2>&1 } | Out-Null
    if ($LASTEXITCODE -eq 0 -and (Test-Path $EnvPath) -and $env:CATFISH_IN_RESTORE -ne '1') {
        if ($SkipBackup -eq '1') {
            Say "→ SkipBackup 1 · 升级前不备份"
        } else {
            Say "→ 先把现在的整套数据备一份, 再动"
            & (Join-Path $ScriptDir 'backup.ps1') -Tag 'before-upgrade'
            if ($LASTEXITCODE -ne 0) {
                Die "没备成 (原因见上), 停在这里 —— 正在跑的服务没动" @("修好再重跑; 确定不备份也要继续: 加 -SkipBackup 1")
            }
        }
    }

    if (-not $ImageTar) {
        # 11/08: 原来取按文件名排第一个 = 日期最旧的包 (新包解压到旧目录上, images\ 里有好几个), 装进旧镜像。
        # 挑法跟 setup.sh pick_image_tar 一样: BUILD-INFO.txt 的 image_tar= → 本机架构里日期最新的 → 所有包里最新的。
        $imagesDir = Join-Path $ScriptDir 'images'
        $auto = $null
        $info = Join-Path $ScriptDir 'BUILD-INFO.txt'
        if (Test-Path $info) {
            $line = Get-Content $info -ErrorAction SilentlyContinue | Where-Object { $_ -like 'image_tar=*' } | Select-Object -Last 1
            if ($line) {
                $want = Join-Path $imagesDir ($line.Substring('image_tar='.Length))
                if (Test-Path $want) { $auto = Get-Item $want }
            }
        }
        if (-not $auto) {
            $arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'amd64' }
            $auto = Get-ChildItem -Path $imagesDir -Filter "catfish-poc-central-$arch-*.tar.gz" -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending | Select-Object -First 1
        }
        if (-not $auto) {
            $auto = Get-ChildItem -Path $imagesDir -Filter '*.tar.gz' -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending | Select-Object -First 1
        }
        if ($auto) {
            Say "→ 自动发现 image tar: $($auto.Name)"
            $ImageTar = $auto.FullName
        }
    }

    if ($ImageTar) {
        if (-not (Test-Path $ImageTar)) { Die "ImageTar 找不到: $ImageTar" }
        if ($SkipImageLoad -eq '1') {
            Say "→ SkipImageLoad 1 · 跳过 load"
            SayWarn "本地镜像可能不是包里那份 · 只在明确知道两者一致时才用这个开关"
        } else {
            # ── 无条件 load ──
            # 老逻辑是"tag 在就跳过", 而升级场景恰恰是"新 tar + 完全相同的 tag",
            # 于是跑的还是旧镜像, 却一路绿灯装完。实测撞过: 6 个 image ID 跟
            # 三小时前那批一模一样, 新构建的修复一个都没进去, verify 全绿。
            # load 本身幂等 (层已存在就秒过), 多等几分钟换"包里是什么就跑什么"。
            Say "→ load image tar (~5-15 min): $ImageTar"
            $before = Invoke-Native { docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' 2>$null } |
                Where-Object { $_ -like 'catfish*' } | Sort-Object

            # gzip 解压交给 docker load 自己做 —— 它认 gzip。
            # 注意用 -i 而不是管道: PowerShell 的管道是 UTF-16 文本流, 二进制
            # 走管道会被改写, docker load 会报 "unexpected EOF"。
            docker load -i $ImageTar
            if ($LASTEXITCODE -ne 0) { Die "docker load 失败 (详情见上)" }
            SayOk "装完"

            $after = Invoke-Native { docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' 2>$null } |
                Where-Object { $_ -like 'catfish*' } | Sort-Object
            if (($before -join "`n") -eq ($after -join "`n")) {
                Say "  · image ID 无变化 (本地原本就是包里这份)"
            } else {
                Say "  · image ID 有更新"
            }
        }
    }

    # verify: 缺镜像就 fail loud, 别让 docker compose 去 pull —— 内网拉不到,
    # 而那时的报错会指向网络, 不指向"tar 没放对地方"。
    $missing = @()
    foreach ($img in $ComposeImages) {
        Invoke-Native { docker image inspect $img 2>&1 } | Out-Null
        if ($LASTEXITCODE -ne 0) { $missing += $img }
    }
    if ($missing.Count -gt 0) {
        Die "本地缺 image: $($missing -join ' ')" @(
            "指定 ImageTar 或把 tar 放到 images\ 目录:",
            "  .\setup.ps1 -ImageTar .\images\catfish-poc-central-amd64-<date>.tar.gz",
            "(内网机连不到 docker.io · 必须本地 load)"
        )
    }
    SayOk "compose 需要的 image 都在本地"

    # 11/08: 镜像核对过了, images\ 里别的旧镜像包 (每个约 1G) 删掉, 下次也不会挑错。只删我们命名的包, 这次装的留着。
    if ($ImageTar -and $SkipImageLoad -ne '1') {
        $keep = (Resolve-Path $ImageTar).Path
        Get-ChildItem -Path (Join-Path $ScriptDir 'images') -Filter 'catfish-poc-central-*.tar.gz' -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -ne $keep } | ForEach-Object {
                $mb = [math]::Round($_.Length / 1MB)
                Remove-Item $_.FullName -ErrorAction SilentlyContinue
                if (-not (Test-Path $_.FullName)) { Say "→ 删掉旧镜像包 $($_.Name) ($mb MB, 这次装的是 $(Split-Path $ImageTar -Leaf))" }
            }
    }
}

# ── 共用逻辑: 在容器里跑 tools/*.py ───────────────────────
#
# 挂两个卷: 装机目录 (读写) 和 tools (只读)。
#
# ⚠ 不传 --user。setup.sh 那边传 `--user $(id -u):$(id -g)` 是为了让 Linux
#   上的产物属主是当前用户; Windows 上没有 uid 这个概念, Docker Desktop 通过
#   9p/virtiofs 转译文件属主, 传了反而会让容器里的进程失去写权限。
function Invoke-Tool {
    param([string]$Script, [string[]]$Args)
    $full = @(
        'run', '--rm',
        '-v', "${MountDir}:/work",
        '-v', "${MountDir}/tools:/tools:ro",
        $IdentityImage,
        'python3', "/tools/$Script", '--dir', '/work'
    ) + $Args
    # 10/22: | Out-Host —— 不接走的话 envgen.py 打的说明 (含只显示一次的 CATFISH_SECRET_KEY) 全成了
    # 函数返回值, 屏幕上看不到; 而且返回值成了一串行, 调用方 `-ne 0` 恒真, 成功了也报失败。
    & docker @full | Out-Host
    return $LASTEXITCODE
}

# ── 2. 生成 / 升级 .env ───────────────────────────────────
#
# 全部判断在 tools/envgen.py 里 —— 跟 setup.sh 同一份实现。
# 那里面几条不变量都是踩出来的: 先捞旧值再覆盖 / PG_PASSWORD 换了连不上
# 已有的库 / CATFISH_SECRET_KEY 换了库里所有 API key 全部解不开。
#
# 大概多少人用 (12/29, 跟 setup.sh 同一套): 只有新装 + 没写 -People / -DeployMode 才问。
# 无人值守 (没有交互终端) 不问, 按默认人数装。
if (-not (Test-Path $EnvPath) -and $RegenEnvOnly -ne '1' -and $LocalOnly -ne '1' -and
    -not $People -and -not $DeployMode -and [Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
    Say ""
    $People = Read-Host "→ 大概多少人用? (写个数字, 例如 300 · 回车 = 200)"
    if (-not $People) { $People = '200' }
    while ($true) {
        $rc = Invoke-Tool 'sizing.py' @('--people', $People, '--local-only', $LocalOnly)
        $ask = if ($rc -eq 0) { "  回车 = 就这样装 · 换个人数直接写数字 · n = 先不装" }
               elseif ($rc -eq 3) { "  回车 = 仍然装在这台 · 换个人数直接写数字 · n = 先不装" }
               else { "  重新写一个人数 (n = 先不装)" }
        $ans = Read-Host $ask
        if ($ans -match '^[nN]$') { Die "没有改动任何配置, 准备好再跑一次 setup.ps1" }
        if ($ans) { $People = $ans; continue }
        if ($rc -eq 0 -or $rc -eq 3) { break }
        $People = '200'
    }
}

$envArgs = @(
    '--server-ip', $ServerIp,
    '--https', $EnableHttps,
    '--https-port', $HttpsPort,
    '--upgrade', $Upgrade
)
if ($GatewayWorkers)  { $envArgs += @('--gateway-workers', $GatewayWorkers) }
if ($IdentityWorkers) { $envArgs += @('--identity-workers', $IdentityWorkers) }
if ($People)          { $envArgs += @('--people', $People) }
if ($DeployMode)      { $envArgs += @('--mode', $DeployMode) }
if ($env:CATFISH_IDENTITY_URL) { $envArgs += @('--identity-url', $env:CATFISH_IDENTITY_URL) }
# 11/08: 不传 = 沿用 .env 里的对外地址 (跟 setup.sh 传空串一个意思; PowerShell 5.1 传空串参数不可靠, 所以不传)
if ($PublicHost) { $envArgs += @('--public-host', $PublicHost) }

# 正在跑的 catfish 容器属于哪个 compose 项目 —— 升级时新容器必须接上它的卷
# (9/23 现场: 包目录改名后 compose 当成新项目, 新建了 5 个空卷; 见 envgen)。
$existingProject = (Invoke-Native { docker inspect catfish-postgres --format '{{ index .Config.Labels "com.docker.compose.project" }}' 2>$null })
if ($LASTEXITCODE -ne 0) { $existingProject = '' }
$existingProject = "$existingProject".Trim()
$envArgs += @('--project-name', $existingProject)

# 既有 pgdata 卷 —— 查卷要 docker, 所以在这边查; 判断在 envgen 里, 免得
# 两个平台各写一遍"有卷但没密码该怎么办"。有现成项目名就只认它的卷。
if ($existingProject) {
    $pgVol = Invoke-Native { docker volume ls -q 2>$null } | Where-Object { $_ -eq "${existingProject}_pgdata" } | Select-Object -First 1
} else {
    $pgVol = Invoke-Native { docker volume ls -q 2>$null } | Where-Object { $_ -match '_pgdata$' } | Select-Object -First 1
}
if ($pgVol) { $envArgs += @('--pg-volume', $pgVol) }

if ($RegenEnvOnly -eq '1') {
    # 用退出码判断, 不靠 stdout 有没有输出 —— docker 的输出格式会变, 退出码不会。
    Invoke-Native { docker image inspect $IdentityImage 2>&1 } | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Die "RegenEnvOnly 需要 catfish-identity 镜像在本地" @(
            "先跑一次完整装机 (会 load 镜像), 之后才能只重生成 .env。"
        )
    }
}
if ((Invoke-Tool 'envgen.py' $envArgs) -ne 0) { Die ".env 生成失败 (详情见上)" }
# .env 和历次备份只留当前账户 / 管理员能读 (12/29; 新装、升级、重跑都收一遍, 以前装的一起收)
Get-ChildItem -Path $ScriptDir -Filter '.env*' -Force | Where-Object { $_.Name -eq '.env' -or $_.Name -like '.env.bak.*' } |
    ForEach-Object { Lock-Path $_.FullName }

# .env 里的项目名导出给后面所有 docker compose 调用 (compose 自己也读 .env,
# 但显式导出一遍, 让"用哪套卷"只有一个来源)。
$env:COMPOSE_PROJECT_NAME = Get-EnvValue 'COMPOSE_PROJECT_NAME'
if (-not $env:COMPOSE_PROJECT_NAME) { Die ".env 里没有 COMPOSE_PROJECT_NAME (envgen 应该写了)" }

# 11/08 对外地址 (域名 / 公网映射), envgen 校验 + 规范化过的, 以 .env 为准
$PublicHosts = Get-EnvValue 'CATFISH_PUBLIC_HOSTS'
$PublicHasDomain = $PublicHosts -cmatch '[a-z]'   # 有字母 = 有域名; 纯数字点 = 公网 IP
# 每项 @{ Host; Port; Url } —— 端口没写 = 跟内部 HTTPS 端口一样; Url = https://主机[:端口] (443 不写)
$PublicEntries = @()
foreach ($e in ($PublicHosts -split ',')) {
    if (-not $e) { continue }
    $h = $e; $p = $HttpsPort
    if ($e -match '^(.+):(\d+)$') { $h = $Matches[1]; $p = $Matches[2] }
    $u = if ($p -eq '443') { "https://$h" } else { "https://${h}:$p" }
    $PublicEntries += [pscustomobject]@{ Host = $h; Port = $p; Url = $u }
}

if ($RegenEnvOnly -eq '1') {
    Say ""
    if ($TlsCert) { Say "  ⓘ RegenEnvOnly 不处理 -TlsCert / -TlsKey (证书要装机时校验、拷贝), 完整跑一次 setup.ps1" }
    Say "✓ .env 已重生 · RegenEnvOnly 模式退出"
    Say "  下一步 · 重启涉及服务:"
    Say "    docker compose up -d --force-recreate identity gateway web"
    exit 0
}

# ── 2.5 · identity 的 users.yaml / clients.yaml ───────────
if ((Invoke-Tool 'seedgen.py' @('--admin-password', $AdminPassword)) -ne 0) {
    Die "identity 种子配置生成失败 (详情见上)"
}

# ── 3. HTTPS 自签证书 ─────────────────────────────────────
#
# Docker 会自己造 certs 目录, 先建好省事。HTTP 模式下目录是空的,
# web 容器的 entrypoint 检测不到证书会降级只跑 :80, 不会反复重启。
New-Item -ItemType Directory -Force -Path (Join-Path $ScriptDir 'certs') | Out-Null
# 10/1: 组件分发目录 (web 容器只读挂载到 /components/, 见 compose web.volumes)
New-Item -ItemType Directory -Force -Path (Join-Path $ScriptDir 'components') | Out-Null
# ── 3a. 正式证书 (11/08, 域名用) —— 跟 setup.sh 同一套: 新给的校验通过才拷进 certs\official\;
# 没给但以前装过的, 按现在的域名再核对一遍 (过期只提醒)。自动续期永远不碰 certs\official\。
function Invoke-CertCheck {
    param([string]$Cert, [string]$Key, [string[]]$Extra)
    $full = @('run', '--rm',
        '-v', "$($Cert -replace '\\', '/'):/in/fullchain.pem:ro",
        '-v', "$($Key -replace '\\', '/'):/in/privkey.pem:ro",
        '-v', "${MountDir}/certs:/certs",
        '-v', "${MountDir}/tools:/tools:ro",
        $IdentityImage,
        'python3', '/tools/certcheck.py', '--cert', '/in/fullchain.pem', '--key', '/in/privkey.pem',
        '--public-hosts', $(if ($PublicHosts) { $PublicHosts } else { 'none' })) + $Extra
    & docker @full | Out-Host
    return $LASTEXITCODE
}
$OfficialCert = Join-Path $ScriptDir 'certs\official\fullchain.pem'
$OfficialKey = Join-Path $ScriptDir 'certs\official\privkey.pem'
if ($TlsCert) {
    if ($EnableHttps -ne '1') { Die "给了 -TlsCert 但没开 HTTPS —— 去掉 -EnableHttps 0 重跑" }
    Say "→ 正式证书: 校验 $TlsCert"
    if ((Invoke-CertCheck $TlsCert $TlsKey @('--out', '/certs')) -ne 0) {
        Die "正式证书没装上 (原因见上), 装机停在这里 —— 正在跑的服务没动"
    }
} elseif ($EnableHttps -eq '1' -and (Test-Path $OfficialCert) -and (Test-Path $OfficialKey)) {
    if ($PublicHasDomain) {
        Say "→ 正式证书: 沿用 certs\official\ (核对跟现在的域名对得上)"
        if ((Invoke-CertCheck $OfficialCert $OfficialKey @('--existing')) -ne 0) { Die "certs\official\ 里的正式证书跟现在的域名对不上 (原因见上)" }
    } else {
        Say "  ⓘ certs\official\ 里有正式证书, 但现在没配域名 (-PublicHost) —— 不启用。不要了可以删掉这个目录"
    }
}

if ($EnableHttps -eq '1') {
    Say "→ 证书 (SAN 含 $ServerIp$(if ($PublicHosts) { " + $PublicHosts" }))"
    # 10/22: | Out-Host —— 原来 `$rc = & docker run ...` 把 certgen 的说明 (签没签、几天后到期) 吞进没人用的变量
    # 11/08: --public-hosts 永远带一个值 (没配就是 none) —— PowerShell 5.1 传空串给外部命令不可靠
    $certgenPublic = if ($PublicHosts) { $PublicHosts } else { 'none' }
    & docker run --rm `
        -v "${MountDir}/certs:/certs" `
        -v "${MountDir}/tools:/tools:ro" `
        $IdentityImage `
        python3 /tools/certgen.py --ip $ServerIp --out /certs --public-hosts $certgenPublic | Out-Host
    if ($LASTEXITCODE -ne 0) { Die "证书生成失败 (详情见上)" }
}

# ── 5. docker compose up ──────────────────────────────────
#
# --force-recreate: 不加的话 compose 对已存在的容器只做 restart, 而环境变量
# 是**建容器时**读的, 老值不会换 —— 现场会反复怀疑"为啥 workers 还是 4 /
# CORS 还挂"。
$composeArgs = @('-f', 'docker-compose.yml')
$RedirectOn = $false
if ($EnableHttps -eq '1') {
    $composeArgs += @('-f', 'docker-compose.https.yml')

    # 443 被别人占着的话 web 容器起不来 (bind: address already in use), 而且
    # 会连累整个 stack。但**我们自己**的 web 容器占着是正常的 ——
    # force-recreate 会先释放旧容器的端口再重绑, 那种情况不该拦。
    $inUse = Get-NetTCPConnection -State Listen -LocalPort ([int]$HttpsPort) -ErrorAction SilentlyContinue
    if ($inUse) {
        $ours = Invoke-Native { docker ps --filter 'name=catfish-web' --format '{{.Ports}}' 2>$null } |
            Where-Object { $_ -match ":$HttpsPort->" }
        if ($ours) {
            Say "→ $HttpsPort 由现有 catfish-web 容器占用 · force-recreate 会自动接管"
        } else {
            $pids = ($inUse | Select-Object -ExpandProperty OwningProcess -Unique) -join ', '
            Die "宿主机 $HttpsPort 端口已被**其它程序**占用 · web 容器会起不来" @(
                "查是谁占着:  Get-Process -Id $pids",
                "二选一:",
                "  A. 停掉占用方 (常见是 IIS / Apache):",
                "       Stop-Service W3SVC     # IIS",
                "  B. 换端口重跑 (员工则访问 https://${ServerIp}:8443):",
                "       .\setup.ps1 -ServerIp $ServerIp -HttpsPort 8443"
            )
        }
    }

    # 11/08 80 → https 跳转 (同 setup.sh): 80 被**别人**占着就不开、说一句, 不拦装机; 我们自己的 web 占着照常接管。
    # .env 里 CATFISH_HTTP_REDIRECT_PORT 可改端口, =0 不要跳转。
    $RedirectPort = if ($env:CATFISH_HTTP_REDIRECT_PORT) { $env:CATFISH_HTTP_REDIRECT_PORT } else { Get-EnvValue 'CATFISH_HTTP_REDIRECT_PORT' }
    if (-not $RedirectPort) { $RedirectPort = '80' }
    if ($RedirectPort -eq '0') {
        Say "→ CATFISH_HTTP_REDIRECT_PORT=0 · 不做 http → https 跳转"
    } else {
        $busy = Get-NetTCPConnection -State Listen -LocalPort ([int]$RedirectPort) -ErrorAction SilentlyContinue
        $oursR = $null
        if ($busy) {
            $oursR = Invoke-Native { docker ps --filter 'name=catfish-web' --format '{{.Ports}}' 2>$null } |
                Where-Object { $_ -match ":$RedirectPort->" }
        }
        if ($busy -and -not $oursR) {
            Say "→ 宿主机 $RedirectPort 端口被别的程序占着 · 不做 http → https 跳转 (门户照常, 员工用 https://$ServerIp 打开)"
            Say "  要跳转: 停掉占用方 (常见是 IIS: Stop-Service W3SVC) 后重跑, 或 .env 里 CATFISH_HTTP_REDIRECT_PORT=其它端口"
        } else {
            $composeArgs += @('-f', 'docker-compose.http-redirect.yml')
            $env:CATFISH_HTTP_REDIRECT_PORT = $RedirectPort
            $RedirectOn = $true
        }
    }
}

Say ""
Say "→ docker compose up --force-recreate ..."
& docker compose @composeArgs up -d --force-recreate
if ($LASTEXITCODE -ne 0) {
    # 12/29: 各服务等 db-init 建好数据库账号才起, 它失败的原因在它自己的日志里
    Say "数据库账号那一步 (catfish-db-init) 的输出:"
    Invoke-Native { docker logs --tail 20 catfish-db-init 2>&1 } | ForEach-Object { Say "    $_" }
    Die "docker compose up 失败 (详情见上)"
}

# ── 6. verify ─────────────────────────────────────────────
$scheme = if ($EnableHttps -eq '1') { 'https' } else { 'http' }
$suffix = if ($EnableHttps -eq '1' -and $HttpsPort -ne '443') { ":$HttpsPort" } else { '' }
$WebUrl = "${scheme}://${ServerIp}${suffix}"

# 自签证书: Invoke-WebRequest 默认拒绝。-SkipCertificateCheck 只在 pwsh 6+
# 有; Windows 自带的 5.1 要改 ServicePointManager。两条都留着, 否则在
# 5.1 上这一整段验证会假红。
$Skip = @{}
if ($PSVersionTable.PSVersion.Major -ge 6) {
    $Skip = @{ SkipCertificateCheck = $true }
} elseif ($EnableHttps -eq '1') {
    Add-Type @"
using System.Net;using System.Security.Cryptography.X509Certificates;
public class CatfishCertPolicy : ICertificatePolicy {
  public bool CheckValidationResult(ServicePoint s, X509Certificate c, WebRequest r, int p) { return true; }
}
"@ -ErrorAction SilentlyContinue
    [System.Net.ServicePointManager]::CertificatePolicy = New-Object CatfishCertPolicy
}

function Test-Url {
    param([string]$Url, [int]$TimeoutSec = 8)
    try {
        $r = Invoke-WebRequest -Uri $Url -TimeoutSec $TimeoutSec -UseBasicParsing @Skip
        return $r
    } catch { return $null }
}

function Wait-Ready {
    param([string]$Name, [string]$Url, [int]$MaxSec = 180)
    Write-Host "  等 $Name 就绪 " -NoNewline
    $t = 0
    while ($t -lt $MaxSec) {
        if (Test-Url $Url 3) { Write-Host " ✓ ${t}s" -ForegroundColor Green; return $true }
        Write-Host "." -NoNewline
        Start-Sleep -Seconds 3
        $t += 3
    }
    Write-Host " ✗ 超时 ${MaxSec}s" -ForegroundColor Red
    return $false
}

Say ""
Wait-Ready 'identity' "$WebUrl/.well-known/openid-configuration" 180 | Out-Null
Wait-Ready 'gateway'  "http://${ServerIp}:8999/healthz"          180 | Out-Null
# 新装时表是服务刚建的, 「网关能看员工部门」这类授权要等表在了才给得上 —— 再跑一次
Invoke-Native { docker start -a catfish-db-init 2>&1 } | ForEach-Object { Say "  $_" }
if ($LASTEXITCODE -ne 0) { Write-Host "  ❌ 数据库授权没做完 (原因见上) · 修好后重跑本脚本" -ForegroundColor Red }

Say ""
Say "── verify ──"

$r = Test-Url "$WebUrl/.well-known/openid-configuration"
if ($r) {
    $iss = ([regex]'"issuer":"([^"]+)"').Match($r.Content)
    Say "  identity discovery: $(if ($iss.Success) { $iss.Groups[1].Value } else { '✓ 200' })"
} else {
    Write-Host "  identity discovery: ❌ 挂 · docker logs catfish-identity" -ForegroundColor Red
}

if (Test-Url "http://${ServerIp}:8999/healthz") {
    Say "  gateway healthz:    ✓ 200"
} else {
    Write-Host "  gateway healthz:    ❌ 挂 · docker logs catfish-gateway" -ForegroundColor Red
}

# 11/08 80 → https 跳转: 不跟着跳, 直接看是不是 301 到 https
if ($RedirectOn) {
    $code = 0; $loc = ''
    try {
        $req = [System.Net.HttpWebRequest]::Create("http://${ServerIp}:$RedirectPort/")
        $req.AllowAutoRedirect = $false
        $req.Timeout = 8000
        $resp = $req.GetResponse()
        $code = [int]$resp.StatusCode; $loc = $resp.Headers['Location']; $resp.Close()
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode; $loc = $_.Exception.Response.Headers['Location'] }
    } catch { }
    if ($code -eq 301 -and $loc -like 'https://*') {
        Say "  http → https 跳转:  ✓ http://$ServerIp$(if ($RedirectPort -ne '80') { ":$RedirectPort" }) → $loc"
    } else {
        SayWarn "http → https 没跳 (得到 $code) · docker logs catfish-web | Select-String catfish-web-ssl · 门户本身不受影响"
    }
}

# ── 11/08 对外地址 (PUBLIC_HOST): 在服务器上模拟外面的请求 —— 连本机, SNI / Host 跟外面一样
# (公网映射换了端口的, Host 带对外端口), 所以 DNS / 映射还没配也验得了。用 Windows 自带的 curl.exe
# (Win10 1803+); 看给的是哪张证书用 .NET 的 SslStream。外面到这台那一段打印给网管。
$PublicTodo = @()
if ($EnableHttps -eq '1' -and $PublicEntries.Count -gt 0) {
    Say "  对外地址 (在服务器上模拟外面的请求, 不依赖 DNS / 映射):"
    $hasOfficial = $PublicHasDomain -and (Test-Path $OfficialCert)
    $curlExe = Get-Command curl.exe -ErrorAction SilentlyContinue
    foreach ($pe in $PublicEntries) {
        $hostHdr = if ($pe.Port -eq '443') { $pe.Host } else { "$($pe.Host):$($pe.Port)" }
        if ($curlExe) {
            $body = Invoke-Native { curl.exe -sk --connect-timeout 3 --max-time 8 --connect-to "$($pe.Host):${HttpsPort}:${ServerIp}:$HttpsPort" -H "Host: $hostHdr" "https://$($pe.Host):$HttpsPort/.well-known/openid-configuration" 2>$null }
            $m = ([regex]'"issuer":"([^"]+)"').Match("$body")
            $got = if ($m.Success) { $m.Groups[1].Value } else { '' }
            if ($got -eq $pe.Url) { Say "    ✓ $($pe.Url) · 登录地址 (issuer) 对" }
            else { Write-Host "    ❌ $($pe.Url) · issuer 是「$(if ($got) { $got } else { '拿不到' })」, 应为 $($pe.Url) —— docker compose logs identity web" -ForegroundColor Red }
        } else {
            SayWarn "没有 curl.exe, 跳过 $($pe.Url) 的 issuer 检查"
        }
        $certIssuer = ''
        try {
            $tcp = New-Object System.Net.Sockets.TcpClient($ServerIp, [int]$HttpsPort)
            $script:servedCert = $null
            $cb = [System.Net.Security.RemoteCertificateValidationCallback] { param($s, $c, $ch, $e) $script:servedCert = $c; $true }
            $ssl = New-Object System.Net.Security.SslStream($tcp.GetStream(), $false, $cb)
            $ssl.AuthenticateAsClient($pe.Host)
            if ($script:servedCert) { $certIssuer = $script:servedCert.Issuer }
            $ssl.Dispose(); $tcp.Close()
        } catch { }
        $wantOfficial = $hasOfficial -and ($pe.Host -cmatch '[a-z]')
        if (-not $certIssuer) { SayWarn "看不出 $($pe.Host) 给的是哪张证书" }
        elseif ($certIssuer -match 'Catfish Internal CA') {
            if ($wantOfficial) { Write-Host "      ❌ 给的是内部证书, 应该是正式证书 —— docker logs catfish-web | Select-String catfish-web-ssl" -ForegroundColor Red }
            else { Say "      · 证书: 内部 CA 签的 (员工用接入码装一次内部 CA; 浏览器首次点「继续前往」)" }
        } elseif ($wantOfficial) { Say "      ✓ 证书: 正式证书 ($certIssuer) —— 员工什么都不用装" }
        else { SayWarn "$($pe.Host) 的证书签发者是「$certIssuer」, 不是内部 CA —— 端口上是不是别的程序?" }
        if ($pe.Host -cmatch '[a-z]') {
            $PublicTodo += "· 域名 $($pe.Host): 内网 DNS 把它解析到 $ServerIp (内网员工用域名时直连这台)"
            $PublicTodo += "  外网要用: 公网 DNS 指到公网出口地址, 出口把 $($pe.Port) 端口映射到 ${ServerIp}:$HttpsPort"
        } else {
            $PublicTodo += "· 在防火墙 / 路由器上把 公网 $($pe.Host):$($pe.Port) 映射到 ${ServerIp}:$HttpsPort;"
        }
        $PublicTodo += "  映射好以后从外网打开 $($pe.Url)/.well-known/openid-configuration 应该看到 issuer 是 $($pe.Url)"
    }
}

$cfg = Test-Url "$WebUrl/config.js"
if ($cfg -and $cfg.Content -match [regex]::Escape($ServerIp)) {
    Say "  web /config.js:     ✓ oidcIssuer 含 $ServerIp"
} else {
    SayWarn "web /config.js 待查 · docker exec catfish-web cat /usr/share/nginx/html/config.js"
}

# 内部服务反代 —— 这三跳是 7/29 现场那个坑的位置: gateway 容器里的
# 127.0.0.1 指向它自己, 不走 compose 服务名就是 502。症状只在「系统管理」
# 页显示"不可达", 登录/聊天/门户全正常, 没人会第一时间点开那一页。
$proxyFail = @()
# 写成 "名字=路径" 的字符串再拆 —— PowerShell 的嵌套数组在某些上下文会被
# 摊平成一维, 那样 $probe[1] 拿到的是字符而不是路径, 而且不会报错。
foreach ($probe in @('mcp=/v1/mcp/registry', 'hub=/v1/hub/healthz', 'wiki=/v1/wiki/healthz')) {
    $name, $path = $probe -split '=', 2
    if (-not (Test-Url "http://${ServerIp}:8999$path" 8)) { $proxyFail += $name }
}
if ($proxyFail.Count -eq 0) {
    Say "  内部服务反代:       ✓ mcp / hub / wiki 三跳都通"
} else {
    SayWarn "内部服务反代有问题: $($proxyFail -join ' ')"
    Say "     查 llm-gateway/config/models.yaml 里 mcp_registry / skills_hub /"
    Say "     wiki_hub 的 upstream_url 是不是 compose 服务名 (不能是 127.0.0.1)。"
}

# ── 7. 记下"这次装的到底是哪一版" ─────────────────────────
#
# 六个镜像的 tag 长期相同, `docker images` 看不出装的是哪一版。tag 那条
# 另外治 (central/VERSION + CI 检查), 但 tag 靠人守纪律, **digest 是内在的**。
# 写成文件: 装完半个月后来查的人不会有当时的终端。
$lines = @(
    "# Catfish 中央端装机记录 —— setup.ps1 自动生成, 请勿手改",
    "installed_at=$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')",
    "installed_by=setup.ps1 (Windows)",
    "server_ip=$ServerIp",
    "https=$EnableHttps"
)
if ($PublicHosts) { $lines += "public_hosts=$PublicHosts" }
if (Test-Path (Join-Path $ScriptDir 'BUILD-INFO.txt')) {
    $lines += "# ↓ 来自交付包的 BUILD-INFO.txt"
    $lines += (Get-Content (Join-Path $ScriptDir 'BUILD-INFO.txt') | ForEach-Object { "package_$_" })
}
$lines += "# ↓ 每个服务实际跑的镜像 (tag 可能重名, image_id 不会)"
foreach ($img in $ComposeImages) {
    $id = Invoke-Native { docker image inspect $img --format '{{.Id}}' 2>$null }
    $created = Invoke-Native { docker image inspect $img --format '{{.Created}}' 2>$null }
    if (-not $id) { $id = '<查不到>' }
    $lines += "image=$img id=$($id -replace '^sha256:', '') created=$created"
}
$lines | Set-Content -Path (Join-Path $ScriptDir 'INSTALLED-BUILD.txt') -Encoding UTF8

Say ""
Say "── 这次装的是哪一版 ──"
Say "  已写入 INSTALLED-BUILD.txt (报障时把这个文件发给我们)"
foreach ($img in $ComposeImages) {
    $id = Invoke-Native { docker image inspect $img --format '{{.Id}}' 2>$null }
    $short = if ($id) { $id.Substring(7, 12) } else { '??' }
    Say ("    {0,-34} {1}" -f $img, $short)
}
SayWarn "tag 相同不代表镜像相同 —— 认上面那串 id, 不是认 tag。"

# ── 8. 删旧镜像 (9/23) ── 跟 setup.sh 同一条规则: 只删 catfish-* 且 tag 不在
# 本次 compose 里的; 放在 verify 全绿之后; rmi 失败只报不停。
Say ""
Say "── 清理旧镜像 ──"
$keep = $ComposeImages | Where-Object { $_ -like 'catfish-*' }
$removed = 0
$all = Invoke-Native { docker images --format '{{.Repository}}:{{.Tag}}' 2>$null } | Where-Object { $_ -like 'catfish-*' } | Sort-Object
foreach ($img in $all) {
    if ($keep -contains $img) { continue }
    Invoke-Native { docker rmi $img 2>&1 } | Out-Null
    if ($LASTEXITCODE -eq 0) { Say "  已删 $img"; $removed++ }
    else { SayWarn "删不掉 $img (还有容器引着它? docker ps -a 看看)" }
}
if ($removed -eq 0) { Say "  没有旧镜像要删" }
Invoke-Native { docker image prune -f 2>&1 } | Out-Null

# ── 服务器证书自动续期 (10/22) ─────────────────────────────
# 证书 397 天到期, 原来靠人记得重跑 setup.ps1。renew-cert.ps1 每天检查, 剩不到 30 天自动重签 + 让 nginx
# 换上 (CA 不变, 员工电脑不用动)。按当前用户注册 (Docker Desktop 本来就要用户登录才在跑), 不用存密码;
# StartWhenAvailable: 03:17 关机错过了, 开机后补跑。重跑 setup.ps1 用 -Force 覆盖同名任务。
$CertAutoRenew = $false
if ($EnableHttps -eq '1') {
    try {
        $act = New-ScheduledTaskAction -Execute 'powershell.exe' `
            -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $ScriptDir 'renew-cert.ps1')`""
        $trg = New-ScheduledTaskTrigger -Daily -At '03:17'
        $set = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName 'CatfishCertRenew' -Action $act -Trigger $trg -Settings $set -Force | Out-Null
        $CertAutoRenew = $true
    } catch {
        SayWarn "证书自动续期的计划任务没注册上: $($_.Exception.Message)"
    }
}

# ── 每天自动备份 (12/29, 同 setup.sh; 跟 HTTPS 无关一律设) ──
$BackupTask = $false
try {
    $act = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $ScriptDir 'backup.ps1')`""
    $trg = New-ScheduledTaskTrigger -Daily -At '02:07'
    $set = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName 'CatfishBackup' -Action $act -Trigger $trg -Settings $set -Force | Out-Null
    $BackupTask = $true
} catch {
    SayWarn "自动备份的计划任务没注册上: $($_.Exception.Message)"
}
$BackupOk = $true
if ($env:CATFISH_IN_RESTORE -ne '1' -and -not (Get-ChildItem (Join-Path $ScriptDir 'backups') -Filter 'catfish-*.tar.gz' -ErrorAction SilentlyContinue)) {
    Say ""
    Say "── 第一次备份 ──"
    & (Join-Path $ScriptDir 'backup.ps1')
    $BackupOk = ($LASTEXITCODE -eq 0)
}

Say ""
Say "═══════════════════════════════════════════════════════"
Say "  装完了。员工访问: $WebUrl"
if ($EnableHttps -eq '1') { foreach ($pe in $PublicEntries) { Say "                    $($pe.Url)   (域名 / 外网)" } }
Say "  默认 sysadmin: admin@catfish.com / $AdminPassword"
Say "  ⚠ 首次登进立即改密"
if ($EnableHttps -eq '1') {
    Say ""
    # 10/14: 桌面端改成「门户地址 + 接入码」, 不用再一台台发 ca.pem 文件 (同 setup.sh)
    $PairingFile = Join-Path $ScriptDir 'certs\pairing-code.txt'
    $PairingCode = if (Test-Path $PairingFile) { (Get-Content $PairingFile -Raw).Trim() } else { '(没生成, 看上面证书那步的输出)' }
    # 接入链接: 落地页走 http (微信里点得开, 不撞自签证书警告), 页面上一点就拉起 Companion (同 setup.sh)
    $HttpPortLine = Get-Content (Join-Path $ScriptDir '.env') -ErrorAction SilentlyContinue | Where-Object { $_ -match '^CATFISH_HTTP_PORT=' } | Select-Object -Last 1
    $HttpPort = if ($HttpPortLine) { ($HttpPortLine -split '=', 2)[1].Trim() } else { '5173' }
    $WebEnc = [uri]::EscapeDataString($WebUrl)
    Say "  ★ 员工接入 (Companion 桌面端): 把下面这段发给员工 (群消息即可, 不用传文件):"
    Say "      接入链接  http://${ServerIp}:$HttpPort/connect.html?web=$WebEnc&code=$PairingCode"
    Say "      门户地址  $WebUrl"
    if ($RedirectOn) { Say "      (直接敲 http://$ServerIp$(if ($RedirectPort -ne '80') { ":$RedirectPort" }) 也行, 会自动跳到 https)" }
    Say "      接入码    $PairingCode"
    Say "    员工装好 Companion 后点接入链接 →「打开鲶鱼 Companion」→ 确认, 自动取证书并核对接入码。"
    Say "    也可以在 Companion「服务器配置」手填门户地址 + 接入码。门户「用户」页能一键复制这段。"
    Say "    接入码是内部 CA 的指纹, CA 十年不变, 接入码也不变。"
    Say "    浏览器: 把 certs\ca.pem (内部 CA, **不是** cert.pem) 推进系统信任库 (域控组策略 / Intune)。"
    Say ""
    # 11/08 域名 / 公网映射: 外面只够得着门户这一个 https 端口, 网关 / 认证 (gw / id) 都走门户地址 (同 setup.sh)
    if ($PublicEntries.Count -gt 0) {
        Say "  ★ 用域名 / 在公司外面的员工, 发这段 (上面那段是内网 IP 的):"
        foreach ($pe in $PublicEntries) {
            $enc = [uri]::EscapeDataString($pe.Url)
            Say "      门户地址  $($pe.Url)"
            Say "      接入链接  $($pe.Url)/connect.html?web=$enc&gw=$enc&id=$enc&code=$PairingCode"
        }
        Say "      接入码    $PairingCode  (跟内网同一个)"
        if ($PublicHasDomain -and (Test-Path $OfficialCert)) { Say "    域名用的是正式证书: 浏览器 / 手机不用装任何东西; 接入码带着也无害。" }
        Say "    手机在外面: 浏览器打开 <上面的门户地址>/m"
        Say ""
        Say "  ★ 要找网管 / 防火墙做的 (服务器自己验不了这一段):"
        foreach ($t in $PublicTodo) { Say "    $t" }
        Say ""
        SayWarn "整个门户开到公网 = 登录页也在公网上: 优先用域名 + 正式证书, 能限来源 IP 就限;"
        Say "    只想让手机在外面用, 可以只开手机中转 (INSTALL.md「中转站单独放 DMZ」)。"
        Say ""
    }
    if ($CertAutoRenew) {
        Say "  ✓ 服务器证书 397 天到期, 已设自动续期 (计划任务 CatfishCertRenew, 每天检查, 剩不到 30 天自动重签并换上)。"
        Say "    CA 不变, 接入码不变, 员工那边什么都不用动。记录: logs\cert-renew.log"
    } else {
        Say "  ⚠ 服务器证书 397 天到期, 自动续期没设上。到期前在服务器上重跑 .\setup.ps1 (或 .\renew-cert.ps1) 自动重签。"
        Say "    CA 不变, 接入码不变, 员工那边什么都不用动。"
    }
} else {
    Say ""
    SayWarn "走 HTTP · 员工用**裸 IP**访问时前端会卡在「加载中…」且不报错"
    Say "     原因: oidc-client 的 PKCE 要 crypto.subtle, 浏览器只在安全上下文提供。"
    Say "     出路: 重跑并开 HTTPS   .\setup.ps1 -ServerIp $ServerIp -EnableHttps 1"
}
Say ""
$CopyLine = Get-Content (Join-Path $ScriptDir 'backup.conf') -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object { $_ -match '^DIR=.' } | Select-Object -Last 1
if (-not $BackupOk) {
    Say "  ❌ 第一次备份没成 (原因见上面「第一次备份」)。修好后跑 .\backup.ps1 确认"
} elseif ($BackupTask) {
    Say "  ✓ 每天夜里自动备份 (计划任务 CatfishBackup: 数据库 + 登录密钥 + 配置), 存在 $ScriptDir\backups\。记录: logs\backup.log"
} else {
    SayWarn "自动备份的计划任务没设上, 要自己定时跑 .\backup.ps1"
}
if ($CopyLine) { Say "    另存一份到 $($CopyLine.Substring(4))" }
else { SayWarn "备份只在这台机器上, 盘坏了会一起丢。另存到别处: .\backup.ps1 -Dir \\服务器\共享" }
Say "    恢复: .\restore.ps1   (备份文件里有加密主密钥, 只放可信的地方)"
Say "═══════════════════════════════════════════════════════"
