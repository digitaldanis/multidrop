# Puts MultiDrop's AirDrop radio for Windows together in build\radio and packs it
# into dist\MultiDrop-AirDrop-Setup.exe.
#
#   packaging\windows\radio\build.ps1 [-Programs build\native]
#
# -Programs: folder with multidrop-radio.exe and multidrop-awdl.exe, cross-built
# from native/ with MinGW-w64 (see native/README.md). Needs Python, Visual
# Studio's C++ tools and Inno Setup 6. Changes nothing outside build\ and dist\.
param([string]$Programs = "build\native")
$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path "$PSScriptRoot\..\..\..")
function Done($what) { if ($LASTEXITCODE) { throw "$what failed: $LASTEXITCODE" } }

if (-not (Test-Path build\download\wdk)) { python packaging\windows\radio\fetch.py build\download; Done "fetch.py" }
& native\driver\build.ps1 -Wdk build\download\wdk -Out build\driver

python -m PyInstaller --noconfirm --clean --onedir --console --name MultiDropRadio `
    --icon "$PWD\data\icons\multidrop.ico" --paths src --distpath build\pyi --workpath build\pyi-work --specpath build `
    packaging\windows\radio\launch.py
Done "PyInstaller"

$to = "build\radio"
if (Test-Path $to) { Remove-Item $to -Recurse -Force }
New-Item -ItemType Directory "$to\driver", "$to\firmware", "$to\licenses" | Out-Null
Copy-Item build\pyi\MultiDropRadio\* $to -Recurse
Copy-Item "$Programs\multidrop-radio.exe", "$Programs\multidrop-awdl.exe", build\download\wintun\wintun.dll $to
Copy-Item build\driver\multidrop_card.inf, build\driver\multidrop_card.dll, build\driver\multidrop_card.cat "$to\driver"
Copy-Item build\download\firmware\* "$to\firmware"
Copy-Item packaging\windows\radio\setup.ps1 $to
Copy-Item LICENSE "$to\licenses\MultiDrop-GPL-3.0.txt"
Copy-Item THIRD_PARTY_NOTICES.md "$to\licenses\THIRD_PARTY_NOTICES.txt"
Copy-Item build\download\wintun\LICENSE.txt "$to\licenses\wintun.txt"
$signature = Get-AuthenticodeSignature "$to\wintun.dll"
if ($signature.Status -ne "Valid") { throw "wintun.dll: $($signature.StatusMessage)" }

$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { choco install innosetup -y --no-progress; Done "Inno Setup" }
$version = (Select-String pyproject.toml -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
# v0.4.0-beta1 installs as that, so the final version sees that it is newer.
if ($env:GITHUB_REF_NAME -match '^v(\d.*-.+)$') { $version = $Matches[1] }
& $iscc /Q "/DAppVersion=$version" packaging\windows\radio\radio.iss
Done "iscc"
Get-Item dist\MultiDrop-AirDrop-Setup.exe | Format-Table Name, Length
