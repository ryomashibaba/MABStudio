# MAB Studio v0.3: fast launch of a previously QA-accepted Windows executable.
# NO build, dependency installation, model request, Minecraft contact, or source mutation.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'GET_STUDIO_SOURCE_FINGERPRINT.ps1')
$studioRoot = Join-Path $env:LOCALAPPDATA 'MABStudio'
$diagnostics = Join-Path $studioRoot 'diagnostics'
$cacheBase = Join-Path $studioRoot 'app-runtime'
try {
    $sourceHash = Get-StudioSourceFingerprint -Root $PSScriptRoot
    if (!(Test-Path -LiteralPath $diagnostics -PathType Container)) {
        throw 'NO_WINDOWS_QA: run RUN_WINDOWS_NATIVE_QA.bat once to build a verified EXE.'
    }
    $selected = $null
    $qaFolders = @(Get-ChildItem -LiteralPath $diagnostics -Directory -Filter 'windows-native-*' |
                   Sort-Object LastWriteTime -Descending)
    foreach ($folder in $qaFolders) {
        $qaPath = Join-Path $folder.FullName 'WINDOWS_NATIVE_QA.json'
        if (!(Test-Path -LiteralPath $qaPath -PathType Leaf)) { continue }
        try {
            $qa = Get-Content -LiteralPath $qaPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($qa.schema -cne 'mab-studio-windows-native-acceptance-v1' -or
                $qa.outcome -cne 'PASS_WINDOWS_NATIVE_SOURCE_AND_TEST_DOUBLE_ONLY' -or
                $qa.stage -cne 'COMPLETE' -or
                [string]$qa.sourceFingerprintSha256 -cne $sourceHash -or
                [string]$qa.previewZipSha256 -cnotmatch '^[0-9a-f]{64}$') { continue }
            $zip = Join-Path $folder.FullName 'MABStudio-Windows-Native-Preview.zip'
            if (!(Test-Path -LiteralPath $zip -PathType Leaf)) { continue }
            if ([System.IO.Path]::GetFullPath([string]$qa.previewZip) -cne
                [System.IO.Path]::GetFullPath($zip)) { continue }
            $selected = @{ Zip = $zip; Sha = [string]$qa.previewZipSha256; Qa = $qaPath;
                Publisher = ($qa.evidenceOrigin -ceq 'PUBLISHER_WINDOWS_QA') }
            break
        } catch { continue }
    }
    if ($null -eq $selected) {
        throw 'NO_EXACT_SOURCE_QA: no successful Windows EXE matches this Studio source.'
    }
    $version = $sourceHash.Substring(0,12) + '-' + $selected.Sha.Substring(0,12)
    $cache = Join-Path $cacheBase $version
    $exe = Join-Path $cache 'MABStudio\MABStudio.exe'
    $receiptPath = Join-Path $cache 'FAST_START_RECEIPT.json'
    $valid = $false
    if ((Test-Path -LiteralPath $exe -PathType Leaf) -and
        (Test-Path -LiteralPath $receiptPath -PathType Leaf)) {
        try {
            $receipt = Get-Content -LiteralPath $receiptPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $valid = ($receipt.sourceFingerprintSha256 -ceq $sourceHash -and
                      $receipt.previewZipSha256 -ceq $selected.Sha -and
                      $receipt.exeSha256 -ceq (Get-StudioFileSha256 -Path $exe) -and
                      (Test-Path -LiteralPath (Join-Path $cache 'MABStudio\node.exe') -PathType Leaf) -and
                      (Test-Path -LiteralPath (Join-Path $cache 'MABStudio\NODE_LICENSE.txt') -PathType Leaf))
        } catch { $valid = $false }
    }
    if (!$valid) {
        if (Test-Path -LiteralPath $cache) {
            throw 'CACHED_EXE_INVALID: existing cached runtime failed verification. Nothing was overwritten.'
        }
        # First launch only: extract a QA-accepted ZIP into a persistent private runtime.
        $actual = Get-StudioFileSha256 -Path $selected.Zip
        if ($actual -cne $selected.Sha) { throw 'WINDOWS_QA_ZIP_HASH_MISMATCH' }
        New-Item -ItemType Directory -Force -Path $cacheBase | Out-Null
        $tmp = Join-Path $cacheBase ('install-' + [Guid]::NewGuid().ToString('N'))
        try {
            New-Item -ItemType Directory -Path $tmp | Out-Null
            Expand-Archive -LiteralPath $selected.Zip -DestinationPath $tmp
            $newExe = Join-Path $tmp 'MABStudio\MABStudio.exe'
            if (!(Test-Path -LiteralPath $newExe -PathType Leaf) -or
                !(Test-Path -LiteralPath (Join-Path $tmp 'MABStudio\node.exe') -PathType Leaf) -or
                !(Test-Path -LiteralPath (Join-Path $tmp 'MABStudio\NODE_LICENSE.txt') -PathType Leaf)) {
                throw 'QA_ARCHIVE_MISSING_RUNTIME_FILES'
            }
            $newReceipt = [ordered]@{
                sourceFingerprintSha256 = $sourceHash
                previewZipSha256 = $selected.Sha
                exeSha256 = Get-StudioFileSha256 -Path $newExe
                sourceQa = $selected.Qa
            }
            $newReceipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $tmp 'FAST_START_RECEIPT.json') -Encoding UTF8
            Move-Item -LiteralPath $tmp -Destination $cache
        } finally {
            if (Test-Path -LiteralPath $tmp) {
                Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }
    if ($selected.Publisher) {
        # Publisher QA is not local compatibility proof. Run the packaged
        # synthetic renderer once on the recipient PC, before adoption.
        $checkPath = Join-Path $cache 'RECIPIENT_NATIVE_QA.json'
        $passed = $false
        if (Test-Path -LiteralPath $checkPath -PathType Leaf) {
            try {
                $check = Get-Content -LiteralPath $checkPath -Raw -Encoding UTF8 | ConvertFrom-Json
                $passed = ($check.result -ceq 'PASS_NATIVE_READONLY_SELF_CHECK' -and
                    $check.runtimeMode -ceq 'PACKAGED_ONEDIR' -and $check.packagedRuntimeVerified -eq $true -and
                    $check.source -ceq 'SYNTHETIC_IN_MEMORY' -and $check.worldWrites -eq 0 -and
                    $check.worldContacts -eq 0 -and $check.localAiCalls -eq 0 -and
                    $check.previewZipSha256 -ceq $selected.Sha -and
                    $check.sourceFingerprintSha256 -ceq $sourceHash)
            } catch { $passed = $false }
        }
        if (!$passed) {
            $probe = Join-Path $cache ('recipient-' + [Guid]::NewGuid().ToString('N') + '.json')
            try {
                $child = Start-Process -FilePath $exe -WorkingDirectory $cache -PassThru -ArgumentList @('--native-selfcheck','--report',('"'+$probe+'"'))
                if (!$child.WaitForExit(120000)) {
                    Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue
                    throw 'RECIPIENT_NATIVE_QA_TIMEOUT'
                }
                if ($child.ExitCode -ne 0 -or !(Test-Path -LiteralPath $probe -PathType Leaf)) {
                    throw 'RECIPIENT_NATIVE_QA_FAILED'
                }
                $check = Get-Content -LiteralPath $probe -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($check.result -cne 'PASS_NATIVE_READONLY_SELF_CHECK' -or
                    $check.runtimeMode -cne 'PACKAGED_ONEDIR' -or $check.packagedRuntimeVerified -ne $true -or
                    $check.source -cne 'SYNTHETIC_IN_MEMORY' -or $null -eq $check.worldWrites -or
                    $null -eq $check.worldContacts -or $null -eq $check.localAiCalls -or
                    $check.worldWrites -ne 0 -or $check.worldContacts -ne 0 -or $check.localAiCalls -ne 0) {
                    throw 'RECIPIENT_NATIVE_QA_INVALID'
                }
                $check | Add-Member -NotePropertyName previewZipSha256 -NotePropertyValue $selected.Sha -Force
                $check | Add-Member -NotePropertyName sourceFingerprintSha256 -NotePropertyValue $sourceHash -Force
                $check | ConvertTo-Json | Set-Content -LiteralPath $probe -Encoding UTF8
                if (Test-Path -LiteralPath $checkPath -PathType Leaf) {
                    [System.IO.File]::Replace($probe,$checkPath,$null)
                } else { [System.IO.File]::Move($probe,$checkPath) }
            } finally {
                if (Test-Path -LiteralPath $probe) { Remove-Item -LiteralPath $probe -Force }
            }
        }
    }
    Write-Host 'Launching verified MAB Studio (no rebuild or AI inference).'
    $proc = Start-Process -FilePath $exe -WorkingDirectory $cache -PassThru
    Start-Sleep -Milliseconds 1200
    $proc.Refresh()
    if ($proc.HasExited) {
        throw ('GUI_EXITED_EARLY: exit code ' + $proc.ExitCode + '. This is a real GUI startup failure; report it.')
    }
    exit 0
} catch {
    Write-Host ('MAB Studio fast launch: FAIL: ' + $_.Exception.Message)
    Write-Host ('Source is unchanged. Windows QA and saved projects were not modified.')
    exit 1
}
