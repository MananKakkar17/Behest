# Starts a private PostgreSQL for development on port 54329 (this computer only).
# Usage:  .\scripts\dev-db.ps1          start and migrate
#         .\scripts\dev-db.ps1 -Stop    stop
param([switch]$Stop)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$data = Join-Path $root ".pgdata"
$bin = $env:PG_BIN
if (-not $bin) {
    $bin = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin" -Directory |
        Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $bin) { throw "PostgreSQL was not found. Install it, or set PG_BIN to its bin folder." }

if ($Stop) { & "$bin\pg_ctl.exe" -D $data stop; exit $LASTEXITCODE }

if (-not (Test-Path (Join-Path $data "PG_VERSION"))) {
    & "$bin\initdb.exe" -D $data -U postgres -A trust -E UTF8 | Out-Null
}
& "$bin\pg_ctl.exe" -D $data status | Out-Null
if ($LASTEXITCODE -ne 0) {
    & "$bin\pg_ctl.exe" -D $data -o "-p 54329 -h 127.0.0.1" -l (Join-Path $data "server.log") -w start
}

$psql = @("-h", "127.0.0.1", "-p", "54329", "-U", "postgres", "-v", "ON_ERROR_STOP=1")
# A development-only password; the server accepts connections from this computer only.
$role = "DO `$`$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='behest_app') " +
        "THEN CREATE ROLE behest_app LOGIN PASSWORD 'behest_dev'; END IF; END `$`$"
$role | & "$bin\psql.exe" @psql -d postgres -q -f -
foreach ($name in "behest", "behest_test", "behest_e2e") {
    $exists = & "$bin\psql.exe" @psql -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname='$name'"
    if (-not $exists) { & "$bin\createdb.exe" -h 127.0.0.1 -p 54329 -U postgres $name }
}

Push-Location (Join-Path $root "backend")
uv run alembic upgrade head
Pop-Location
Write-Host "Database ready on 127.0.0.1:54329"
