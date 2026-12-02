<#
.SYNOPSIS
Pack the model lab folder (jipfit-model-lab) into one zip for the person who runs the model experiments.

.DESCRIPTION
Collects the folders below from -Lab into a temporary folder, zips them as jipfit-model-lab-YYYYMMDD.zip in
-Output and writes jipfit-model-lab-YYYYMMDD.sha256 (SHA-256 of the zip) and README.md (a copy of
operations/model-lab-bundle.md) beside it. The lab folder itself is only read.

Included:
  panel-*/       everything (manifest included)
  extras/        everything
  experiments/   ledger.csv, specs/ and the *.py files
  reports/       everything
  candidates/    W2_hl48 only; every candidate with -AllCandidates

Left out by name, whatever folder they are in: .env, *.key and files whose name has "secret" or "token". Their
names are printed; their content is never opened.

Stops when -Lab has no panel-* folder, or when a zip with the same name already exists in -Output (it is never
overwritten). With -WhatIf only the file count and total size are printed and nothing is written.

Works in Windows PowerShell 5.1 and PowerShell 7. The folder is not part of the DB backup (operations/backup.md).

.PARAMETER Lab
The model lab folder. Default: jipfit-model-lab next to this repository.

.PARAMETER Output
Folder that receives the zip, the .sha256 file and README.md. Default: jipfit-team-share\모델작업환경 next to
this repository.

.PARAMETER AllCandidates
Put every folder of candidates/ into the zip instead of W2_hl48 only.

.EXAMPLE
.\operations\pack_model_lab.ps1 -WhatIf
.\operations\pack_model_lab.ps1
.\operations\pack_model_lab.ps1 -AllCandidates -Output D:\share
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$Lab = (Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'jipfit-model-lab'),
    [string]$Output = (Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'jipfit-team-share\모델작업환경'),
    [switch]$AllCandidates
)
$ErrorActionPreference = 'Stop'
$DefaultCandidate = 'W2_hl48'
$ReadmeSource = Join-Path $PSScriptRoot 'model-lab-bundle.md'

function Get-FullPath([string]$Path) {
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path).TrimEnd('\')
}

function Test-ExcludedName([string]$Name) {
    return ($Name -ieq '.env') -or ($Name -like '*.key') -or ($Name -like '*secret*') -or ($Name -like '*token*')
}

function Format-Size([long]$Bytes) {
    return ('{0:N1} MB' -f ($Bytes / 1MB))
}

# --- Checks that read only ---
$labPath = Get-FullPath $Lab
if (-not (Test-Path -LiteralPath $labPath -PathType Container)) { throw "-Lab folder not found: $labPath" }
$panels = @(Get-ChildItem -LiteralPath $labPath -Directory -Force | Where-Object { $_.Name -like 'panel-*' })
if ($panels.Count -eq 0) { throw "No panel-* folder in $labPath. Pass the model lab folder with -Lab." }

$outputPath = Get-FullPath $Output
$stamp = Get-Date -Format 'yyyyMMdd'
$baseName = "jipfit-model-lab-$stamp"
$zipPath = Join-Path $outputPath "$baseName.zip"
if (Test-Path -LiteralPath $zipPath) { throw "$zipPath already exists. It is not overwritten: move or rename it, then run again." }

# --- What goes in ---
$entries = New-Object System.Collections.Generic.List[object]
$excluded = New-Object System.Collections.Generic.List[string]
$notBundled = New-Object System.Collections.Generic.List[string]

function Add-Files($Files) {
    foreach ($file in $Files) {
        $relative = $file.FullName.Substring($labPath.Length).TrimStart('\')
        if (Test-ExcludedName $file.Name) { $excluded.Add($relative); continue }
        $entries.Add([pscustomobject]@{ Relative = $relative; Source = $file.FullName; Length = $file.Length })
    }
}

function Get-Tree([string]$Directory) {
    return Get-ChildItem -LiteralPath $Directory -Recurse -File -Force
}

foreach ($panel in $panels) { Add-Files (Get-Tree $panel.FullName) }
foreach ($name in 'extras', 'reports') {
    $directory = Join-Path $labPath $name
    if (Test-Path -LiteralPath $directory -PathType Container) { Add-Files (Get-Tree $directory) }
    else { Write-Warning "$name/ is not in the lab folder; nothing of it goes into the zip." }
}

$experiments = Join-Path $labPath 'experiments'
if (Test-Path -LiteralPath $experiments -PathType Container) {
    foreach ($item in Get-ChildItem -LiteralPath $experiments -Force) {
        if ($item.PSIsContainer) {
            if ($item.Name -eq 'specs') { Add-Files (Get-Tree $item.FullName) }
            else { $notBundled.Add("experiments/$($item.Name)/") }
        }
        elseif ($item.Name -eq 'ledger.csv' -or $item.Name -like '*.py') { Add-Files @($item) }
        else { $notBundled.Add("experiments/$($item.Name)") }
    }
} else {
    Write-Warning 'experiments/ is not in the lab folder; nothing of it goes into the zip.'
}

$candidates = Join-Path $labPath 'candidates'
if (Test-Path -LiteralPath $candidates -PathType Container) {
    foreach ($candidate in Get-ChildItem -LiteralPath $candidates -Directory -Force) {
        if ($AllCandidates -or $candidate.Name -eq $DefaultCandidate) { Add-Files (Get-Tree $candidate.FullName) }
        else { $notBundled.Add("candidates/$($candidate.Name)/") }
    }
    if (-not $AllCandidates -and -not (Test-Path -LiteralPath (Join-Path $candidates $DefaultCandidate))) {
        Write-Warning "candidates/$DefaultCandidate is not in the lab folder."
    }
} else {
    Write-Warning 'candidates/ is not in the lab folder; nothing of it goes into the zip.'
}
foreach ($item in Get-ChildItem -LiteralPath $labPath -Force) {
    if ($item.Name -notlike 'panel-*' -and $item.Name -notin 'extras', 'reports', 'experiments', 'candidates') {
        $notBundled.Add($item.Name + $(if ($item.PSIsContainer) { '/' } else { '' }))
    }
}

$totalBytes = [long]0
foreach ($entry in $entries) { $totalBytes += $entry.Length }

if ($WhatIfPreference) {
    Write-Host "WhatIf: nothing is written."
    Write-Host ("  Lab:    {0}" -f $labPath)
    Write-Host ("  Zip:    {0}" -f $zipPath)
    Write-Host ("  Files:  {0:N0}, {1} before compression" -f $entries.Count, (Format-Size $totalBytes))
    Write-Host ("  Left out by the secret rules: {0} file(s)" -f $excluded.Count)
    foreach ($name in $excluded) { Write-Host "    excluded: $name" }
    Write-Host ("  Not bundled: {0}" -f ($notBundled -join ', '))
    return
}

# --- File list, then the real work ---
Write-Host "Files going into $baseName.zip ($($entries.Count) files, $(Format-Size $totalBytes)):"
foreach ($entry in $entries) { Write-Host ("  {0}  ({1:N0} bytes)" -f $entry.Relative, $entry.Length) }
foreach ($name in $excluded) { Write-Host "Left out by the secret rules (name only, not opened): $name" -ForegroundColor Yellow }
if ($notBundled.Count -gt 0) { Write-Host ("Not bundled: {0}" -f ($notBundled -join ', ')) }

$staging = Join-Path ([System.IO.Path]::GetTempPath()) ('pack-model-lab-' + [guid]::NewGuid().ToString('N'))
try {
    New-Item -ItemType Directory -Path $staging | Out-Null
    foreach ($entry in $entries) {
        $target = Join-Path $staging $entry.Relative
        $parent = Split-Path $target -Parent
        if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent | Out-Null }
        Copy-Item -LiteralPath $entry.Source -Destination $target
    }
    if (-not (Test-Path -LiteralPath $outputPath)) { New-Item -ItemType Directory -Path $outputPath | Out-Null }
    if (Test-Path -LiteralPath $zipPath) { throw "$zipPath appeared meanwhile. It is not overwritten." }
    Write-Host 'Compressing...'
    Compress-Archive -Path (Join-Path $staging '*') -DestinationPath $zipPath -CompressionLevel Optimal
} finally {
    if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
}

$hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
$shaPath = Join-Path $outputPath "$baseName.sha256"
[System.IO.File]::WriteAllText($shaPath, "$hash  $baseName.zip`n", (New-Object System.Text.UTF8Encoding($false)))
if (Test-Path -LiteralPath $ReadmeSource) {
    Copy-Item -LiteralPath $ReadmeSource -Destination (Join-Path $outputPath 'README.md') -Force
} else {
    Write-Warning "$ReadmeSource not found: README.md was not copied."
}

Write-Host "Done: $zipPath ($(Format-Size (Get-Item -LiteralPath $zipPath).Length))"
Write-Host "SHA-256: $hash"
Write-Host "Also written: $shaPath, README.md"
