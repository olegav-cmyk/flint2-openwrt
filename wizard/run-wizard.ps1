[CmdletBinding()]
param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$script:WizardDirectory = $PSScriptRoot
$script:StateDirectory = Join-Path $env:LOCALAPPDATA 'OpenWrtWizard'

function Find-Python {
    foreach ($name in @('python.exe','python3.exe','py.exe')) {
        foreach ($command in @(Get-Command $name -CommandType Application -ErrorAction SilentlyContinue)) {
            $exe = $command.Source
            if ($exe -match '\\Microsoft\\WindowsApps\\') { continue }
            $prefix = if ($name -eq 'py.exe') { @('-3') } else { @() }
            try {
                $v = & $exe @prefix -c "import sys,venv; print(sys.version_info[0], sys.version_info[1])" 2>$null
                if ($LASTEXITCODE -eq 0 -and $v) {
                    $parts = ($v -join ' ').Trim().Split(' ')
                    if ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 11) {
                        return [pscustomobject]@{ Exe = $exe; Prefix = $prefix }
                    }
                }
            } catch { }
        }
    }
    return $null
}

# Если мастер уже запущен — просто открываем его, второй экземпляр не плодим.
try {
    $probe = Invoke-WebRequest -Uri 'http://127.0.0.1:8787/api/state' -TimeoutSec 2 -UseBasicParsing
    if ($probe.StatusCode -eq 200) {
        Write-Host 'Мастер уже запущен: http://127.0.0.1:8787/'
        if (!$NoBrowser) { Start-Process 'http://127.0.0.1:8787/' }
        exit 0
    }
} catch { }

New-Item -ItemType Directory -Path $script:StateDirectory -Force | Out-Null
$venvDir = Join-Path $script:StateDirectory 'venv'
$venvPy = Join-Path $venvDir 'Scripts\python.exe'
$needCreate = !(Test-Path -LiteralPath $venvPy)
if (!$needCreate) {
    & $venvPy -I -c "import paramiko" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'В окружении мастера нет paramiko — доустанавливаю...'
        & $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $script:WizardDirectory 'requirements.txt')
        if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить paramiko. Проверьте интернет и pip.' }
    }
}
if ($needCreate) {
    $py = Find-Python
    if (!$py) { throw 'Не найден Python 3.11+. Установите Python с python.org и повторите запуск.' }
    Write-Host "Создаю окружение Python в $venvDir ..."
    & $py.Exe @($py.Prefix) -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось создать окружение Python (venv).' }
    Write-Host 'Ставлю paramiko (первый запуск)...'
    & $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $script:WizardDirectory 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить paramiko. Проверьте интернет и pip.' }
    & $venvPy -I -c "import paramiko" 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'paramiko не импортируется после установки.' }
}

$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
Write-Host 'Запускаю локальный мастер... Не закрывайте это окно во время операций.'
$serverArgs = @((Join-Path $script:WizardDirectory 'server.py'))
if ($NoBrowser) { $serverArgs += '--no-browser' }
& $venvPy @serverArgs
exit $LASTEXITCODE
