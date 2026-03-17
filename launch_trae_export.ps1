$ErrorActionPreference = "Stop"
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding
try { chcp 65001 | Out-Null } catch {}

$toolDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonScript = Join-Path $toolDir "trae_export_current_chat.py"
$exportsDir = if ($env:TRAE_EXPORT_DIR) { $env:TRAE_EXPORT_DIR } else { Join-Path $toolDir "exports" }
$debugPort = if ($env:TRAE_DEBUG_PORT) { [int]$env:TRAE_DEBUG_PORT } else { 9223 }

$traeCandidates = @(
    $env:TRAE_EXE,
    "C:\Software\Code\Trae\Trae.exe",
    "C:\Program Files\Trae\Trae.exe",
    "C:\Users\$env:USERNAME\AppData\Local\Programs\Trae\Trae.exe"
) | Where-Object { $_ }

$traeExe = $traeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

New-Item -ItemType Directory -Force -Path $exportsDir | Out-Null

if (-not $traeExe) {
    throw "Trae executable not found. Set TRAE_EXE first."
}

Write-Host "[1/4] Closing old Trae processes..."
Get-Process Trae -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2

Write-Host "[2/4] Starting Trae in debug mode..."
Start-Process -FilePath $traeExe -ArgumentList "--remote-debugging-port=$debugPort"
Start-Sleep -Seconds 6

Write-Host "[3/4] Login to Trae, then click the target conversation."
Write-Host "      The exporter will warm up history, scan the virtual list, and write html / md / json."
python -X utf8 $pythonScript --port $debugPort --wait-timeout 900 --stable-polls 4 --output-dir $exportsDir

if ($LASTEXITCODE -ne 0) {
    throw "Export failed. Please confirm Trae is logged in and the target conversation is open."
}

Write-Host ""
Write-Host "[4/4] Export finished. Output folder: $exportsDir"
