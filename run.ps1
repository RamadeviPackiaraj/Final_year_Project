$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $projectRoot ".venv39\Scripts\python.exe"

if (-not (Test-Path $python)) {
    throw "Missing virtual environment at .venv39. Run: py -3.9 -m venv .venv39"
}

Write-Host "Using Python:" $python
& $python manage.py migrate
& $python manage.py check
& $python manage.py runserver
