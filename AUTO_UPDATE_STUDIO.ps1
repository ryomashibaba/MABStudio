# MAB Studio v0.3 -- local trusted-feed update bootstrap (PowerShell 5.1).
# A sync client (for example Google Drive for desktop) supplies the feed.
# Never downloads arbitrary executable code, changes the pinned B143 engine,
# accepts untested builds, or modifies stored projects or Minecraft worlds.
param([switch]$ChooseFeed)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'GET_STUDIO_SOURCE_FINGERPRINT.ps1')
$studioData = Join-Path $env:LOCALAPPDATA 'MABStudio'
$updateRoot = Join-Path $studioData 'auto-update'
$feedConfig = Join-Path $updateRoot 'trusted-feed.txt'
$portableFeedConfig = Join-Path $updateRoot 'portable-feed.txt'
$activePath = Join-Path $updateRoot 'active.json'
$previousPath = Join-Path $updateRoot 'previous.json'
$script:stagedPointer = $null
$sourceRoot = Join-Path $updateRoot 'sources'
$failedPath = Join-Path $updateRoot 'failed.json'
$feedName = 'MABStudio_Work_Handoff_20261118'

function Resolve-TrustedFeed {
    if (Test-Path -LiteralPath $feedConfig -PathType Leaf) {
        $path = ([System.IO.File]::ReadAllText($feedConfig, [System.Text.Encoding]::UTF8)).Trim()
        if ($path -and (Test-Path -LiteralPath $path -PathType Container)) {
            return (Resolve-Path -LiteralPath $path).ProviderPath
        }
        # Never silently switch a configured feed to another folder.
        return $null
    }
    # Only predictable Google Drive for desktop mount points are considered.
    # No drive-wide recursive search and no publicly shared Drive links.
    $candidates = @()
    foreach ($drive in @(Get-PSDrive -PSProvider FileSystem)) {
        foreach ($segment in @('My Drive','マイドライブ')) {
            $candidates += Join-Path (Join-Path $drive.Root $segment) $feedName
        }
    }
    foreach ($base in @((Join-Path $env:USERPROFILE 'My Drive'),
                       (Join-Path $env:USERPROFILE 'Google Drive'))) {
        $candidates += Join-Path $base $feedName
    }
    foreach ($candidate in $candidates) {
        if ((Test-Path -LiteralPath $candidate -PathType Container) -and
            (Test-Path -LiteralPath (Join-Path $candidate 'STUDIO_RELEASE.json') -PathType Leaf)) {
            New-Item -ItemType Directory -Force -Path $updateRoot | Out-Null
            $selected = (Resolve-Path -LiteralPath $candidate).ProviderPath
            [System.IO.File]::WriteAllText($feedConfig,$selected,[System.Text.Encoding]::UTF8)
            return $selected
        }
    }
    return $null
}

function Read-AcceptedPointer {
    param([string]$Path)
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    try {
        $current = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
        if ([string]$current.schema -cne 'mab-studio-auto-update-state-v1' -or
            [string]$current.releaseSha -cnotmatch '^[a-f0-9]{40}$' -or
            [string]$current.sourceFingerprintSha256 -cnotmatch '^[a-f0-9]{64}$' -or
            [string]$current.releaseSequence -cnotmatch '^[0-9]{10,15}$') { return $null }
        $allowed = [System.IO.Path]::GetFullPath((Join-Path $sourceRoot ([string]$current.releaseSha)))
        if ([System.IO.Path]::GetFullPath([string]$current.sourcePath) -cne $allowed -or
            !(Test-Path -LiteralPath (Join-Path $allowed 'OPEN_MAB_STUDIO.ps1') -PathType Leaf) -or
            !(Test-Path -LiteralPath (Join-Path $allowed 'RUN_WINDOWS_NATIVE_QA.bat') -PathType Leaf) -or
            (Get-StudioSourceFingerprint -Root $allowed) -cne [string]$current.sourceFingerprintSha256) {
            return $null
        }
        return $current
    } catch { return $null }
}

function Write-AcceptedPointer {
    param([string]$Path, $Pointer)
    $tempPath = Join-Path $updateRoot ('pointer-' + [Guid]::NewGuid().ToString('N') + '.json')
    try {
        $Pointer | ConvertTo-Json | Set-Content -LiteralPath $tempPath -Encoding UTF8
        if (Test-Path -LiteralPath $Path -PathType Leaf) {
            [System.IO.File]::Replace($tempPath, $Path, $null)
        } else {
            [System.IO.File]::Move($tempPath, $Path)
        }
    } finally {
        if (Test-Path -LiteralPath $tempPath) {
            Remove-Item -LiteralPath $tempPath -Force -ErrorAction SilentlyContinue
        }
    }
}

function Invoke-AcceptedLaunch {
    param([string]$Source)
    # OPEN_MAB_STUDIO.ps1 has its own exit statements. Run in a child host
    # so a failed startup cannot exit the updater before fallback.
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Source 'OPEN_MAB_STUDIO.ps1') | Out-Host
    return [int]$LASTEXITCODE
}

function Mark-FailedRelease {
    param([string]$Sha)
    [ordered]@{releaseSha=$Sha;failedAt=(Get-Date).ToUniversalTime().ToString('o')} |
        ConvertTo-Json | Set-Content -LiteralPath $failedPath -Encoding UTF8
}

function Test-ReleasePackage {
    param([string]$Path, [string]$ReleaseSha)
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($Path)
    try {
        $prefix = 'MABStudio_v03_' + $ReleaseSha.Substring(0,7) + '/'
        $files = 0
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName
            if (!$name.StartsWith($prefix,[StringComparison]::Ordinal) -or
                $name.Contains('\') -or $name.Contains(':') -or
                $name.StartsWith('/') -or
                @($name.Split('/')) -contains '..' -or
                @($name.Split('/')) -contains '.') {
                throw 'UNSAFE_STUDIO_RELEASE_ARCHIVE'
            }
            if ($entry.Length -gt 16MB) { throw 'RELEASE_ENTRY_TOO_LARGE' }
            if (!$name.EndsWith('/')) { $files++ }
        }
        if ($files -lt 30 -or $files -gt 800) { throw 'RELEASE_FILE_COUNT_INVALID' }
    } finally { $zip.Dispose() }
}

function Import-PortablePublisherQA {
    param([string]$Feed, $Release, [string]$Fingerprint)
    # An automatically discovered folder name does not grant portable-EXE trust.
    if (!(Test-Path -LiteralPath $portableFeedConfig -PathType Leaf)) { return $false }
    $explicitFeed = ([System.IO.File]::ReadAllText($portableFeedConfig,[System.Text.Encoding]::UTF8)).Trim()
    if ($explicitFeed -cne $Feed) { return $false }
    if (!$Release.portableArchiveName -and !$Release.portableQaName) { return $false }
    $prefix = 'MABStudio_v03_' + ([string]$Release.releaseSha).Substring(0,7)
    if ([string]$Release.portableArchiveName -cne ($prefix + '_Portable_Windows.zip') -or
        [string]$Release.portableQaName -cne ($prefix + '_Portable_QA.json') -or
        [string]$Release.portableArchiveSha256 -cnotmatch '^[a-f0-9]{64}$' -or
        [string]$Release.portableQaSha256 -cnotmatch '^[a-f0-9]{64}$') { throw 'PORTABLE_MANIFEST_INVALID' }
    $zip = Join-Path $Feed ([string]$Release.portableArchiveName)
    $qaFile = Join-Path $Feed ([string]$Release.portableQaName)
    if (!(Test-Path -LiteralPath $zip -PathType Leaf) -or !(Test-Path -LiteralPath $qaFile -PathType Leaf)) {
        throw 'PORTABLE_ASSETS_NOT_SYNCED'
    }
    if ((Get-Item -LiteralPath $qaFile).Length -gt 4096 -or
        (Get-Item -LiteralPath $zip).Length -gt 2GB -or
        (Get-StudioFileSha256 -Path $qaFile) -cne [string]$Release.portableQaSha256) {
        throw 'PORTABLE_QA_DIGEST_OR_SIZE_INVALID'
    }
    $qa = Get-Content -LiteralPath $qaFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($qa.schema -cne 'mab-studio-windows-native-acceptance-v1' -or
        $qa.evidenceOrigin -cne 'PUBLISHER_WINDOWS_QA' -or
        $qa.outcome -cne 'PASS_WINDOWS_NATIVE_SOURCE_AND_TEST_DOUBLE_ONLY' -or
        $qa.stage -cne 'COMPLETE' -or
        $qa.portableZipNativeSelfCheck -cne 'PASS_EXTRACTED_EXE_SYNTHETIC_3128' -or
        $qa.portableZipSourceGui -cne 'PASS_EXTRACTED_EXE_PINNED_B143_NATIVE_GUI' -or
        $qa.thirdPartyLicenseFilesIncluded -isnot [bool] -or !$qa.thirdPartyLicenseFilesIncluded -or
        $qa.sourceFingerprintSha256 -cne $Fingerprint -or
        $qa.previewZipSha256 -cne [string]$Release.portableArchiveSha256 -or
        $qa.previewZipBytes -ne (Get-Item -LiteralPath $zip).Length) { throw 'PORTABLE_QA_SOURCE_MISMATCH' }
    $diagnostics = Join-Path $studioData 'diagnostics'
    New-Item -ItemType Directory -Force -Path $diagnostics | Out-Null
    $stage = Join-Path $diagnostics ('portable-stage-' + [Guid]::NewGuid().ToString('N'))
    $target = Join-Path $diagnostics ('windows-native-publisher-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        $localZip = Join-Path $stage 'MABStudio-Windows-Native-Preview.zip'
        Copy-Item -LiteralPath $zip -Destination $localZip
        if ((Get-StudioFileSha256 -Path $localZip) -cne $qa.previewZipSha256) {
            throw 'PORTABLE_ARCHIVE_HASH_MISMATCH'
        }
        $qa | Add-Member -NotePropertyName previewZip -NotePropertyValue (Join-Path $target 'MABStudio-Windows-Native-Preview.zip') -Force
        $qa | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $stage 'WINDOWS_NATIVE_QA.json') -Encoding UTF8
        Move-Item -LiteralPath $stage -Destination $target
        return $true
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
}

function Assert-CachedReleaseMatches {
    param([string]$VerifiedSource, [string]$CachedSource)
    # Every distributed file must still match the verified ZIP, including
    # launchers and QA scripts outside the app fingerprint. Generated runtime
    # files may remain; app/build-input additions are covered by fingerprint.
    $base = (Resolve-Path -LiteralPath $VerifiedSource).ProviderPath.TrimEnd('\','/')
    foreach ($entry in @(Get-ChildItem -LiteralPath $base -Recurse -File -Force)) {
        $relative = $entry.FullName.Substring($base.Length+1)
        $cached = Join-Path $CachedSource $relative
        if (!(Test-Path -LiteralPath $cached -PathType Leaf) -or
            (Get-Item -LiteralPath $cached).Length -ne $entry.Length -or
            (Get-StudioFileSha256 -Path $cached) -cne (Get-StudioFileSha256 -Path $entry.FullName)) {
            throw ('CACHED_RELEASE_FILE_MISMATCH: ' + $relative)
        }
    }
    if ((Get-StudioSourceFingerprint -Root $VerifiedSource) -cne
        (Get-StudioSourceFingerprint -Root $CachedSource)) {
        throw 'CACHED_RELEASE_FINGERPRINT_MISMATCH'
    }
}

function Try-StageUpdate {
    param([string]$Feed, [string]$Current)
    $manifestPath = Join-Path $Feed 'STUDIO_RELEASE.json'
    if (!(Test-Path -LiteralPath $manifestPath -PathType Leaf)) { return $Current }
    if ((Get-Item -LiteralPath $manifestPath).Length -gt 4096) { throw 'RELEASE_MANIFEST_TOO_LARGE' }
    $release = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $sha = [string]$release.releaseSha
    $filename = [string]$release.archiveName
    $checksum = [string]$release.archiveSha256
    $sequenceText = [string]$release.releaseSequence
    if ([string]$release.schema -cne 'mab-studio-source-release-v1' -or
        $sha -cnotmatch '^[a-f0-9]{40}$' -or
        $filename -cne ('MABStudio_v03_' + $sha.Substring(0,7) + '_Windows_Update_Once.zip') -or
        $checksum -cnotmatch '^[a-f0-9]{64}$' -or
        $sequenceText -cnotmatch '^[0-9]{10,15}$') { throw 'RELEASE_MANIFEST_INVALID' }
    $sequence = [Int64]::Parse($sequenceText)
    $currentRelease = Read-AcceptedPointer -Path $activePath
    if ($null -eq $currentRelease) { $currentRelease = Read-AcceptedPointer -Path $previousPath }
    if ($null -ne $currentRelease -and $sequence -le [Int64]$currentRelease.releaseSequence) { return $Current }
    if (Test-Path -LiteralPath $failedPath -PathType Leaf) {
        try {
            $failed = Get-Content -LiteralPath $failedPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($failed.releaseSha -ceq $sha -and
                ((Get-Date).ToUniversalTime() - [DateTime]::Parse([string]$failed.failedAt).ToUniversalTime()).TotalHours -lt 12) {
                return $Current
            }
        } catch { }
    }
    $destination = Join-Path $sourceRoot $sha
    if ([System.IO.Path]::GetFullPath($Current) -ceq [System.IO.Path]::GetFullPath($destination)) { return $Current }
    $archive = Join-Path $Feed $filename
    if (!(Test-Path -LiteralPath $archive -PathType Leaf)) { return $Current }
    if ((Get-Item -LiteralPath $archive).Length -gt 32MB) { throw 'RELEASE_ARCHIVE_TOO_LARGE' }
    New-Item -ItemType Directory -Force -Path $sourceRoot | Out-Null
    $staging = Join-Path $updateRoot ('stage-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $staging -Force | Out-Null
    try {
        # Hash the exact local copy that will be extracted, not a mutable sync
        # folder path checked before extraction.
        $localArchive = Join-Path $staging 'release.zip'
        Copy-Item -LiteralPath $archive -Destination $localArchive
        if ((Get-Item -LiteralPath $localArchive).Length -gt 32MB -or
            (Get-StudioFileSha256 -Path $localArchive) -cne $checksum) {
            throw 'RELEASE_SHA256_MISMATCH'
        }
        Test-ReleasePackage -Path $localArchive -ReleaseSha $sha
        $extract = Join-Path $staging 'source'
        Expand-Archive -LiteralPath $localArchive -DestinationPath $extract
        $inner = Join-Path $extract ('MABStudio_v03_' + $sha.Substring(0,7))
        foreach ($required in @('app\main.py','OPEN_MAB_STUDIO.ps1','RUN_WINDOWS_NATIVE_QA.bat',
                                'GET_STUDIO_SOURCE_FINGERPRINT.ps1','AUTO_UPDATE_STUDIO.ps1')) {
            if (!(Test-Path -LiteralPath (Join-Path $inner $required) -PathType Leaf)) {
                throw ('RELEASE_REQUIRED_FILE_MISSING: ' + $required)
            }
        }
        if (Test-Path -LiteralPath $destination -PathType Container) {
            Assert-CachedReleaseMatches -VerifiedSource $inner -CachedSource $destination
        } else {
            Move-Item -LiteralPath $inner -Destination $destination
        }
    } finally {
        Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
    }
    # Do not execute a different build during active local-model inference.
    # The updater runs only before the GUI starts; validation is isolated.
    $fingerprint = Get-StudioSourceFingerprint -Root $destination
    $portable = Import-PortablePublisherQA -Feed $Feed -Release $release -Fingerprint $fingerprint
    if ($portable) {
        $script:stagedPointer = [ordered]@{schema='mab-studio-auto-update-state-v1';releaseSha=$sha;releaseSequence=$sequence;
                           sourcePath=$destination;sourceFingerprintSha256=$fingerprint}
        Write-Host '[MAB Studio] Publisher QA verified; checking packaged runtime on this PC (no rebuild).'
        return $destination
    }
    Write-Host ('[MAB Studio] Verifying new source ' + $sha.Substring(0,12) + ' with Windows QA...')
    $priorNoPause = $env:MAB_STUDIO_NO_PAUSE
    $env:MAB_STUDIO_NO_PAUSE = '1'
    # A native .bat emits stdout to PowerShell's success pipeline. If this
    # output escapes the function, $launchFrom becomes an array of log lines
    # instead of the accepted source directory. Keep QA visible, not returned.
    try {
        & (Join-Path $destination 'RUN_WINDOWS_NATIVE_QA.bat') | Out-Host
        $qaExit = $LASTEXITCODE
    } finally { $env:MAB_STUDIO_NO_PAUSE = $priorNoPause }
    if ($qaExit -ne 0) {
        [ordered]@{releaseSha=$sha;failedAt=(Get-Date).ToUniversalTime().ToString('o')} |
            ConvertTo-Json | Set-Content -LiteralPath $failedPath -Encoding UTF8
        throw 'WINDOWS_QA_FAILED_FOR_NEW_RELEASE'
    }
    $qaFolders = @(Get-ChildItem -LiteralPath (Join-Path $studioData 'diagnostics') -Directory -Filter 'windows-native-*' |
                   Sort-Object LastWriteTime -Descending)
    $accepted = $false
    foreach ($folder in $qaFolders) {
        $receipt = Join-Path $folder.FullName 'WINDOWS_NATIVE_QA.json'
        if (!(Test-Path -LiteralPath $receipt -PathType Leaf)) { continue }
        try {
            $result = Get-Content -LiteralPath $receipt -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($result.outcome -ceq 'PASS_WINDOWS_NATIVE_SOURCE_AND_TEST_DOUBLE_ONLY' -and
                $result.stage -ceq 'COMPLETE' -and
                $result.sourceFingerprintSha256 -ceq $fingerprint) { $accepted = $true; break }
        } catch { continue }
    }
    if (!$accepted) {
        [ordered]@{releaseSha=$sha;failedAt=(Get-Date).ToUniversalTime().ToString('o')} |
            ConvertTo-Json | Set-Content -LiteralPath $failedPath -Encoding UTF8
        throw 'WINDOWS_QA_RECEIPT_MISSING_FOR_NEW_RELEASE'
    }
    $pointer = [ordered]@{schema='mab-studio-auto-update-state-v1';releaseSha=$sha;releaseSequence=$sequence;
                           sourcePath=$destination;sourceFingerprintSha256=$fingerprint}
    $script:stagedPointer = $pointer
    Write-Host ('[MAB Studio] Update passed QA; checking actual launch: ' + $sha.Substring(0,12))
    return $destination
}

if ($ChooseFeed) {
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = '信頼する配布元の更新フォルダを選択（検証済みEXEの起動を許可します）'
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        New-Item -ItemType Directory -Force -Path $updateRoot | Out-Null
        $selectedFeed = (Resolve-Path -LiteralPath $dialog.SelectedPath).ProviderPath
        [System.IO.File]::WriteAllText($feedConfig,$selectedFeed,[System.Text.Encoding]::UTF8)
        [System.IO.File]::WriteAllText($portableFeedConfig,$selectedFeed,[System.Text.Encoding]::UTF8)
        Write-Host '[MAB Studio] Trusted update folder recorded. No update installed yet.'
    }
    exit 0
}

$active = Read-AcceptedPointer -Path $activePath
$previous = Read-AcceptedPointer -Path $previousPath
$current = $active
if ($null -eq $current) { $current = $previous }
$currentSource = $PSScriptRoot
if ($null -ne $current) { $currentSource = [string]$current.sourcePath }
$launchFrom = $currentSource
try {
    $feed = Resolve-TrustedFeed
    if ($feed) {
        New-Item -ItemType Directory -Force -Path $updateRoot | Out-Null
        $launchFrom = Try-StageUpdate -Feed $feed -Current $currentSource
    }
} catch {
    $script:stagedPointer = $null
    $launchFrom = $currentSource
    Write-Host ('[MAB Studio] Automatic update skipped: ' + $_.Exception.Message)
    Write-Host '[MAB Studio] Previously accepted version remains available.'
}

$exitCode = Invoke-AcceptedLaunch -Source $launchFrom
if ($exitCode -eq 0) {
    if ($null -ne $script:stagedPointer) {
        try {
            if ($null -ne $current) {
                Write-AcceptedPointer -Path $previousPath -Pointer $current
            }
            Write-AcceptedPointer -Path $activePath -Pointer $script:stagedPointer
            Remove-Item -LiteralPath $failedPath -Force -ErrorAction SilentlyContinue
            Write-Host '[MAB Studio] New version launched and selected.'
        } catch {
            # A GUI already exists. Never start a second instance on a
            # pointer-write failure. Retain the old selection for next launch.
            Write-Host ('[MAB Studio] Selection not saved: ' + $_.Exception.Message)
        }
    } elseif ($null -eq $active -and $null -ne $current) {
        try { Write-AcceptedPointer -Path $activePath -Pointer $current } catch { }
    }
    exit 0
}

if ($null -ne $script:stagedPointer) {
    try { Mark-FailedRelease -Sha $script:stagedPointer.releaseSha } catch { }
    Write-Host '[MAB Studio] New version failed to launch; trying last accepted version.'
    if ($launchFrom -cne $currentSource) {
        $exitCode = Invoke-AcceptedLaunch -Source $currentSource
        if ($exitCode -eq 0) { exit 0 }
    }
} elseif ($null -ne $current) {
    try { Mark-FailedRelease -Sha $current.releaseSha } catch { }
}
# At most one attempt per distinct fallback source. Never rebuild or delete
# runtime caches, projects, or world data on this path.
if ($null -ne $previous -and [string]$previous.sourcePath -cne $currentSource -and
    [string]$previous.sourcePath -cne $launchFrom) {
    $exitCode = Invoke-AcceptedLaunch -Source ([string]$previous.sourcePath)
    if ($exitCode -eq 0) {
        try { Write-AcceptedPointer -Path $activePath -Pointer $previous } catch { }
        exit 0
    }
}
if ($PSScriptRoot -cne $currentSource -and $PSScriptRoot -cne $launchFrom -and
    ($null -eq $previous -or $PSScriptRoot -cne [string]$previous.sourcePath)) {
    $exitCode = Invoke-AcceptedLaunch -Source $PSScriptRoot
    if ($exitCode -eq 0) { exit 0 }
}
exit $exitCode
