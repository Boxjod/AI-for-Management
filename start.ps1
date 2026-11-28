$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$projectPython = Join-Path $PSScriptRoot '.conda\python.exe'
if (-not (Test-Path -LiteralPath $projectPython)) {
    throw 'Project Python environment is missing. Run: conda create --prefix ".conda" python=3.10 pip -y'
}
$env:PATH = "$PSScriptRoot\.conda;$PSScriptRoot\.conda\Library\bin;$PSScriptRoot\.conda\Scripts;$env:PATH"
& $projectPython -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('flask') else 1)"
if ($LASTEXITCODE -ne 0) {
    & $projectPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
if (-not $env:AI4M_SIMULATION) { $env:AI4M_SIMULATION = '1' }
Write-Host 'AI4PM: http://127.0.0.1:8765 (default port)'
if ($env:AI4M_SIMULATION -eq '1') { Write-Host 'Automatic 30-minute classroom simulation. Each launch creates a fresh demo workspace.' }
& $projectPython app.py
