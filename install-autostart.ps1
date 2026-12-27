# Creates a shortcut to autostart.vbs in the Startup folder of this user.
param([string]$Folder = [Environment]::GetFolderPath('Startup'))
$ErrorActionPreference = 'Stop'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $Folder 'disc-stream.lnk'))
$link.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'
$link.Arguments = '"' + (Join-Path $PSScriptRoot 'autostart.vbs') + '"'
$link.WorkingDirectory = $PSScriptRoot
$link.Save()
Write-Host "OK: $($link.FullName)"
