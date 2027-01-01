# Builds JarvisSetup.exe. Needs uv and Inno Setup 6.   packaging\windows.ps1 [version]
param([string]$Version = "1.0.0")
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path $PSScriptRoot
$out = Join-Path $root "dist"; $app = Join-Path $out "windows"
Remove-Item $app -Recurse -Force -ErrorAction SilentlyContinue
New-Item $app -ItemType Directory -Force | Out-Null
# A complete Python of its own, so people need nothing else installed
uv python install 3.13 --install-dir "$out\uvpython" --no-bin
$python = Get-ChildItem "$out\uvpython" -Directory -Filter "cpython-3.13*" | Where-Object { -not $_.LinkType } | Select-Object -First 1
Copy-Item $python.FullName "$app\python" -Recurse
Remove-Item "$app\python\Lib\EXTERNALLY-MANAGED" -ErrorAction SilentlyContinue
uv pip install --python "$app\python\python.exe" --break-system-packages -r "$root\requirements.txt" -r "$root\win\requirements.txt"
# Some PCs lack Microsoft's C++ runtime, which the speech libraries need
foreach ($dll in "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140_1.dll", "concrt140.dll", "vcomp140.dll") {
  $have = @("$app\python\Lib\site-packages\PySide6\$dll", "$env:windir\System32\$dll") | Where-Object { Test-Path $_ } | Select-Object -First 1
  if ($have -and -not (Test-Path "$app\python\$dll")) { Copy-Item $have "$app\python\$dll" }
}
Copy-Item "$root\core", "$root\win", "$root\LICENSE" $app -Recurse
Get-ChildItem $app -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
foreach ($d in "tcl", "include", "Lib\test", "Lib\idlelib", "Lib\tkinter", "Lib\ensurepip") { Remove-Item "$app\python\$d" -Recurse -Force -ErrorAction SilentlyContinue }
$env:QT_QPA_PLATFORM = "offscreen"
& "$app\python\python.exe" "$app\win\look.py" "$app\Jarvis.ico"
Remove-Item Env:QT_QPA_PLATFORM
& "$app\python\python.exe" -m compileall -q -j 0 "$app\python\Lib" "$app\core" "$app\win"
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 isn't installed" }
& $iscc "/DVersion=$Version" "/DSource=$app" "/O$out" "$PSScriptRoot\jarvis.iss"
Get-Item "$out\JarvisSetup.exe" | Format-List Name, Length
