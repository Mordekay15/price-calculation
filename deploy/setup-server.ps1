<#
.SYNOPSIS
    Installs or updates the Stremet price tool on a Windows server and runs it
    as a Windows service (NSSM).

.DESCRIPTION
    Install these by hand first (see README, "Run on a Windows server"):
    Python 3.12 (64-bit), Git, Microsoft Visual C++ Redistributable (x64),
    NSSM, and optionally ODA File Converter.

    Then run this script in PowerShell as administrator. It:
      1. checks that the programs above are installed,
      2. gets the code (git clone the first time, git pull after that),
      3. makes the Python environment (.venv) and installs requirements.txt,
      4. checks that Sparrow runs,
      5. installs or updates the Windows service and starts it,
      6. opens the port in the Windows firewall,
      7. checks that the app answers.

    Run it again to update the app to the latest code. The saved price lists
    (price_data_*.json in the app folder) are kept.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File setup-server.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File setup-server.ps1 -Branch main -Port 8080
#>
param(
    # Where the app is installed.
    [string]$InstallDir = "C:\stremet\price-calculation",
    # Which branch of the code to run.
    [string]$Branch = "dev",
    [string]$RepoUrl = "https://github.com/Mordekay15/price-calculation.git",
    # The port people open in the browser: http://<server>:<Port>
    [int]$Port = 8501,
    [string]$ServiceName = "StremetPrice",
    # Sparrow runs at once. 0 = half of the server's cores.
    [int]$SparrowParallel = 0
)

$ErrorActionPreference = "Stop"

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Ok($text)   { Write-Host "    OK  $text" -ForegroundColor Green }
function Warn($text) { Write-Host "    !!  $text" -ForegroundColor Yellow }
function Fail($text) { Write-Host ""; Write-Host "FAILED: $text" -ForegroundColor Red; exit 1 }

# Runs a program and stops the script if it fails.
function Run {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { Fail "$Exe $($Arguments -join ' ') (exit code $LASTEXITCODE)" }
}

# --- 0. Administrator ------------------------------------------------------
$me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fail "Run PowerShell as administrator (right-click > Run as administrator)."
}

# --- 1. Programs installed by hand ------------------------------------------
Step "Checking the programs installed by hand"
$missing = @()

$git = Get-Command git -ErrorAction SilentlyContinue
if ($git) { Ok "Git" } else { $missing += "Git:  winget install Git.Git" }

# A native program writing to a redirected stderr is an error in Windows
# PowerShell 5.1, so the quiet checks below run inside try/catch.
function Quiet {
    param([string]$Exe, [string[]]$Arguments)
    try { & $Exe @Arguments *> $null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}

$python = $null
if ((Get-Command py -ErrorAction SilentlyContinue) -and (Quiet py @("-3.12", "-c", "import sys"))) {
    $python = "py"
}
if ($python) { Ok "Python 3.12" } else { $missing += "Python 3.12:  winget install Python.Python.3.12" }

$nssm = $null
$nssmCmd = Get-Command nssm -ErrorAction SilentlyContinue
if ($nssmCmd) {
    $nssm = $nssmCmd.Source
} else {
    $guess = Get-ChildItem "C:\Program Files\nssm*\win64\nssm.exe", "C:\nssm*\win64\nssm.exe" -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($guess) { $nssm = $guess.FullName }
}
if ($nssm) { Ok "NSSM ($nssm)" }
else { $missing += "NSSM:  winget install NSSM.NSSM  (or download from https://nssm.cc)" }

$vc = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" -ErrorAction SilentlyContinue
if ($vc -and $vc.Installed -eq 1) { Ok "Visual C++ Redistributable (x64)" }
else { $missing += "Visual C++ Redistributable (x64):  winget install Microsoft.VCRedist.2015+.x64" }

$oda = Get-ChildItem "$env:ProgramFiles\ODA\ODAFileConverter*\ODAFileConverter.exe" -ErrorAction SilentlyContinue
if ($oda) { Ok "ODA File Converter ($($oda[-1].Directory.Name))" }
else { Warn "ODA File Converter not found in $env:ProgramFiles\ODA. DWG files use the built-in converter (less reliable)." }

if ($missing.Count -gt 0) {
    Write-Host ""
    Write-Host "Install these first, then open a NEW PowerShell window and run this script again:" -ForegroundColor Red
    $missing | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    exit 1
}

# --- 2. The code -------------------------------------------------------------
Step "Getting the code ($Branch) into $InstallDir"
if (Test-Path (Join-Path $InstallDir ".git")) {
    Run git @("-C", $InstallDir, "fetch", "origin", $Branch)
    Run git @("-C", $InstallDir, "checkout", $Branch)
    Run git @("-C", $InstallDir, "pull", "--ff-only", "origin", $Branch)
} else {
    New-Item -ItemType Directory -Force -Path (Split-Path $InstallDir) | Out-Null
    Run git @("clone", "--branch", $Branch, $RepoUrl, $InstallDir)
}
Ok (& git -C $InstallDir log -1 --format="%h %s")

# --- 3. Python environment and packages --------------------------------------
Step "Installing the Python packages"
$venvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Run py @("-3.12", "-m", "venv", (Join-Path $InstallDir ".venv"))
}
Run $venvPython @("-m", "pip", "install", "--upgrade", "pip")
Run $venvPython @("-m", "pip", "install", "-r", (Join-Path $InstallDir "requirements.txt"))
Ok "requirements.txt installed"

# --- 4. Sparrow --------------------------------------------------------------
Step "Checking Sparrow"
$sparrow = Join-Path $InstallDir "bin\sparrow.exe"
if (Quiet $sparrow @("--help")) { Ok "bin\sparrow.exe runs" }
else { Warn "bin\sparrow.exe did not start. Install the Visual C++ Redistributable (x64) and run this script again." }

# --- 5. The Windows service ----------------------------------------------------
Step "Setting up the Windows service $ServiceName"
$streamlit = Join-Path $InstallDir ".venv\Scripts\streamlit.exe"
$appArgs = "run app.py --server.port=$Port --server.address=0.0.0.0 --server.headless=true " +
           "--server.maxUploadSize=500 --client.toolbarMode=viewer --browser.gatherUsageStats=false"
$logs = Join-Path $InstallDir "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

if (Get-Service $ServiceName -ErrorAction SilentlyContinue) {
    Quiet $nssm @("stop", $ServiceName) | Out-Null   # fails harmlessly when already stopped
    Run $nssm @("set", $ServiceName, "Application", $streamlit)
} else {
    Run $nssm @("install", $ServiceName, $streamlit)
}
Run $nssm @("set", $ServiceName, "AppParameters", $appArgs)
Run $nssm @("set", $ServiceName, "AppDirectory", $InstallDir)
Run $nssm @("set", $ServiceName, "DisplayName", "Stremet price tool")
Run $nssm @("set", $ServiceName, "Start", "SERVICE_AUTO_START")
Run $nssm @("set", $ServiceName, "AppStdout", (Join-Path $logs "app.log"))
Run $nssm @("set", $ServiceName, "AppStderr", (Join-Path $logs "app.log"))
Run $nssm @("set", $ServiceName, "AppRotateFiles", "1")
Run $nssm @("set", $ServiceName, "AppRotateBytes", "10485760")
if ($SparrowParallel -gt 0) {
    Run $nssm @("set", $ServiceName, "AppEnvironmentExtra", "SPARROW_PARALLEL=$SparrowParallel")
} else {
    Run $nssm @("reset", $ServiceName, "AppEnvironmentExtra")
}
Run $nssm @("start", $ServiceName)
Ok "service started (logs in $logs\app.log)"

# --- 6. Firewall -------------------------------------------------------------
Step "Opening port $Port in the firewall"
$ruleName = "Stremet price tool ($Port)"
if (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue) {
    Ok "rule already there"
} else {
    New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow | Out-Null
    Ok "rule added"
}

# --- 7. Does it answer? ------------------------------------------------------
Step "Waiting for the app to answer"
$up = $false
for ($i = 0; $i -lt 30 -and -not $up; $i++) {
    Start-Sleep -Seconds 2
    try {
        $r = Invoke-WebRequest "http://localhost:$Port/_stcore/health" -UseBasicParsing -TimeoutSec 5
        $up = ($r.StatusCode -eq 200)
    } catch { }
}
if (-not $up) { Fail "the app did not answer on port $Port within a minute. See $logs\app.log" }

Write-Host ""
Write-Host "Done. Open http://$($env:COMPUTERNAME):$Port in a browser." -ForegroundColor Green
Write-Host "To update later, run this script again."
