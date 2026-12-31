$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$root = Join-Path $PSScriptRoot 'dist\YouTubeTranslate'
$rt = "$root\runtime"
$py = (Get-Content backend\.venv\pyvenv.cfg | Select-String '^home = ').Line.Substring(7)
$cache = "$env:USERPROFILE\.cache\huggingface\hub\models--Systran--faster-whisper-base"
$model = "$cache\snapshots\$(Get-Content $cache\refs\main)"
if (Test-Path $root) {throw 'Move dist\YouTubeTranslate before rebuilding to avoid including personal files.'}
New-Item -ItemType Directory -Path $rt,"$root\Extension","$root\backend\model" | Out-Null
function Copy-RuntimeTree($src,$dst) {
    robocopy $src $dst /E /XD __pycache__ site-packages /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) {throw "Copy failed: $src"}
}
Copy-RuntimeTree "$py\Lib" "$rt\Lib"
Copy-RuntimeTree "$py\tcl" "$rt\tcl"
Copy-RuntimeTree "$py\DLLs" "$rt\DLLs"
Copy-RuntimeTree "backend\.venv\Lib\site-packages" "$rt\Lib\site-packages"
Copy-Item "$py\python.exe","$py\*.dll","$py\LICENSE.txt" $rt
Copy-Item "$env:windir\System32\msvcp140*.dll","$env:windir\System32\concrt140.dll" $rt
@(".","DLLs","Lib","Lib\site-packages","..\backend") | Set-Content "$rt\python312._pth" -Encoding ascii
Copy-Item "$model\model.bin","$model\config.json","$model\tokenizer.json","$model\vocabulary.txt" "$root\backend\model"
Copy-Item backend\floating.py,backend\listen.py,backend\native.py,backend\translation.py,portable\native.cmd "$root\backend"
@('GEMINI_API_KEY=','GEMINI_MODEL=gemini-3.5-flash-lite','GEMINI_FALLBACK_MODELS=gemini-3.1-flash-lite','CLOUDFLARE_ACCOUNT_ID=','CLOUDFLARE_API_KEY=','GROQ_API_KEY=') | Set-Content "$root\backend\.env" -Encoding ascii
Copy-Item portable\Setup.cmd,portable\Register.ps1,portable\HUONG-DAN.txt $root
Copy-Item icons "$root\Extension" -Recurse
Copy-Item content.js,monitor.js,quota.js,offscreen.html,pcm.js,popup.css,popup.js,popup.html "$root\Extension"
(Get-Content background.js -Raw -Encoding utf8).Replace('local.youtube_translate.whisper','local.youtube_translate.portable') | Set-Content "$root\Extension\background.js" -Encoding utf8
$m = Get-Content manifest.json -Raw -Encoding utf8 | ConvertFrom-Json
$m | Add-Member -NotePropertyName key -NotePropertyValue ([IO.File]::ReadAllText("$PSScriptRoot\portable\key.txt").Trim())
$m.name += ' Portable'
[IO.File]::WriteAllText("$root\Extension\manifest.json",($m | ConvertTo-Json -Depth 10))
tar.exe -a -cf dist\YouTubeTranslate-Windows-x64.zip -C dist YouTubeTranslate
if ($LASTEXITCODE) {throw 'ZIP failed'}




