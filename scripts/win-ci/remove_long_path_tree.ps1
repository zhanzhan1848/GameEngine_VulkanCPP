# Remove a directory tree that may exceed MAX_PATH (260).
# Windows Remove-Item / git clean both fail with "Filename too long" on deep
# MSVC/CMake trees (build-d3d12, build-winparity, ...). Robocopy /MIR of an
# empty directory onto the target, then rmdir, works with \\?\ long paths.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/win-ci/remove_long_path_tree.ps1 -Path build-d3d12
#   # or dot-source and call Remove-LongPathTree

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Path
)

function Remove-LongPathTree {
    param([Parameter(Mandatory = $true)][string]$Target)

    if (-not $Target) { return $true }
    if (-not (Test-Path -LiteralPath $Target)) {
        Write-Output "[remove-long-path] skip (missing): $Target"
        return $true
    }

    $full = [System.IO.Path]::GetFullPath($Target)
    Write-Output "[remove-long-path] removing: $full"

    $empty = Join-Path $env:TEMP ("empty-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $empty | Out-Null
    try {
        # \\?\ enables long-path APIs for robocopy / rmdir
        $src = if ($full.StartsWith('\\?\')) { $full } else { '\\?\' + $full }
        $dst = '\\?\' + $empty
        # Mirror empty -> target deletes contents; exit codes 0-7 are success-ish
        & robocopy $dst $src /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS /NC /NS | Out-Null
        $rc = $LASTEXITCODE
        if ($rc -ge 8) {
            Write-Output "::warning::robocopy /MIR wipe returned $rc for $full"
        }
        cmd /c "rmdir /s /q `"$src`"" | Out-Null
        if (Test-Path -LiteralPath $full) {
            Remove-Item -LiteralPath $full -Recurse -Force -ErrorAction SilentlyContinue
        }
    } finally {
        Remove-Item -LiteralPath $empty -Recurse -Force -ErrorAction SilentlyContinue
    }

    if (Test-Path -LiteralPath $full) {
        Write-Output "::warning::still present after long-path wipe: $full"
        return $false
    }
    Write-Output "[remove-long-path] removed: $full"
    return $true
}

$ok = Remove-LongPathTree -Target $Path
if (-not $ok) { exit 1 }
exit 0
