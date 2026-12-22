# Builds the driver package (multidrop_card.dll, .inf, .cat) with the MSVC tools
# and the Windows SDK that are installed; from the driver kit it only needs one
# NuGet package, fetched by packaging/windows/radio/fetch.py.
#
#   native\driver\build.ps1 -Wdk build\download\wdk -Out build\driver
#
# The catalog is not signed: each computer signs its own copy when MultiDrop's
# AirDrop is set up there (packaging/windows/radio/setup.ps1).
param(
    [Parameter(Mandatory)][string]$Wdk,
    [Parameter(Mandatory)][string]$Out
)
$ErrorActionPreference = "Stop"
# UMDF 2.31 came with Windows 10 2004, the oldest Windows this supports.
$umdf = "2.31"
$version = "1.0.0.0"

$here = $PSScriptRoot
$Wdk = (Resolve-Path $Wdk).Path
New-Item -ItemType Directory -Force $Out | Out-Null
$Out = (Resolve-Path $Out).Path
$obj = Join-Path $Out "..\driver-obj"
New-Item -ItemType Directory -Force $obj | Out-Null

$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw "Visual Studio's C++ tools were not found" }

# /guard:cf, /DYNAMICBASE, /CETCOMPAT and the static runtime: what the driver
# kit's own project files use for a user-mode driver.
$cl = @(
    "/nologo /c /W4 /WX /wd4324 /O2 /MT /GS /guard:cf /Zi /std:c11",
    "/DUNICODE /D_UNICODE /DUMDF_VERSION_MAJOR=2 /DUMDF_VERSION_MINOR=31 /DUMDF_USING_NTSTATUS",
    "/D_WIN32_WINNT=0x0A00 /DWINVER=0x0A00 /DNTDDI_VERSION=0x0A000008",
    "/external:W0 /external:I`"$Wdk\c\Include\wdf\umdf\$umdf`"",
    "/Fo`"$obj\multidrop_card.obj`" /Fd`"$obj\multidrop_card_c.pdb`" `"$here\multidrop_card.c`""
) -join " "
$link = @(
    "/nologo /DLL /MACHINE:X64 /SUBSYSTEM:WINDOWS /OPT:REF /OPT:ICF /DEBUG /GUARD:CF /DYNAMICBASE /NXCOMPAT /CETCOMPAT /WX",
    "/OUT:`"$Out\multidrop_card.dll`" /PDB:`"$obj\multidrop_card.pdb`" /PDBALTPATH:multidrop_card.pdb /IMPLIB:`"$obj\multidrop_card.lib`"",
    "`"$obj\multidrop_card.obj`" `"$Wdk\c\Lib\wdf\umdf\x64\$umdf\WdfDriverStubUm.lib`" ntdll.lib kernel32.lib"
) -join " "
$bat = Join-Path $obj "build.bat"
@"
@echo off
call "$vs\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
cl $cl || exit /b 1
link $link || exit /b 1
"@ | Set-Content -Encoding ascii $bat
& cmd.exe /c $bat
if ($LASTEXITCODE) { throw "the driver could not be built" }

# What the driver kit's stampinf does.
$inf = (Get-Content "$here\multidrop_card.inf" -Raw).
    Replace("; stamped by the build", "$((Get-Date).ToUniversalTime().ToString('MM/dd/yyyy', [cultureinfo]::InvariantCulture)),$version").
    Replace('$ARCH$', "amd64").Replace('$UMDFVERSION$', "2.31.0")
if ($inf -match '\$(ARCH|UMDFVERSION)\$') { throw "the INF was not stamped" }
[IO.File]::WriteAllText("$Out\multidrop_card.inf", $inf, [Text.Encoding]::ASCII)

$infverif = Get-ChildItem $Wdk -Recurse -Filter infverif.exe | Select-Object -First 1
if ($infverif) {
    & $infverif.FullName /v /w "$Out\multidrop_card.inf"
    if ($LASTEXITCODE) { throw "infverif found mistakes in the INF" }
}
$inf2cat = Get-ChildItem $Wdk -Recurse -Filter Inf2Cat.exe | Select-Object -First 1
& $inf2cat.FullName "/driver:$Out" /os:10_VB_X64 /uselocaltime /verbose
if ($LASTEXITCODE -or -not (Test-Path "$Out\multidrop_card.cat")) { throw "no catalog" }
Get-ChildItem $Out | Format-Table Name, Length
