# The part of "MultiDrop AirDrop radio" that needs more than copying files.
# Run by its setup program (radio.iss) with administrator rights. Everything it
# changes goes away again with -Uninstall. Log: %TEMP%\multidrop-radio-setup.log
#
#   -Stop        end the service; it gives the Wi-Fi card back first
#   -Install     after the files are in place: a folder for the service's data,
#                the driver's signature, the service
#   -Uninstall   before the files go
#
# The signature: Windows only takes signed drivers. This makes a certificate on
# this computer, signs our driver with it and deletes its private key at once,
# so nothing else can ever be signed with it.
#
# Follows mtdrop's setup (https://github.com/jp10b/mtdrop, GPL-3.0-or-later).
param([switch]$Stop, [switch]$Install, [switch]$Uninstall)

$ErrorActionPreference = "Stop"
# Windows' own modules only: with those of PowerShell 7 in the path some of
# them do not load, and nothing of a user's belongs into this.
$env:PSModulePath = Join-Path $PSHOME "Modules"
$Service = "MultiDropRadio"
$Subject = "CN=MultiDrop AirDrop radio (made on this computer)"
$Data = Join-Path $env:ProgramData "MultiDrop Radio"
$Exe = Join-Path $PSScriptRoot "MultiDropRadio.exe"
$Log = Join-Path $env:TEMP "multidrop-radio-setup.log"

function Say([string]$text) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $text
    Add-Content -Path $Log -Value $line -Encoding utf8
    Write-Output $line
}

function Run([string]$program, [string[]]$arguments) {
    # What a program writes to stderr is no reason to stop.
    $ErrorActionPreference = "Continue"
    & $program @arguments 2>&1 | ForEach-Object { Say "  $_" }
}

function Stop-Radio {
    $s = Get-Service $Service -ErrorAction SilentlyContinue
    if ($s -and $s.Status -ne "Stopped") {
        Say "stopping the service; if AirDrop is on, the Wi-Fi card goes back first"
        if ($s.Status -ne "StopPending") { Stop-Service $Service -Force -NoWait }
        (Get-Service $Service).WaitForStatus("Stopped", [TimeSpan]::FromMinutes(4))
    }
    # The service manager says "stopped" a moment before the program is gone.
    foreach ($name in "MultiDropRadio", "multidrop-radio", "multidrop-awdl") {
        foreach ($p in @(Get-Process $name -ErrorAction SilentlyContinue)) {
            if (-not $p.WaitForExit(20000)) { throw "$name still runs" }
        }
    }
}

function Remove-Certificates {
    foreach ($store in "Root", "TrustedPublisher") {
        Get-ChildItem "Cert:\LocalMachine\$store" | Where-Object Subject -eq $Subject | ForEach-Object {
            Remove-Item $_.PSPath
            Say "certificate removed from $store"
        }
    }
}

function New-DataFolder {
    # The saved Wi-Fi networks are kept here while AirDrop is on, and what lies
    # here is run or installed as SYSTEM: administrators only, from the start.
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetSecurityDescriptorSddlForm("O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)")
    if (Test-Path $Data) {
        # Anybody may create folders in ProgramData. One of a user is not ours.
        $owner = (Get-Acl $Data).GetOwner([System.Security.Principal.SecurityIdentifier]).Value
        if ($owner -notin "S-1-5-32-544", "S-1-5-18") {
            Say "$Data belonged to $owner; starting afresh"
            Remove-Item $Data -Recurse -Force
        }
    }
    if (-not (Test-Path $Data)) { [void][IO.Directory]::CreateDirectory($Data, $acl) }
    [IO.Directory]::SetAccessControl($Data, $acl)
}

function Set-DriverSignature {
    Remove-Certificates
    $driver = Join-Path $PSScriptRoot "driver"
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $Subject `
        -CertStoreLocation Cert:\CurrentUser\My -KeyExportPolicy NonExportable `
        -HashAlgorithm SHA256 -NotAfter (Get-Date).AddYears(10)
    try {
        $public = Join-Path $driver "multidrop_card.cer"
        Export-Certificate -Cert $cert -FilePath $public | Out-Null
        foreach ($store in "Root", "TrustedPublisher") {
            Import-Certificate -FilePath $public -CertStoreLocation "Cert:\LocalMachine\$store" | Out-Null
        }
        foreach ($file in "multidrop_card.dll", "multidrop_card.cat") {
            $r = Set-AuthenticodeSignature (Join-Path $driver $file) -Certificate $cert -HashAlgorithm SHA256
            if ($r.Status -ne "Valid") { throw "$file could not be signed: $($r.StatusMessage)" }
        }
    } finally {
        Remove-Item "Cert:\CurrentUser\My\$($cert.Thumbprint)" -DeleteKey
    }
    Say "driver signed with $($cert.Thumbprint); the private key is deleted"
}

function Register-Radio {
    $path = "`"$Exe`""
    if (Get-Service $Service -ErrorAction SilentlyContinue) {
        Run "sc.exe" "config", $Service, "binPath=", $path, "start=", "delayed-auto"
    } else {
        New-Service $Service -BinaryPathName $path -DisplayName "MultiDrop AirDrop radio" -StartupType Automatic `
            -Description "Lends the Wi-Fi card to MultiDrop while AirDrop is on and gives it back afterwards. Runs only when needed." | Out-Null
        Run "sc.exe" "config", $Service, "start=", "delayed-auto"
    }
    Run "sc.exe" "failure", $Service, "reset=", "86400", "actions=", "restart/5000/restart/10000/restart/60000"
    # Windows' own rights for a service, plus: signed-in users may start it.
    Run "sc.exe" "sdset", $Service, ("D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)" +
        "(A;;CCLCSWLOCRRCRP;;;IU)(A;;CCLCSWLOCRRC;;;SU)")
    if ($LASTEXITCODE) { throw "the service's rights could not be set ($LASTEXITCODE)" }
    Start-Service $Service
    Say "service registered and started"
}

try {
    Say "---- setup.ps1 $($PSBoundParameters.Keys -join ' ') in $PSScriptRoot"
    if ($Stop) {
        Stop-Radio
    } elseif ($Install) {
        New-DataFolder
        Set-DriverSignature
        Register-Radio
        Run $Exe "--check"
    } elseif ($Uninstall) {
        Stop-Radio
        # Only does something if the card did not come back by itself.
        Run $Exe "--give-back"
        if ($LASTEXITCODE) { throw "the Wi-Fi card is not back on its own driver; see $Data\service.log. Restart Windows and try again." }
        if (Get-Service $Service -ErrorAction SilentlyContinue) { Run "sc.exe" "delete", $Service }
        Remove-Certificates
        Remove-Item (Join-Path $PSScriptRoot "driver\multidrop_card.cer") -ErrorAction SilentlyContinue
        if (Test-Path $Data) { Remove-Item $Data -Recurse -Force }
    } else {
        throw "nothing to do: -Stop, -Install or -Uninstall"
    }
    Say "ok"
    exit 0
} catch {
    Say "FAILED: $($_.Exception.Message)"
    exit 1
}
