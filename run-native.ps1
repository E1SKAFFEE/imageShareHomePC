# Native start helper (Weg B) - starts the app AND the tunnel in two windows.
# Loads .env (incl. SECRET_PATH + limits) into the app process and prints the
# share link for you.

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

# --- Parse .env into a hashtable (ignore comments / blank lines) ---
$envVars = @{}
if (Test-Path "$root\.env") {
    foreach ($line in Get-Content "$root\.env") {
        if ($line -match '^\s*#') { continue }
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $envVars[$Matches[1]] = $Matches[2]
        }
    }
}
$envVars["DATA_DIR"] = "$root\data"
$secret = $envVars["SECRET_PATH"]

# Build a command that sets every env var, then launches uvicorn.
$setEnv = ($envVars.GetEnumerator() | ForEach-Object {
    "`$env:$($_.Key)='$($_.Value)'"
}) -join "; "

# Window 1: the FastAPI app
Start-Process powershell -ArgumentList @(
    "-NoExit","-Command",
    "$setEnv; cd '$root\app'; uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1"
)

Start-Sleep -Seconds 2

# Window 2: the Cloudflare Quick Tunnel
Start-Process powershell -ArgumentList @(
    "-NoExit","-Command",
    "& '$root\cloudflared.exe' tunnel --url http://localhost:8000"
)

Write-Host ""
Write-Host "Beide Fenster wurden geoeffnet. Suche im cloudflared-Fenster die Zeile mit"
Write-Host "  https://<zufall>.trycloudflare.com"
Write-Host ""
Write-Host "Dein Teil-Link ist dann:"
Write-Host "  https://<zufall>.trycloudflare.com/$secret/"
