param([switch]$Native)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
function Invoke-CheckedUv {
    & uv @args
    if ($LASTEXITCODE -ne 0) { throw "uv failed with exit code $LASTEXITCODE" }
}
if (-not (Test-Path .venv)) { Invoke-CheckedUv venv --python 3.13 .venv }
$deps = New-TemporaryFile
try {
    $extra = @("--extra", "dev")
    if ($Native) { $extra += @("--extra", "native") }
    Invoke-CheckedUv export --frozen --no-emit-project @extra --no-emit-workspace --output-file $deps.FullName --quiet
    Invoke-CheckedUv pip install --python .venv/Scripts/python.exe --require-hashes -r $deps.FullName
    Invoke-CheckedUv pip install --python .venv/Scripts/python.exe --no-deps -e .
} finally { Remove-Item -LiteralPath $deps.FullName }
& .venv/Scripts/opencad.exe doctor
if ($LASTEXITCODE -ne 0) { throw "Self test failed" }
Write-Output (Resolve-Path .venv/Scripts/opencad-mcp.exe)
