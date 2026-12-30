# First run creates the environment; later runs just start the dashboard.
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) {
    py -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -q -r requirements.txt
}
.\.venv\Scripts\python.exe app.py @args
