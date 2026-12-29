# backup.ps1 / restore.ps1 / Lock-Path 在真 Windows PowerShell 5.1 上跑一遍 (12/29), 用假 docker。
#   powershell -ExecutionPolicy Bypass -File test_backup_windows.ps1      退出码 0 = 全过
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script:bad = 0
function Check { param([string]$Name, [bool]$Ok, $Detail = '') if ($Ok) { Write-Host "  OK  $Name" } else { Write-Host "  BAD $Name $Detail"; $script:bad++ } }

foreach ($f in (Get-ChildItem $here -Recurse -Filter '*.ps1')) {
    $e = $null
    [void][Management.Automation.Language.Parser]::ParseFile($f.FullName, [ref]$null, [ref]$e)
    Check "parse $($f.Name)" (-not $e) ($e | Out-String)
}

$t = Join-Path ([IO.Path]::GetTempPath()) "catfish bk $(Get-Random)"
$app = Join-Path $t 'app'; $nas = Join-Path $t 'nas'; $bin = Join-Path $t 'bin'
New-Item -ItemType Directory -Force -Path $app, $nas, $bin | Out-Null
Copy-Item (Join-Path $here 'backup.ps1'), (Join-Path $here 'restore.ps1') $app
Set-Content (Join-Path $app '.env') "CATFISH_OIDC_ISSUER=https://10.0.0.8:8443`nCATFISH_ENABLE_HTTPS=1" -Encoding ASCII
# setup.ps1 换成假的: 只记下 restore.ps1 是怎么调它的
Set-Content (Join-Path $app 'setup.ps1') 'param([string]$Upgrade,[string]$SkipImageLoad,[string]$ServerIp,[string]$LocalOnly,[string]$EnableHttps) "$Upgrade $SkipImageLoad $ServerIp $LocalOnly $EnableHttps $env:CATFISH_IN_RESTORE" | Set-Content "$PSScriptRoot\setup.called" -Encoding ASCII; exit 0' -Encoding ASCII
Set-Content -Encoding ASCII (Join-Path $bin 'docker.ps1') @'
$a = $args -join ' '
Add-Content $env:CALLS $a -Encoding ASCII
$global:LASTEXITCODE = 0
if ($a -like "*$($env:DOCKER_FAIL)*" -and $env:DOCKER_FAIL) { [Console]::Error.WriteLine('boom'); exit 1 }
if ($a -like '*inspect*Health*') { 'healthy' }
elseif ($a -like '*inspect*project*') { 'catfish' }
elseif ($a -like '*inspect*Image*') { 'catfish-identity:20261229-aaaaaaaa' }
elseif ($a -like '*pg_database_size*') { '1000' }
elseif ($a -like 'ps *') { 'catfish-postgres'; 'catfish-web'; 'catfish-gateway' }
elseif ($a -match ' pack --name (\S+)') { Set-Content (Join-Path $env:APPDIR "backups\$($Matches[1])") 'data' -Encoding ASCII; 'packed' }
exit 0
'@
Set-Content (Join-Path $bin 'docker.cmd') "@powershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0docker.ps1`" %*" -Encoding ASCII
Remove-Item (Join-Path $bin 'docker.exe') -ErrorAction SilentlyContinue
$env:PATH = "$bin;$env:PATH"; $env:CALLS = Join-Path $t 'calls'; $env:APPDIR = $app; $env:DOCKER_FAIL = ''
# 直接在 PATH 里找到的会是 docker.ps1 (PowerShell 优先认 .ps1), 效果一样
function Files { param($p) @(Get-ChildItem $p -Filter '*.tar.gz' | ForEach-Object { $_.Name }) }
function Run { param([string]$Script, [string[]]$Rest)
    $ErrorActionPreference = 'Continue'
    $o = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $app $Script) @Rest 2>&1 | Out-String
    $script:code = $LASTEXITCODE; $script:text = $o }

Run 'backup.ps1' @('-Dir', $nas, '-Keep', '2')
Check 'set dir/keep' ($code -eq 0) $text
Run 'backup.ps1' @('-Dir', $app); Check 'refuse dir inside app' ($code -eq 1) $text
Run 'backup.ps1' @('-Dir', 'nope'); Check 'refuse relative dir' ($code -eq 1) $text
Run 'backup.ps1' @()
Check 'backup + copy' ($code -eq 0 -and (Files "$app\backups").Count -eq 1 -and (Files $nas).Count -eq 1) $text
Check 'file name' (@(Files $nas)[0] -match '^catfish-10\.0\.0\.8-\d{8}-\d{6}\.tar\.gz$') (Files $nas)
Start-Sleep 1; Run 'backup.ps1' @(); Start-Sleep 1; Run 'backup.ps1' @()
Check 'keep 2' ((Files "$app\backups").Count -eq 2 -and (Files $nas).Count -eq 2) $text
$env:DOCKER_FAIL = 'pgwork.sh dump'
Run 'backup.ps1' @(); Check 'dump failure is loud' ($code -eq 1 -and $text -match 'boom' -and (Files "$app\backups").Count -eq 2) $text
$env:DOCKER_FAIL = ''
Rename-Item (Join-Path $nas '.catfish-backup-here') 'x'
Run 'backup.ps1' @(); Check 'share gone is loud' ($code -eq 1 -and (Files $nas).Count -eq 2) $text
Rename-Item (Join-Path $nas 'x') '.catfish-backup-here'

# 权限: 只剩当前账户 / 管理员 / 系统, 不继承
$acl = Get-Acl "$app\backups"
$ids = @($acl.Access | ForEach-Object { $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } | Sort-Object -Unique)
$want = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-32-544', 'S-1-5-18') | Sort-Object -Unique
Check 'acl' ($acl.AreAccessRulesProtected -and -not (Compare-Object $ids $want)) ($ids -join ',')

# 恢复: 放在外面 (网络盘) 的备份要先拷进来, 用完删; 顺序 load → stop → swap → unpack → setup → drop-old
Set-Content $env:CALLS '' -Encoding ASCII
$src = Join-Path $nas @(Files $nas)[0]
Run 'restore.ps1' @($src, '-Yes')
Check 'restore ok' ($code -eq 0) $text
$seq = @(Get-Content $env:CALLS | ForEach-Object { if ($_ -match 'pgwork\.sh (load|swap|drop-old)|backup\.py (unpack|extract-db)|^(stop) ') { "$($Matches[1])$($Matches[2])$($Matches[3])" } }) -join ' '
Check 'restore order' ($seq -eq 'extract-db load stop swap unpack drop-old') $seq
Check 'setup args' ((Get-Content "$app\setup.called") -eq '1 1 10.0.0.8 0 1 1') (Get-Content "$app\setup.called")
Check 'postgres not stopped' (-not (Select-String -Path $env:CALLS -Pattern '^stop .*postgres'))
Check 'temp copy removed' (-not (Test-Path "$app\backups\restoring.tmp"))
Check 'source kept' (Test-Path $src)

# 换到一半失败: 库换回去, 服务起回来
Set-Content $env:CALLS '' -Encoding ASCII; $env:DOCKER_FAIL = 'backup.py unpack'
Run 'restore.ps1' @($src, '-Yes')
Check 'unpack failure rolls back' ($code -eq 1 -and (Select-String -Path $env:CALLS -Pattern 'pgwork.sh unswap') -and (Select-String -Path $env:CALLS -Pattern '^start catfish-web catfish-gateway')) $text
$env:DOCKER_FAIL = 'pgwork.sh dump'; Set-Content $env:CALLS '' -Encoding ASCII
Run 'restore.ps1' @($src, '-Yes')
Check 'no safety backup, no restore' ($code -eq 1 -and -not (Select-String -Path $env:CALLS -Pattern 'pgwork.sh load')) $text
$env:DOCKER_FAIL = ''

Remove-Item $t -Recurse -Force
if ($bad) { Write-Host "$bad failed"; exit 1 }
Write-Host 'all passed'
exit 0
