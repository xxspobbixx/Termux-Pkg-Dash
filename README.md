# PkgDash

Web-Dashboard für Termux (Android, ohne Root) – nur Python-Standardbibliothek, keine weiteren Abhängigkeiten.

Aktuelle Version: **1.3.0**

## Module

Übersicht · Pakete · **Katalog** · Terminal · Server · System · Dateien · Backup · Git · Auto · Einstellungen

- **Übersicht:** Systemkarten (RAM, Speicher, Akku per Termux:API, Uptime), installierte Pakete, laufende Dienste, Backups, Update-Prüfung. **Widgets** lassen sich ein-/ausblenden und sortieren. **Ereignis-Glocke** (Dienst-Absturz, Backup fertig, Akku niedrig, Update verfügbar) und **Akku-Verlauf** als Diagramm.
- **Pakete:** pkg/apt, pip, npm, gem und cargo suchen, installieren, entfernen, aktualisieren, Favoriten. **Update-Übersicht** (veraltete Pakete einzeln oder alle mit Fortschrittsbalken), **Paket-Sets** (Webserver, Python-Entwicklung, Netzwerk-Tools, Medien, Editoren + eigene Sets, fehlende Pakete werden übersprungen) und **Installations-Verlauf**.
- **Katalog:** apt-Pakete als Shop-Kacheln mit Suche, Kategorie-/Quellen-Filter, Detailansicht, Favoriten. **Empfehlungen** und **zuletzt angesehen**, eigene **Sterne-Bewertung** pro Paket, Screenshot nur wenn `katalog.json` eine `image`-URL liefert (über eigenen Proxy mit Anmeldung geladen). Manuelle Einträge aus `katalog.json` (PyPI/npm über pip/npm, GitHub/Add-on/proot zeigen den Installationsbefehl). Cache: `~/.termux-katalog/`
- **Terminal:** Web-Terminal (nur mit `--terminal`), gespeicherte Befehle, Verlauf.
- **Server:** nginx, PHP-FPM, MariaDB, sshd und Python-HTTP starten/stoppen (Status-Ampel), Ports, Konfiguration, Logs. **Dienst-Autostart** per Termux:Boot-Skript (`~/.termux/boot/pkgdash-services.sh`). **Lokale Webseiten** anlegen/starten/stoppen mit Log, **QR-Code** zur URL (reines Python) und optional **HTTPS** mit selbstsigniertem Zertifikat (openssl). **Datenbank-Browser** für MariaDB/MySQL – nur lesend, nur SELECT/SHOW/DESCRIBE.
- **System:** RAM, Speicher, Akku, Uptime. **Speicherfresser** (größte Pakete, größte Ordner, apt-Cache leeren), **Prozess-Manager** mit Live-Aktualisierung und CPU/RAM-Summen (nur eigene Prozesse, keine System-PIDs), **Netzwerk** (WLAN-Info per Termux:API, IPs, offene Ports, Download-Speedtest) und **Handy-Steuerung** per Termux:API (Taschenlampe, Vibration, Benachrichtigung, Zwischenablage, Sprachbefehle).
- **Dateien:** Dateimanager mit Suche, ZIP packen/entpacken, Papierkorb – nur Home und `~/storage`. **Editor** mit Syntax-Highlighting (Python/PHP/JS/CSS/HTML/Shell/JSON), Zeilennummern und Sicherung der alten Version vor dem Speichern. **Freigabe-Links**: einzelne Datei zeitlich begrenzt per Token-Link teilen (Download ohne Login nur für diese Datei, jederzeit widerrufbar).
- **Backup:** Paketlisten und Ordner sichern, Vorschau, Wiederherstellen, tägliches Backup per Cron, **Backup-Verlauf** und **Remote-Upload per SFTP/SCP** (SSH-Key-Auth).
- **Git:** Klonen, Status, Pull, Push, Commit, Branches, Log.
- **Auto:** Skript-Bibliothek und Cron-Jobs (cronie).
- **Einstellungen:** Port, Design (dunkel/hell), Zugangsschlüssel neu erzeugen, Akku-Warnschwelle, Benachrichtigungen, Speedtest-URL, Datenbank- und SFTP-Zugang, **Benutzer & Rollen** (Admin / Nur Lesen, Passwort-Hash mit PBKDF2), **Selbst-Update per Klick** vom GitHub-Release (mit Sicherung + Neustart-Button), Hilfe mit Tastaturkürzeln (**Strg+K** Befehlspalette, **Alt+1…9** Tabs, **?** Hilfe).

Fehlende Zusatz-Tools (Termux:API, MariaDB, openssh, openssl) werden mit Installationsbefehl angezeigt statt Fehler zu werfen.

## Start

```bash
pkg install python
cd ~/pkgdash
python pkgdash.py
# mit Terminal:
python pkgdash.py --terminal
```

Die Ausgabe zeigt URL und Zugangsschlüssel. URL im Browser öffnen – danach merkt sich der Browser die Anmeldung per Cookie. Alternativ auf der Anmeldeseite den Schlüssel oder Benutzername + Passwort eingeben.

### Im Hintergrund (Termux weiter nutzen)

```bash
cd ~/pkgdash
nohup python pkgdash.py --terminal > ~/pkgdash.log 2>&1 &
echo $! > ~/pkgdash.pid
head -25 ~/pkgdash.log    # URL + Schlüssel
```

Stoppen: `kill $(cat ~/pkgdash.pid)`

Optional: `termux-wake-lock`, damit Android den Prozess seltener beendet.

## Sicherheit

- Dashboard hört **nur auf 127.0.0.1** – nur von diesem Gerät erreichbar, nicht im WLAN.
- Zugangsschlüssel wird beim ersten Start erzeugt und in `~/.pkgdash/access_key` gespeichert (nur für den eigenen Benutzer lesbar). Er steht nicht im HTML; Anmeldung per HttpOnly-Cookie. Neuer Schlüssel in den Einstellungen (nur per Schlüssel-Login).
- Zusätzliche Benutzer: Passwörter als PBKDF2-Hash in `~/.pkgdash/users.json` (0600). **Nur-Lesen-Benutzer können serverseitig keine Änderungen auslösen** (alle POST-Aktionen werden mit 403 abgelehnt).
- Freigabe-Links sind der einzige unauthentifizierte Endpunkt: nur GET, nur genau eine Datei, Token wird nur als Hash gespeichert, Ablauf + Widerruf, Rate-Limit.
- Datenbank-Browser ist strikt lesend (nur SELECT/SHOW/DESCRIBE, eine Anweisung, Zeilenlimit); das DB-Passwort steht nicht in der Prozessliste.
- Selbst-Update lädt nur von GitHub (Host-Whitelist), prüft ZIP-Inhalte (nur PkgDash-Dateien, keine Symlinks) und sichert die alten Dateien vorher.
- Dateimanager/Editor/Freigaben sind auf Home und `~/storage` begrenzt (Symlinks nach außen werden blockiert), ZIP-Entpacken prüft Pfade, Symlinks und Größen.
- Terminal nur mit `--terminal` aktiv – wer den Schlüssel hat, hat vollen Shell-Zugriff. Schlüssel nicht weitergeben.
- Einstellungen und Daten liegen in `~/.pkgdash/`, Katalog-Cache in `~/.termux-katalog/`.

## Dateien

- `pkgdash.py` – Dashboard (Server + Oberfläche)
- `pkgdash_features.py` – Erweiterungen (alle Zusatzfunktionen)
- `pkgdash_qr.py` – QR-Code-Erzeugung in reinem Python
- `pkgdash_ui.js` – Oberfläche der Erweiterungen
- `sources.py` – Katalog / apt-Quelle
- `katalog.json` – manuelle Katalog-Einträge + Empfehlungen (eigene ergänzbar)

## Changelog

### 1.3.0
Alle 20 gewünschten Erweiterungen: Update-Übersicht mit Fortschritt + Installations-Verlauf, Paket-Sets (vordefiniert + eigene), Speicherfresser + Cache leeren, Katalog-Empfehlungen/zuletzt angesehen/Sterne-Bewertung/Screenshot-Proxy, Akku-Verlauf mit Warnschwelle, Prozess-Manager live mit Summen, Netzwerk-Info + offene Ports + Speedtest, Termux:API-Steuerung (Taschenlampe, Vibration, Benachrichtigung, Zwischenablage), Dienst-Autostart per Termux:Boot, lokale Webseiten-Verwaltung, Datenbank-Browser (nur lesend), QR-Codes + selbstsigniertes HTTPS für Seiten, Editor mit Syntax-Highlighting und Sicherung, Remote-Backup per SFTP + Backup-Verlauf, Freigabe-Links mit Ablauf/Widerruf, Übersicht-Widgets anpassen, Ereignis-Benachrichtigungen mit Glocke, mehrere Benutzer mit Rollen (Admin/Nur Lesen), Befehlspalette (Strg+K) + Tastaturkürzel + Sprachbefehle, Selbst-Update per Klick vom GitHub-Release.

### 1.2.0
- **Sicherheit:** Startseite gab bisher den Zugangsschlüssel ohne Anmeldung heraus – behoben (Login-Seite + HttpOnly-Cookie, Schlüssel nicht mehr im HTML). Strenge Host-Prüfung (DNS-Rebinding), Origin-Prüfung, Rate-Limit, Security-Header, XSS-Escaping, ZIP-Größen-/Symlink-Schutz, Schlüssel nicht mehr im Log.
- Neue **Übersicht** mit Systemkarten und Update-Prüfung (URL in den Einstellungen, nur Anzeige).
- Neue **Einstellungen**: Port, Design (dunkel Standard), Update-URL, Schlüssel neu erzeugen. Schlüssel bleibt über Neustarts gleich.
- Katalog: manuelle Einträge aus `katalog.json` (Beispiele yt-dlp, httpie, speedtest-cli), PyPI/npm direkt installierbar, Favoriten-Filter und ★ im Detail.
- Backup: tägliches Backup per Cron mit einem Klick einrichten.
- Server läuft jetzt mehrthreadig (lange Installationen blockieren die Oberfläche nicht mehr).

### 1.1
- Server-, System-, Dateien-, Backup-, Git- und Auto-Module, Termux-Katalog (apt).
