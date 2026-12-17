param(
    [string]$BuildPython = "python",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path $PSScriptRoot -Parent
$cacheRoot = Join-Path $PSScriptRoot ".cache"
$runtimeRoot = Join-Path $PSScriptRoot "build/python"
$pythonVersion = "3.14.10"
$pythonHash = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
$utf8 = [Text.UTF8Encoding]::new($false)
New-Item -ItemType Directory -Force -Path $cacheRoot, (Join-Path $cacheRoot "tmp"), (Join-Path $cacheRoot "pip") | Out-Null
$env:TEMP = Join-Path $cacheRoot "tmp"
$env:TMP = $env:TEMP
$env:PIP_CACHE_DIR = Join-Path $cacheRoot "pip"
$env:ELECTRON_CACHE = Join-Path $cacheRoot "electron"
$env:ELECTRON_BUILDER_CACHE = Join-Path $cacheRoot "electron-builder"
$env:ELECTRON_BUILDER_COMPRESSION_LEVEL = "5"
$env:npm_config_cache = Join-Path $cacheRoot "npm"
$env:PYTHONDONTWRITEBYTECODE = "1"

$archive = Join-Path $cacheRoot "python-$pythonVersion-embed-amd64.zip"
if (-not (Test-Path -LiteralPath $archive)) {
    Invoke-WebRequest "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-embed-amd64.zip" -OutFile $archive -UseBasicParsing
}
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -ne $pythonHash) { throw "The Python runtime checksum does not match python.org. Remove the cached archive and try again." }
$resolvedRuntime = [IO.Path]::GetFullPath($runtimeRoot)
if (-not $resolvedRuntime.StartsWith([IO.Path]::GetFullPath((Join-Path $PSScriptRoot "build")) + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw "Unsafe runtime build directory." }
if (Test-Path -LiteralPath $resolvedRuntime) { Remove-Item -LiteralPath $resolvedRuntime -Recurse -Force }
Expand-Archive -LiteralPath $archive -DestinationPath $runtimeRoot
$sitePackages = Join-Path $runtimeRoot "Lib/site-packages"
New-Item -ItemType Directory -Force -Path $sitePackages | Out-Null
$bootstrap = Join-Path $cacheRoot "bootstrap"
New-Item -ItemType Directory -Force -Path $bootstrap | Out-Null
& $BuildPython -m pip download --disable-pip-version-check --only-binary=:all: --no-deps --dest $bootstrap "pip==26.3"
if ($LASTEXITCODE) { throw "Could not download the packaging-only pip bootstrap." }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $bootstrap "pip-26.3-py3-none-any.whl"), $sitePackages)
[IO.File]::WriteAllText((Join-Path $runtimeRoot "python314._pth"), "python314.zip`n.`nLib/site-packages`napp`nimport site`n", $utf8)
$bundledPython = Join-Path $runtimeRoot "python.exe"
$locked = Join-Path $PSScriptRoot "requirements-windows.lock"
$requirements = if (Test-Path -LiteralPath $locked) { $locked } else { Join-Path $repoRoot "requirements.txt" }
& $bundledPython -m pip install --disable-pip-version-check --no-compile --only-binary=:all: --no-warn-script-location --upgrade --target $sitePackages -r $requirements
if ($LASTEXITCODE) { throw "Could not bundle the scientific environment. No source builds or system packages are installed." }
if (-not (Test-Path -LiteralPath $locked)) {
    $resolvedPackages = & $bundledPython -m pip freeze --path $sitePackages --all
    if ($LASTEXITCODE) { throw "Could not record the desktop dependency versions." }
    [IO.File]::WriteAllLines($locked, $resolvedPackages, $utf8)
}
New-Item -ItemType Directory -Force -Path (Join-Path $runtimeRoot "app") | Out-Null
$applicationRoot = Join-Path $runtimeRoot "app/sc_analyst"
New-Item -ItemType Directory -Force -Path $applicationRoot | Out-Null
Get-ChildItem -LiteralPath (Join-Path $repoRoot "sc_analyst") -Exclude "__pycache__" | Copy-Item -Destination $applicationRoot -Recurse
$env:NUMBA_CACHE_DIR = Join-Path $cacheRoot "numba"
$env:MPLCONFIGDIR = Join-Path $cacheRoot "matplotlib"
& $bundledPython -c "import json, pathlib, scanpy, sc_analyst.api; from sc_analyst import __version__; assert __version__ == json.loads(pathlib.Path(r'$PSScriptRoot/package.json').read_text())['version'], 'Desktop and analysis versions differ'"
if ($LASTEXITCODE) { throw "The bundled scientific runtime could not load or has a mismatched application version." }
Copy-Item -LiteralPath $locked -Destination (Join-Path $runtimeRoot "requirements-windows.lock")

if (-not $SkipInstaller) {
    Push-Location $PSScriptRoot
    try {
        $ErrorActionPreference = "Continue"
        & npm.cmd ci --no-audit --no-fund --loglevel=error
        if ($LASTEXITCODE) { throw "Could not install the pinned desktop packaging tools." }
        & npm.cmd run package
        if ($LASTEXITCODE) { throw "The Windows installer build failed." }
        $ErrorActionPreference = "Stop"
        $version = (Get-Content -Raw -LiteralPath "package.json" | ConvertFrom-Json).version
        $installer = Get-Item -LiteralPath "dist/SC_Analyst-$version-windows-x64-setup.exe"
        $digest = (Get-FileHash -LiteralPath $installer.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        [IO.File]::WriteAllText($installer.FullName + ".sha256", "$digest  $($installer.Name)`n", $utf8)
    } finally { Pop-Location }
}
