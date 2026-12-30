# Move Windstrap to another Windhawk release: ./update-windhawk.ps1 2.0.0-beta.1
param([Parameter(Mandatory)][string]$Tag)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$deps = "$root/build/deps"
$repository = 'https://github.com/ramensoftware/windhawk'

function Get-VersionFlag([string]$tag) {
    if ($tag -notmatch '^(\d+)\.(\d+)\.(\d+)(-|$)') { throw "$tag is not a Windhawk release tag." }
    '-DWH_WINDHAWK_VERSION=0x{0:x2}{1:x2}{2:x2}00' -f [int]$Matches[1], [int]$Matches[2], [int]$Matches[3]
}
function Get-Match([string]$file, [string]$pattern) {
    if ([IO.File]::ReadAllText("$root/$file") -notmatch $pattern) { throw "$file no longer contains $pattern" }
    $Matches[1]
}

$oldTag = Get-Match 'src/authoring.hpp' 'upstream_tag = "([^"]+)"'
$oldCommit = Get-Match 'src/authoring.hpp' 'upstream_commit = "([^"]+)"'
$oldHash = Get-Match 'build-kit.ps1' 'windhawk-\$upstream\.zip" ([0-9A-F]{64})'
$flag = Get-VersionFlag $Tag

# An annotated tag has a second line, with the commit it stands for.
$commit = (& git ls-remote $repository "refs/tags/$Tag" "refs/tags/$Tag^{}" | Select-Object -Last 1) -replace '\s.*'
if (!$commit) { throw "Windhawk has no release $Tag." }
if ($commit -eq $oldCommit) { Write-Host "Windstrap already uses Windhawk $Tag."; return }

New-Item -ItemType Directory -Force $deps | Out-Null
$archive = "$deps/windhawk-$commit.zip"
if (!(Test-Path $archive)) {
    & curl.exe -fLsS "https://codeload.github.com/ramensoftware/windhawk/zip/$commit" -o $archive
    if ($LASTEXITCODE) {
        Remove-Item -LiteralPath $archive -ErrorAction Ignore # An incomplete download.
        throw 'Could not download the source code of Windhawk.'
    }
}
if (!(Test-Path "$deps/windhawk-$commit/LICENSE")) { Expand-Archive -LiteralPath $archive -DestinationPath $deps -Force }

# Change nothing unless the engine patch still fits. It is already applied if this version was built before.
$patch = "$root/src/engine/windhawk-engine.patch"
$ErrorActionPreference = 'Continue' # Windows PowerShell would stop at what git says here.
& git -C $root apply "--directory=build/deps/windhawk-$commit" --reverse --check $patch 2>$null
$ErrorActionPreference = 'Stop'
if ($LASTEXITCODE) {
    & git -C $root apply "--directory=build/deps/windhawk-$commit" --check $patch
    if ($LASTEXITCODE) { throw "src/engine/windhawk-engine.patch doesn't apply to Windhawk $Tag. Update the patch, then run this again." }
}

$replacements = [ordered]@{
    $oldCommit = $commit
    $oldHash = (Get-FileHash -LiteralPath $archive).Hash
    $oldTag = $Tag
    (Get-VersionFlag $oldTag) = $flag
}
foreach ($file in 'build-kit.ps1','src/authoring.hpp','src/authoring.cpp','BUILDING.md','THIRD-PARTY.md') {
    $text = $updated = [IO.File]::ReadAllText("$root/$file")
    foreach ($entry in $replacements.GetEnumerator()) { $updated = $updated.Replace($entry.Key, $entry.Value) }
    if ($updated -ne $text) {
        [IO.File]::WriteAllText("$root/$file", $updated)
        Write-Host "Updated $file"
    }
}
Write-Host "Windstrap now uses Windhawk $Tag. The engine patch still applies."
& python "$root/tests/verify-flags.py"
Write-Host "`nRebuilt in Windstrap, and changed in Windhawk since $oldTag`:"
foreach ($row in [IO.File]::ReadAllLines("$root/UPDATING-WINDHAWK.md") -match '^\|.*`windhawk') {
    $what, $theirs, $ours = $row.Trim('| ') -split ' \| '
    $changed = [regex]::Matches($theirs, '`([^`]+)`') | ForEach-Object { $_.Groups[1].Value } | Where-Object {
        $before, $after = foreach ($version in $oldCommit, $commit) { Get-FileHash -LiteralPath "$deps/windhawk-$version/src/$_" -ErrorAction SilentlyContinue }
        !$after -or $before.Hash -ne $after.Hash
    }
    if ($changed) { Write-Host "- $what`n    $($changed -join "`n    ")`n    -> $ours" }
}
Write-Host @"

Next, as described in UPDATING-WINDHAWK.md:
1. Compare the files listed above.
2. Install Windhawk $Tag, and change tested_compiler in src/authoring.hpp if its Clang version is different.
3. Run ./build-kit.ps1 -Restore
4. Run the tests, and tests/check-mods.py with a copy of the windhawk-mods collection.
"@
