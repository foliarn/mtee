<#
.SYNOPSIS
Run MTEE from the sources on your everyday data, with the plugins of the sibling checkout and this repository.

.DESCRIPTION
Starts the current branch (normally `dev`) on the standard data folder
(%APPDATA%\MTEE\MTEE): your library, playlists, settings and the plugins' state are the
everyday ones, so nothing has to be set up again. The MTEE Remote plugin comes from the sibling
checkout `..\mtee-remote` (its `plugins\` folder), which is not part of this repository; it is
passed only when that folder exists; so are the marketplace plugins of the sibling checkout
`..\mtee-plugins` (its `plugins\` folder, for example Rekordbox). The `plugins\` folder of this repository is passed when it
exists. Switch a plugin on once in the Plugins view and it stays on.

The core writes a safety copy of the database before each migration. With -Backup, a copy is
also made now (`mtee.sqlite3.before-dev-run-<time>.bak` next to the database).

Extra arguments go to MTEE, for example: scripts\run_dev.ps1 --data-dir .local\dev

.EXAMPLE
pwsh -File scripts\run_dev.ps1
.EXAMPLE
pwsh -File scripts\run_dev.ps1 -Backup
#>
[CmdletBinding()]
param(
    [switch]$Backup,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$MteeArgs = @()
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

if ($Backup) {
    $database = Join-Path $env:APPDATA 'MTEE\MTEE\mtee.sqlite3'
    if (-not (Test-Path -LiteralPath $database)) {
        throw "No database at $database."
    }
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
    $copy = "$database.before-dev-run-$stamp.bak"
    # The online backup of SQLite: consistent even with a write-ahead log.
    uv run python -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" $database $copy
    if ($LASTEXITCODE -ne 0) { throw 'The backup failed; MTEE was not started.' }
    Write-Host "Backup: $copy"
}

# Plugin folders: MTEE Remote and the marketplace plugins live in sibling checkouts, and this repository's own
# plugins\ folder is passed only if it still exists. Each folder that exists is one --plugin-dir.
$pluginDirs = @(
    (Join-Path (Split-Path -Parent $repo) 'mtee-remote\plugins'),
    (Join-Path (Split-Path -Parent $repo) 'mtee-plugins\plugins'),
    (Join-Path $repo 'plugins')
) | Where-Object { Test-Path -LiteralPath $_ -PathType Container }
$pluginArgs = @()
foreach ($dir in $pluginDirs) { $pluginArgs += @('--plugin-dir', $dir) }

uv run python -m mtee @pluginArgs @MteeArgs
exit $LASTEXITCODE
