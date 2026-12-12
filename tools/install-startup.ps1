# Runs rlrpc hidden at Windows logon, so it is ready whenever Rocket League starts,
# whichever launcher starts it (Steam, Epic, Slipstream, -noeac...).
#   powershell -ExecutionPolicy Bypass -File tools\install-startup.ps1           # install + start now
#   powershell -ExecutionPolicy Bypass -File tools\install-startup.ps1 -Remove   # uninstall
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$lnk  = Join-Path ([Environment]::GetFolderPath('Startup')) 'Rocket League RPC.lnk'

if ($Remove) {
    Remove-Item $lnk -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -match '-m rlrpc' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    "Removed startup entry and stopped hidden rlrpc."
    return
}

$pyw = (Get-Command pythonw.exe, pyw.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $pyw) { throw "pythonw.exe not found on PATH. Reinstall Python with 'Add to PATH' ticked." }
if (-not (Test-Path (Join-Path $root 'config.toml'))) { throw "Create $root\config.toml first (copy config.example.toml)." }

$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath       = $pyw
$s.Arguments        = '-m rlrpc'
$s.WorkingDirectory = $root
$s.Description      = 'Rocket League Discord Rich Presence'
$s.Save()
Start-Process $pyw -ArgumentList '-m rlrpc' -WorkingDirectory $root
"Installed: $lnk`nRunning now in the background. Logs: $root\rlrpc.log"
