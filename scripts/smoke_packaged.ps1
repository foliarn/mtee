<#
.SYNOPSIS
    Runs the packaged MTEE in smoke test mode and returns its exit code.

.DESCRIPTION
    The distributed executable is a windowed program: started directly from a
    shell it returns at once and its exit code cannot be read. This script waits
    for the process and propagates the real code, so a failed start is never
    reported as a success.

    With -Installer, the script first runs dist/MTEE-Setup-<version>.exe silently into
    .local/ci/install (per user, no administrator rights), smoke-tests the installed
    MTEE.exe, then runs the uninstaller silently. The uninstaller runs even when the
    smoke test fails.

.PARAMETER DataDir
    Directory used for the settings, the cache and the logs of this check.

.PARAMETER Installer
    Test the installer instead of the one-folder bundle.

.EXAMPLE
    pwsh -File scripts/smoke_packaged.ps1 -DataDir .local/validation/packaged

.EXAMPLE
    pwsh -File scripts/smoke_packaged.ps1 -Installer -DataDir .local/validation/installed
#>

[CmdletBinding()]
param(
    [string]$DataDir = '.local/validation/01-packaged',
    [switch]$Installer
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$projectRoot = Split-Path -Parent $PSScriptRoot

$resolvedDataDir = if ([System.IO.Path]::IsPathRooted($DataDir)) {
    $DataDir
} else {
    Join-Path $projectRoot $DataDir
}

function Invoke-Smoke {
    param([string]$Executable)

    Write-Host "Starting $Executable --smoke-test"
    $process = Start-Process -FilePath $Executable `
        -ArgumentList '--data-dir', $resolvedDataDir, '--smoke-test' `
        -Wait -PassThru
    return $process.ExitCode
}

if (-not $Installer) {
    $executable = Join-Path $projectRoot 'dist/MTEE/MTEE.exe'
    if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) {
        Write-Error "Distribution not found: $executable. Build it with scripts/build_windows.ps1."
        exit 1
    }

    $exitCode = Invoke-Smoke -Executable $executable
    if ($exitCode -ne 0) {
        Write-Error "The packaged application exited with code $exitCode."
        exit $exitCode
    }

    Write-Host 'The packaged application loaded its window and quit with code 0.'
    exit 0
}

# Installer mode: silent per-user install into a git-ignored folder, smoke test, silent uninstall.
$versionMatch = [regex]::Match((Get-Content -LiteralPath (Join-Path $projectRoot 'src/mtee/__init__.py') -Raw), '__version__\s*=\s*"([^"]+)"')
if (-not $versionMatch.Success) {
    Write-Error 'Could not read __version__ from src/mtee/__init__.py.'
    exit 1
}
$setup = Join-Path $projectRoot "dist/MTEE-Setup-$($versionMatch.Groups[1].Value).exe"
if (-not (Test-Path -LiteralPath $setup -PathType Leaf)) {
    Write-Error "Installer not found: $setup. Build it with scripts/build_windows.ps1."
    exit 1
}

$installDir = Join-Path $projectRoot '.local/ci/install'
$installedExe = Join-Path $installDir 'MTEE.exe'
$uninstaller = Join-Path $installDir 'unins000.exe'
$silentFlags = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'

# The test install shares the AppId of the real installer (packaging/mtee.iss). On a machine
# where MTEE is really installed, it would take over that install's uninstall entry, and the
# silent uninstall below would leave the real install unregistered: refuse instead.
$uninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{4AC69CC0-4A3F-48F2-84A9-C18B92A72E35}_is1'
if (Test-Path -LiteralPath $uninstallKey) {
    $registered = (Get-ItemProperty -LiteralPath $uninstallKey).InstallLocation
    $registeredFull = if ($registered) { [IO.Path]::GetFullPath($registered).TrimEnd('\') } else { '' }
    if ($registeredFull -ne [IO.Path]::GetFullPath($installDir).TrimEnd('\')) {
        Write-Error "MTEE is installed for this user in '$registered'. The installer smoke test would replace that registration; run it on a machine without an MTEE install (CI)."
        exit 1
    }
}

# A previous run that stopped early may have left an install behind: remove it first.
if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
    $previous = Start-Process -FilePath $uninstaller -ArgumentList "$silentFlags" -Wait -PassThru
    if ($previous.ExitCode -ne 0) {
        Write-Error "The previous test install could not be removed (exit code $($previous.ExitCode))."
        exit $previous.ExitCode
    }
}
if (Test-Path -LiteralPath $installDir) {
    Remove-Item -LiteralPath $installDir -Recurse -Force
}

$installExitCode = 1
$smokeExitCode = 1
$uninstallExitCode = 1
try {
    Write-Host "Installing $setup silently into $installDir"
    $install = Start-Process -FilePath $setup `
        -ArgumentList "$silentFlags /CURRENTUSER `"/DIR=$installDir`"" -Wait -PassThru
    $installExitCode = $install.ExitCode
    if ($installExitCode -ne 0) {
        Write-Error "The silent installation failed with exit code $installExitCode."
    } else {
        $smokeExitCode = Invoke-Smoke -Executable $installedExe
        if ($smokeExitCode -ne 0) {
            Write-Error "The installed application exited with code $smokeExitCode."
        } else {
            Write-Host 'The installed application loaded its window and quit with code 0.'
        }
    }
} finally {
    if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
        Write-Host "Uninstalling silently from $installDir"
        $uninstall = Start-Process -FilePath $uninstaller -ArgumentList "$silentFlags" -Wait -PassThru
        $uninstallExitCode = $uninstall.ExitCode
    } else {
        Write-Warning "The uninstaller is missing from $installDir."
    }
}

if ($installExitCode -ne 0) { exit $installExitCode }
if ($smokeExitCode -ne 0) { exit $smokeExitCode }
if ($uninstallExitCode -ne 0) {
    Write-Error "The silent uninstallation exited with code $uninstallExitCode."
    exit $uninstallExitCode
}
Write-Host 'Installer test passed: installed, smoke-tested and uninstalled.'
exit 0
