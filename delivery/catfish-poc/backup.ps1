<#
    中央端整套备份 (Windows + Docker Desktop, 12/29) —— backup.sh 的 PowerShell 版, 备份文件两边通用。

      .\backup.ps1                          现在备份一次
      .\backup.ps1 -List                    看有哪些备份
      .\backup.ps1 -Dir \\服务器\共享       以后每次再存一份到这里 (或 D:\backup); -Dir none 取消
      .\backup.ps1 -Keep 14                 保留最近几份 (默认 7)

    恢复: .\restore.ps1 <备份文件>
    setup.ps1 装机时注册成计划任务 CatfishBackup (每天 02:07, 关机错过了开机后补), 升级前也会先备一份。
    打包 / 核对在 tools/backup.py 和 tools/pgwork.sh 里, 跟 Linux 同一份; 这里只管调 docker、轮换、另存。
    备份文件里有 .env (加密主密钥、数据库密码) 和证书私钥, 只放可信的地方。
#>
param([string]$Dir, [string]$Keep, [string]$Tag, [string]$Restoring, [switch]$List)
$ErrorActionPreference = 'Stop'
function Invoke-Native { param([scriptblock]$Cmd) $ErrorActionPreference = 'Continue'; & $Cmd }
function SayWarn { param($m) Write-Host "  ⚠ $m" -ForegroundColor Yellow }
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$Out = Join-Path $Root 'backups'
$ConfPath = Join-Path $Root 'backup.conf'
$Mark = '.catfish-backup-here'
$LogPath = Join-Path $Root 'logs\backup.log'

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

function Log {
    param($m)
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $m"
    Write-Host $line
    New-Item -ItemType Directory -Force -Path (Split-Path $LogPath) | Out-Null
    Add-Content -Path $LogPath -Value $line -Encoding UTF8
}
function Fail {
    param($m)
    # setup.ps1 / restore.ps1 在同一个进程里调这里, 不放开的话下一次备份会以为还有一个在跑
    if ($script:lock) { $script:lock.Dispose() }
    Log "❌ 备份失败: $m"
    if (Test-Path $Out) { Set-Content -Path (Join-Path $Out '上次失败.txt') -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $m" -Encoding UTF8 }
    exit 1
}
function Get-Conf {
    param([string]$Key)
    $l = Get-Content $ConfPath -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object { $_ -like "$Key=*" } | Select-Object -Last 1
    if ($l) { return $l.Substring($Key.Length + 1).Trim() }
    return ''
}
function Get-Files {
    param([string]$Path, [string]$Prefix = 'catfish-')
    @(Get-ChildItem $Path -Filter '*.tar.gz' -ErrorAction SilentlyContinue |
        Where-Object { $_.Name.StartsWith($Prefix) -and $_.Name -match '-\d{8}-\d{6}(-before-[a-z]+)?\.tar\.gz$' })
}

if ($Dir -or $Keep) {
    $k = if ($Keep) { $Keep } else { Get-Conf 'KEEP' }
    if (-not $k) { $k = '7' }
    if ($k -notmatch '^[1-9]\d*$') { Write-Host "❌ 保留份数要写大于 0 的整数, 现在是「$k」"; exit 1 }
    $d = Get-Conf 'DIR'
    if ($Dir) {
        $d = if ($Dir -eq 'none') { '' } else { $Dir.TrimEnd('\') }
        if ($d) {
            if ($d -notmatch '^([A-Za-z]:\\|\\\\)') { Write-Host "❌ 备份目录要写完整路径 (D:\backup 或 \\服务器\共享), 现在是「$d」"; exit 1 }
            if (-not (Test-Path $d -PathType Container)) { Write-Host "❌ 备份目录不存在, 或当前账户打不开: $d"; exit 1 }
            if ("$d\".StartsWith("$Root\", [StringComparison]::OrdinalIgnoreCase)) { Write-Host "❌ 备份目录不能放在装机目录里面, 那等于没有第二份"; exit 1 }
            # 留个记号: 盘符以后指到别的盘上时能认出来
            try { New-Item -ItemType File -Force -Path (Join-Path $d $Mark) | Out-Null } catch { Write-Host "❌ 当前账户写不进 $d"; exit 1 }
            if ($d.Substring(0, 2) -eq $Root.Substring(0, 2)) { SayWarn "$d 跟中央端在同一块盘上: 盘坏了两份一起没。最好换成另一台机器或网络盘" }
        }
    }
    Set-Content -Path $ConfPath -Value @("KEEP=$k", "DIR=$d") -Encoding UTF8
    Write-Host "  ✓ 备份设置: 保留最近 $k 份$(if ($d) { ", 另存一份到 $d" })"
    exit 0
}

$KeepN = Get-Conf 'KEEP'; $KeepN = if ($KeepN) { [int]$KeepN } else { 7 }
$Copy = Get-Conf 'DIR'
if ($List) {
    foreach ($p in @($Out, $Copy)) {
        if (-not $p) { continue }
        Write-Host "${p}:"
        foreach ($f in (Get-Files $p)) { Write-Host ("  {0,8:N1} MB  {1}" -f ($f.Length / 1MB), $f.Name) }
    }
    exit 0
}

$EnvFile = Join-Path $Root '.env'
if (-not (Test-Path $EnvFile)) { Log '没有 .env (还没装机), 跳过'; exit 0 }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
Lock-Path $Out
# 同一时刻只跑一个: 独占打开锁文件, 进程没了系统自己放开
try { $lock = [IO.File]::Open((Join-Path $Out '.lock'), 'OpenOrCreate', 'ReadWrite', 'None') }
catch { Log '❌ 另一个备份 / 恢复正在跑, 等它完了再来'; exit 1 }

$pg = "$(Invoke-Native { docker inspect catfish-postgres --format '{{.Config.Image}}' 2>$null })".Trim()
$tool = "$(Invoke-Native { docker inspect catfish-identity --format '{{.Config.Image}}' 2>$null })".Trim()
if (-not $pg -or -not $tool) { Fail '找不到 catfish-postgres / catfish-identity 容器 (Docker Desktop 没启动? 中央端没起来?)' }
$project = "$(Invoke-Native { docker inspect catfish-postgres --format '{{ index .Config.Labels "com.docker.compose.project" }}' 2>$null })".Trim()
Invoke-Native { docker start catfish-postgres 2>&1 } | Out-Null
for ($i = 0; $i -lt 60; $i++) {
    Invoke-Native { docker exec catfish-postgres pg_isready -q -h 127.0.0.1 -U catfish 2>&1 } | Out-Null
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 1
}
$bytes = "$(Invoke-Native { docker exec catfish-postgres psql -h 127.0.0.1 -U catfish -d catfish -tAc 'SELECT pg_database_size(current_database())' 2>&1 })".Trim()
if ($bytes -notmatch '^\d+$') { Fail "连不上数据库: $bytes" }

$m = $Root -replace '\\', '/'
$vols = @()
foreach ($v in @('identity_data', 'gateway_data', 'hubdata', 'wikidata')) {
    Invoke-Native { docker volume inspect "${project}_$v" 2>&1 } | Out-Null
    if ($LASTEXITCODE -eq 0) { $vols += @('-v', "${project}_${v}:/vol/${v}:ro") }
}
function Invoke-BackupTool {
    param([string[]]$ToolArgs)
    $a = @('run', '--rm', '--user', '0:0', '--network', 'none', '-v', "${m}:/work:ro", '-v', "${m}/tools:/tools:ro", '-v', "${m}/backups:/out") +
        $vols + @($tool, 'python3', '/tools/backup.py') + $ToolArgs
    $o = Invoke-Native { & docker @a 2>&1 }
    $script:rc = $LASTEXITCODE
    return (($o | ForEach-Object { "$_" }) -join ' | ')
}

$issuer = "$(Get-Content $EnvFile | Where-Object { $_ -like 'CATFISH_OIDC_ISSUER=*' } | Select-Object -Last 1)"
$hostName = ($issuer -replace '^.*://', '') -replace '[:/].*$', ''
if (-not $hostName) { $hostName = 'central' }
$prefix = "catfish-$hostName-"
$name = "$prefix$(Get-Date -Format 'yyyyMMdd-HHmmss')$(if ($Tag) { "-$Tag" }).tar.gz"
Log "→ 备份中央端 (数据库 $([math]::Round([long]$bytes / 1MB)) MB)…"
$err = ''
$o = Invoke-BackupTool @('precheck', '--db-bytes', $bytes)
if ($rc -ne 0) { $err = $o }
if (-not $err) {
    $a = @('run', '--rm', '--user', '0:0', '--network', 'container:catfish-postgres', '-v', "${m}/tools:/tools:ro", '-v', "${m}/backups:/out",
        '--entrypoint', 'sh', $pg, '/tools/pgwork.sh', 'dump')
    $o = Invoke-Native { & docker @a 2>&1 }
    if ($LASTEXITCODE -ne 0) { $err = '导出数据库: ' + (($o | ForEach-Object { "$_" }) -join ' | ') }
}
if (-not $err) {
    $done = Invoke-BackupTool @('pack', '--name', $name, '--version', ($tool -replace '^.*:', ''))
    if ($rc -ne 0) { $err = $done }
}
Invoke-BackupTool @('clean') | Out-Null
if ($err) { Fail $err }
Log "✓ $done"

function Remove-Old {   # 只删自己这台的旧份; 升级前 / 恢复前那种另算, 留 3 份; 正要拿来恢复的不删
    param([string]$Path)
    $all = Get-Files $Path $prefix | Sort-Object Name -Descending
    $old = @($all | Where-Object { $_.Name -notlike '*-before-*' } | Select-Object -Skip $KeepN) +
           @($all | Where-Object { $_.Name -like '*-before-*' } | Select-Object -Skip 3)
    foreach ($f in $old) { if ($f -and $f.Name -ne $Restoring) { Remove-Item $f.FullName -Force -ErrorAction SilentlyContinue } }
}
Remove-Old $Out
if ($Copy) {
    if (-not (Test-Path (Join-Path $Copy $Mark))) { Fail "本机的备份有了, 但另存的地方 $Copy 打不开 (里面没有 $Mark)" }
    $src = Join-Path $Out $name; $part = Join-Path $Copy "$name.partial"
    try {
        Copy-Item $src $part -Force
        if ((Get-FileHash $src).Hash -ne (Get-FileHash $part).Hash) { throw '存过去的内容对不上' }
        Move-Item $part (Join-Path $Copy $name) -Force
    } catch {
        Remove-Item $part -Force -ErrorAction SilentlyContinue
        Fail "本机的备份有了, 但没能存到 ${Copy}: $($_.Exception.Message)"
    }
    Remove-Old $Copy
    Log "✓ 另存了一份到 $Copy"
}
Remove-Item (Join-Path $Out '上次失败.txt') -Force -ErrorAction SilentlyContinue
$lock.Dispose()
exit 0
