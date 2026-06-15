# =====================================================================
#  Bild-Sharing-Server - All-in-one Setup & Start (Weg B, ohne Docker)
#
#  Macht alles automatisch:
#    1. Python finden, sonst installieren (winget, sonst Direkt-Download)
#    2. Python-Pakete installieren (fastapi, uvicorn, pillow, multipart)
#    3. cloudflared.exe herunterladen (falls noch nicht da)
#    4. App + Cloudflare Quick Tunnel starten (zwei Fenster)
#    5. Den fertigen Teil-Link (inkl. Geheim-Pfad) anzeigen
#
#  Start (Rechtsklick "Mit PowerShell ausfuehren" geht NICHT zuverlaessig
#  wegen ExecutionPolicy - nimm diesen Befehl):
#     powershell -ExecutionPolicy Bypass -File .\start.ps1
# =====================================================================

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }

function Info($m){ Write-Host "[i] $m" -ForegroundColor Cyan }
function Ok($m){ Write-Host "[OK] $m" -ForegroundColor Green }
function Warn($m){ Write-Host "[!] $m" -ForegroundColor Yellow }

# ---------------------------------------------------------------------
# 1. Python finden oder installieren
# ---------------------------------------------------------------------
function Resolve-PythonExe {
    # py-Launcher
    try {
        $exe = & py -3 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $exe) { return $exe.Trim() }
    } catch {}
    # python im PATH (Windows-Store-Stub ueberspringen)
    try {
        $exe = & python -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $exe -and $exe -notmatch 'WindowsApps') { return $exe.Trim() }
    } catch {}
    # bekannte Installationsorte durchsuchen
    $globs = @(
        "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe",
        "$env:ProgramFiles\Python3*\python.exe",
        "${env:ProgramFiles(x86)}\Python3*\python.exe",
        "C:\Python3*\python.exe"
    )
    foreach ($g in $globs) {
        $f = Get-ChildItem $g -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
        if ($f) { return $f.FullName }
    }
    return $null
}

$py = Resolve-PythonExe
if (-not $py) {
    Info "Python nicht gefunden - versuche Installation..."
    $installed = $false

    # a) winget (auf Windows 10/11 meist vorhanden)
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Info "Installiere Python ueber winget..."
        try {
            winget install -e --id Python.Python.3.12 --source winget `
                --accept-package-agreements --accept-source-agreements --silent
            $installed = $true
        } catch { Warn "winget-Installation fehlgeschlagen, versuche Direkt-Download." }
    }

    # b) Fallback: offizielles Installer-Setup herunterladen und still installieren
    if (-not $installed) {
        $pyUrl = "https://www.python.org/ftp/python/3.12.4/python-3.12.4-amd64.exe"
        $pyInst = "$env:TEMP\python-3.12.4-amd64.exe"
        Info "Lade Python-Installer herunter..."
        Invoke-WebRequest -Uri $pyUrl -OutFile $pyInst
        Info "Installiere Python (still, nur fuer dich)..."
        Start-Process $pyInst -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0" -Wait
    }

    $py = Resolve-PythonExe
    if (-not $py) {
        Warn "Python wurde installiert, ist aber in dieser Sitzung noch nicht auffindbar."
        Warn "Bitte PowerShell SCHLIESSEN, neu oeffnen und start.ps1 erneut ausfuehren."
        exit 1
    }
}
Ok "Python: $py"
& $py --version

# ---------------------------------------------------------------------
# 2. Pakete installieren
# ---------------------------------------------------------------------
Info "Installiere/aktualisiere Python-Pakete..."
& $py -m pip install --upgrade pip --quiet
& $py -m pip install fastapi "uvicorn[standard]" pillow python-multipart --quiet
Ok "Pakete bereit."

# ---------------------------------------------------------------------
# 3. cloudflared.exe besorgen
# ---------------------------------------------------------------------
$cf = "$root\cloudflared.exe"
if (-not (Test-Path $cf)) {
    Info "Lade cloudflared.exe herunter..."
    $cfUrl = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
    Invoke-WebRequest -Uri $cfUrl -OutFile $cf
}
Ok "cloudflared bereit."

# ---------------------------------------------------------------------
# 4. .env einlesen (SECRET_PATH + Limits)
# ---------------------------------------------------------------------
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
New-Item -ItemType Directory -Force -Path "$root\data" | Out-Null

# ---------------------------------------------------------------------
# 5. App starten (Fenster 1)
# ---------------------------------------------------------------------
$setEnv = ($envVars.GetEnumerator() | ForEach-Object { "`$env:$($_.Key)='$($_.Value)'" }) -join "; "
Info "Starte die App (Fenster 1)..."
Start-Process powershell -ArgumentList @(
    "-NoExit","-Command",
    "$setEnv; cd '$root\app'; & '$py' -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1"
)
Start-Sleep -Seconds 3

# ---------------------------------------------------------------------
# 6. Tunnel starten (Fenster 2) + URL automatisch auslesen
# ---------------------------------------------------------------------
$log = "$root\tunnel.log"
Remove-Item $log -ErrorAction SilentlyContinue
Info "Starte den Cloudflare Quick Tunnel (Fenster 2)..."
Start-Process powershell -ArgumentList @(
    "-NoExit","-Command",
    "& '$cf' tunnel --no-autoupdate --url http://localhost:8000 2>&1 | Tee-Object -FilePath '$log'"
)

Info "Warte auf die oeffentliche URL..."
$publicUrl = $null
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Path $log) {
        $m = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($m) { $publicUrl = $m.Matches[0].Value; break }
    }
}

Write-Host ""
Write-Host "=====================================================================" -ForegroundColor Green
if ($publicUrl) {
    Ok "Server laeuft!"
    Write-Host ""
    Write-Host "  DEIN TEIL-LINK:" -ForegroundColor White
    Write-Host "  $publicUrl/$secret/" -ForegroundColor Yellow
} else {
    Warn "URL noch nicht gefunden. Schau ins Tunnel-Fenster (Fenster 2) nach der Zeile"
    Warn "  https://<zufall>.trycloudflare.com"
    Write-Host "  Dein Link ist dann:  https://<zufall>.trycloudflare.com/$secret/" -ForegroundColor Yellow
}
Write-Host "=====================================================================" -ForegroundColor Green
Write-Host ""
Write-Host "Bilder liegen in:  $root\data"
Write-Host "Stoppen:           beide neuen PowerShell-Fenster schliessen"
Write-Host "Neu starten:       start.ps1 erneut ausfuehren (URL aendert sich jedes Mal!)"
Write-Host ""
