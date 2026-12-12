# PkgDash

Web-Dashboard für Termux (Android, ohne Root) – nur Python-Standardbibliothek, keine weiteren Abhängigkeiten.

Aktuelle Version: **1.2.0**

## Module

Übersicht · Pakete · **Katalog** · Terminal · Server · System · Dateien · Backup · Git · Auto · Einstellungen

- **Übersicht:** Systemkarten (RAM, Speicher, Akku per Termux:API, Uptime), installierte Pakete, laufende Dienste, Backups, Update-Prüfung.
- **Pakete:** pkg/apt, pip, npm, gem und cargo suchen, installieren, entfernen, aktualisieren, Favoriten und Paket-Sets.
- **Katalog:** apt-Pakete als Shop-Kacheln mit Suche, Kategorie-/Quellen-Filter, Detailansicht (Version, Größe, Abhängigkeiten), Favoriten und Installieren/Entfernen/Aktualisieren. Manuelle Einträge aus `katalog.json` (PyPI/npm werden über pip/npm installiert, GitHub/Add-on/proot zeigen den Installationsbefehl). Cache: `~/.termux-katalog/`
- **Terminal:** Web-Terminal (nur mit `--terminal`), gespeicherte Befehle, Verlauf.
- **Server:** nginx, PHP-FPM, MariaDB, sshd und Python-HTTP starten/stoppen, Ports, Konfiguration mit Backup + Syntaxprüfung, Logs. Standard nur 127.0.0.1, WLAN-Freigabe (0.0.0.0) nur mit Warnung.
- **System:** RAM, Speicher, Akku, Uptime, Prozesse beenden, größte Pakete und Dateien.
- **Dateien:** Dateimanager mit Editor, Suche, ZIP packen/entpacken, Papierkorb – nur Home und `~/storage`.
- **Backup:** Paketlisten und Ordner sichern, Vorschau, Wiederherstellen, tägliches Backup per Cron einrichten.
- **Git:** Klonen, Status, Pull, Push, Commit, Branches, Log.
- **Auto:** Skript-Bibliothek und Cron-Jobs (cronie).
- **Einstellungen:** Port, Design (dunkel/hell), Update-Prüf-URL, Zugangsschlüssel neu erzeugen.

## Start

```bash
pkg install python
cd ~/pkgdash
python pkgdash.py
# mit Terminal:
python pkgdash.py --terminal
```

Die Ausgabe zeigt URL und Zugangsschlüssel. URL im Browser öffnen – danach merkt sich der Browser die Anmeldung per Cookie. Alternativ auf der Anmeldeseite den Schlüssel eingeben.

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
- Zugangsschlüssel wird beim ersten Start erzeugt und in `~/.pkgdash/access_key` gespeichert (nur für den eigenen Benutzer lesbar). Er steht nicht mehr im HTML; Anmeldung per HttpOnly-Cookie. Neuer Schlüssel in den Einstellungen.
- Eigenen Schlüssel setzen: `python pkgdash.py --key MEINSCHLUESSEL` (wird nicht gespeichert).
- Dateimanager ist auf Home und `~/storage` begrenzt (Symlinks nach außen werden blockiert), ZIP-Entpacken prüft Pfade, Symlinks und Größen.
- Terminal nur mit `--terminal` aktiv – wer den Schlüssel hat, hat vollen Shell-Zugriff. Schlüssel nicht weitergeben.
- Einstellungen und Daten liegen in `~/.pkgdash/`, Katalog-Cache in `~/.termux-katalog/`.

## Dateien

- `pkgdash.py` – Dashboard (Server + Oberfläche)
- `sources.py` – Katalog / apt-Quelle
- `katalog.json` – manuelle Katalog-Einträge (eigene ergänzbar)

## Changelog

### 1.2.0
- **Sicherheit:** Startseite gab bisher den Zugangsschlüssel ohne Anmeldung heraus – behoben (Login-Seite + HttpOnly-Cookie, Schlüssel nicht mehr im HTML). Strenge Host-Prüfung (DNS-Rebinding), Origin-Prüfung, Rate-Limit, Security-Header, XSS-Escaping, ZIP-Größen-/Symlink-Schutz, Schlüssel nicht mehr im Log.
- Neue **Übersicht** mit Systemkarten und Update-Prüfung (URL in den Einstellungen, nur Anzeige).
- Neue **Einstellungen**: Port, Design (dunkel Standard), Update-URL, Schlüssel neu erzeugen. Schlüssel bleibt über Neustarts gleich.
- Katalog: manuelle Einträge aus `katalog.json` (Beispiele yt-dlp, httpie, speedtest-cli), PyPI/npm direkt installierbar, Favoriten-Filter und ★ im Detail.
- Backup: tägliches Backup per Cron mit einem Klick einrichten.
- Server läuft jetzt mehrthreadig (lange Installationen blockieren die Oberfläche nicht mehr).

### 1.1
- Server-, System-, Dateien-, Backup-, Git- und Auto-Module, Termux-Katalog (apt).
