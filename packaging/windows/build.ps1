# Builds the Windows app: dist\G502Hub\G502Hub.exe (portable folder), dist\G502Hub-<commit>-portable.zip
# and, when Inno Setup 6 is installed, dist\G502Hub-<commit>-setup.exe.
#
#   powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
#
# Needs Python 3.11+ (python.org) and git. GitHub Actions runs the same script (.github/workflows/windows.yml).
param([switch]$SkipInstall, [switch]$NoInstaller)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$root = (Resolve-Path "$here\..\..").Path
Set-Location $root

function Run { & $args[0] $args[1..($args.Count - 1)]; if ($LASTEXITCODE) { throw "$($args -join ' ') failed ($LASTEXITCODE)" } }

if (-not $SkipInstall) {
    Run python -m pip install --upgrade pip
    Run python -m pip install hidapi PySide6 numpy soundcard pyinstaller pillow
}

$commit = (git rev-parse HEAD).Trim()
$short = $commit.Substring(0, 7)
$version = (python -c "import g502hub; print(g502hub.__version__)").Trim()
Write-Host "Building G502 Hub $version ($short)"

# Record the commit in the frozen app, so it can tell which release it is; put the file back after
$buildPy = "$root\g502hub\build.py"
$original = [IO.File]::ReadAllText($buildPy)  # no BOM added on the way back, unlike Set-Content in PowerShell 5
try {
    [IO.File]::WriteAllText($buildPy, ($original -replace 'COMMIT = ""', "COMMIT = `"$commit`""))
    Run python "$here\make_icon.py" "$here\G502Hub.ico"
    Run python -m PyInstaller --noconfirm --clean --distpath "$root\dist" --workpath "$root\build\pyinstaller" "$here\G502Hub.spec"
} finally {
    [IO.File]::WriteAllText($buildPy, $original)
}

$zip = "$root\dist\G502Hub-$short-portable.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "$root\dist\G502Hub" -DestinationPath $zip
Write-Host "Portable: $zip"

if (-not $NoInstaller) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
              "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($iscc) {
        Run $iscc "/DAppVersion=$version" "/DCommit=$short" "/DSourceDir=$root\dist\G502Hub" "$here\G502Hub.iss"
        Write-Host "Installer: $root\dist\G502Hub-$short-setup.exe"
    } else {
        Write-Warning "Inno Setup 6 isn't installed (winget install JRSoftware.InnoSetup); skipped the installer"
    }
}
