# Run through allow-firewall.bat (needs administrator).
# Opens the port only for the IPs listed under "allow" in config.json. Run it again after changing them.
$ErrorActionPreference = 'Stop'
try {
  $config = Get-Content (Join-Path $PSScriptRoot 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
  Get-NetFirewallRule -Name 'disc-stream' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
  New-NetFirewallRule -Name 'disc-stream' -DisplayName "disc-stream (TCP $($config.port))" -Direction Inbound -Action Allow -Protocol TCP -LocalPort $config.port -RemoteAddress $config.allow -Profile Any | Out-Null
  Write-Host "OK: TCP $($config.port) is open to $($config.allow -join ', ')." -ForegroundColor Green
  # A block rule always beats an allow rule. Windows adds one for node.exe when its first-run prompt is cancelled for a network type.
  $block = Get-NetFirewallApplicationFilter -Program "$env:ProgramFiles\nodejs\node.exe" -ErrorAction SilentlyContinue | Get-NetFirewallRule |
    Where-Object { $_.Action -eq 'Block' -and $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and ($_ | Get-NetFirewallPortFilter).Protocol -in 'TCP', 'Any' }
  if ($block) {
    Write-Host 'These rules block node.exe and take priority over the rule above:' -ForegroundColor Yellow
    $block | Format-Table DisplayName, Profile, Direction | Out-Host
    Write-Host 'If you turn them off, other connections to node.exe are still refused by default unless another rule allows them.'
    if ((Read-Host 'Turn them off? (y/N)') -eq 'y') {
      $block | Disable-NetFirewallRule
      Write-Host 'OK: turned off.' -ForegroundColor Green
    } else { Write-Host 'Left as they are. Devices on that network type cannot connect.' -ForegroundColor Yellow }
  }
} catch { Write-Host "FAILED: $_" -ForegroundColor Red }
Read-Host 'Press Enter to close'
