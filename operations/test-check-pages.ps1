#Requires -Version 7.0
# Offline regression checks. No Docker engine, credentials, network or Pester required.
$ErrorActionPreference = 'Stop'

function Test-Scenario([string]$Case, [string]$Expected, [switch]$StartTunnel) {
    $calls = [Collections.Generic.List[string]]::new()
    $requests = [Collections.Generic.List[string]]::new()
    function Start-Sleep { }
    function docker {
        $cmd = $args -join ' '
        $calls.Add($cmd)
        Set-Variable -Scope 1 -Name LASTEXITCODE -Value 0
        if (!$cmd.StartsWith('compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates ')) {
            throw "Unexpected Compose arguments $cmd"
        }
        switch -Wildcard ($cmd) {
            '* ps -a --orphans *' {
                if ($Case -eq 'engine') { Set-Variable -Scope 1 -Name LASTEXITCODE -Value 1 }
                if ($Case -eq 'legacy') { 'tunnel running' }
                if ($Case -eq 'legacy-stopped') { 'tunnel exited' }
                if ($Case -eq 'restarting') { 'tunnel-named restarting' }
                if ($Case -notin 'stopped','start','start-error','crash','timeout','restarting') { 'tunnel-named running' }
                'updater running'
            }
            '* up -d --no-recreate --no-deps tunnel-named' {
                if ($Case -eq 'start-error') { Set-Variable -Scope 1 -Name LASTEXITCODE -Value 1 }
            }
            '* ps --status running --services tunnel-named' { if ($Case -ne 'crash') { 'tunnel-named' } }
            '* exec -T updater sha256sum /app/*' {
                $leaf = Split-Path $args[-1] -Leaf
                $hash = (Get-FileHash "backend/$leaf").Hash.ToLowerInvariant()
                "$hash  /app/$leaf"
            }
            default { throw "Unexpected Docker call $cmd" }
        }
    }
    function Invoke-WebRequest([uri]$Uri, [int]$TimeoutSec, [switch]$SkipHttpErrorCheck, [int]$MaximumRedirection) {
        $requests.Add($Uri.Host)
        $response = @{StatusCode = 200; Content = '{"username":null,"email":null,"favorites":[]}'}
        switch ($Uri.Host) {
            '127.0.0.1' { if ($Case -eq 'local') { $response.Content = '{"username":"user","favorites":[]}' } }
            'api.jipfit.dev' {
                if ($Case -in 'origin','both','timeout') { throw 'unreachable' }
                if ($Case -eq 'start' -and ($requests -eq $Uri.Host).Count -eq 1) { $response.StatusCode = 503 }
            }
            'jipfit-48v.pages.dev' {
                if ($Case -in 'pages','both') { $response.StatusCode = 502 }
                if ($Case -eq 'html') { $response.Content = '<html>' }
                if ($Uri.AbsolutePath -eq '/api/complexes') {
                    $response.Content = '[{"complex_id":"one"}]'
                    if ($Case -eq 'empty') { $response.Content = '[]' }
                    if ($Case -eq 'bad-list') { $response.Content = '[' }
                }
            }
            default { throw "Unexpected host $Uri" }
        }
        return $response
    }

    $before = (Get-Location).Path
    $failure = ''
    try { $messages = & "$PSScriptRoot/check-pages.ps1" -StartTunnel:$StartTunnel 3>&1 6>&1 }
    catch { $failure = $_.Exception.Message }
    if ((Get-Location).Path -ne $before) { throw 'Working directory changed' }
    if ($Expected -and !$failure.StartsWith($Expected)) { throw "$Case expected '$Expected', got '$failure'" }
    if ($Expected -and "$messages" -match 'PASS local API') { throw "$Case printed PASS after failure" }
    if (!$Expected -and ($failure -or "$messages" -notmatch 'PASS local API' -or "$messages" -notmatch 'Direct guest API')) {
        throw "$Case missing PASS or direct access warning. $failure"
    }
    if (!$failure -and "$messages" -notmatch 'identical to working tree \(including line endings\): True') {
        throw "$Case missing true updater hash comparison"
    }
    if ($Case -eq 'legacy-stopped' -and "$messages" -notmatch 'Legacy tunnel container remains \(state: exited\)') {
        throw 'Stopped legacy tunnel was not reported'
    }
    $starts = @($calls -match ' up ').Count
    if ($starts -ne [int]($Case -in 'start','start-error','crash','timeout')) { throw "$Case unexpected start count $starts" }
    if ($Case -eq 'start' -and ($requests -eq 'api.jipfit.dev').Count -lt 2) { throw 'Connector retry missing' }
    if ($Case -eq 'ok' -and ($requests -join ',') -ne '127.0.0.1,api.jipfit.dev,jipfit-48v.pages.dev,jipfit-48v.pages.dev') {
        throw 'Unexpected endpoint order'
    }
    Write-Output "PASS $Case"
}

Test-Scenario ok
Test-Scenario running -StartTunnel
Test-Scenario local 'Local FastAPI' -StartTunnel
Test-Scenario engine 'Cannot read Compose' -StartTunnel
Test-Scenario legacy 'Legacy tunnel' -StartTunnel
Test-Scenario legacy-stopped
Test-Scenario stopped 'tunnel-named is not running'
Test-Scenario restarting 'tunnel-named is not running (state: restarting)'
Test-Scenario start -StartTunnel
Test-Scenario start-error 'Cannot start' -StartTunnel
Test-Scenario crash 'tunnel-named did not stay' -StartTunnel
Test-Scenario timeout 'Pages works but' -StartTunnel
Test-Scenario origin 'Pages works but' -StartTunnel
Test-Scenario both 'Origin and Pages failed'
Test-Scenario pages 'Origin works' -StartTunnel
Test-Scenario html 'Origin works'
Test-Scenario empty 'Invalid or empty'
Test-Scenario bad-list 'Pages apartment list is not JSON'
