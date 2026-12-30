param([ValidatePattern('^[a-p]{32}$')][string]$ExtensionId = 'djgifgjphbgnccbfmcoeipdimojnembf')
$ErrorActionPreference = 'Stop'
$name = 'local.youtube_translate.whisper'
$manifest = Join-Path $PSScriptRoot 'backend\native.json'
$hostPath = Join-Path $PSScriptRoot 'backend\native.cmd'
if (!(Test-Path "$PSScriptRoot\backend\.venv\Scripts\python.exe")) { throw 'Missing Python environment' }
$json = @{
  name = $name
  description = 'Local YouTube Whisper'
  path = $hostPath
  type = 'stdio'
  allowed_origins = @("chrome-extension://$ExtensionId/")
} | ConvertTo-Json
[IO.File]::WriteAllText($manifest, $json)
$key = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$name"
New-Item -Path $key -Force | Out-Null
Set-Item -Path $key -Value $manifest
(Get-Item $key).GetValue('')
