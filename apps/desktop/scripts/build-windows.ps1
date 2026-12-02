param(
    [string]$PythonExecutable = "",
    # Extra Tauri config merged at build time (release-windows.ps1 uses it to sign updates).
    [string]$TauriConfigPath = ""
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "python-env.ps1")
$PythonExecutable = Assert-EchoPythonReady (Resolve-EchoPython $PythonExecutable)
$DesktopRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = (Resolve-Path (Join-Path $DesktopRoot "..\..")).Path
& $PythonExecutable (Join-Path $RepoRoot "scripts\check-version.py")
if ($LASTEXITCODE -ne 0) { throw "EchoSpeak version consistency check failed." }
$WebRoot = Join-Path $RepoRoot "apps\web"

& (Join-Path $PSScriptRoot "build-sidecar.ps1") -PythonExecutable $PythonExecutable
if ($LASTEXITCODE -ne 0) {
    throw "Sidecar preparation failed with exit code $LASTEXITCODE."
}

& $PythonExecutable (Join-Path $PSScriptRoot "check-backend-package.py") (Join-Path $DesktopRoot "src-tauri\backend-dist")
if ($LASTEXITCODE -ne 0) { throw "Unexpected backend packaging input." }

if (-not (Test-Path -LiteralPath (Join-Path $WebRoot "node_modules"))) {
    npm --prefix $WebRoot ci
    if ($LASTEXITCODE -ne 0) { throw "Web dependency install failed." }
}
if (-not (Test-Path -LiteralPath (Join-Path $DesktopRoot "node_modules"))) {
    npm --prefix $DesktopRoot ci
    if ($LASTEXITCODE -ne 0) { throw "Desktop dependency install failed." }
}

if ($TauriConfigPath) {
    npm --prefix $DesktopRoot run tauri -- build --config $TauriConfigPath
} else {
    npm --prefix $DesktopRoot run tauri build
}
if ($LASTEXITCODE -ne 0) {
    throw "Tauri Windows build failed with exit code $LASTEXITCODE."
}

$BundleRoot = Join-Path $DesktopRoot "src-tauri\target\release\bundle"
Write-Host "Windows bundles: $BundleRoot"
