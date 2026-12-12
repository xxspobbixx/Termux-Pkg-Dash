#!/usr/bin/env python3
"""
PkgDash Erweiterungen v1.3.0 – alle Zusatzfunktionen.

Wird von pkgdash.py importiert; der Kontext (Pfade, Hilfsfunktionen)
kommt per init() aus dem Hauptmodul, damit es keine Zirkel-Importe gibt.
Nur Python-Standardbibliothek, deutsche UI-Texte.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

try:
    import pkgdash_qr
except ImportError:  # pragma: no cover
    pkgdash_qr = None

CTX = None  # Hauptmodul pkgdash, gesetzt per init()


def init(ctx) -> None:
    global CTX
    CTX = ctx


def _data() -> Path:
    return CTX.DATA_DIR


def _home() -> Path:
    return CTX.HOME


def _load(name: str, default: Any) -> Any:
    return CTX.load_json(_data() / name, default)


def _save(name: str, data: Any) -> None:
    CTX.save_json(_data() / name, data)


def _now() -> int:
    return int(time.time())


def _ts(ts: Optional[int] = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or _now()))


# ---------------------------------------------------------------------------
# Feature-Einstellungen (~/.pkgdash/feature_settings.json, 0600)
# ---------------------------------------------------------------------------

FEATURE_DEFAULTS: Dict[str, Any] = {
    "battery_warn_percent": 20,
    "notify_termux": False,
    "speedtest_url": "https://speed.cloudflare.com/__down?bytes=5000000",
    "db_host": "127.0.0.1",
    "db_port": 3306,
    "db_user": "",
    "db_pass": "",
    "sftp_target": "",          # z. B. benutzer@server:/pfad/backups
    "sftp_port": 22,
    "autostart_services": [],   # Dienst-IDs für Termux:Boot
    "widgets": [],              # [{id, visible}] Reihenfolge der Übersicht
}

WIDGET_DEFS = [
    ("version", "Version"), ("manager", "Manager"),
    ("installed", "Installierte Pakete"), ("updates", "Updates verfügbar"),
    ("ram", "RAM frei"), ("disk", "Speicher frei"), ("battery", "Akku"),
    ("uptime", "Uptime"), ("services", "Dienste laufen"),
    ("backups", "Backups"), ("events", "Ereignisse"),
]


def feature_settings() -> Dict[str, Any]:
    data = _load("feature_settings.json", {})
    out = dict(FEATURE_DEFAULTS)
    if isinstance(data, dict):
        for k in FEATURE_DEFAULTS:
            if k in data:
                out[k] = data[k]
    return out


def save_feature_settings(data: Dict[str, Any]) -> Dict[str, Any]:
    cur = feature_settings()
    for k in FEATURE_DEFAULTS:
        if k in data and data[k] is not None:
            cur[k] = data[k]
    # Validierung / Begrenzung
    try:
        cur["battery_warn_percent"] = min(95, max(1, int(cur["battery_warn_percent"])))
    except Exception:
        cur["battery_warn_percent"] = 20
    for k in ("db_port", "sftp_port"):
        try:
            cur[k] = min(65535, max(1, int(cur[k])))
        except Exception:
            cur[k] = FEATURE_DEFAULTS[k]
    cur["notify_termux"] = bool(cur["notify_termux"])
    for k, maxlen in (("speedtest_url", 500), ("db_host", 120), ("db_user", 80),
                      ("db_pass", 200), ("sftp_target", 300)):
        cur[k] = str(cur.get(k) or "")[:maxlen]
    if cur["speedtest_url"] and not cur["speedtest_url"].startswith("https://"):
        raise ValueError("Speedtest-URL muss mit https:// beginnen")
    if not re.fullmatch(r"[A-Za-z0-9._-]*", cur["db_host"]):
        raise ValueError("Ungültiger Datenbank-Host")
    if cur["sftp_target"] and not re.fullmatch(
            r"[A-Za-z0-9._-]+@[A-Za-z0-9._-]+(:[A-Za-z0-9._/-]*)?", cur["sftp_target"]):
        raise ValueError("SFTP-Ziel muss die Form benutzer@server:/pfad haben")
    if not isinstance(cur["autostart_services"], list):
        cur["autostart_services"] = []
    cur["autostart_services"] = [str(s)[:40] for s in cur["autostart_services"][:10]]
    if not isinstance(cur["widgets"], list):
        cur["widgets"] = []
    known = {w[0] for w in WIDGET_DEFS}
    cur["widgets"] = [
        {"id": w["id"], "visible": bool(w.get("visible", True))}
        for w in cur["widgets"]
        if isinstance(w, dict) and w.get("id") in known
    ][:len(WIDGET_DEFS)]
    _save("feature_settings.json", cur)
    return cur


def public_feature_settings() -> Dict[str, Any]:
    """Einstellungen ohne Passwort (für die UI)."""
    s = feature_settings()
    s["db_pass_set"] = bool(s.get("db_pass"))
    s["db_pass"] = ""
    return s


def widget_config() -> List[Dict[str, Any]]:
    saved = {w["id"]: w for w in feature_settings().get("widgets") or []}
    order = [w["id"] for w in feature_settings().get("widgets") or []]
    out = []
    for wid in order:
        label = dict(WIDGET_DEFS).get(wid, wid)
        out.append({"id": wid, "label": label,
                    "visible": saved.get(wid, {}).get("visible", True)})
    for wid, label in WIDGET_DEFS:
        if wid not in order:
            out.append({"id": wid, "label": label, "visible": True})
    return out


# ---------------------------------------------------------------------------
# Ereignisse / Benachrichtigungen (Feature 17)
# ---------------------------------------------------------------------------

_events_lock = threading.Lock()


def add_event(kind: str, title: str, body: str = "") -> None:
    with _events_lock:
        events = _load("events.json", [])
        if not isinstance(events, list):
            events = []
        events.append({"ts": _now(), "time": _ts(), "kind": kind,
                       "title": title[:200], "body": body[:500], "read": False})
        _save("events.json", events[-200:])
    if feature_settings().get("notify_termux") and CTX.which("termux-notification"):
        try:
            CTX.run_cmd(["termux-notification", "--title", f"PkgDash: {title}"[:80],
                         "--content", body[:200] or title[:200]], timeout=10)
        except Exception:
            pass


def list_events() -> Dict[str, Any]:
    events = _load("events.json", [])
    if not isinstance(events, list):
        events = []
    return {"events": list(reversed(events[-100:])),
            "unread": sum(1 for e in events if not e.get("read"))}


def mark_events_read() -> Dict[str, Any]:
    with _events_lock:
        events = _load("events.json", [])
        if isinstance(events, list):
            for e in events:
                e["read"] = True
            _save("events.json", events)
    return {"ok": True, "unread": 0}


# ---------------------------------------------------------------------------
# Installations-Verlauf (Feature 1)
# ---------------------------------------------------------------------------

_history_lock = threading.Lock()


def record_history(mgr: str, name: str, action: str, ok: bool, message: str = "") -> None:
    if action not in ("install", "remove", "update"):
        return
    with _history_lock:
        hist = _load("history.json", [])
        if not isinstance(hist, list):
            hist = []
        hist.append({"ts": _now(), "time": _ts(), "mgr": mgr, "name": name,
                     "action": action, "ok": bool(ok),
                     "message": (message or "")[:200]})
        _save("history.json", hist[-500:])


def list_history(limit: int = 100) -> Dict[str, Any]:
    hist = _load("history.json", [])
    if not isinstance(hist, list):
        hist = []
    return {"history": list(reversed(hist[-limit:]))}


# ---------------------------------------------------------------------------
# Paket-Sets (Feature 2)
# ---------------------------------------------------------------------------

DEFAULT_SETS = [
    {"name": "Webserver", "mgr": "pkg", "packages": ["nginx", "php", "mariadb"],
     "beschreibung": "nginx + PHP + MariaDB"},
    {"name": "Python-Entwicklung", "mgr": "pkg", "packages": ["python", "git"],
     "beschreibung": "Python und Git"},
    {"name": "Netzwerk-Tools", "mgr": "pkg",
     "packages": ["nmap", "iproute2", "dnsutils"],
     "beschreibung": "nmap, ip-Tools, DNS-Tools"},
    {"name": "Medien", "mgr": "pkg", "packages": ["ffmpeg", "imagemagick"],
     "beschreibung": "ffmpeg und ImageMagick"},
    {"name": "Editoren", "mgr": "pkg", "packages": ["vim", "nano"],
     "beschreibung": "vim und nano"},
]


def _custom_sets() -> List[Dict[str, Any]]:
    sets = _load("sets.json", [])
    return sets if isinstance(sets, list) else []


def list_sets() -> Dict[str, Any]:
    out = []
    for s in DEFAULT_SETS:
        out.append({**s, "custom": False})
    for s in _custom_sets():
        if isinstance(s, dict) and s.get("name"):
            out.append({"name": s["name"], "mgr": s.get("mgr", "pkg"),
                        "packages": s.get("packages") or [],
                        "beschreibung": s.get("beschreibung", ""), "custom": True})
    return {"sets": out}


def save_set(name: str, mgr: str, packages: List[str]) -> Dict[str, Any]:
    name = (name or "").strip()[:60]
    if not name:
        return {"ok": False, "message": "Name fehlt"}
    if mgr not in CTX.MANAGERS:
        return {"ok": False, "message": "Unbekannter Manager"}
    pkgs = []
    for p in packages or []:
        p = str(p).strip()
        if p and CTX.valid_pkg_name(p) and p not in pkgs:
            pkgs.append(p)
    if not pkgs:
        return {"ok": False, "message": "Keine gültigen Pakete angegeben"}
    sets = [s for s in _custom_sets() if s.get("name") != name]
    sets.append({"name": name, "mgr": mgr, "packages": pkgs[:50]})
    _save("sets.json", sets)
    return {"ok": True, "message": f"Set „{name}“ gespeichert ({len(pkgs)} Pakete)."}


def delete_set(name: str) -> Dict[str, Any]:
    sets = [s for s in _custom_sets() if s.get("name") != name]
    _save("sets.json", sets)
    return {"ok": True, "message": f"Set „{name}“ gelöscht."}


def install_set(name: str) -> Dict[str, Any]:
    """Set installieren; fehlende/fehlerhafte Pakete werden übersprungen."""
    s = next((x for x in list_sets()["sets"] if x["name"] == name), None)
    if not s:
        return {"ok": False, "message": "Set nicht gefunden"}
    mgr = s.get("mgr", "pkg")
    lines, ok_count, skipped = [], 0, []
    for pkg in s.get("packages") or []:
        r = CTX.pkg_action(mgr, pkg, "install")
        if r.get("ok"):
            ok_count += 1
            lines.append(f"{pkg}: OK")
        else:
            skipped.append(pkg)
            lines.append(f"{pkg}: übersprungen ({(r.get('message') or 'Fehler')[:80]})")
    msg = f"Set „{name}“: {ok_count}/{len(s.get('packages') or [])} installiert"
    if skipped:
        msg += f"\nÜbersprungen: {', '.join(skipped)}"
    return {"ok": ok_count > 0, "message": msg + "\n\n" + "\n".join(lines),
            "installed": ok_count, "skipped": skipped}


# ---------------------------------------------------------------------------
# Katalog-Extras: Bewertungen, zuletzt angesehen, Empfehlungen (Feature 4)
# ---------------------------------------------------------------------------

def get_ratings() -> Dict[str, Any]:
    data = _load("ratings.json", {})
    return {"ratings": data if isinstance(data, dict) else {}}


def set_rating(name: str, stars: int) -> Dict[str, Any]:
    if not CTX.valid_pkg_name(name):
        return {"ok": False, "message": "Ungültiger Paketname"}
    try:
        stars = int(stars)
    except Exception:
        return {"ok": False, "message": "Ungültige Bewertung"}
    if stars < 0 or stars > 5:
        return {"ok": False, "message": "Bewertung muss 0–5 Sterne sein"}
    data = _load("ratings.json", {})
    if not isinstance(data, dict):
        data = {}
    if stars == 0:
        data.pop(name, None)
    else:
        data[name] = stars
    _save("ratings.json", data)
    return {"ok": True, "ratings": data}


def record_recent(name: str) -> Dict[str, Any]:
    if not CTX.valid_pkg_name(name):
        return {"ok": False}
    recent = _load("recent.json", [])
    if not isinstance(recent, list):
        recent = []
    recent = [n for n in recent if n != name]
    recent.insert(0, name)
    _save("recent.json", recent[:20])
    return {"ok": True, "recent": recent[:20]}


def katalog_extras() -> Dict[str, Any]:
    recent = _load("recent.json", [])
    empfohlen: List[str] = []
    # Empfehlungen aus katalog.json (neben pkgdash.py) lesen
    katalog_file = Path(__file__).resolve().parent / "katalog.json"
    try:
        raw = json.loads(katalog_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            empfohlen = [str(x) for x in raw.get("empfohlen") or []
                         if CTX.valid_pkg_name(str(x))][:30]
    except Exception:
        pass
    return {"recent": recent if isinstance(recent, list) else [],
            "empfohlen": empfohlen,
            "ratings": get_ratings()["ratings"]}


def katalog_image_url(name: str) -> Optional[str]:
    """Bild-URL nur, wenn der Katalog-Eintrag eine liefert (nichts erfunden)."""
    katalog_file = Path(__file__).resolve().parent / "katalog.json"
    try:
        raw = json.loads(katalog_file.read_text(encoding="utf-8"))
        items = raw.get("packages") if isinstance(raw, dict) else []
        for it in items or []:
            if isinstance(it, dict) and it.get("name") == name:
                url = str(it.get("image") or "")
                if url.startswith("https://"):
                    return url
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Speicherfresser (Feature 3)
# ---------------------------------------------------------------------------

def _dir_size(path: Path, deadline: float, max_depth: int = 3) -> int:
    total = 0
    stack = [(path, 0)]
    while stack:
        if time.time() > deadline:
            break
        current, depth = stack.pop()
        try:
            for child in current.iterdir():
                try:
                    if child.is_symlink():
                        continue
                    if child.is_dir():
                        if depth < max_depth:
                            stack.append((child, depth + 1))
                    else:
                        total += child.stat().st_size
                except Exception:
                    continue
        except Exception:
            continue
    return total


def storage_info() -> Dict[str, Any]:
    deadline = time.time() + 8
    dirs = []
    try:
        for child in sorted(_home().iterdir()):
            if time.time() > deadline:
                break
            try:
                if child.is_dir() and not child.is_symlink():
                    size = _dir_size(child, deadline)
                    dirs.append({"path": str(child), "name": child.name,
                                 "size_mb": round(size / 1024 / 1024, 2),
                                 "size": size})
            except Exception:
                continue
    except Exception:
        pass
    dirs.sort(key=lambda d: d["size"], reverse=True)
    # apt-Cache
    cache_dirs = [CTX.PREFIX / "var" / "cache" / "apt" / "archives",
                  _home() / ".cache" / "pip"]
    caches = []
    for cd in cache_dirs:
        if cd.exists():
            size = _dir_size(cd, time.time() + 4, max_depth=2)
            caches.append({"path": str(cd),
                           "size_mb": round(size / 1024 / 1024, 2)})
    return {"ok": True,
            "largest_packages": CTX.system_largest_packages(20).get("packages", []),
            "largest_dirs": dirs[:20],
            "caches": caches}


# ---------------------------------------------------------------------------
# Prozesse mit Summen (Feature 6, Liste/Kill existieren im Hauptmodul)
# ---------------------------------------------------------------------------

def processes_with_totals(q: str = "") -> Dict[str, Any]:
    data = CTX.system_processes(q)
    procs = data.get("processes", [])
    total_cpu = 0.0
    total_mem = 0.0
    my_uid = os.getuid() if hasattr(os, "getuid") else None
    for p in procs:
        try:
            total_cpu += float(str(p.get("cpu", "0")).replace(",", "."))
        except Exception:
            pass
        try:
            total_mem += float(str(p.get("mem", "0")).replace(",", "."))
        except Exception:
            pass
        p["own"] = True
        if my_uid is not None:
            try:
                p["own"] = Path(f"/proc/{p['pid']}").stat().st_uid == my_uid
            except Exception:
                p["own"] = False
    data["total_cpu"] = round(total_cpu, 1)
    data["total_mem"] = round(total_mem, 1)
    data["count"] = len(procs)
    return data


# ---------------------------------------------------------------------------
# Netzwerk (Feature 7)
# ---------------------------------------------------------------------------

def _open_ports() -> List[Dict[str, Any]]:
    ports = []
    seen = set()
    for fname, proto in (("/proc/net/tcp", "tcp"), ("/proc/net/tcp6", "tcp6")):
        try:
            lines = Path(fname).read_text().splitlines()[1:]
        except Exception:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 4 or parts[3] != "0A":  # 0A = LISTEN
                continue
            try:
                port = int(parts[1].rsplit(":", 1)[1], 16)
            except Exception:
                continue
            if (proto, port) in seen:
                continue
            seen.add((proto, port))
            ports.append({"port": port, "proto": proto})
    ports.sort(key=lambda p: p["port"])
    return ports[:100]


def network_info() -> Dict[str, Any]:
    info = CTX.system_info()
    result: Dict[str, Any] = {
        "ips": info.get("ips", []),
        "hostname": socket.gethostname(),
        "ports": _open_ports(),
        "wifi": None,
        "wifi_hint": None,
    }
    if CTX.which("termux-wifi-connectioninfo"):
        rc, out, _err = CTX.run_cmd(["termux-wifi-connectioninfo"], timeout=10)
        if rc == 0 and out.strip():
            try:
                result["wifi"] = json.loads(out)
            except Exception:
                result["wifi"] = {"raw": out.strip()[:300]}
        else:
            result["wifi_hint"] = "Termux:API nicht erreichbar (App installiert?)"
    else:
        result["wifi_hint"] = "WLAN-Info braucht Termux:API: pkg install termux-api"
    return result


def speedtest() -> Dict[str, Any]:
    url = feature_settings().get("speedtest_url") or ""
    if not url.startswith("https://"):
        return {"ok": False, "message": "Keine gültige Speedtest-URL (https) in den Einstellungen."}
    limit = 10 * 1024 * 1024
    start = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"PkgDash/{CTX.VERSION}"})
        downloaded = 0
        with urllib.request.urlopen(req, timeout=30) as resp:
            while downloaded < limit:
                chunk = resp.read(min(65536, limit - downloaded))
                if not chunk:
                    break
                downloaded += len(chunk)
        elapsed = max(time.time() - start, 0.001)
        mbps = downloaded * 8 / elapsed / 1_000_000
        return {"ok": True, "bytes": downloaded, "seconds": round(elapsed, 2),
                "mbps": round(mbps, 2),
                "message": f"Download: {mbps:.2f} Mbit/s "
                           f"({downloaded / 1024 / 1024:.2f} MB in {elapsed:.2f} s)"}
    except Exception as e:
        return {"ok": False, "message": f"Speedtest fehlgeschlagen: {e}"}


# ---------------------------------------------------------------------------
# Termux:API-Steuerung (Feature 8) + Sprache (Feature 19)
# ---------------------------------------------------------------------------

TERMUX_API_HINT = ("Termux:API ist nicht installiert.\n"
                   "Installation: pkg install termux-api\n"
                   "Außerdem die App „Termux:API“ aus F-Droid installieren.")


def termux_api_status() -> Dict[str, Any]:
    tools = ["termux-torch", "termux-vibrate", "termux-notification",
             "termux-clipboard-get", "termux-clipboard-set",
             "termux-battery-status", "termux-speech-to-text",
             "termux-wifi-connectioninfo"]
    found = {t: bool(CTX.which(t)) for t in tools}
    return {"available": any(found.values()), "tools": found,
            "hint": None if any(found.values()) else TERMUX_API_HINT}


def _termux_cmd(args: List[str], timeout: int = 15) -> Dict[str, Any]:
    if not CTX.which(args[0]):
        return {"ok": False, "message": TERMUX_API_HINT}
    rc, out, err = CTX.run_cmd(args, timeout=timeout)
    if rc != 0:
        return {"ok": False,
                "message": (err or out or "Fehler").strip()[:300]}
    return {"ok": True, "output": out.strip()[:2000]}


def torch(on: bool) -> Dict[str, Any]:
    r = _termux_cmd(["termux-torch", "on" if on else "off"])
    if r.get("ok"):
        r["message"] = "Taschenlampe " + ("an" if on else "aus")
    return r


def vibrate(ms: int) -> Dict[str, Any]:
    try:
        ms = min(5000, max(10, int(ms)))
    except Exception:
        ms = 300
    r = _termux_cmd(["termux-vibrate", "-d", str(ms)])
    if r.get("ok"):
        r["message"] = f"Vibriert ({ms} ms)"
    return r


def notify_phone(title: str, body: str) -> Dict[str, Any]:
    title = (title or "PkgDash")[:80]
    body = (body or "")[:300]
    r = _termux_cmd(["termux-notification", "--title", title,
                     "--content", body or title])
    if r.get("ok"):
        r["message"] = "Benachrichtigung ans Handy gesendet"
    return r


def clipboard_get() -> Dict[str, Any]:
    r = _termux_cmd(["termux-clipboard-get"])
    if r.get("ok"):
        r["text"] = r.pop("output", "")
    return r


def clipboard_set(text: str) -> Dict[str, Any]:
    text = (text or "")[:10000]
    if not CTX.which("termux-clipboard-set"):
        return {"ok": False, "message": TERMUX_API_HINT}
    try:
        proc = subprocess.run(["termux-clipboard-set"], input=text, text=True,
                              capture_output=True, timeout=10, cwd=str(_home()))
        if proc.returncode != 0:
            return {"ok": False, "message": (proc.stderr or "Fehler")[:300]}
        return {"ok": True, "message": "Zwischenablage gesetzt"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def speech_to_text() -> Dict[str, Any]:
    r = _termux_cmd(["termux-speech-to-text"], timeout=35)
    if r.get("ok"):
        r["text"] = r.pop("output", "")
    return r


# ---------------------------------------------------------------------------
# Akku-Verlauf (Feature 5)
# ---------------------------------------------------------------------------

_battery_warned = False


def battery_status() -> Optional[Dict[str, Any]]:
    if not CTX.which("termux-battery-status"):
        return None
    rc, out, _err = CTX.run_cmd(["termux-battery-status"], timeout=10)
    if rc != 0 or not out.strip():
        return None
    try:
        return json.loads(out)
    except Exception:
        return None


def log_battery() -> None:
    global _battery_warned
    bat = battery_status()
    if not bat or bat.get("percentage") is None:
        return
    entry = {"ts": _now(), "percentage": bat.get("percentage"),
             "status": bat.get("status", ""),
             "temperature": bat.get("temperature")}
    path = _data() / "battery.jsonl"
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        # Datei begrenzen (letzte 2000 Einträge)
        lines = path.read_text(encoding="utf-8").splitlines()
        if len(lines) > 2000:
            path.write_text("\n".join(lines[-2000:]) + "\n", encoding="utf-8")
    except Exception:
        pass
    warn_at = feature_settings().get("battery_warn_percent", 20)
    pct = bat.get("percentage")
    charging = str(bat.get("status", "")).upper() in ("CHARGING", "FULL")
    if pct is not None and pct <= warn_at and not charging and not _battery_warned:
        _battery_warned = True
        add_event("akku", f"Akku niedrig: {pct} %",
                  f"Warnschwelle {warn_at} % unterschritten.")
    elif pct is not None and (pct > warn_at + 5 or charging):
        _battery_warned = False


def battery_history(limit: int = 200) -> Dict[str, Any]:
    path = _data() / "battery.jsonl"
    entries = []
    if path.exists():
        try:
            for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
                try:
                    entries.append(json.loads(line))
                except Exception:
                    continue
        except Exception:
            pass
    return {"available": CTX.which("termux-battery-status") is not None,
            "current": battery_status(),
            "history": entries,
            "warn_percent": feature_settings().get("battery_warn_percent", 20),
            "hint": None if CTX.which("termux-battery-status") else TERMUX_API_HINT}


# ---------------------------------------------------------------------------
# Dienst-Autostart per Termux:Boot (Feature 9)
# ---------------------------------------------------------------------------

BOOT_SCRIPT_NAME = "pkgdash-services.sh"
# Startbefehle je Dienst (wie im Server-Modul des Hauptprogramms)
_SERVICE_START_CMDS = {
    "nginx": "nginx",
    "php-fpm": "php-fpm",
    "mariadb": "mysqld_safe --user=$(whoami) >/dev/null 2>&1 &",
    "sshd": "sshd",
}


def autostart_status() -> Dict[str, Any]:
    boot_dir = _home() / ".termux" / "boot"
    script = boot_dir / BOOT_SCRIPT_NAME
    services = []
    for svc in CTX.all_service_status():
        services.append({**svc, "autostart": svc["id"] in
                         (feature_settings().get("autostart_services") or [])})
    return {"ok": True, "script_exists": script.exists(),
            "script_path": str(script),
            "selected": feature_settings().get("autostart_services") or [],
            "services": services,
            "hint": ("Braucht die App „Termux:Boot“ aus F-Droid; das Skript "
                     "läuft dann beim Handy-Start automatisch.")}


def autostart_save(service_ids: List[str], include_pkgdash: bool = False) -> Dict[str, Any]:
    valid = [sid for sid in (service_ids or []) if sid in _SERVICE_START_CMDS]
    settings = feature_settings()
    settings["autostart_services"] = valid
    save_feature_settings(settings)
    boot_dir = _home() / ".termux" / "boot"
    script = boot_dir / BOOT_SCRIPT_NAME
    if not valid and not include_pkgdash:
        try:
            if script.exists():
                script.unlink()
        except Exception as e:
            return {"ok": False, "message": str(e)}
        return {"ok": True, "message": "Autostart entfernt (keine Dienste gewählt)."}
    lines = ["#!/data/data/com.termux/files/usr/bin/bash",
             "# PkgDash Dienst-Autostart (Termux:Boot)",
             "termux-wake-lock 2>/dev/null"]
    for sid in valid:
        lines.append(_SERVICE_START_CMDS[sid])
    if include_pkgdash:
        here = Path(__file__).resolve().parent
        lines.append(f"cd {here} && nohup python pkgdash.py --terminal "
                     f"> ~/pkgdash.log 2>&1 &")
    try:
        boot_dir.mkdir(parents=True, exist_ok=True)
        script.write_text("\n".join(lines) + "\n", encoding="utf-8")
        script.chmod(0o700)
    except Exception as e:
        return {"ok": False, "message": str(e)}
    return {"ok": True,
            "message": f"Autostart-Skript geschrieben: {script}\n"
                       "Termux:Boot-App muss installiert sein."}


# ---------------------------------------------------------------------------
# Webseiten-Verwaltung + QR + SSL (Features 10 + 12)
# ---------------------------------------------------------------------------

_sites: Dict[str, Dict[str, Any]] = {}
_sites_lock = threading.Lock()


def _websites() -> List[Dict[str, Any]]:
    data = _load("websites.json", [])
    return data if isinstance(data, list) else []


def _save_websites(sites: List[Dict[str, Any]]) -> None:
    _save("websites.json", sites)


def _site_url(site: Dict[str, Any]) -> str:
    scheme = "https" if site.get("https") else "http"
    return f"{scheme}://127.0.0.1:{site['port']}/"


def list_websites() -> Dict[str, Any]:
    out = []
    for site in _websites():
        running = site["id"] in _sites
        out.append({**site, "running": running, "url": _site_url(site),
                    "cert_exists": _cert_paths(site["id"])[0].exists()})
    return {"websites": out,
            "openssl": CTX.which("openssl") is not None,
            "openssl_hint": None if CTX.which("openssl")
            else "Für HTTPS: pkg install openssl"}


def _port_free(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


def create_website(name: str, folder: str, port: int, https: bool = False) -> Dict[str, Any]:
    name = (name or "").strip()[:60]
    if not name:
        return {"ok": False, "message": "Name fehlt"}
    try:
        port = int(port)
    except Exception:
        return {"ok": False, "message": "Ungültiger Port"}
    if not (1024 <= port <= 65535):
        return {"ok": False, "message": "Port muss 1024–65535 sein"}
    rp, err = CTX._safe_path(folder or "", must_exist=True)
    if err or not rp or not rp.is_dir():
        return {"ok": False, "message": err or "Ordner existiert nicht"}
    sites = _websites()
    if any(s.get("port") == port for s in sites):
        return {"ok": False, "message": f"Port {port} ist schon einer Seite zugeordnet"}
    if not _port_free(port):
        return {"ok": False, "message": f"Port {port} ist belegt"}
    site = {"id": secrets.token_hex(6), "name": name, "folder": str(rp),
            "port": port, "https": bool(https)}
    sites.append(site)
    _save_websites(sites)
    return {"ok": True, "message": f"Seite „{name}“ angelegt ({_site_url(site)}).",
            "website": site}


def delete_website(site_id: str) -> Dict[str, Any]:
    stop_website(site_id)
    sites = [s for s in _websites() if s.get("id") != site_id]
    _save_websites(sites)
    return {"ok": True, "message": "Seite gelöscht."}


def _cert_paths(site_id: str) -> Tuple[Path, Path]:
    cert_dir = _data() / "certs"
    return cert_dir / f"{site_id}.crt", cert_dir / f"{site_id}.key"


def create_certificate(site_id: str) -> Dict[str, Any]:
    if not CTX.which("openssl"):
        return {"ok": False, "message": "openssl fehlt. Installation: pkg install openssl"}
    crt, key = _cert_paths(site_id)
    crt.parent.mkdir(parents=True, exist_ok=True)
    base = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-days", "365", "-keyout", str(key), "-out", str(crt),
            "-subj", "/CN=localhost"]
    rc, out, err = CTX.run_cmd(
        base + ["-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"], timeout=60)
    if rc != 0:  # älteres openssl ohne -addext
        rc, out, err = CTX.run_cmd(base, timeout=60)
    if rc != 0:
        return {"ok": False, "message": f"Zertifikat fehlgeschlagen: {(err or out)[:300]}"}
    try:
        key.chmod(0o600)
    except Exception:
        pass
    return {"ok": True,
            "message": "Selbstsigniertes Zertifikat erzeugt. Der Browser wird "
                       "eine Warnung zeigen (normal bei selbstsigniert) – "
                       "Ausnahme bestätigen."}


def start_website(site_id: str) -> Dict[str, Any]:
    site = next((s for s in _websites() if s.get("id") == site_id), None)
    if not site:
        return {"ok": False, "message": "Seite nicht gefunden"}
    with _sites_lock:
        if site_id in _sites:
            return {"ok": True, "message": "Seite läuft bereits.", "url": _site_url(site)}
    rp, err = CTX._safe_path(site["folder"], must_exist=True)
    if err or not rp:
        return {"ok": False, "message": err or "Ordner fehlt"}
    if not _port_free(site["port"]):
        return {"ok": False, "message": f"Port {site['port']} ist belegt"}
    log_dir = _data() / "websites"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{site_id}.log"
    folder = str(rp)

    class SiteHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=folder, **kwargs)

        def log_message(self, fmt, *args):
            try:
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
            except Exception:
                pass

    try:
        server = ThreadingHTTPServer(("127.0.0.1", site["port"]), SiteHandler)
    except OSError as e:
        return {"ok": False, "message": f"Start fehlgeschlagen: {e}"}
    if site.get("https"):
        crt, key = _cert_paths(site_id)
        if not crt.exists() or not key.exists():
            server.server_close()
            return {"ok": False,
                    "message": "Kein Zertifikat. Erst „Zertifikat erzeugen“ klicken."}
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(str(crt), str(key))
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
        except Exception as e:
            server.server_close()
            return {"ok": False, "message": f"HTTPS fehlgeschlagen: {e}"}
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    with _sites_lock:
        _sites[site_id] = {"server": server, "thread": thread}
    return {"ok": True, "message": f"Seite läuft: {_site_url(site)}",
            "url": _site_url(site)}


def stop_website(site_id: str) -> Dict[str, Any]:
    with _sites_lock:
        entry = _sites.pop(site_id, None)
    if entry:
        try:
            entry["server"].shutdown()
            entry["server"].server_close()
        except Exception:
            pass
        return {"ok": True, "message": "Seite gestoppt."}
    return {"ok": True, "message": "Seite lief nicht."}


def website_log(site_id: str, lines: int = 80) -> Dict[str, Any]:
    if not re.fullmatch(r"[a-f0-9]{6,32}", site_id or ""):
        return {"ok": False, "message": "Ungültige ID"}
    return {"ok": True, "log": CTX.read_tail(_data() / "websites" / f"{site_id}.log", lines)}


def qr_svg_for(text: str) -> Tuple[Optional[str], Optional[str]]:
    if pkgdash_qr is None:
        return None, "pkgdash_qr.py fehlt"
    text = (text or "").strip()
    if not text or len(text.encode("utf-8")) > 213:
        return None, "Text leer oder zu lang (max. 213 Bytes)"
    try:
        return pkgdash_qr.qr_svg(text), None
    except Exception as e:
        return None, str(e)


# ---------------------------------------------------------------------------
# Datenbank-Browser MariaDB/MySQL (Feature 11, nur lesend)
# ---------------------------------------------------------------------------

_IDENT_RE = re.compile(r"^[A-Za-z0-9_$-]+$")
_FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|replace|grant|"
    r"revoke|call|load|outfile|dumpfile|set|use|lock|unlock|rename|"
    r"analyze|optimize|repair|flush|kill|shutdown|into)\b", re.IGNORECASE)


def validate_select(sql: str) -> Tuple[Optional[str], Optional[str]]:
    """Nur eine einzelne SELECT/SHOW/DESCRIBE/EXPLAIN-Anweisung erlauben."""
    q = (sql or "").strip()
    if not q:
        return None, "Leere Abfrage"
    if len(q) > 4000:
        return None, "Abfrage zu lang"
    if "--" in q or "/*" in q or "#" in q:
        return None, "Kommentare sind nicht erlaubt"
    q = q.rstrip(";").strip()
    if ";" in q:
        return None, "Nur eine Anweisung erlaubt"
    first = q.split(None, 1)[0].upper()
    if first not in ("SELECT", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"):
        return None, "Nur SELECT, SHOW und DESCRIBE sind erlaubt (nur lesend)."
    if _FORBIDDEN_SQL.search(q):
        return None, "Diese Anweisung ist nicht erlaubt (nur lesend)."
    if first == "SELECT" and not re.search(r"\blimit\b", q, re.IGNORECASE):
        q += " LIMIT 200"
    return q, None


def _mysql_client() -> Optional[str]:
    return CTX.which("mysql") or CTX.which("mariadb")


def db_status() -> Dict[str, Any]:
    client = _mysql_client()
    s = feature_settings()
    return {"client": bool(client),
            "hint": None if client else
            "MariaDB-Client fehlt. Installation: pkg install mariadb",
            "host": s.get("db_host"), "port": s.get("db_port"),
            "user": s.get("db_user"), "pass_set": bool(s.get("db_pass"))}


def _db_query(sql: str) -> Dict[str, Any]:
    client = _mysql_client()
    if not client:
        return {"ok": False,
                "message": "MariaDB-Client fehlt. Installation: pkg install mariadb"}
    s = feature_settings()
    if not s.get("db_user"):
        return {"ok": False,
                "message": "Kein Datenbank-Benutzer in den Einstellungen hinterlegt."}
    env = os.environ.copy()
    if s.get("db_pass"):
        env["MYSQL_PWD"] = s["db_pass"]  # nicht in der Prozessliste sichtbar
    args = [client, "--batch", "--raw",
            f"--host={s.get('db_host') or '127.0.0.1'}",
            f"--port={int(s.get('db_port') or 3306)}",
            f"--user={s['db_user']}", "--execute", sql]
    rc, out, err = CTX.run_cmd(args, timeout=20, env=env)
    if rc != 0:
        return {"ok": False, "message": (err or out or "Datenbankfehler").strip()[:500]}
    lines = out.splitlines()
    if not lines:
        return {"ok": True, "columns": [], "rows": []}
    columns = lines[0].split("\t")
    rows = [line.split("\t") for line in lines[1:501]]
    return {"ok": True, "columns": columns, "rows": rows,
            "truncated": len(lines) - 1 > 500}


def db_databases() -> Dict[str, Any]:
    return _db_query("SHOW DATABASES")


def db_tables(database: str) -> Dict[str, Any]:
    if not _IDENT_RE.fullmatch(database or ""):
        return {"ok": False, "message": "Ungültiger Datenbankname"}
    return _db_query(f"SHOW TABLES FROM `{database}`")


def db_table_rows(database: str, table: str, page: int = 1,
                  per_page: int = 50) -> Dict[str, Any]:
    if not _IDENT_RE.fullmatch(database or "") or not _IDENT_RE.fullmatch(table or ""):
        return {"ok": False, "message": "Ungültiger Name"}
    try:
        page = max(1, int(page))
        per_page = min(200, max(1, int(per_page)))
    except Exception:
        page, per_page = 1, 50
    offset = (page - 1) * per_page
    return _db_query(
        f"SELECT * FROM `{database}`.`{table}` LIMIT {per_page} OFFSET {offset}")


def db_custom_query(sql: str) -> Dict[str, Any]:
    q, err = validate_select(sql)
    if err:
        return {"ok": False, "message": err}
    return _db_query(q)


# ---------------------------------------------------------------------------
# Datei-Editor (Feature 13, Backend; Highlighting macht die UI)
# ---------------------------------------------------------------------------

EDITOR_MAX_BYTES = 500_000


def editor_open(path: str) -> Dict[str, Any]:
    rp, err = CTX._safe_path(path, must_exist=True)
    if err or not rp or not rp.is_file():
        return {"ok": False, "message": err or "Keine Datei"}
    try:
        data = rp.read_bytes()
    except Exception as e:
        return {"ok": False, "message": str(e)}
    if len(data) > EDITOR_MAX_BYTES:
        return {"ok": False,
                "message": f"Datei zu groß für den Editor (>{EDITOR_MAX_BYTES} Bytes)"}
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return {"ok": False, "message": "Binärdatei – im Editor nicht bearbeitbar"}
    return {"ok": True, "path": str(rp), "content": text,
            "size": len(data)}


def editor_save(path: str, content: str) -> Dict[str, Any]:
    if content is None or len(content.encode("utf-8")) > EDITOR_MAX_BYTES:
        return {"ok": False, "message": "Inhalt zu groß"}
    rp, err = CTX._safe_path(path)
    if err or not rp:
        return {"ok": False, "message": err or "Ungültiger Pfad"}
    if rp.exists() and rp.is_dir():
        return {"ok": False, "message": "Pfad ist ein Verzeichnis"}
    backup = CTX.backup_file(rp) if rp.exists() else None
    try:
        rp.parent.mkdir(parents=True, exist_ok=True)
        if not CTX._path_allowed(rp.parent.resolve()):
            return {"ok": False, "message": "Elternverzeichnis nicht erlaubt"}
        rp.write_text(content, encoding="utf-8")
    except Exception as e:
        return {"ok": False, "message": str(e)}
    msg = f"Gespeichert: {rp}"
    if backup:
        msg += f"\nSicherung der alten Version: {backup.name}"
    return {"ok": True, "message": msg, "backup": str(backup) if backup else None}


# ---------------------------------------------------------------------------
# Backup remote per SFTP/SCP (Feature 14)
# ---------------------------------------------------------------------------

def backup_remote_upload(name: str) -> Dict[str, Any]:
    safe = Path(name or "").name
    path = CTX.BACKUP_DIR / safe
    if not safe or not path.exists():
        return {"ok": False, "message": "Backup nicht gefunden"}
    target = feature_settings().get("sftp_target") or ""
    if not target:
        return {"ok": False,
                "message": "Kein SFTP-Ziel in den Einstellungen (benutzer@server:/pfad)."}
    scp = CTX.which("scp")
    if not scp:
        return {"ok": False,
                "message": "scp fehlt. Installation: pkg install openssh"}
    port = int(feature_settings().get("sftp_port") or 22)
    dest = target if target.endswith("/") or ":" not in target else target + "/"
    args = [scp, "-P", str(port), "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=15", str(path), dest]
    rc, out, err = CTX.run_cmd(args, timeout=300)
    if rc != 0:
        return {"ok": False,
                "message": f"Upload fehlgeschlagen: {(err or out).strip()[:400]}\n"
                           "SSH-Key-Auth nötig (kein Passwort-Login)."}
    add_event("backup", "Backup hochgeladen", f"{safe} → {target}")
    return {"ok": True, "message": f"{safe} nach {target} hochgeladen."}


def backup_history() -> Dict[str, Any]:
    items = []
    for b in CTX.backup_list().get("backups", []):
        items.append({**b, "time": _ts(b.get("mtime"))})
    return {"backups": items,
            "sftp_target": feature_settings().get("sftp_target") or "",
            "scp": CTX.which("scp") is not None,
            "hint": None if CTX.which("scp")
            else "Für Remote-Backup: pkg install openssh"}


# ---------------------------------------------------------------------------
# Freigabe-Links (Feature 15) – einziger unauthentifizierter Endpunkt
# ---------------------------------------------------------------------------

_shares_lock = threading.Lock()


def _shares() -> List[Dict[str, Any]]:
    data = _load("shares.json", [])
    return data if isinstance(data, list) else []


def create_share(path: str, hours: float = 24) -> Dict[str, Any]:
    rp, err = CTX._safe_path(path, must_exist=True)
    if err or not rp or not rp.is_file():
        return {"ok": False, "message": err or "Keine Datei"}
    try:
        hours = min(24 * 30, max(0.05, float(hours)))
    except Exception:
        hours = 24
    token = secrets.token_urlsafe(32)
    entry = {"id": secrets.token_hex(6), "path": str(rp), "name": rp.name,
             "token_hash": hashlib.sha256(token.encode()).hexdigest(),
             "created": _now(), "expires": _now() + int(hours * 3600),
             "downloads": 0}
    with _shares_lock:
        shares = [s for s in _shares() if s.get("expires", 0) > _now()]
        shares.append(entry)
        _save("shares.json", shares)
    return {"ok": True, "id": entry["id"], "token": token,
            "url": f"/share/{token}", "expires": _ts(entry["expires"]),
            "message": f"Freigabe für {rp.name} erstellt, gültig bis "
                       f"{_ts(entry['expires'])}. Link nur an Vertrauenspersonen geben."}


def list_shares() -> Dict[str, Any]:
    out = []
    for s in _shares():
        out.append({"id": s["id"], "name": s["name"], "path": s["path"],
                    "created": _ts(s.get("created")),
                    "expires": _ts(s.get("expires")),
                    "expired": s.get("expires", 0) <= _now(),
                    "downloads": s.get("downloads", 0)})
    return {"shares": out}


def revoke_share(share_id: str) -> Dict[str, Any]:
    with _shares_lock:
        shares = [s for s in _shares() if s.get("id") != share_id]
        _save("shares.json", shares)
    return {"ok": True, "message": "Freigabe widerrufen."}


def resolve_share(token: str, count: bool = True) -> Optional[Dict[str, Any]]:
    """Token prüfen (Hash-Vergleich), Ablauf + Jail erneut prüfen."""
    if not token or len(token) > 200:
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    with _shares_lock:
        shares = _shares()
        for s in shares:
            if hmac.compare_digest(s.get("token_hash", ""), digest):
                if s.get("expires", 0) <= _now():
                    return None
                rp, err = CTX._safe_path(s["path"], must_exist=True)
                if err or not rp or not rp.is_file():
                    return None
                if count:
                    s["downloads"] = s.get("downloads", 0) + 1
                    _save("shares.json", shares)
                return {"path": rp, "name": s["name"]}
    return None


# ---------------------------------------------------------------------------
# Benutzer mit Rollen (Feature 18)
# ---------------------------------------------------------------------------

_sessions: Dict[str, Dict[str, Any]] = {}
_sessions_lock = threading.Lock()
_USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{2,40}$")


def _users() -> Dict[str, Any]:
    data = _load("users.json", {})
    return data if isinstance(data, dict) else {}


def _hash_password(password: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex),
        200_000).hex()


def list_users() -> Dict[str, Any]:
    return {"users": [{"name": name, "role": u.get("role", "readonly"),
                       "created": u.get("created", "")}
                      for name, u in sorted(_users().items())]}


def create_user(name: str, password: str, role: str) -> Dict[str, Any]:
    name = (name or "").strip()
    if not _USERNAME_RE.fullmatch(name):
        return {"ok": False, "message": "Benutzername: 2–40 Zeichen (Buchstaben, Zahlen, . _ -)"}
    if role not in ("admin", "readonly"):
        return {"ok": False, "message": "Rolle muss admin oder readonly sein"}
    if not password or len(password) < 8:
        return {"ok": False, "message": "Passwort mindestens 8 Zeichen"}
    users = _users()
    salt = secrets.token_hex(16)
    users[name] = {"role": role, "salt": salt,
                   "hash": _hash_password(password, salt),
                   "created": _ts()}
    _save("users.json", users)
    return {"ok": True, "message": f"Benutzer „{name}“ ({role}) angelegt."}


def delete_user(name: str) -> Dict[str, Any]:
    users = _users()
    if name not in users:
        return {"ok": False, "message": "Benutzer nicht gefunden"}
    del users[name]
    _save("users.json", users)
    with _sessions_lock:
        for token in [t for t, s in _sessions.items() if s.get("user") == name]:
            del _sessions[token]
    return {"ok": True, "message": f"Benutzer „{name}“ gelöscht."}


def verify_user(name: str, password: str) -> Optional[str]:
    """Gibt die Rolle zurück oder None. Zeitkonstanter Vergleich."""
    user = _users().get(name or "")
    if not user or not password:
        # Dummy-Hash gegen Timing-Unterschiede
        _hash_password(password or "x", "00" * 16)
        return None
    candidate = _hash_password(password, user.get("salt", "00" * 16))
    if hmac.compare_digest(candidate, user.get("hash", "")):
        return user.get("role", "readonly")
    return None


def create_session(user: str, role: str) -> str:
    token = secrets.token_urlsafe(32)
    with _sessions_lock:
        _sessions[token] = {"user": user, "role": role,
                            "expires": _now() + 7 * 24 * 3600}
    return token


def session_role(token: str) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    with _sessions_lock:
        sess = _sessions.get(token)
        if not sess:
            return None
        if sess.get("expires", 0) <= _now():
            del _sessions[token]
            return None
        return dict(sess)


def destroy_session(token: str) -> None:
    with _sessions_lock:
        _sessions.pop(token, None)


# ---------------------------------------------------------------------------
# Überwachung: Akku-Log + Dienst-Absturz-Erkennung (Features 5 + 17)
# ---------------------------------------------------------------------------

_monitor_started = False
_service_state: Dict[str, bool] = {}
_intentional_stops: Dict[str, float] = {}


def note_service_action(service_id: str, action: str) -> None:
    if action == "stop":
        _intentional_stops[service_id] = time.time()
    elif action == "start":
        _intentional_stops.pop(service_id, None)
        _service_state[service_id] = True


def _monitor_loop() -> None:
    first = True
    while True:
        try:
            log_battery()
        except Exception:
            pass
        try:
            for svc in CTX.all_service_status():
                sid, running = svc["id"], bool(svc.get("running"))
                was = _service_state.get(sid)
                if (not first and was and not running
                        and time.time() - _intentional_stops.get(sid, 0) > 120):
                    add_event("dienst", f"Dienst abgestürzt: {svc.get('label', sid)}",
                              "Der Dienst lief und ist jetzt gestoppt.")
                _service_state[sid] = running
            first = False
        except Exception:
            pass
        time.sleep(60)


def start_monitor() -> None:
    global _monitor_started
    if _monitor_started:
        return
    _monitor_started = True
    threading.Thread(target=_monitor_loop, daemon=True).start()


# ---------------------------------------------------------------------------
# Selbst-Update per Klick (Feature 20)
# ---------------------------------------------------------------------------

GITHUB_REPO = "xxspobbixx/Termux-Pkg-Dash"
_UPDATE_HOSTS = {"github.com", "api.github.com",
                 "release-assets.githubusercontent.com",
                 "objects.githubusercontent.com"}
_UPDATE_FILES = {"pkgdash.py", "sources.py", "katalog.json", "README.md",
                 "pkgdash_features.py", "pkgdash_qr.py", "pkgdash_ui.js"}


def _ver_tuple(v: str) -> Tuple[int, ...]:
    parts = [int(x) for x in re.findall(r"\d+", v or "")[:3]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def version_newer(latest: str, current: str) -> bool:
    return _ver_tuple(latest) > _ver_tuple(current)


def _https_get(url: str, limit: int, timeout: int = 30) -> bytes:
    """GET mit Host-Whitelist, Redirects werden einzeln geprüft."""
    for _ in range(6):
        host = urlparse(url).hostname or ""
        if urlparse(url).scheme != "https" or host not in _UPDATE_HOSTS:
            raise ValueError(f"Nicht erlaubter Update-Host: {host}")

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(
            url, headers={"User-Agent": f"PkgDash/{CTX.VERSION}",
                          "Accept": "application/vnd.github+json"})
        try:
            with opener.open(req, timeout=timeout) as resp:
                data = resp.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("Antwort zu groß")
                return data
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                location = e.headers.get("Location") or ""
                if not location:
                    raise
                url = location
                continue
            raise
    raise ValueError("Zu viele Weiterleitungen")


def self_update_check() -> Dict[str, Any]:
    url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    try:
        raw = _https_get(url, 262_144, timeout=15)
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        return {"ok": False, "version": CTX.VERSION,
                "message": f"Update-Prüfung fehlgeschlagen (offline?): {e}"}
    tag = str(data.get("tag_name") or "").lstrip("v")
    if not tag:
        return {"ok": False, "version": CTX.VERSION,
                "message": "Kein Release auf GitHub gefunden."}
    asset = None
    for a in data.get("assets") or []:
        name = str(a.get("name") or "")
        if name.endswith(".zip") and "pkgdash" in name.lower():
            asset = {"name": name,
                     "url": a.get("browser_download_url") or "",
                     "size": a.get("size") or 0}
            break
    newer = version_newer(tag, CTX.VERSION)
    if newer:
        try:
            add_event("update", f"PkgDash-Update verfügbar: v{tag}",
                      f"Installiert ist v{CTX.VERSION}.")
        except Exception:
            pass
    return {"ok": True, "version": CTX.VERSION, "latest": tag,
            "update_available": newer, "asset": asset,
            "html_url": data.get("html_url") or "",
            "message": (f"Update verfügbar: v{tag} (installiert v{CTX.VERSION})."
                        if newer else f"PkgDash ist aktuell (v{CTX.VERSION}).")}


def self_update_install() -> Dict[str, Any]:
    check = self_update_check()
    if not check.get("ok"):
        return check
    if not check.get("update_available"):
        return {"ok": True, "message": check["message"]}
    asset = check.get("asset")
    if not asset or not asset.get("url"):
        return {"ok": False,
                "message": "Kein ZIP-Asset im Release gefunden. Bitte manuell aktualisieren: "
                           + (check.get("html_url") or "")}
    if asset.get("size", 0) > 10 * 1024 * 1024:
        return {"ok": False, "message": "Update-ZIP zu groß (>10 MB), abgebrochen."}
    try:
        raw = _https_get(asset["url"], 10 * 1024 * 1024, timeout=60)
    except Exception as e:
        return {"ok": False, "message": f"Download fehlgeschlagen: {e}"}
    # ZIP prüfen: nur erlaubte Dateien, keine Symlinks, Größenlimits
    tmp = _data() / "update-download.zip"
    try:
        tmp.write_bytes(raw)
        if not zipfile.is_zipfile(tmp):
            return {"ok": False, "message": "Heruntergeladene Datei ist kein ZIP."}
        with zipfile.ZipFile(tmp) as zf:
            infos = zf.infolist()
            if len(infos) > 50 or sum(i.file_size for i in infos) > 20_000_000:
                return {"ok": False, "message": "Update-ZIP zu groß, abgebrochen."}
            files: Dict[str, bytes] = {}
            for info in infos:
                if info.is_dir():
                    continue
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    return {"ok": False, "message": "Symlink im Update-ZIP blockiert."}
                base = Path(info.filename).name
                if base not in _UPDATE_FILES:
                    continue
                if ".." in Path(info.filename).parts:
                    return {"ok": False, "message": "Ungültiger Pfad im Update-ZIP."}
                files[base] = zf.read(info)
        if "pkgdash.py" not in files:
            return {"ok": False, "message": "pkgdash.py fehlt im Update-ZIP."}
        # Aktuelle Dateien sichern, dann ersetzen
        here = Path(__file__).resolve().parent
        backup_dir = _data() / f"update-backup-{time.strftime('%Y%m%d-%H%M%S')}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            current = here / name
            if current.exists():
                shutil.copy2(current, backup_dir / name)
        for name, content in files.items():
            target = here / name
            target.write_bytes(content)
        try:
            add_event("update", f"PkgDash auf v{check['latest']} aktualisiert",
                      "Neustart nötig, damit die neue Version läuft.")
        except Exception:
            pass
        return {"ok": True, "restart_needed": True,
                "message": f"Update auf v{check['latest']} installiert "
                           f"({len(files)} Dateien, Sicherung in {backup_dir.name}).\n"
                           "Bitte PkgDash neu starten (Button unten oder in Termux)."}
    except Exception as e:
        return {"ok": False, "message": f"Update fehlgeschlagen: {e}"}
    finally:
        try:
            tmp.unlink()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# HTTP-Routing (wird von pkgdash.Handler aufgerufen, Auth ist schon geprüft)
# ---------------------------------------------------------------------------

def _admin_only(handler) -> bool:
    if handler._auth_role() != "admin":
        handler._json(403, {"ok": False,
                            "message": "Nur für Admins / Schlüssel-Login."})
        return False
    return True


def handle_get(handler, path: str, qs: Dict[str, list]) -> bool:
    def q(name: str, default: str = "") -> str:
        return (qs.get(name) or [default])[0]

    if path == "/api/f/settings":
        handler._json(200, {"ok": True, "settings": public_feature_settings(),
                            "widgets": widget_config(),
                            "role": handler._auth_role(),
                            "user": handler._auth_user()})
        return True
    if path == "/api/f/events":
        handler._json(200, list_events())
        return True
    if path == "/api/f/history":
        handler._json(200, list_history())
        return True
    if path == "/api/f/sets":
        handler._json(200, list_sets())
        return True
    if path == "/api/f/katalog-extras":
        handler._json(200, katalog_extras())
        return True
    if path == "/api/f/katalog-image":
        return _katalog_image(handler, q("name"))
    if path == "/api/f/storage":
        handler._json(200, storage_info())
        return True
    if path == "/api/f/processes":
        handler._json(200, processes_with_totals(q("q")))
        return True
    if path == "/api/f/network":
        handler._json(200, network_info())
        return True
    if path == "/api/f/termux-api":
        handler._json(200, termux_api_status())
        return True
    if path == "/api/f/clipboard":
        handler._json(200, clipboard_get())
        return True
    if path == "/api/f/battery":
        handler._json(200, battery_history())
        return True
    if path == "/api/f/autostart":
        handler._json(200, autostart_status())
        return True
    if path == "/api/f/websites":
        handler._json(200, list_websites())
        return True
    if path == "/api/f/website-log":
        handler._json(200, website_log(q("id")))
        return True
    if path == "/api/f/qr":
        svg, err = qr_svg_for(q("text"))
        if err:
            handler._json(400, {"ok": False, "message": err})
            return True
        body = svg.encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "image/svg+xml; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler._security_headers()
        handler.end_headers()
        handler.wfile.write(body)
        return True
    if path == "/api/f/db/status":
        handler._json(200, db_status())
        return True
    if path == "/api/f/db/databases":
        handler._json(200, db_databases())
        return True
    if path == "/api/f/db/tables":
        handler._json(200, db_tables(q("db")))
        return True
    if path == "/api/f/db/rows":
        try:
            page = int(q("page", "1"))
        except Exception:
            page = 1
        handler._json(200, db_table_rows(q("db"), q("table"), page))
        return True
    if path == "/api/f/editor/open":
        handler._json(200, editor_open(q("path")))
        return True
    if path == "/api/f/backup-history":
        handler._json(200, backup_history())
        return True
    if path == "/api/f/shares":
        handler._json(200, list_shares())
        return True
    if path == "/api/f/users":
        if _admin_only(handler):
            handler._json(200, list_users())
        return True
    if path == "/api/f/self-update/check":
        handler._json(200, self_update_check())
        return True
    return False


def _katalog_image(handler, name: str) -> bool:
    """Screenshot über eigenen Proxy laden (Auth nötig, nur katalog.json-URLs)."""
    url = katalog_image_url(name)
    if not url:
        handler._json(404, {"ok": False, "message": "Kein Bild hinterlegt"})
        return True
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"PkgDash/{CTX.VERSION}"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            ctype = resp.headers.get_content_type()
            if not ctype.startswith("image/"):
                handler._json(502, {"ok": False, "message": "Kein Bild"})
                return True
            data = resp.read(3 * 1024 * 1024 + 1)
            if len(data) > 3 * 1024 * 1024:
                handler._json(502, {"ok": False, "message": "Bild zu groß"})
                return True
        handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "private, max-age=3600")
        handler._security_headers()
        handler.end_headers()
        handler.wfile.write(data)
    except Exception as e:
        handler._json(502, {"ok": False, "message": f"Bild laden fehlgeschlagen: {e}"})
    return True


def handle_post(handler, path: str, body: Dict[str, Any]) -> bool:
    # Nur-Lesen wird bereits zentral im Handler mit 403 abgelehnt.
    if path == "/api/f/settings":
        if not _admin_only(handler):
            return True
        try:
            saved = save_feature_settings(body)
        except ValueError as e:
            handler._json(400, {"ok": False, "message": str(e)})
            return True
        handler._json(200, {"ok": True, "settings": public_feature_settings(),
                            "message": "Einstellungen gespeichert."})
        return True
    if path == "/api/f/events/read":
        handler._json(200, mark_events_read())
        return True
    if path == "/api/f/sets/save":
        handler._json(200, save_set(body.get("name", ""), body.get("mgr", "pkg"),
                                    body.get("packages") or []))
        return True
    if path == "/api/f/sets/delete":
        handler._json(200, delete_set(body.get("name", "")))
        return True
    if path == "/api/f/rating":
        handler._json(200, set_rating(body.get("name", ""), body.get("stars", 0)))
        return True
    if path == "/api/f/recent":
        handler._json(200, record_recent(body.get("name", "")))
        return True
    if path == "/api/f/speedtest":
        handler._json(200, speedtest())
        return True
    if path == "/api/f/torch":
        handler._json(200, torch(bool(body.get("on"))))
        return True
    if path == "/api/f/vibrate":
        handler._json(200, vibrate(body.get("ms", 300)))
        return True
    if path == "/api/f/notify":
        handler._json(200, notify_phone(body.get("title", ""), body.get("body", "")))
        return True
    if path == "/api/f/clipboard":
        handler._json(200, clipboard_set(body.get("text", "")))
        return True
    if path == "/api/f/speech":
        handler._json(200, speech_to_text())
        return True
    if path == "/api/f/autostart":
        handler._json(200, autostart_save(body.get("services") or [],
                                          bool(body.get("include_pkgdash"))))
        return True
    if path == "/api/f/websites/create":
        handler._json(200, create_website(body.get("name", ""),
                                          body.get("folder", ""),
                                          body.get("port", 0),
                                          bool(body.get("https"))))
        return True
    if path == "/api/f/websites/start":
        handler._json(200, start_website(body.get("id", "")))
        return True
    if path == "/api/f/websites/stop":
        handler._json(200, stop_website(body.get("id", "")))
        return True
    if path == "/api/f/websites/delete":
        handler._json(200, delete_website(body.get("id", "")))
        return True
    if path == "/api/f/websites/cert":
        handler._json(200, create_certificate(body.get("id", "")))
        return True
    if path == "/api/f/db/query":
        handler._json(200, db_custom_query(body.get("sql", "")))
        return True
    if path == "/api/f/editor/save":
        handler._json(200, editor_save(body.get("path", ""),
                                       body.get("content", "")))
        return True
    if path == "/api/f/backup-remote":
        handler._json(200, backup_remote_upload(body.get("name", "")))
        return True
    if path == "/api/f/shares/create":
        handler._json(200, create_share(body.get("path", ""),
                                        body.get("hours", 24)))
        return True
    if path == "/api/f/shares/revoke":
        handler._json(200, revoke_share(body.get("id", "")))
        return True
    if path == "/api/f/users/create":
        if _admin_only(handler):
            handler._json(200, create_user(body.get("name", ""),
                                           body.get("password", ""),
                                           body.get("role", "readonly")))
        return True
    if path == "/api/f/users/delete":
        if _admin_only(handler):
            handler._json(200, delete_user(body.get("name", "")))
        return True
    if path == "/api/f/self-update/install":
        if _admin_only(handler):
            handler._json(200, self_update_install())
        return True
    if path == "/api/f/self-update/restart":
        if not _admin_only(handler):
            return True
        handler._json(200, {"ok": True,
                            "message": "PkgDash startet neu – Seite in ein paar Sekunden neu laden."})
        threading.Timer(0.5, _restart_process).start()
        return True
    return False


def _restart_process() -> None:
    import sys
    try:
        os.execv(sys.executable, [sys.executable] + sys.argv)
    except Exception:
        pass


def serve_share(handler, token: str) -> None:
    """Unauthentifizierter Download genau einer freigegebenen Datei."""
    resolved = resolve_share(token)
    if not resolved:
        handler.send_error(404, "Freigabe nicht gefunden oder abgelaufen")
        return
    rp = resolved["path"]
    try:
        safe_name = re.sub(r'[^A-Za-z0-9._-]', "_", resolved["name"])
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("Content-Disposition",
                            f'attachment; filename="{safe_name}"')
        handler.send_header("Content-Length", str(rp.stat().st_size))
        handler.send_header("Cache-Control", "no-store")
        handler._security_headers()
        handler.end_headers()
        with open(rp, "rb") as fh:
            shutil.copyfileobj(fh, handler.wfile, length=65536)
    except Exception:
        pass
