# Install the same WGSL compiler used for the Player shader bundle on macOS.
$ErrorActionPreference = 'Stop'
$version = '30.0.0'
$toolchain = '1.97.1-x86_64-pc-windows-msvc'
$root = Join-Path $env:RUNNER_TOOL_CACHE "primal-naga\$version"
$cached = Join-Path $root 'bin\naga.exe'

function Test-NagaVersion($exe) {
    if (-not $exe -or -not (Test-Path -LiteralPath $exe -PathType Leaf)) { return $false }
    $actual = & $exe --version
    return $LASTEXITCODE -eq 0 -and "$actual".Trim() -eq $version
}

$naga = (Get-Command naga.exe -CommandType Application -ErrorAction SilentlyContinue).Path
if (-not (Test-NagaVersion $naga)) { $naga = $cached }
if (-not (Test-NagaVersion $naga)) {
    # Keep the compiler, registry and toolchain outside the checkout. A clean
    # build or a different workflow on this runner can reuse the installation.
    $env:CARGO_HOME = Join-Path $env:RUNNER_TOOL_CACHE 'primal-rust\cargo'
    $env:RUSTUP_HOME = Join-Path $env:RUNNER_TOOL_CACHE 'primal-rust\rustup'
    $rustup = Join-Path $env:CARGO_HOME 'bin\rustup.exe'
    if (-not (Test-Path $rustup)) {
        $installer = Join-Path $env:RUNNER_TEMP 'rustup-init.exe'
        $url = 'https://static.rust-lang.org/rustup/archive/1.28.2/x86_64-pc-windows-msvc/rustup-init.exe'
        curl.exe --fail --location --retry 4 --output $installer $url
        if ($LASTEXITCODE -ne 0) { throw 'Could not download rustup-init' }
        $sha = '88d8258dcf6ae4f7a80c7d1088e1f36fa7025a1cfd1343731b4ee6f385121fc0'
        if ((Get-FileHash -Algorithm SHA256 $installer).Hash -ne $sha) { throw 'rustup-init checksum mismatch' }
        & $installer -y --no-modify-path --default-toolchain none
        if ($LASTEXITCODE -ne 0) { throw 'Could not initialize rustup' }
    }
    $env:PATH = "$(Join-Path $env:CARGO_HOME 'bin');$env:PATH"
    & $rustup toolchain install $toolchain --profile minimal --no-self-update
    if ($LASTEXITCODE -ne 0) { throw "Could not install Rust $toolchain" }
    # cargo install discovers .cargo/config in ancestors of both the working
    # directory and CARGO_HOME. The runner's work and tool directories can
    # both be under a developer profile with a private registry replacement.
    $account = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $env:CARGO_HOME = Join-Path $env:ProgramData "PrimalCI-Cargo-$account"
    New-Item -ItemType Directory -Path $env:CARGO_HOME -Force | Out-Null
    Push-Location ([IO.Path]::GetPathRoot($env:CARGO_HOME))
    try {
        & $rustup run $toolchain cargo install naga-cli --version "=$version" --locked --root $root --force
    } finally {
        Pop-Location
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-NagaVersion $cached)) { throw "Could not install Naga $version" }
}

Write-Host "Player shader compiler: $naga ($version)"
"PRIMAL_CI_NAGA=$naga" | Out-File -FilePath $env:GITHUB_ENV -Encoding utf8 -Append
