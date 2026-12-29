<#
    从备份恢复中央端 (Windows + Docker Desktop, 12/29) —— restore.sh 的 PowerShell 版, 步骤和说明见那边文件头。

      .\restore.ps1                      列出有哪些备份
      .\restore.ps1 <备份文件>           恢复 (会先问一次; 现在的数据会先自动备一份)
      .\restore.ps1 <备份文件> -Yes      不问
      -NoSafetyBackup                    现在的数据已经坏了、备不出来时, 跳过「先备一份」

    换一台机器: 先在新机器上照常 setup.ps1 装好, 再跑这条。
#>
param([string]$File, [switch]$Yes, [switch]$NoSafetyBackup)
$ErrorActionPreference = 'Stop'
function Invoke-Native { param([scriptblock]$Cmd) $ErrorActionPreference = 'Continue'; & $Cmd }
function Die { param($m) Write-Host ""; Write-Host "❌ $m" -ForegroundColor Red; exit 1 }
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$Out = Join-Path $Root 'backups'
if (-not $File) { & (Join-Path $Root 'backup.ps1') -List; Write-Host "`n恢复: .\restore.ps1 <上面某个文件的完整路径>"; exit 0 }
if (-not (Test-Path $File -PathType Leaf)) { $File = Join-Path $Out $File }
if (-not (Test-Path $File -PathType Leaf)) { Die "找不到备份文件: $File" }
$File = (Resolve-Path $File).ProviderPath
$EnvFile = Join-Path $Root '.env'
if (-not (Test-Path $EnvFile)) { Die '这台机器还没装中央端 (没有 .env)。先 .\setup.ps1 装好, 再恢复' }
$pgImg = "$(Invoke-Native { docker inspect catfish-postgres --format '{{.Config.Image}}' 2>$null })".Trim()
$tool = "$(Invoke-Native { docker inspect catfish-identity --format '{{.Config.Image}}' 2>$null })".Trim()
if (-not $pgImg -or -not $tool) { Die '找不到中央端的容器, 先 .\setup.ps1 把中央端装起来' }
$project = "$(Invoke-Native { docker inspect catfish-postgres --format '{{ index .Config.Labels "com.docker.compose.project" }}' 2>$null })".Trim()
function Get-EnvValue {
    param([string]$Key)
    $l = Get-Content $EnvFile | Where-Object { $_ -like "$Key=*" } | Select-Object -Last 1
    if ($l) { return $l.Substring($Key.Length + 1).Trim() }
    return ''
}
$ip = ((Get-EnvValue 'CATFISH_OIDC_ISSUER') -replace '^.*://', '') -replace '[:/].*$', ''
if (-not $ip) { Die '.env 里没有 CATFISH_OIDC_ISSUER, 不知道这台的地址' }

New-Item -ItemType Directory -Force -Path $Out | Out-Null
$m = $Root -replace '\\', '/'
# Docker Desktop 挂不了网络共享, 备份不在装机目录里就先拷进来 (用完删)
$local = $File
if (-not $File.StartsWith("$Out\", [StringComparison]::OrdinalIgnoreCase)) {
    $local = Join-Path $Out 'restoring.tmp'
    Copy-Item $File $local -Force
}
$inName = '/out/' + (Split-Path $local -Leaf)
$vols = @()
foreach ($v in @('identity_data', 'gateway_data', 'hubdata', 'wikidata')) { $vols += @('-v', "${project}_${v}:/vol/${v}") }
function Invoke-Tool {
    param([string]$Cmd)
    $a = @('run', '--rm', '--user', '0:0', '--network', 'none', '-v', "${m}:/work", '-v', "${m}/tools:/tools:ro", '-v', "${m}/backups:/out") +
        $vols + @($tool, 'python3', '/tools/backup.py', $Cmd, '--in', $inName, '--version', ($tool -replace '^.*:', ''))
    & docker @a | Out-Host
    return $LASTEXITCODE
}
function Invoke-Pg {
    param([string]$Cmd)
    $a = @('run', '--rm', '--user', '0:0', '--network', 'container:catfish-postgres', '-v', "${m}/tools:/tools:ro", '-v', "${m}/backups:/out",
        '--entrypoint', 'sh', $pgImg, '/tools/pgwork.sh', $Cmd)
    & docker @a | Out-Host
    return $LASTEXITCODE
}
function Clear-Work {
    Invoke-Tool 'clean' | Out-Null
    if ($local -ne $File) { Remove-Item $local -Force -ErrorAction SilentlyContinue }
}

Write-Host "→ 核对备份 $(Split-Path $File -Leaf)…"
if ((Invoke-Tool 'check') -ne 0) { Clear-Work; Die '这个备份不能用, 什么都没动' }
Write-Host ""
Write-Host "  恢复后, 这台中央端 ($(Get-EnvValue 'CATFISH_OIDC_ISSUER')) 的账号、数据、配置都变回备份那时的样子;"
Write-Host "  备份之后产生的数据不会保留 (现在的会先自动备一份)。期间服务停几分钟。"
if (-not $Yes) {
    $ans = Read-Host "  确认恢复? 输入 yes"
    if ($ans -ne 'yes') { Clear-Work; Write-Host "  没有恢复, 什么都没动"; exit 1 }
}
$undo = ''
if (-not $NoSafetyBackup) {
    & (Join-Path $Root 'backup.ps1') -Tag 'before-restore' -Restoring (Split-Path $File -Leaf)
    if ($LASTEXITCODE -ne 0) { Clear-Work; Die '现在的数据没备成 (原因见上), 恢复停在这里, 什么都没动。确定现在的数据不要了: 加 -NoSafetyBackup' }
    $s = Get-ChildItem $Out -Filter '*-before-restore.tar.gz' | Sort-Object LastWriteTime | Select-Object -Last 1
    $undo = "`n   要退回恢复之前: .\restore.ps1 `"$($s.FullName)`""
}

Invoke-Native { docker start catfish-postgres 2>&1 } | Out-Null
Write-Host "→ 数据库装到旁边 (服务还在用现在的)…"
if ((Invoke-Tool 'extract-db') -ne 0) { Clear-Work; Die '备份里的数据库取不出来, 什么都没动' }
if ((Invoke-Pg 'load') -ne 0) { Clear-Work; Die '恢复停在这里, 现场没动' }

$apps = @(Invoke-Native { docker ps --filter "label=com.docker.compose.project=$project" --format '{{.Names}}' 2>$null } | Where-Object { $_ -and $_ -ne 'catfish-postgres' })
Write-Host "→ 停服务, 换上备份里的文件和数据库…"
if ($apps.Count) { Invoke-Native { & docker stop @apps 2>&1 } | Out-Null }
function Undo-Swap {   # 换到一半失败: 库换回去、服务起回来
    Invoke-Pg 'unswap' | Out-Null
    Invoke-Pg 'drop-old' | Out-Null
    if ($apps.Count) { Invoke-Native { & docker start @apps 2>&1 } | Out-Null }
    Clear-Work
}
if ((Invoke-Pg 'swap') -ne 0) { Undo-Swap; Die '数据库没换成, 已换回原来的, 服务已起回来' }
if ((Invoke-Tool 'unpack') -ne 0) { Undo-Swap; Die '文件没换成 (原因见上), 数据库已换回原来的, 服务已起回来' }
Clear-Work

Write-Host "→ 起服务并检查 (setup.ps1)…"
$env:CATFISH_IN_RESTORE = '1'
$local1 = if ($ip -like '127.*') { '1' } else { '0' }
$https = Get-EnvValue 'CATFISH_ENABLE_HTTPS'; if (-not $https) { $https = '1' }
& (Join-Path $Root 'setup.ps1') -Upgrade 1 -SkipImageLoad 1 -ServerIp $ip -LocalOnly $local1 -EnableHttps $https
$rc = $LASTEXITCODE
Remove-Item Env:CATFISH_IN_RESTORE
if ($rc) { Die "数据已经换成备份里的, 但服务没起好 (原因见上)。修好后重跑 .\setup.ps1 -Upgrade 1 -ServerIp $ip$undo" }
foreach ($c in @('catfish-identity', 'catfish-gateway')) {
    $ok = $false
    for ($i = 0; $i -lt 60; $i++) {
        if ("$(Invoke-Native { docker inspect $c --format '{{.State.Health.Status}}' 2>$null })".Trim() -eq 'healthy') { $ok = $true; break }
        Start-Sleep -Seconds 3
    }
    if (-not $ok) { Die "$c 没有恢复正常: docker logs --tail 50 $c$undo" }
}
Invoke-Pg 'drop-old' | Out-Null
Write-Host ""
Write-Host "✓ 恢复完成, 登录和网关都正常。账号密码是备份那时的 (不是上面打的默认密码)。$undo"
exit 0
