#Requires -Version 7
<#
.SYNOPSIS
Back up everything the operating server needs into one dated folder: the full DB dump, lifecycle-data/,
verified-metadata/ and .env.

.DESCRIPTION
Run from anywhere on the operating PC while the db container is up. Nothing in the DB or in the source
folders is changed. The backup is first written as "<name>.partial" and renamed only when every step has
succeeded, so a folder without that suffix is complete.

The dump is a full one, accounts included (unlike the team-share dump). The folder holds .env with the API
keys: keep it on this PC or on private storage only, never in Git or a shared folder.

Refuses to start while the monthly existence check runs, because DB tables and lifecycle-data/ change together
then. Restore steps are in operations/backup.md.

.PARAMETER Destination
Folder that receives the dated backup folders. Default: jipfit-backups next to this repository.
The script runs docker compose from the repository root (the parent of operations/).

.EXAMPLE
.\operations\backup.ps1
.\operations\backup.ps1 -Destination D:\jipfit-backups
#>
param(
    [string]$Destination = (Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'jipfit-backups')
)
$ErrorActionPreference = 'Stop'
$LifecycleLock = 2011280100  # backend/lifecycle_check/store.py LOCK_KEY
$TempDump = '/tmp/jipfit-backup.dump'

function Invoke-Checked {
    param([string]$What, [scriptblock]$Command)
    $output = & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)." }
    return $output
}

function Get-Scalar([string]$Sql) {
    $value = Invoke-Checked "Query" { docker compose exec -T db psql -U jipfit -d jipfit -At -c $Sql }
    return ($value | Select-Object -First 1).Trim()
}

function Assert-NoMonthlyCheck {
    $held = Get-Scalar "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND classid=0 AND objid=$LifecycleLock AND objsubid=1"
    if ($held -ne '0') {
        throw 'The monthly existence check is running (its DB lock is held). Run the backup after it finishes.'
    }
}

function Get-FolderSummary([string]$Path) {
    if (-not (Test-Path $Path)) { return @{ files = 0; bytes = 0 } }
    $items = Get-ChildItem -LiteralPath $Path -Recurse -File -Force
    return @{ files = @($items).Count; bytes = [long](($items | Measure-Object Length -Sum).Sum ?? 0) }
}

function Copy-Folder([string]$Source, [string]$Target) {
    if (-not (Test-Path $Source)) { return }
    robocopy $Source $Target /E /COPY:DAT /DCOPY:DAT /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying $Source failed (robocopy exit $LASTEXITCODE)." }
    $global:LASTEXITCODE = 0
    $from = Get-FolderSummary $Source
    $to = Get-FolderSummary $Target
    if ($from.files -ne $to.files -or $from.bytes -ne $to.bytes) {
        throw "Copy of $Source is incomplete: $($to.files)/$($from.files) files, $($to.bytes)/$($from.bytes) bytes."
    }
}

Push-Location (Split-Path $PSScriptRoot -Parent)  # repository root: compose.yaml, lifecycle-data/, .env
$partial = $null
try {
    Invoke-Checked 'Database check (is the db container up?)' { docker compose exec -T db pg_isready -U jipfit -d jipfit } | Out-Null
    Assert-NoMonthlyCheck

    # Required items: a backup without them cannot restore the server.
    if (-not (Test-Path '.env')) { throw '.env is missing: a backup without the API keys cannot restore the server.' }
    if (-not (Test-Path 'lifecycle-data/reference') -or -not (Get-ChildItem 'lifecycle-data/reference' -Recurse -File -Force | Select-Object -First 1)) {
        throw 'lifecycle-data/reference is missing or empty.'
    }

    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    New-Item -ItemType Directory -Force $Destination | Out-Null
    $final = Join-Path (Resolve-Path $Destination) "jipfit-backup-$stamp"
    $partial = "$final.partial"
    if (Test-Path $final) { throw "$final already exists." }
    New-Item -ItemType Directory $partial | Out-Null
    Write-Host "Backing up into $partial"

    # 1. DB: full dump, checked to be readable before it leaves the container.
    $counts = [ordered]@{
        complexes = [long](Get-Scalar 'SELECT count(*) FROM complexes')
        trades = [long](Get-Scalar 'SELECT count(*) FROM trades')
        complex_lifecycle_fingerprints = [long](Get-Scalar 'SELECT count(*) FROM complex_lifecycle_fingerprints')
        last_lifecycle_run = (Get-Scalar "SELECT COALESCE((SELECT month || ' ' || status FROM complex_lifecycle_runs ORDER BY month DESC LIMIT 1), 'none')")
    }
    try {
        Invoke-Checked 'pg_dump' { docker compose exec -T db pg_dump -U jipfit -d jipfit -Fc -f $TempDump } | Out-Null
        $toc = Invoke-Checked 'Dump check' { docker compose exec -T db pg_restore -l $TempDump }
        $dataEntries = @($toc | Where-Object { $_ -match ' TABLE DATA ' }).Count
        if ($dataEntries -lt 1) { throw 'The dump has no table data.' }
        Invoke-Checked 'Copying the dump out of the container' { docker compose cp "db:$TempDump" (Join-Path $partial 'jipfit.dump') } | Out-Null
    } finally {
        docker compose exec -T db rm -f $TempDump | Out-Null
    }
    $dump = Get-Item (Join-Path $partial 'jipfit.dump')
    Write-Host ("  DB dump: {0:N0} MB, {1} tables with data" -f ($dump.Length / 1MB), $dataEntries)

    # 2. Files outside the DB.
    Copy-Folder 'lifecycle-data' (Join-Path $partial 'lifecycle-data')
    Copy-Folder 'verified-metadata' (Join-Path $partial 'verified-metadata')
    Copy-Item '.env' (Join-Path $partial '.env')
    $lifecycle = Get-FolderSummary 'lifecycle-data'
    Write-Host ("  lifecycle-data: {0:N0} files, {1:N0} MB" -f $lifecycle.files, ($lifecycle.bytes / 1MB))

    # A monthly check that started meanwhile may have changed files after the dump.
    Assert-NoMonthlyCheck

    $commit = (git rev-parse --short HEAD 2>$null)
    $dirty = [bool](git status --porcelain --untracked-files=no 2>$null)
    $manifest = [ordered]@{
        created_at = (Get-Date).ToString('o')
        git_commit = $commit
        git_uncommitted_changes = $dirty
        db = $counts
        dump = [ordered]@{
            file = 'jipfit.dump'; bytes = $dump.Length; tables_with_data = $dataEntries
            sha256 = (Get-FileHash -Algorithm SHA256 $dump.FullName).Hash.ToLowerInvariant()
        }
        lifecycle_data = $lifecycle
        verified_metadata = (Get-FolderSummary 'verified-metadata')
        env_included = (Test-Path '.env')
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 (Join-Path $partial 'MANIFEST.json')

    Rename-Item $partial (Split-Path $final -Leaf)
    $partial = $null
    Write-Host "Done: $final"
    Write-Host 'It contains .env with the API keys: keep it private. Restore: operations/backup.md'
} catch {
    if ($partial) { Write-Host "Backup incomplete; left as $partial" -ForegroundColor Red }
    throw
} finally {
    Pop-Location
}
