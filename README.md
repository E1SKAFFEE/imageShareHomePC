# Bild-Sharing-Server (Quick Tunnel)

Ein einfacher Dienst zum Teilen von Bildern. **Jeder, der den Link hat, kann
Bilder hochladen und alle hochgeladenen Bilder ansehen/herunterladen.** Keine
Benutzerkonten, kein Login. Erreichbar aus dem Internet über einen
**Cloudflare Quick Tunnel** – keine Router-/Firewall-Freigabe nötig, weil die
Verbindung von innen nach außen aufgebaut wird.

Projektordner: dieser Ordner (`imageShareHomePC`).

---

## ⚠️ Bitte merken

- Der Link funktioniert **nur, solange dieser PC eingeschaltet ist und das
  Programm läuft.**
- Der Quick Tunnel vergibt **bei jedem Neustart eine neue zufällige URL**
  (`https://<zufall>.trycloudflare.com`). Für eine **dauerhaft gleiche Adresse**
  bräuchte man einen *Named Tunnel + eigene Domain* – nur auf ausdrücklichen
  Wunsch einrichten.

---

## Dein Geheim-Token (SECRET_PATH)

```
SECRET_PATH = aZ7kQ2mP9rT4wX1nL6vB8s
```

Die App ist **nur** unter diesem Pfad erreichbar. Der zu teilende Link lautet:

```
https://<zufall>.trycloudflare.com/aZ7kQ2mP9rT4wX1nL6vB8s/
```

`<zufall>` liest du nach dem Start aus den `cloudflared`-Logs. Wer nur die
nackte `…trycloudflare.com`-Adresse ohne den Pfad aufruft, bekommt **404**.

> Token wechseln = alten Link sofort ungültig machen: in `.env` den Wert von
> `SECRET_PATH` ändern und den Dienst neu starten.

---

## Wo liegen die Bilder?

Im Unterordner **`data\`** (überlebt Neustarts).
- Originale (re-encodiert, EXIF entfernt): `data\<uuid>.<ext>`
- Thumbnails: `data\thumbs\<uuid>.jpg`

Bei **Weg A (Docker)** ist `./data` als Volume in den Container gemountet –
selber Ordner auf der Platte.

---

## Schnellstart — ein Skript, das alles macht (ohne Docker)

Installiert Python (falls nötig) + Pakete, lädt `cloudflared.exe`, startet App +
Tunnel und zeigt den fertigen Link:

```powershell
cd F:\1_repos\imageShareHomePC
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Beim allerersten Lauf kann eine Python-Installation nötig sein — falls das
Skript dazu auffordert, PowerShell danach einmal neu öffnen und `start.ps1`
erneut ausführen. Stoppen = die beiden neuen Fenster schließen. Neu starten =
`start.ps1` nochmal (die `trycloudflare.com`-URL ändert sich dabei jedes Mal).

---

## Weg A — Docker Desktop (empfohlen)

### Einmalig: starten & URL holen
```powershell
cd F:\1_repos\imageShareHomePC
docker compose up -d --build
docker compose logs cloudflared
```
In der Log-Ausgabe steht eine Zeile `https://<zufall>.trycloudflare.com`.
Dein Teil-Link = diese URL + `/aZ7kQ2mP9rT4wX1nL6vB8s/`.

Die URL erneut anzeigen:
```powershell
docker compose logs cloudflared | Select-String trycloudflare.com
```

### Start / Stop
```powershell
docker compose up -d      # starten
docker compose down       # stoppen
docker compose restart    # neu starten (z. B. nach .env-Änderung)
```

### Autostart beim Anmelden
Docker Desktop → **Settings → General → „Start Docker Desktop when you log in"**
aktivieren. Zusammen mit `restart: unless-stopped` startet der Dienst dann
automatisch, sobald du dich anmeldest. **Hinweis:** Bei jedem Neustart gibt es
eine neue `trycloudflare.com`-URL – nach dem Anmelden also erneut
`docker compose logs cloudflared` ausführen, um den aktuellen Link zu holen.

---

## Weg B — nativ ohne Docker (Fallback)

Nur nötig, wenn Docker nicht läuft (z. B. Virtualisierung im BIOS deaktiviert).

### Vorbereitung (einmalig)
```powershell
# Python 3 von python.org installieren ("Add Python to PATH" anhaken)
pip install fastapi "uvicorn[standard]" pillow python-multipart
```
`cloudflared.exe` (Windows amd64) von den offiziellen Cloudflare-GitHub-Releases
herunterladen und in diesen Ordner (`F:\1_repos\imageShareHomePC\`) legen.

### Starten (komfortabel, beide Fenster automatisch)
```powershell
cd F:\1_repos\imageShareHomePC
powershell -ExecutionPolicy Bypass -File .\run-native.ps1
```

### Starten (manuell, zwei Fenster)
```powershell
# Fenster 1 – App
$env:DATA_DIR="F:\1_repos\imageShareHomePC\data"
cd F:\1_repos\imageShareHomePC\app
uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```
```powershell
# Fenster 2 – Tunnel
F:\1_repos\imageShareHomePC\cloudflared.exe tunnel --url http://localhost:8000
```
Aus der Tunnel-Ausgabe die `https://<zufall>.trycloudflare.com`-Zeile ablesen.
Teil-Link = diese URL + `/aZ7kQ2mP9rT4wX1nL6vB8s/`.

### Stoppen
Beide PowerShell-Fenster schließen (oder `Strg+C`).

### Autostart (optional)
Verknüpfung zu `run-native.ps1` in den Autostart-Ordner legen
(`shell:startup` im Ausführen-Dialog) oder einen Eintrag im Taskplaner anlegen.

---

## Sicherheit / Härtung (aktiv)

- **Echte Bildprüfung:** jede Datei wird mit Pillow geöffnet, `verify()`-geprüft
  und **komplett neu encodiert** – das entfernt getarnte Schaddaten und EXIF.
  Erlaubt sind nur **JPEG, PNG, GIF, WebP**; alles andere wird abgelehnt.
- **Eigene zufällige Dateinamen** (UUID + korrekte Endung); der vom Nutzer
  gelieferte Name wird ignoriert (kein Path-Traversal).
- **Größenlimit:** max. **10 MB** pro Bild, server-seitiges Body-Limit **60 MB**
  pro Request.
- **Abmessungs-Limit:** längste Kante max. **4000 px**, größere Bilder werden
  herunterskaliert.
- **Rate-Limiting pro IP:** max. **40 Uploads / 60 s** (In-Memory).
- **Thumbnails** (max. 300 px) für eine flüssige Galerie.
- **Zugriffsschutz „nur mit Link"** über `SECRET_PATH`.

Alle Werte sind in `.env` einstellbar.

---

## Endpunkte (intern)

| Methode | Pfad (unter `/<SECRET_PATH>/`) | Zweck |
|--------|-------------------------------|-------|
| GET  | `/`              | Galerie + Upload-Formular |
| POST | `/upload`        | eine/mehrere Dateien hochladen |
| GET  | `/image/{id}`    | Vollbild |
| GET  | `/thumb/{id}`    | Thumbnail |
| GET  | `/healthz` (ohne Token) | Health-Check |
