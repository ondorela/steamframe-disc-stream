# Run through allow-firewall.bat (needs administrator).
# Opens the port only for the IPs listed under "allow" in config.json. Run it again after changing them.
$ErrorActionPreference = 'Stop'
try {
  $config = Get-Content (Join-Path $PSScriptRoot 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
  Get-NetFirewallRule -Name 'disc-stream' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
  New-NetFirewallRule -Name 'disc-stream' -DisplayName "disc-stream (TCP $($config.port))" -Direction Inbound -Action Allow -Protocol TCP -LocalPort $config.port -RemoteAddress $config.allow -Profile Any | Out-Null
  Write-Host "OK: TCP $($config.port) is open to $($config.allow -join ', ')." -ForegroundColor Green
  $block = Get-NetFirewallApplicationFilter -Program "$env:ProgramFiles\nodejs\node.exe" -ErrorAction SilentlyContinue | Get-NetFirewallRule | Where-Object { $_.Action -eq 'Block' -and $_.Enabled -eq 'True' }
  if ($block) { Write-Host 'WARNING: these rules block node.exe and take priority:' -ForegroundColor Yellow; $block | Format-Table DisplayName, Profile, Direction }
} catch { Write-Host "FAILED: $_" -ForegroundColor Red }
Read-Host 'Press Enter to close'
