# Dot-sourced by the Windows scripts. Same rule as node-deps.sh: node_modules is reused only while
# package-lock.json, package.json and the node/npm versions match the stamp written after the last `npm ci`.
function Ensure-NodeModules {
    param([Parameter(Mandatory = $true)][string]$Dir)
    $lockHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $Dir "package-lock.json")).Hash
    $pkgHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $Dir "package.json")).Hash
    $want = "lock=$lockHash`npackage=$pkgHash`nnode=$(node --version)`nnpm=$(npm --version)"
    $modules = Join-Path $Dir "node_modules"
    $stampPath = Join-Path $modules ".echospeak-install-stamp"
    if ((Test-Path -LiteralPath $stampPath) -and (([string](Get-Content -Raw -LiteralPath $stampPath)).Trim() -eq $want)) {
        Write-Host "node_modules in $Dir match package-lock.json; reusing"
        return
    }
    Write-Host "node_modules in $Dir are missing or stale; running npm ci"
    npm --prefix $Dir ci
    if ($LASTEXITCODE -ne 0) { throw "Dependency install failed in $Dir." }
    $dry = npm config get dry-run 2>$null
    if ($LASTEXITCODE -ne 0 -or "$dry".Trim() -ne "false") { return }
    Set-Content -LiteralPath $stampPath -Value $want
}
