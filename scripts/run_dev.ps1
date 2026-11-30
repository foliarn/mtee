<#
.SYNOPSIS
Run MTEE from the sources on your everyday data, with the plugins of this repository.

.DESCRIPTION
Starts the current branch (normally `dev`) on the standard data folder
(%APPDATA%\MTEE\MTEE): your library, playlists, settings and the plugins' state are the
everyday ones, so nothing has to be set up again. The plugins of `plugins\` (MTEE Remote) are
loaded from the sources; switch one on once in the Plugins view and it stays on.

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

uv run python -m mtee --plugin-dir (Join-Path $repo 'plugins') @MteeArgs
exit $LASTEXITCODE
