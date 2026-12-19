#Requires -Version 7.0
# Read-only by default. -StartTunnel may start the named connector, never recreate it.
param([switch]$StartTunnel)

$ErrorActionPreference = 'Stop'
$files = @('-f', 'compose.yaml', '-f', 'compose.named-tunnel.yaml', '--profile', 'updates')
$origin = 'https://api.jipfit.dev'
$public = 'https://jipfit-48v.pages.dev'

function Test-Guest([string]$Base) {
    try {
        $response = Invoke-WebRequest "$Base/api/account" -TimeoutSec 15 -SkipHttpErrorCheck -MaximumRedirection 0
        Write-Host "$Base/api/account HTTP $($response.StatusCode)"
        if ($response.StatusCode -ne 200) { return $false }
        $guest = ConvertFrom-Json -InputObject $response.Content -NoEnumerate
        return ($guest -is [PSCustomObject] -and $guest.PSObject.Properties.Name -ccontains 'username' -and
            $null -eq $guest.username -and $guest.favorites -is [array] -and $guest.favorites.Count -eq 0)
    } catch {
        Write-Host "$Base/api/account failed ($($_.Exception.GetType().Name))"
        return $false
    }
}

Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    if (-not (Test-Guest 'http://127.0.0.1:8000')) {
        throw 'Local FastAPI failed. Check api and db before the tunnel.'
    }
    $states = docker compose @files ps -a --orphans --format '{{.Service}} {{.State}}'
    if ($LASTEXITCODE) { throw 'Cannot read Compose status. Check Docker Desktop and the named tunnel configuration.' }
    $legacy = @($states | ForEach-Object { "$_".Trim() } | Where-Object { $_ -match '^tunnel\s+\S+$' })
    if ($legacy.Count) {
        $legacyStates = @($legacy | ForEach-Object { ($_ -split '\s+', 2)[1] })
        $legacyActive = @($legacyStates | Where-Object { $_ -notin @('created','exited','dead') })
        if ($legacyActive.Count) {
            throw "Legacy tunnel is still active (state: $($legacyActive -join ', ')). Confirm the old connector is stopped before accepting the cutover."
        }
        Write-Warning "Legacy tunnel container remains (state: $($legacyStates -join ', ')) but is not active. Do not start it; remove it only in a separately approved cleanup."
    }
    $namedState = 'missing'
    $named = @($states | Where-Object { $_ -match '^tunnel-named\s+\S+$' } | Select-Object -First 1)
    if ($named.Count) { $namedState = ($named[0] -split '\s+', 2)[1] }
    $originOK = $false
    if ($namedState -ne 'running') {
        if (-not $StartTunnel) { throw "tunnel-named is not running (state: $namedState). Check its state or run check-pages.ps1 -StartTunnel." }
        docker compose @files up -d --no-recreate --no-deps tunnel-named
        if ($LASTEXITCODE) { throw 'Cannot start tunnel-named. Check its token and Docker Desktop.' }
        for ($attempt = 0; $attempt -lt 10; $attempt++) {
            Start-Sleep -Seconds 2
            $originOK = Test-Guest $origin
            if ($originOK) { break }
        }
        $running = docker compose @files ps --status running --services tunnel-named
        if ($LASTEXITCODE -or $running -notcontains 'tunnel-named') { throw 'tunnel-named did not stay running.' }
    } else {
        $originOK = Test-Guest $origin
    }

    if ($states -match '^updater running$') {
        foreach ($file in 'districts.py','fetch_macro.py','molit.py') {
            $localHash = (Get-FileHash -Algorithm SHA256 "backend/$file").Hash
            $remote = docker compose @files exec -T updater sha256sum "/app/$file"
            if ($LASTEXITCODE) { Write-Warning "Cannot check updater $file"; continue }
            $same = $localHash -eq (($remote -split '\s+')[0])
            Write-Host "updater $file identical to working tree (including line endings): $same"
        }
    } else { Write-Warning 'updater is not running. Check the updates profile.' }

    $pagesOK = Test-Guest $public
    if (-not $originOK) {
        if ($pagesOK) { throw 'Pages works but the direct API check failed. Check origin access policy and DNS before restarting anything.' }
        throw 'Origin and Pages failed. Check tunnel-named logs, DNS and the api.jipfit.dev route to http://api:8000.'
    }
    Write-Warning 'Direct guest API access is public. The Pages Worker does not filter requests sent directly to api.jipfit.dev.'
    if (-not $pagesOK) { throw 'Origin works. Check Pages Worker and Production API_ORIGIN=https://api.jipfit.dev.' }

    $list = Invoke-WebRequest "$public/api/complexes?include_sort=true&district=%EA%B4%91%EC%A7%84%EA%B5%AC" -TimeoutSec 90 -SkipHttpErrorCheck -MaximumRedirection 0
    if ($list.StatusCode -ne 200) { throw "Pages apartment list failed (HTTP $($list.StatusCode))." }
    try { $homes = ConvertFrom-Json -InputObject $list.Content -NoEnumerate }
    catch { throw 'Pages apartment list is not JSON.' }
    if ($homes -isnot [array] -or !$homes.Count -or !$homes[0].complex_id) { throw 'Invalid or empty Pages apartment list.' }
    Write-Host 'PASS local API, named tunnel, Pages guest and Gwangjin list. Next: python operations\verify_public.py'
} finally { Pop-Location }
