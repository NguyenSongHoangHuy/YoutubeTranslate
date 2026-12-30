param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'local.youtube_translate.portable'
$key = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$name"
$path = Join-Path $PSScriptRoot 'backend\native.json'
if ($Remove) {
    if ((Test-Path $key) -and (Get-Item $key).GetValue('') -eq $path) {
        Remove-Item -LiteralPath $key
        Write-Host 'Da go dang ky.'
    }
    exit
}
$python = Join-Path $PSScriptRoot 'runtime\python.exe'
Write-Host 'Dang kiem tra Whisper...'
$env:HF_HUB_OFFLINE = '1'
& $python -B -c "import listen; print('Whisper OK')"
if ($LASTEXITCODE -ne 0) {throw 'Khong khoi dong duoc Whisper.'}
$json = @{
    name = $name
    type = 'stdio'
    description = 'YouTube Translator Portable'
    path = Join-Path $PSScriptRoot 'backend\native.cmd'
    allowed_origins = @('chrome-extension://hleaepcjibfemifoikoodcnnfpjibbcc/')
} | ConvertTo-Json
[IO.File]::WriteAllText($path, $json)
New-Item -Path $key -Force | Out-Null
Set-Item -Path $key -Value $path
Write-Host 'OK. Mo chrome://extensions va chon Load unpacked -> thu muc Extension.'
