# Windows x64. All tools live beside the checkout and never touch the registry.
$ErrorActionPreference = 'Stop'
$forward = $args
$runtime = '.tf-portable'
$entry = 'tools\portable.py'
if ($args[0] -eq 'studio') {
    $runtime = '.tf-win'
    $entry = 'tools\windows.py'
    $forward = @($args | Select-Object -Skip 1)
}
$base = Join-Path (Split-Path -Parent $PSScriptRoot) $runtime
$dir = Join-Path $base 'x86_64-pc-windows-msvc'
$folder = Join-Path $dir 'python'
$python = Join-Path $folder 'python.exe'
if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 required.' }
foreach ($path in @($base, $dir, $folder, $python)) {
    if ((Test-Path -LiteralPath $path) -and ((Get-Item -Force -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Unexpected runtime link. Use a fresh workspace.'
    }
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    if ($forward[0] -ne 'install' -or (Test-Path -LiteralPath $folder)) {
        throw 'Run the selected launcher with install in a clean workspace first.'
    }
    $temp = Join-Path $dir ([Guid]::NewGuid().ToString('N').Substring(0, 8))
    [void][IO.Directory]::CreateDirectory($temp)
    $file = Join-Path $temp 'python.tgz'
    $url = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261211/cpython-3.12.16%2B20261211-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'
    & "$env:SystemRoot\System32\curl.exe" -qfsSL --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 20 -o $file $url
    if ($LASTEXITCODE -ne 0) { throw 'Python download failed.' }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne '7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd') {
        throw 'Python SHA-256 mismatch.'
    }
    # Some inbox tar builds replace non-ASCII command-line paths with '?'.
    Push-Location -LiteralPath $temp
    try {
        & "$env:SystemRoot\System32\tar.exe" -xzf 'python.tgz'
    } finally {
        Pop-Location
    }
    if ($LASTEXITCODE -ne 0) { throw 'Python extraction failed. Try a shorter workspace path.' }
    [IO.Directory]::Move((Join-Path $temp 'python'), $folder)
    [IO.File]::Delete($file)
    [IO.Directory]::Delete($temp)
}
& $python -I -B -X utf8 (Join-Path $PSScriptRoot $entry) @forward
exit $LASTEXITCODE
