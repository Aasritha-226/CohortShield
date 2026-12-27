param(
    [string]$DatabasePath = "output/phase2-final/cohortshield.duckdb",
    [string]$PrivacyHistoryPath = "output/phase2-final/privacy_history.sqlite3",
    [int]$ApiPort = 8000,
    [int]$DashboardPort = 8501,
    [string]$PythonPath
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $ProjectRoot

if ($ApiPort -lt 1 -or $ApiPort -gt 65535 -or $DashboardPort -lt 1 -or $DashboardPort -gt 65535) {
    throw "API and dashboard ports must be integers from 1 through 65535."
}

if ([string]::IsNullOrWhiteSpace($PythonPath)) {
    $ProjectPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
    $ActivatedPython = if ($env:VIRTUAL_ENV) { Join-Path $env:VIRTUAL_ENV "Scripts\python.exe" } else { $null }
    if (Test-Path -LiteralPath $ProjectPython -PathType Leaf) {
        $PythonPath = $ProjectPython
    } elseif ($ActivatedPython -and (Test-Path -LiteralPath $ActivatedPython -PathType Leaf)) {
        $PythonPath = $ActivatedPython
    } else {
        $PythonPath = (Get-Command python -ErrorAction Stop).Source
    }
} elseif (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    $ResolvedCommand = Get-Command $PythonPath -ErrorAction Stop
    $PythonPath = $ResolvedCommand.Source
}
$PythonPath = (Resolve-Path -LiteralPath $PythonPath).Path

$RuntimeCheck = & $PythonPath -c "import sys, duckdb, fastapi, plotly, streamlit, uvicorn; print(f'Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}'); raise SystemExit(0 if sys.version_info >= (3, 10) and sys.version_info < (4, 0) else 2)" 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "Selected interpreter '$PythonPath' is not a supported CohortShield environment or lacks required packages. Runtime check: $RuntimeCheck"
}

$ResolvedDatabase = Join-Path $ProjectRoot $DatabasePath
$ResolvedHistory = Join-Path $ProjectRoot $PrivacyHistoryPath
if (-not (Test-Path -LiteralPath $ResolvedDatabase -PathType Leaf)) {
    throw "The processed research database is missing. Build it once with: python -m cohortshield build --data data --output output/phase2-final"
}
$env:COHORTSHIELD_DB_PATH = $ResolvedDatabase
$env:COHORTSHIELD_PRIVACY_HISTORY_PATH = $ResolvedHistory
$env:COHORTSHIELD_KEY_FILE = Join-Path $ProjectRoot ".cohortshield.key"
$env:COHORTSHIELD_API_URL = "http://127.0.0.1:$ApiPort"

function Get-ListenerProcessIds([int]$Port) {
    try {
        return @(
            Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop |
                Select-Object -ExpandProperty OwningProcess -Unique
        )
    } catch {
        return @()
    }
}

function Test-QualitySchema($Summary) {
    if ($null -eq $Summary) { return $false }
    $RequiredFields = @(
        "input_records", "accepted_records", "removed_records", "rejected_records",
        "flag_events_by_source", "flagged_records"
    )
    foreach ($Field in $RequiredFields) {
        if ($Summary.PSObject.Properties.Name -notcontains $Field) { return $false }
    }
    return $true
}

function Test-CohortShieldApi([string]$BaseUrl) {
    try {
        $Health = Invoke-RestMethod -Uri "$BaseUrl/health" -TimeoutSec 2
        if ($Health.status -ne "ok") { return $false }
        $Summary = Invoke-RestMethod -Uri "$BaseUrl/quality/summary" -TimeoutSec 5
        if (-not (Test-QualitySchema $Summary)) {
            throw "The API responded, but its quality summary schema is stale. It must provide removed_records, rejected_records, flag_events_by_source, and unique flagged_records."
        }
        return $true
    } catch {
        if ($_.Exception.Message -like "The API responded, but its quality summary schema is stale.*") { throw }
        return $false
    }
}

$ApiBaseUrl = $env:COHORTSHIELD_API_URL
$ApiReady = $false
try { $ApiReady = Test-CohortShieldApi $ApiBaseUrl } catch {
    $ApiListeners = Get-ListenerProcessIds $ApiPort
    if ($ApiListeners.Count -gt 0) {
        throw "A service on port $ApiPort returned an outdated or unsupported quality schema (listener PID(s): $($ApiListeners -join ', ')). It was not stopped. Restart the known CohortShield API yourself or choose another port with -ApiPort."
    }
    throw
}

if (-not $ApiReady) {
    $ApiListeners = Get-ListenerProcessIds $ApiPort
    if ($ApiListeners.Count -gt 0) {
        throw "API port $ApiPort is already occupied by listener PID(s): $($ApiListeners -join ', '). No process was stopped. Choose another port with -ApiPort."
    }
    $null = Start-Process -FilePath $PythonPath -ArgumentList @(
        "-m", "uvicorn", "cohortshield.api:app", "--host", "127.0.0.1", "--port", "$ApiPort"
    ) -WorkingDirectory $ProjectRoot -WindowStyle Hidden -PassThru
    for ($Attempt = 0; $Attempt -lt 30; $Attempt++) {
        Start-Sleep -Milliseconds 500
        try {
            if (Test-CohortShieldApi $ApiBaseUrl) { $ApiReady = $true; break }
        } catch {
            throw "The API started but returned an outdated quality-summary schema. It was left running; no process was stopped."
        }
    }
}
if (-not $ApiReady) {
    $ApiListeners = Get-ListenerProcessIds $ApiPort
    throw "The API did not become ready on port $ApiPort. Listener PID(s): $($ApiListeners -join ', '). No process was stopped."
}

$DashboardUrl = "http://127.0.0.1:$DashboardPort"
$DashboardReady = $false
try {
    $HealthResponse = Invoke-WebRequest -UseBasicParsing -Uri "$DashboardUrl/_stcore/health" -TimeoutSec 2
    $RootResponse = Invoke-WebRequest -UseBasicParsing -Uri $DashboardUrl -TimeoutSec 3
    $DashboardReady = $HealthResponse.StatusCode -eq 200 -and $RootResponse.Content.Contains("CohortShield | Clinical Research")
} catch {
    $DashboardReady = $false
}

if ($DashboardReady -and $ApiPort -ne 8000) {
    throw "A CohortShield dashboard already occupies port $DashboardPort, and its API URL cannot be verified against requested port $ApiPort. No process was stopped. Choose another -DashboardPort or restart the known dashboard manually with COHORTSHIELD_API_URL=http://127.0.0.1:$ApiPort."
}

if (-not $DashboardReady) {
    $DashboardListeners = Get-ListenerProcessIds $DashboardPort
    if ($DashboardListeners.Count -gt 0) {
        throw "Dashboard port $DashboardPort is occupied by listener PID(s): $($DashboardListeners -join ', '), but CohortShield could not verify the app there. No process was stopped. Choose another port with -DashboardPort."
    }
    $null = Start-Process -FilePath $PythonPath -ArgumentList @(
        "-m", "streamlit", "run", "dashboard/app.py", "--server.address", "127.0.0.1",
        "--server.port", "$DashboardPort", "--server.headless", "true"
    ) -WorkingDirectory $ProjectRoot -WindowStyle Hidden -PassThru
    for ($Attempt = 0; $Attempt -lt 30; $Attempt++) {
        Start-Sleep -Milliseconds 500
        try {
            $HealthResponse = Invoke-WebRequest -UseBasicParsing -Uri "$DashboardUrl/_stcore/health" -TimeoutSec 2
            $RootResponse = Invoke-WebRequest -UseBasicParsing -Uri $DashboardUrl -TimeoutSec 3
            $DashboardReady = $HealthResponse.StatusCode -eq 200 -and $RootResponse.Content.Contains("CohortShield | Clinical Research")
            if ($DashboardReady) { break }
        } catch {
            $DashboardReady = $false
        }
    }
}
if (-not $DashboardReady) {
    $DashboardListeners = Get-ListenerProcessIds $DashboardPort
    throw "The dashboard did not become ready on port $DashboardPort. Listener PID(s): $($DashboardListeners -join ', '). No process was stopped."
}

Start-Process $DashboardUrl
Write-Output "Python: $PythonPath ($RuntimeCheck)"
Write-Output "API: $ApiBaseUrl (current quality schema verified)"
Write-Output "CohortShield is available at $DashboardUrl"
