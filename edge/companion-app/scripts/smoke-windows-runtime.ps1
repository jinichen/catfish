param([Parameter(Mandatory = $true)][string]$Resources)
$ErrorActionPreference = 'Stop'
$Resources = (Resolve-Path -LiteralPath $Resources).Path
$Work = Join-Path $env:RUNNER_TEMP ('catfish-runtime-smoke-' + [guid]::NewGuid().ToString('N'))
$PreviousHermesHome = $env:HERMES_HOME
$PreviousPythonUtf8 = $env:PYTHONUTF8
$PreviousPythonEncoding = $env:PYTHONIOENCODING
$PreviousProjectEnv = $env:UV_PROJECT_ENVIRONMENT
$PreviousUvPython = $env:UV_PYTHON
$DllHolder = $null
try {
    New-Item -ItemType Directory -Force -Path $Work | Out-Null
    $env:HERMES_HOME = Join-Path $Work 'hermes home'
    $env:PYTHONUTF8 = '1'
    $env:PYTHONIOENCODING = 'utf-8'
    New-Item -ItemType Directory -Force -Path $env:HERMES_HOME | Out-Null
    $Uv = Join-Path $Resources 'uv.exe'
    New-Item -ItemType Directory -Force -Path (Join-Path $env:HERMES_HOME 'bin') | Out-Null
    Copy-Item -LiteralPath $Uv -Destination (Join-Path $env:HERMES_HOME 'bin\uv.exe')
    # hermes v0.22.0 (10/14): Python 3.14 tar.gz + the wheelhouse inside the Hermes archive,
    # the same offline install as Companion's hermes_install_native.rs (no more uv sync --locked).
    tar -xzf (Join-Path $Resources 'cpython-3.14.7-embed.tar.gz') -C $Work
    if ($LASTEXITCODE -ne 0) { throw 'Bundled Python extraction failed' }
    $BasePython = Join-Path $Work 'python\python.exe'
    if (-not (Test-Path -LiteralPath $BasePython)) { throw 'Bundled Python missing' }
    tar -xzf (Join-Path $Resources 'hermes-agent-bundle.tar.gz') -C $env:HERMES_HOME
    if ($LASTEXITCODE -ne 0) { throw 'Hermes archive extraction failed' }
    Rename-Item (Join-Path $env:HERMES_HOME 'hermes-agent-src') 'hermes-agent'
    $Agent = Join-Path $env:HERMES_HOME 'hermes-agent'
    $Wheelhouse = Join-Path $Agent 'wheelhouse'
    & $Uv venv (Join-Path $Agent 'venv') --python $BasePython --no-python-downloads
    if ($LASTEXITCODE -ne 0) { throw 'Hermes venv creation failed' }
    $VenvPython = Join-Path $Agent 'venv\Scripts\python.exe'
    & $Uv pip install --offline --no-index --find-links $Wheelhouse --require-hashes --no-deps --python $VenvPython `
        -r (Join-Path $Agent 'catfish-requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Bundled Hermes dependencies failed' }
    & $Uv pip install --offline --no-index --find-links $Wheelhouse --no-deps --python $VenvPython -e $Agent
    if ($LASTEXITCODE -ne 0) { throw 'Hermes editable install failed' }
    $Python = Join-Path $Agent 'venv\Scripts\python.exe'
    # 11/6: group-chat local DB encryption (sqlcipher3) on real Windows with the bundled interpreter
    & $Python (Join-Path $PSScriptRoot 'smoke_sqlcipher.py')
    if ($LASTEXITCODE -ne 0) { throw 'Bundled SQLCipher smoke failed' }
    $Edge = Join-Path $Work 'edge'
    New-Item -ItemType Directory -Force -Path $Edge | Out-Null
    tar -xzf (Join-Path $Resources 'catfish-edge-runtime.tar.gz') -C $Edge
    if ($LASTEXITCODE -ne 0) { throw 'Edge archive extraction failed' }
    & $Python (Join-Path $PSScriptRoot 'smoke_tool_bridge.py') --python $Python `
        --source (Join-Path $Edge 'tool-bridge\src') --hermes $Agent
    if ($LASTEXITCODE -ne 0) { throw 'Packaged Tool Bridge failed its real startup / IPC smoke' }
    # 11/10: local search reads Word / PPT / Excel with the packaged libraries and images via Windows OCR.
    # The Chinese OCR feature may or may not be on this machine; the smoke accepts either correct outcome.
    try {
        $ocrState = (Get-WindowsCapability -Online -Name 'Language.OCR~~~zh-CN~0.0.1.0' -ErrorAction Stop).State
    } catch { $ocrState = "unknown ($($_.Exception.Message))" }
    Write-Host "zh-CN OCR capability: $ocrState"
    & $Python (Join-Path $PSScriptRoot 'smoke_local_search.py') --source (Join-Path $Edge 'local-search\src')
    if ($LASTEXITCODE -ne 0) { throw 'Packaged local search failed its document / OCR smoke' }

    # 1.3.64: bundled speech model really transcribes a WeChat (silk) clip with the packaged Python + engine
    $Speech = Join-Path $Work 'speech'
    New-Item -ItemType Directory -Force -Path $Speech | Out-Null
    tar -xzf (Join-Path $Resources 'catfish-speech.tar.gz') -C $Speech
    if ($LASTEXITCODE -ne 0) { throw 'Speech archive extraction failed' }
    & $Python (Join-Path $PSScriptRoot 'smoke_speech.py') --speech $Speech
    if ($LASTEXITCODE -ne 0) { throw 'Bundled speech model smoke failed' }

    $Installer = Join-Path $Resources 'install-catfish-email.ps1'
    $Distribution = Join-Path $Resources 'catfish-email-dist.tar.gz'
    # Use Windows PowerShell 5.1, the exact shell used by the desktop installer.
    & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Installer -DistributionPath $Distribution
    if ($LASTEXITCODE -ne 0) { throw 'Isolated email installation failed' }
    $Runtime = Join-Path $env:HERMES_HOME 'email-runtime'
    $Old = (Get-Content -LiteralPath (Join-Path $Runtime 'current.txt') -Raw).Trim()
    $OldPython = Join-Path $Runtime "$Old\Scripts\python.exe"
    $Ready = Join-Path $Work 'dll-loaded.txt'
    $HoldScript = Join-Path $Work 'hold_dll.py'
    [IO.File]::WriteAllText($HoldScript, "import sys, time, pathlib, win32api, pythoncom`npathlib.Path(sys.argv[1]).write_text('loaded')`ntime.sleep(180)")
    $DllHolder = Start-Process -FilePath $OldPython -ArgumentList @("`"$HoldScript`"", "`"$Ready`"") -PassThru -WindowStyle Hidden
    $Deadline = [DateTime]::UtcNow.AddSeconds(20)
    while (-not (Test-Path -LiteralPath $Ready)) {
        if ($DllHolder.HasExited -or [DateTime]::UtcNow -gt $Deadline) { throw 'COM DLL holder did not become ready' }
        Start-Sleep -Milliseconds 100
    }
    $SharedDlls = @(Get-ChildItem (Join-Path $Agent 'venv\Lib\site-packages\pywin32_system32') -Filter '*.dll' -ErrorAction SilentlyContinue)
    $Before = @($SharedDlls | Get-FileHash | Select-Object -ExpandProperty Hash) -join ','
    & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Installer -DistributionPath $Distribution
    if ($LASTEXITCODE -ne 0) { throw 'Email update while COM DLL loaded failed' }
    $New = (Get-Content -LiteralPath (Join-Path $Runtime 'current.txt') -Raw).Trim()
    if ($New -eq $Old -or $DllHolder.HasExited) { throw 'Update did not preserve the active old runtime' }
    $Backup = Join-Path $Runtime ($New + '.previous.txt')
    if (-not (Test-Path -LiteralPath $Backup -PathType Leaf)) {
        throw 'Atomic email update did not retain the previous pointer'
    }
    if ((Get-Content -LiteralPath $Backup -Raw).Trim() -ne $Old) {
        throw 'Atomic email update backed up the wrong generation'
    }
    if (Test-Path -LiteralPath (Join-Path $Runtime ($New + '.txt'))) {
        throw 'Atomic email update left its pending pointer behind'
    }
    $After = @($SharedDlls | Get-FileHash | Select-Object -ExpandProperty Hash) -join ','
    if ($Before -ne $After) { throw 'Email update modified Hermes shared DLLs' }
    $NewPython = Join-Path $Runtime "$New\Scripts\python.exe"
    & $NewPython -c 'import catfish_email.discovery, win32api, pythoncom'
    if ($LASTEXITCODE -ne 0) { throw 'New isolated runtime failed imports' }
    # A failure after venv installation but before publication must preserve the
    # last working pointer and clean only the new, unpublished generation.
    $Fixture = Join-Path $Work 'broken-email-fixture'
    New-Item -ItemType Directory -Force -Path $Fixture | Out-Null
    tar -xzf $Distribution -C $Fixture
    if ($LASTEXITCODE -ne 0) { throw 'Email fixture extraction failed' }
    $BadDistribution = Join-Path $Work 'email-without-skill.tar.gz'
    tar -czf $BadDistribution --exclude=hermes-skill -C $Fixture .
    if ($LASTEXITCODE -ne 0) { throw 'Email failure fixture creation failed' }
    $BeforeDirs = @(Get-ChildItem $Runtime -Directory -Filter 'env-*').Count
    & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Installer -DistributionPath $BadDistribution
    if ($LASTEXITCODE -eq 0) { throw 'Incomplete email distribution unexpectedly succeeded' }
    if ((Get-Content -LiteralPath (Join-Path $Runtime 'current.txt') -Raw).Trim() -ne $New) {
        throw 'Failed upgrade changed the active email pointer'
    }
    if (@(Get-ChildItem $Runtime -Directory -Filter 'env-*').Count -ne $BeforeDirs) {
        throw 'Failed upgrade left an unpublished email environment'
    }
    Write-Host 'Windows packaged runtime smoke passed'
} finally {
    if ($DllHolder -and -not $DllHolder.HasExited) { Stop-Process -Id $DllHolder.Id -Force }
    $env:HERMES_HOME = $PreviousHermesHome
    $env:PYTHONUTF8 = $PreviousPythonUtf8
    $env:PYTHONIOENCODING = $PreviousPythonEncoding
    $env:UV_PROJECT_ENVIRONMENT = $PreviousProjectEnv
    $env:UV_PYTHON = $PreviousUvPython
    # Keep isolated smoke files for debugging. The hosted runner disposes of them.
    Write-Host "Smoke evidence: $Work"
}
# The deliberate failed-upgrade test leaves LASTEXITCODE nonzero; report the
# outcome of the assertions, not that expected child-process failure.
exit 0
