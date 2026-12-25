<#
Builds the portable JobPilot folder for the Windows installer: build\JobPilot\
  python\        embeddable Python 3.12 with JobPilot and its dependencies installed
  app.py, launcher.pyw, jobpilot.ico, .env.example

The source is a clean export (tracked files plus untracked-but-not-ignored files), never the
working folder itself, so .env, jobs.db, master_cv.md, cv_outputs etc. cannot end up in it.
Playwright needs no browser download: JobPilot drives the user's own Edge/Chrome over CDP.

Usage: powershell -File packaging\build_windows.ps1 [-BuildDir <dir>]
#>
param(
    [string]$BuildDir = (Join-Path (Split-Path $PSScriptRoot -Parent) "build")
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$PythonVersion = "3.12.10"
$PythonUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
$PythonSha256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
# A released wheel never changes; get-pip.py does with every pip release, which breaks its checksum.
$PipWheel = "pip-26.3.1-py3-none-any.whl"
$PipUrl = "https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/$PipWheel"
$PipSha256 = "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"

$Repo = Split-Path $PSScriptRoot -Parent
$Cache = Join-Path $BuildDir "cache"
$Src = Join-Path $BuildDir "src"
$Out = Join-Path $BuildDir "JobPilot"
$Py = Join-Path $Out "python\python.exe"

function Get-Verified($Url, $Sha256, $Dest) {
    if (-not (Test-Path $Dest) -or (Get-FileHash $Dest -Algorithm SHA256).Hash -ne $Sha256.ToUpper()) {
        Write-Host "Downloading $Url"
        Invoke-WebRequest -Uri $Url -OutFile $Dest
    }
    $actual = (Get-FileHash $Dest -Algorithm SHA256).Hash
    if ($actual -ne $Sha256.ToUpper()) { throw "SHA256 mismatch for $Url`: got $actual" }
}

function Invoke-Native {
    & $args[0] $args[1..($args.Count - 1)]
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $($args -join ' ')" }
}

# Never delete anything outside the build folder
if (Test-Path $Src) { Remove-Item $Src -Recurse -Force }
if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
New-Item -ItemType Directory -Force $Cache, $Src, $Out | Out-Null

# 1. Clean export of the repo
Write-Host "== Exporting clean source"
Push-Location $Repo
try {
    $files = git ls-files -z --cached --others --exclude-standard
    if ($LASTEXITCODE -ne 0) { throw "git ls-files failed" }
    foreach ($rel in ($files -split "`0" | Where-Object { $_ })) {
        if (-not (Test-Path -LiteralPath $rel -PathType Leaf)) { continue }
        $dest = Join-Path $Src $rel
        New-Item -ItemType Directory -Force (Split-Path $dest -Parent) | Out-Null
        Copy-Item -LiteralPath $rel -Destination $dest
    }
} finally { Pop-Location }
$version = [regex]::Match((Get-Content (Join-Path $Src "pyproject.toml") -Raw), '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
if (-not $version) { throw "Could not read version from pyproject.toml" }
Write-Host "JobPilot version $version"

# 2. Embeddable Python
Write-Host "== Python $PythonVersion"
$zip = Join-Path $Cache "python-$PythonVersion-embed-amd64.zip"
Get-Verified $PythonUrl $PythonSha256 $zip
Expand-Archive $zip -DestinationPath (Join-Path $Out "python")
$pth = Get-ChildItem (Join-Path $Out "python") -Filter "python*._pth" | Select-Object -First 1
$lines = Get-Content $pth.FullName | ForEach-Object { if ($_ -match '^\s*#\s*import site') { "import site" } else { $_ } }
$lines = @($lines) + "Lib\site-packages"
Set-Content $pth.FullName $lines -Encoding ascii
New-Item -ItemType Directory -Force (Join-Path $Out "python\Lib\site-packages") | Out-Null

# 3. pip, then JobPilot (no dev extras)
Write-Host "== Installing pip and JobPilot"
$pip = Join-Path $Cache $PipWheel
Get-Verified $PipUrl $PipSha256 $pip
Invoke-Native $Py -m zipfile -e $pip (Join-Path $Out "python\Lib\site-packages")     # a wheel is a zip file
# The embeddable Python ignores PYTHONPATH, so pip's isolated build env cannot see setuptools:
# install it temporarily and build without isolation.
Invoke-Native $Py -m pip install --no-warn-script-location --no-cache-dir "setuptools>=68"
Invoke-Native $Py -m pip install --no-warn-script-location --no-cache-dir --no-build-isolation $Src
Invoke-Native $Py -m pip uninstall -y setuptools

# Playwright ships its own driver (node); make sure it came along
$driver = Join-Path $Out "python\Lib\site-packages\playwright\driver\node.exe"
if (-not (Test-Path $driver)) { throw "Playwright driver missing: $driver" }

# 4. App files
Copy-Item (Join-Path $Src "app.py") $Out
Copy-Item (Join-Path $Src ".env.example") $Out
Copy-Item (Join-Path $PSScriptRoot "launcher.pyw") $Out
Copy-Item (Join-Path $PSScriptRoot "jobpilot.ico") $Out
New-Item -ItemType Directory -Force (Join-Path $Out ".streamlit") | Out-Null
Copy-Item (Join-Path $Src ".streamlit\config.toml") (Join-Path $Out ".streamlit")

# 5. Smoke test: the package imports from the embedded Python
Invoke-Native $Py -c "import jobpilot.ui.app, jobpilot.launcher, streamlit, playwright; print('import ok')"

$size = (Get-ChildItem $Out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("== Done: {0} ({1:N0} MB), version {2}" -f $Out, $size, $version)
