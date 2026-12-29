# SPDX-License-Identifier: AGPL-3.0-or-later
# One-time setup of ForgeCAD on Windows.
#
#   Right-click the Start button > Terminal, then:
#     cd C:\path\to\forgecad
#     powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
#
# Creates .venv, installs the requirements, runs the tests and the end-to-end
# check, and makes a ForgeCAD shortcut on the desktop. Safe to run again.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Step($text) { Write-Host "`n=== $text ===" -ForegroundColor Cyan }

Step "Checking Python"
$py = $null
foreach ($candidate in @("py -3.12", "py -3.13", "py -3.11", "python")) {
    try {
        $version = & cmd /c "$candidate -c ""import sys; print('%d.%d' % sys.version_info[:2])"" 2>nul"
        if ($LASTEXITCODE -eq 0 -and $version -match '^3\.(1[0-3])$') { $py = $candidate; break }
    } catch { }
}
if (-not $py) {
    Write-Host "Python 3.10 - 3.13 (64-bit) was not found. Install Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and run this script again." -ForegroundColor Red
    exit 1
}
Write-Host "Using: $py ($version)"

Step "Creating the virtual environment (.venv)"
if (-not (Test-Path ".venv\Scripts\python.exe")) { & cmd /c "$py -m venv .venv" }
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host "Installing the requirements failed (see above)." -ForegroundColor Red; exit 1 }

Step "Running the tests"
& $venvPy -m pytest -q -rs
$testsOk = ($LASTEXITCODE -eq 0)

Step "End-to-end check on the real geometry kernel"
& $venvPy scripts\verify_milestone1.py out
$e2eOk = ($LASTEXITCODE -eq 0)

Step "Example files (examples\)"
& $venvPy -m forgecad.tools.make_examples examples
if ($LASTEXITCODE -ne 0) { Write-Host "The example files could not be written (see above); ForgeCAD itself is not affected." -ForegroundColor Yellow }

Step "Desktop shortcut"
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "ForgeCAD.lnk"))
$link.TargetPath = $pythonw
$link.Arguments = "-m forgecad"
$link.WorkingDirectory = $root
$link.Description = "ForgeCAD"
$link.Save()
Write-Host "Created ForgeCAD shortcut on the desktop."

Step "Summary"
Write-Host ("Tests:            " + $(if ($testsOk) { "PASSED" } else { "FAILED - see the output above" }))
Write-Host ("End-to-end check: " + $(if ($e2eOk) { "PASSED" } else { "FAILED - see the output above" }))
Write-Host "Start ForgeCAD from the desktop shortcut, or:  .venv\Scripts\python -m forgecad"
if (-not ($testsOk -and $e2eOk)) { exit 1 }
