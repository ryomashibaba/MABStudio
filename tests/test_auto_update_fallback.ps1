# Windows PowerShell 5.1 offline fixture for the real update bootstrap.
# No build, real GUI, model, network, or existing user data.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('mab-update-fixture-' + [Guid]::NewGuid().ToString('N'))
$oldLocal = $env:LOCALAPPDATA
$oldLog = $env:MAB_FIXTURE_LAUNCH_LOG
try {
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $env:LOCALAPPDATA = Join-Path $tmp 'local'
    $env:MAB_FIXTURE_LAUNCH_LOG = Join-Path $tmp 'launch.log'
    $root = Join-Path $env:LOCALAPPDATA 'MABStudio\auto-update'
    $sources = Join-Path $root 'sources'
    $feed = Join-Path $tmp 'empty-feed'
    $base = Join-Path $tmp 'base'
    foreach ($dir in @($root,$sources,$feed,$base)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    Copy-Item (Join-Path $repo 'AUTO_UPDATE_STUDIO.ps1') $base
    Copy-Item (Join-Path $repo 'GET_STUDIO_SOURCE_FINGERPRINT.ps1') $base
    . (Join-Path $base 'GET_STUDIO_SOURCE_FINGERPRINT.ps1')
    Set-Content -LiteralPath (Join-Path $root 'trusted-feed.txt') -Value $feed -Encoding UTF8
    function New-FixtureSource {
        param([string]$Directory,[string]$Label,[int]$Code)
        New-Item -ItemType Directory -Force -Path (Join-Path $Directory 'app') | Out-Null
        Set-Content -LiteralPath (Join-Path $Directory 'app\main.py') -Value '# test only'
        foreach ($name in @('build_windows_native.bat','prepare_education_readonly.bat','RUN_WINDOWS_NATIVE_QA.bat')) {
            Set-Content -LiteralPath (Join-Path $Directory $name) -Value '@exit /b 99'
        }
        @("Add-Content -LiteralPath `$env:MAB_FIXTURE_LAUNCH_LOG -Value '$Label'","exit $Code") |
            Set-Content -LiteralPath (Join-Path $Directory 'OPEN_MAB_STUDIO.ps1') -Encoding UTF8
    }
    function Set-FixturePointer {
        param([string]$Name,[string]$Sha,[string]$Directory,[long]$Sequence)
        [ordered]@{schema='mab-studio-auto-update-state-v1';releaseSha=$Sha;releaseSequence=$Sequence;
                   sourcePath=$Directory;sourceFingerprintSha256=(Get-StudioSourceFingerprint -Root $Directory)} |
            ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root $Name) -Encoding UTF8
    }
    $a = 'a'*40
    $b = 'b'*40
    $active = Join-Path $sources $a
    $previous = Join-Path $sources $b
    New-FixtureSource -Directory $base -Label 'base' -Code 0
    New-FixtureSource -Directory $active -Label 'active' -Code 1
    New-FixtureSource -Directory $previous -Label 'previous' -Code 0
    Set-FixturePointer -Name 'active.json' -Sha $a -Directory $active -Sequence 202612010001
    Set-FixturePointer -Name 'previous.json' -Sha $b -Directory $previous -Sequence 202612010000
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $base 'AUTO_UPDATE_STUDIO.ps1') | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Fallback did not succeed' }
    if ((Get-Content -LiteralPath $env:MAB_FIXTURE_LAUNCH_LOG) -join ',' -cne 'active,previous') { throw 'Wrong launch order' }
    $pointer = Get-Content -LiteralPath (Join-Path $root 'active.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($pointer.releaseSha -cne $b) { throw 'Previous pointer not restored' }
    Remove-Item -LiteralPath $env:MAB_FIXTURE_LAUNCH_LOG
    Set-Content -LiteralPath (Join-Path $previous 'app\main.py') -Value '# modified'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $base 'AUTO_UPDATE_STUDIO.ps1') | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Base fallback failed' }
    if ((Get-Content -LiteralPath $env:MAB_FIXTURE_LAUNCH_LOG) -join ',' -cne 'base') { throw 'Tampered source launched' }
    Write-Host 'PASS: offline fallback and tampered pointer rejection'
} finally {
    $env:LOCALAPPDATA = $oldLocal
    $env:MAB_FIXTURE_LAUNCH_LOG = $oldLog
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
}
