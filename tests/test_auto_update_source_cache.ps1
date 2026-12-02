# Offline Windows PowerShell 5.1 regression. No updater/GUI launch, model, or network.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
. (Join-Path $repo 'GET_STUDIO_SOURCE_FINGERPRINT.ps1')
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $repo 'AUTO_UPDATE_STUDIO.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count -ne 0) { throw 'UPDATER_PARSE_FAILED' }
$fn = $ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Assert-CachedReleaseMatches'}, $true)
if ($null -eq $fn) { throw 'CACHE_CHECK_MISSING' }
. ([scriptblock]::Create($fn.Extent.Text))
$root = Join-Path ([IO.Path]::GetTempPath()) ('mab-update-test-' + [Guid]::NewGuid().ToString('N'))
try {
    $source = Join-Path $root 'verified'
    $cache = Join-Path $root 'cached'
    New-Item -ItemType Directory -Path (Join-Path $source 'app') -Force | Out-Null
    foreach ($name in @('app/main.py','build_windows_native.bat','prepare_education_readonly.bat',
                        'OPEN_MAB_STUDIO.ps1','RUN_WINDOWS_NATIVE_QA.bat')) {
        [IO.File]::WriteAllText((Join-Path $source $name), 'fixture:' + $name)
    }
    Copy-Item -LiteralPath $source -Destination $cache -Recurse
    Assert-CachedReleaseMatches -VerifiedSource $source -CachedSource $cache
    New-Item -ItemType Directory -Path (Join-Path $cache 'app/__pycache__') | Out-Null
    [IO.File]::WriteAllText((Join-Path $cache 'app/__pycache__/generated.pyc'), 'generated')
    Assert-CachedReleaseMatches -VerifiedSource $source -CachedSource $cache

    function Assert-Rejected([string]$Expected) {
        try {
            Assert-CachedReleaseMatches -VerifiedSource $source -CachedSource $cache
        } catch {
            if ($_.Exception.Message -like ($Expected + '*')) { return }
            throw
        }
        throw ('EXPECTED_REJECTION: ' + $Expected)
    }
    $launcher = Join-Path $cache 'OPEN_MAB_STUDIO.ps1'
    [IO.File]::WriteAllText($launcher, 'modified launcher')
    Assert-Rejected 'CACHED_RELEASE_FILE_MISMATCH'
    if ([IO.File]::ReadAllText($launcher) -ne 'modified launcher') { throw 'CACHE_CHANGED' }
    Copy-Item -LiteralPath (Join-Path $source 'OPEN_MAB_STUDIO.ps1') -Destination $launcher -Force
    $extra = Join-Path $cache 'app/extra.py'
    [IO.File]::WriteAllText($extra, 'extra app code')
    Assert-Rejected 'CACHED_RELEASE_FINGERPRINT_MISMATCH'
    Remove-Item -LiteralPath $extra
    Remove-Item -LiteralPath (Join-Path $cache 'RUN_WINDOWS_NATIVE_QA.bat')
    Assert-Rejected 'CACHED_RELEASE_FILE_MISMATCH'
    Write-Host 'PASS: cached release comparison (5 cases); no app execution'
} finally {
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}
