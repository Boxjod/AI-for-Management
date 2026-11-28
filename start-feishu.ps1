$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$projectPython = Join-Path $PSScriptRoot '.conda\python.exe'
if (-not (Test-Path -LiteralPath $projectPython)) {
    throw 'Project Python environment is missing. Follow README.md to install it first.'
}
$env:PATH = "$PSScriptRoot\.conda;$PSScriptRoot\.conda\Library\bin;$PSScriptRoot\.conda\Scripts;$env:PATH"
& $projectPython -c "import flask, lark_oapi"
if ($LASTEXITCODE -ne 0) {
    & $projectPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
& $projectPython feishu_bot.py @args
exit $LASTEXITCODE
