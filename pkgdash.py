#!/usr/bin/env python3
"""
PkgDash – Web-Dashboard für Termux (Android, ohne Root)
Pakete + Katalog + Terminal + Server + System + Dateien + Backup + Git + Auto
Nur Python-Standardbibliothek.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import zipfile
import tempfile
from datetime import datetime
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

try:
    import sources as katalog_sources
except ImportError:
    katalog_sources = None

try:
    import pkgdash_features as features
except ImportError:
    features = None

# ---------------------------------------------------------------------------
# Konfiguration & Pfade
# ---------------------------------------------------------------------------

HOME = Path.home()
PREFIX = Path(os.environ.get("PREFIX", "/data/data/com.termux/files/usr"))
DATA_DIR = HOME / ".pkgdash"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SERVER_DATA = DATA_DIR / "server"
SERVER_DATA.mkdir(parents=True, exist_ok=True)

TRASH_DIR = DATA_DIR / "trash"
TRASH_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR = DATA_DIR / "backups"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)
SCRIPTS_DIR = DATA_DIR / "scripts"
SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
CRON_DIR = DATA_DIR / "cron"
CRON_DIR.mkdir(parents=True, exist_ok=True)
AUTO_LOG = DATA_DIR / "auto.log"
STORAGE_DIR = HOME / "storage"
ALLOWED_ROOTS = [HOME.resolve()]
if STORAGE_DIR.exists():
    try:
        ALLOWED_ROOTS.append(STORAGE_DIR.resolve())
    except Exception:
        pass

FAVORITES_FILE = DATA_DIR / "favorites.json"
SAVED_CMDS_FILE = DATA_DIR / "saved_commands.json"
SETS_FILE = DATA_DIR / "sets.json"
HISTORY_FILE = DATA_DIR / "term_history.json"
SERVER_STATE_FILE = SERVER_DATA / "state.json"
PYHTTP_PID_FILE = SERVER_DATA / "pyhttp.pid"
PYHTTP_LOG_FILE = SERVER_DATA / "pyhttp.log"

VERSION = "1.3.0"
HOST = "127.0.0.1"  # bewusst nur Loopback – Dashboard hat Terminal/Dateizugriff
PORT = 8765
SETTINGS_FILE = DATA_DIR / "settings.json"
KEY_FILE = DATA_DIR / "access_key"
DEFAULT_SETTINGS = {"port": 8765, "theme": "dark", "update_url": ""}

def load_settings() -> Dict[str, Any]:
    data = load_json(SETTINGS_FILE, {}) if 'load_json' in globals() else {}
    out = dict(DEFAULT_SETTINGS)
    if isinstance(data, dict):
        out.update({k: data[k] for k in DEFAULT_SETTINGS if k in data})
    try:
        out["port"] = min(65535, max(1024, int(out["port"])))
    except Exception:
        out["port"] = 8765
    if out["theme"] not in ("dark", "light"):
        out["theme"] = "dark"
    if not isinstance(out["update_url"], str):
        out["update_url"] = ""
    return out

def save_settings(data: Dict[str, Any]) -> Dict[str, Any]:
    cur = load_settings()
    for k in DEFAULT_SETTINGS:
        if k in data:
            cur[k] = data[k]
    cur = {**DEFAULT_SETTINGS, **cur}
    try:
        cur["port"] = min(65535, max(1024, int(cur["port"])))
    except Exception:
        cur["port"] = 8765
    if cur["theme"] not in ("dark", "light"):
        cur["theme"] = "dark"
    url = str(cur.get("update_url") or "").strip()
    if url and not url.startswith("https://"):
        raise ValueError("Update-URL muss mit https:// beginnen")
    cur["update_url"] = url[:500]
    SETTINGS_FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    try: SETTINGS_FILE.chmod(0o600)
    except Exception: pass
    return cur

def _load_or_create_key() -> str:
    try:
        if KEY_FILE.exists():
            k = KEY_FILE.read_text(encoding="utf-8").strip()
            if len(k) >= 24:
                return k
    except Exception:
        pass
    k = secrets.token_urlsafe(32)
    try:
        KEY_FILE.write_text(k, encoding="utf-8")
        KEY_FILE.chmod(0o600)
    except Exception:
        pass
    return k

ACCESS_KEY = _load_or_create_key()

# Terminal-Prozess (nur wenn --terminal)
_term_proc: Optional[subprocess.Popen] = None
_term_lock = threading.Lock()
_term_cwd = str(HOME)

# Python-HTTP-Server Prozess
_pyhttp_proc: Optional[subprocess.Popen] = None
_pyhttp_lock = threading.Lock()

# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------

PKG_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9+._@/-]*$")


def valid_pkg_name(name: str) -> bool:
    if not name or len(name) > 200:
        return False
    return bool(PKG_NAME_RE.match(name))


def load_json(path: Path, default: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def save_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try: path.chmod(0o600)
    except Exception: pass


def which(cmd: str) -> Optional[str]:
    return shutil.which(cmd)


def run_cmd(
    args: List[str],
    timeout: int = 120,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, str]:
    """Führt Befehl ohne Shell aus. Gibt (rc, stdout, stderr) zurück."""
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd or str(HOME),
            env=env or os.environ.copy(),
        )
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "Zeitüberschreitung"
    except FileNotFoundError:
        return 127, "", f"Befehl nicht gefunden: {args[0]}"
    except Exception as e:
        return 1, "", str(e)


def missing_msg(prog: str, how: str) -> str:
    return (
        f"„{prog}“ ist nicht installiert.\n\n"
        f"Installation in Termux:\n{how}\n\n"
        "Danach PkgDash neu starten."
    )


def is_process_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_tail(path: Path, lines: int = 80) -> str:
    try:
        if not path.exists():
            return "(Logdatei nicht vorhanden)"
        data = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(data[-lines:])
    except Exception as e:
        return f"(Log nicht lesbar: {e})"


def backup_file(path: Path) -> Optional[Path]:
    if not path.exists():
        return None
    ts = time.strftime("%Y%m%d-%H%M%S")
    bak = path.with_suffix(path.suffix + f".bak-{ts}")
    try:
        shutil.copy2(path, bak)
        return bak
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Paket-Manager (unverändert aus Etappe 1)
# ---------------------------------------------------------------------------

MANAGERS = {
    "pkg": {
        "bin": "pkg",
        "detect": lambda: which("pkg"),
        "search": lambda q: ["pkg", "search", q],
        "info": lambda n: ["pkg", "show", n],
        "install": lambda n: ["pkg", "install", "-y", n],
        "remove": lambda n: ["pkg", "uninstall", "-y", n],
        "update": lambda n: ["pkg", "install", "-y", n],
        "list": lambda: ["pkg", "list-installed"],
        "outdated": lambda: ["apt", "list", "--upgradable"],
        "cache": lambda: ["pkg", "clean"],
        "install_how": "pkg ist bereits Standard in Termux",
    },
    "apt": {
        "bin": "apt",
        "detect": lambda: which("apt") or which("apt-get"),
        "search": lambda q: ["apt-cache", "search", q],
        "info": lambda n: ["apt-cache", "show", n],
        "install": lambda n: ["apt-get", "install", "-y", n],
        "remove": lambda n: ["apt-get", "remove", "-y", n],
        "update": lambda n: ["apt-get", "install", "--only-upgrade", "-y", n],
        "list": lambda: ["dpkg", "-l"],
        "outdated": lambda: ["apt", "list", "--upgradable"],
        "cache": lambda: ["apt-get", "clean"],
        "install_how": "pkg install apt",
    },
    "pip": {
        "bin": "pip",
        "detect": lambda: which("pip") or which("pip3"),
        "search": lambda q: None,
        "info": lambda n: ["pip", "show", n],
        "install": lambda n: ["pip", "install", "--user", n],
        "remove": lambda n: ["pip", "uninstall", "-y", n],
        "update": lambda n: ["pip", "install", "--user", "--upgrade", n],
        "list": lambda: ["pip", "list", "--format=json"],
        "outdated": lambda: ["pip", "list", "--outdated", "--format=json"],
        "cache": lambda: ["pip", "cache", "purge"],
        "install_how": "pkg install python\npip install --upgrade pip",
    },
    "npm": {
        "bin": "npm",
        "detect": lambda: which("npm"),
        "search": lambda q: ["npm", "search", "--json", q],
        "info": lambda n: ["npm", "view", n],
        "install": lambda n: ["npm", "install", "-g", n],
        "remove": lambda n: ["npm", "uninstall", "-g", n],
        "update": lambda n: ["npm", "update", "-g", n],
        "list": lambda: ["npm", "list", "-g", "--depth=0", "--json"],
        "outdated": lambda: ["npm", "outdated", "-g", "--json"],
        "cache": lambda: ["npm", "cache", "clean", "--force"],
        "install_how": "pkg install nodejs",
    },
    "gem": {
        "bin": "gem",
        "detect": lambda: which("gem"),
        "search": lambda q: ["gem", "search", "--remote", q],
        "info": lambda n: ["gem", "info", n],
        "install": lambda n: ["gem", "install", n],
        "remove": lambda n: ["gem", "uninstall", "-x", n],
        "update": lambda n: ["gem", "update", n],
        "list": lambda: ["gem", "list", "--local"],
        "outdated": lambda: ["gem", "outdated"],
        "cache": lambda: ["gem", "cleanup"],
        "install_how": "pkg install ruby",
    },
    "cargo": {
        "bin": "cargo",
        "detect": lambda: which("cargo"),
        "search": lambda q: ["cargo", "search", q, "--limit", "20"],
        "info": lambda n: ["cargo", "search", n, "--limit", "1"],
        "install": lambda n: ["cargo", "install", n],
        "remove": lambda n: ["cargo", "uninstall", n],
        "update": lambda n: ["cargo", "install", n, "--force"],
        "list": lambda: ["cargo", "install", "--list"],
        "outdated": lambda: None,
        "cache": lambda: None,
        "install_how": "pkg install rust",
    },
}


def detect_managers() -> List[str]:
    found = []
    for name, cfg in MANAGERS.items():
        if cfg["detect"]():
            found.append(name)
    if "pkg" in found and "apt" in found:
        found.remove("apt")
    return found


def parse_list_output(mgr: str, stdout: str) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    if mgr == "pip":
        try:
            data = json.loads(stdout)
            for p in data:
                items.append({"name": p.get("name", ""), "version": p.get("version", "")})
            return items
        except Exception:
            pass
    if mgr == "npm":
        try:
            data = json.loads(stdout)
            deps = data.get("dependencies") or {}
            for name, info in deps.items():
                items.append({"name": name, "version": info.get("version", "")})
            return items
        except Exception:
            pass
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("Listing") or line.startswith("WARNING"):
            continue
        if mgr in ("pkg", "apt"):
            if line.startswith("ii ") or line.startswith("iU "):
                parts = line.split()
                if len(parts) >= 3:
                    items.append({"name": parts[1], "version": parts[2]})
            elif "/" in line and not line.startswith("N:"):
                name = line.split("/")[0]
                ver = line.split()[1] if len(line.split()) > 1 else ""
                items.append({"name": name, "version": ver})
        elif mgr == "gem":
            m = re.match(r"^(\S+)\s+\(([^)]+)\)", line)
            if m:
                items.append({"name": m.group(1), "version": m.group(2)})
        elif mgr == "cargo":
            if line and not line.startswith(" "):
                name = line.split()[0] if line.split() else line
                items.append({"name": name, "version": ""})
            elif line.strip().startswith("v"):
                if items:
                    items[-1]["version"] = line.strip()
        else:
            parts = line.split()
            if parts:
                items.append({"name": parts[0], "version": parts[1] if len(parts) > 1 else ""})
    return items


def parse_search_output(mgr: str, stdout: str, q: str) -> List[str]:
    names: List[str] = []
    if mgr == "npm":
        try:
            data = json.loads(stdout)
            if isinstance(data, list):
                for p in data:
                    names.append(p.get("name", ""))
            return [n for n in names if n]
        except Exception:
            pass
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if mgr in ("pkg", "apt"):
            name = line.split()[0].split("/")[0]
            if name and not name.startswith("WARNING"):
                names.append(name)
        elif mgr == "gem":
            m = re.match(r"^(\S+)", line)
            if m:
                names.append(m.group(1))
        elif mgr == "cargo":
            m = re.match(r"^(\S+)\s+=", line)
            if m:
                names.append(m.group(1))
        else:
            names.append(line.split()[0])
    seen = set()
    out = []
    for n in names:
        if n and n not in seen and valid_pkg_name(n):
            seen.add(n)
            out.append(n)
    return out[:80]


def pkg_action(mgr: str, name: str, action: str) -> Dict[str, Any]:
    if mgr not in MANAGERS:
        return {"ok": False, "message": f"Unbekannter Manager: {mgr}"}
    if not valid_pkg_name(name):
        return {"ok": False, "message": "Ungültiger Paketname"}
    cfg = MANAGERS[mgr]
    if not cfg["detect"]():
        return {"ok": False, "message": missing_msg(mgr, cfg["install_how"])}

    key = action if action in ("install", "remove", "update", "info") else None
    if not key:
        return {"ok": False, "message": "Ungültige Aktion"}

    builder = cfg.get(key)
    if not builder:
        return {"ok": False, "message": f"Aktion {action} für {mgr} nicht unterstützt"}

    args = builder(name)
    if args is None:
        return {"ok": False, "message": f"Aktion {action} für {mgr} nicht verfügbar"}

    rc, out, err = run_cmd(args, timeout=300)
    text = (out + "\n" + err).strip()
    if action == "info":
        return {"ok": True, "info": text or "Keine Information verfügbar"}
    if rc == 0:
        result = {"ok": True, "message": f"{action} von „{name}“ erfolgreich.\n\n{text[:1500]}"}
    else:
        result = {"ok": False, "message": f"Fehler (Code {rc}):\n{text[:1500]}"}
    if features is not None:
        try:
            features.record_history(mgr, name, action, result["ok"],
                                    "" if result["ok"] else text[:200])
        except Exception:
            pass
    return result


# ---------------------------------------------------------------------------
# Server-Modul
# ---------------------------------------------------------------------------

def _expand(p: str) -> Path:
    return Path(p.replace("$PREFIX", str(PREFIX)).replace("$HOME", str(HOME)))


SERVICES: Dict[str, Dict[str, Any]] = {
    "nginx": {
        "label": "nginx",
        "pkg": "nginx",
        "install_how": "pkg install nginx",
        "bin": "nginx",
        "conf": "$PREFIX/etc/nginx/nginx.conf",
        "logs": ["$PREFIX/var/log/nginx/error.log", "$PREFIX/var/log/nginx/access.log"],
        "pid_file": "$PREFIX/var/run/nginx.pid",
        "start_cmd": ["nginx"],
        "stop_cmd": ["nginx", "-s", "stop"],
        "reload_cmd": ["nginx", "-s", "reload"],
        "test_cmd": ["nginx", "-t"],
        "default_port": 8080,
        "listen_hint": "listen 8080;",
        "wlan_warning": True,
    },
    "php-fpm": {
        "label": "PHP-FPM",
        "pkg": "php",
        "install_how": "pkg install php",
        "bin": "php-fpm",
        "conf": "$PREFIX/etc/php-fpm.conf",
        "logs": ["$PREFIX/var/log/php-fpm.log"],
        "pid_file": "$PREFIX/var/run/php-fpm.pid",
        "start_cmd": ["php-fpm"],
        "stop_cmd": None,  # via pid
        "reload_cmd": None,
        "test_cmd": ["php-fpm", "-t"],
        "default_port": 9000,
        "listen_hint": "listen = 127.0.0.1:9000",
        "wlan_warning": False,
    },
    "mariadb": {
        "label": "MariaDB",
        "pkg": "mariadb",
        "install_how": "pkg install mariadb\nmysql_install_db\nmysqld_safe &",
        "bin": "mysqld",
        "alt_bins": ["mariadbd", "mysqld_safe"],
        "conf": "$PREFIX/etc/my.cnf",
        "logs": ["$PREFIX/var/log/mysql/error.log", "$HOME/.mysql_error.log"],
        "pid_file": "$PREFIX/var/run/mysqld.pid",
        "start_cmd": ["mysqld_safe", "--datadir=$PREFIX/var/lib/mysql"],
        "stop_cmd": ["mysqladmin", "-u", "root", "shutdown"],
        "reload_cmd": None,
        "test_cmd": None,
        "default_port": 3306,
        "listen_hint": "bind-address = 127.0.0.1",
        "wlan_warning": True,
    },
    "sshd": {
        "label": "SSH (sshd)",
        "pkg": "openssh",
        "install_how": "pkg install openssh\nssh-keygen -A",
        "bin": "sshd",
        "conf": "$PREFIX/etc/ssh/sshd_config",
        "logs": [],
        "pid_file": "$PREFIX/var/run/sshd.pid",
        "start_cmd": ["sshd"],
        "stop_cmd": None,
        "reload_cmd": None,
        "test_cmd": ["sshd", "-t"],
        "default_port": 8022,
        "listen_hint": "Port 8022\nListenAddress 127.0.0.1",
        "wlan_warning": True,
    },
    "python-http": {
        "label": "Python HTTP",
        "pkg": None,
        "install_how": "Bereits in Python enthalten",
        "bin": "python",
        "conf": None,
        "logs": [str(PYHTTP_LOG_FILE)],
        "pid_file": str(PYHTTP_PID_FILE),
        "start_cmd": None,  # speziell behandelt
        "stop_cmd": None,
        "reload_cmd": None,
        "test_cmd": None,
        "default_port": 8000,
        "listen_hint": "bind 127.0.0.1",
        "wlan_warning": True,
        "managed": True,
    },
}


def service_installed(sid: str) -> bool:
    cfg = SERVICES.get(sid)
    if not cfg:
        return False
    if sid == "python-http":
        return which("python") is not None or which("python3") is not None
    if which(cfg["bin"]):
        return True
    for b in cfg.get("alt_bins") or []:
        if which(b):
            return True
    return False


def service_pid(sid: str) -> Optional[int]:
    cfg = SERVICES[sid]
    if sid == "python-http":
        with _pyhttp_lock:
            if _pyhttp_proc and _pyhttp_proc.poll() is None:
                return _pyhttp_proc.pid
        try:
            if PYHTTP_PID_FILE.exists():
                pid = int(PYHTTP_PID_FILE.read_text().strip())
                if is_process_running(pid):
                    return pid
        except Exception:
            pass
        return None

    # pgrep nach Binärname
    bin_name = cfg["bin"]
    rc, out, _ = run_cmd(["pgrep", "-x", bin_name], timeout=5)
    if rc == 0 and out.strip():
        try:
            return int(out.strip().split()[0])
        except Exception:
            pass
    # alt bins
    for b in cfg.get("alt_bins") or []:
        rc, out, _ = run_cmd(["pgrep", "-x", b], timeout=5)
        if rc == 0 and out.strip():
            try:
                return int(out.strip().split()[0])
            except Exception:
                pass
    # pid-Datei
    pf = cfg.get("pid_file")
    if pf:
        p = _expand(pf)
        try:
            if p.exists():
                pid = int(p.read_text().strip())
                if is_process_running(pid):
                    return pid
        except Exception:
            pass
    return None


def service_status(sid: str) -> Dict[str, Any]:
    cfg = SERVICES.get(sid)
    if not cfg:
        return {"id": sid, "error": "Unbekannter Dienst"}
    installed = service_installed(sid)
    pid = service_pid(sid) if installed else None
    running = pid is not None
    port = None
    state = load_json(SERVER_STATE_FILE, {})
    svc_state = state.get(sid) or {}
    port = svc_state.get("port", cfg.get("default_port"))
    bind = svc_state.get("bind", "127.0.0.1")
    return {
        "id": sid,
        "label": cfg["label"],
        "installed": installed,
        "running": running,
        "pid": pid,
        "port": port,
        "bind": bind,
        "install_how": cfg.get("install_how", ""),
        "has_conf": bool(cfg.get("conf")),
        "has_logs": bool(cfg.get("logs")),
        "wlan_warning": bool(cfg.get("wlan_warning")),
        "pkg": cfg.get("pkg"),
    }


def all_service_status() -> List[Dict[str, Any]]:
    return [service_status(sid) for sid in SERVICES]


def _stop_by_pid(pid: int) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)
        time.sleep(0.4)
        if is_process_running(pid):
            os.kill(pid, signal.SIGKILL)
        return True
    except Exception:
        return False


def service_start(sid: str, bind: str = "127.0.0.1", port: Optional[int] = None) -> Dict[str, Any]:
    cfg = SERVICES.get(sid)
    if not cfg:
        return {"ok": False, "message": "Unbekannter Dienst"}
    if not service_installed(sid):
        return {"ok": False, "message": missing_msg(cfg["label"], cfg.get("install_how", ""))}

    if service_pid(sid):
        return {"ok": True, "message": f"{cfg['label']} läuft bereits."}

    state = load_json(SERVER_STATE_FILE, {})
    svc_state = state.get(sid) or {}
    if port is None:
        port = int(svc_state.get("port") or cfg.get("default_port") or 0)
    if bind not in ("127.0.0.1", "0.0.0.0"):
        bind = "127.0.0.1"

    # Python HTTP speziell
    if sid == "python-http":
        return _start_pyhttp(bind, port)

    # Allgemeine Start-Logik
    start_cmd = cfg.get("start_cmd")
    if not start_cmd:
        return {"ok": False, "message": "Kein Startbefehl definiert"}

    # Platzhalter ersetzen
    args = []
    for a in start_cmd:
        a = a.replace("$PREFIX", str(PREFIX)).replace("$HOME", str(HOME))
        args.append(a)

    # sshd: Port und ListenAddress per -o
    if sid == "sshd":
        args = ["sshd", "-o", f"Port={port}", "-o", f"ListenAddress={bind}", "-o", "PidFile=" + str(_expand(cfg["pid_file"]))]

    rc, out, err = run_cmd(args, timeout=15)
    text = (out + "\n" + err).strip()
    time.sleep(0.5)
    pid = service_pid(sid)
    if pid:
        svc_state["port"] = port
        svc_state["bind"] = bind
        state[sid] = svc_state
        save_json(SERVER_STATE_FILE, state)
        return {"ok": True, "message": f"{cfg['label']} gestartet (PID {pid}).\n{text[:400]}"}
    # mancher Dienst gibt rc!=0 obwohl er läuft, oder braucht Hintergrund
    if sid == "mariadb":
        # mysqld_safe oft im Hintergrund
        args2 = ["mysqld_safe", f"--datadir={PREFIX}/var/lib/mysql"]
        try:
            subprocess.Popen(
                args2,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            time.sleep(1.5)
            pid = service_pid(sid)
            if pid:
                svc_state["port"] = port
                svc_state["bind"] = bind
                state[sid] = svc_state
                save_json(SERVER_STATE_FILE, state)
                return {"ok": True, "message": f"MariaDB gestartet (PID {pid})."}
        except Exception as e:
            return {"ok": False, "message": f"MariaDB-Start fehlgeschlagen: {e}"}
    return {"ok": False, "message": f"Start fehlgeschlagen.\n{text[:600]}"}


def _start_pyhttp(bind: str, port: int) -> Dict[str, Any]:
    global _pyhttp_proc
    with _pyhttp_lock:
        if _pyhttp_proc and _pyhttp_proc.poll() is None:
            return {"ok": True, "message": "Python-HTTP läuft bereits."}
        py = which("python3") or which("python")
        if not py:
            return {"ok": False, "message": "Python nicht gefunden"}
        logf = open(PYHTTP_LOG_FILE, "a", encoding="utf-8")
        try:
            _pyhttp_proc = subprocess.Popen(
                [py, "-m", "http.server", str(port), "--bind", bind],
                cwd=str(HOME),
                stdout=logf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            PYHTTP_PID_FILE.write_text(str(_pyhttp_proc.pid))
            state = load_json(SERVER_STATE_FILE, {})
            state["python-http"] = {"port": port, "bind": bind}
            save_json(SERVER_STATE_FILE, state)
            time.sleep(0.3)
            if _pyhttp_proc.poll() is None:
                return {"ok": True, "message": f"Python-HTTP gestartet auf {bind}:{port} (PID {_pyhttp_proc.pid})."}
            return {"ok": False, "message": "Python-HTTP konnte nicht gestartet werden (sofort beendet)."}
        except Exception as e:
            return {"ok": False, "message": str(e)}


def service_stop(sid: str) -> Dict[str, Any]:
    cfg = SERVICES.get(sid)
    if not cfg:
        return {"ok": False, "message": "Unbekannter Dienst"}

    if sid == "python-http":
        global _pyhttp_proc
        with _pyhttp_lock:
            pid = None
            if _pyhttp_proc and _pyhttp_proc.poll() is None:
                pid = _pyhttp_proc.pid
                try:
                    os.killpg(os.getpgid(pid), signal.SIGTERM)
                except Exception:
                    _pyhttp_proc.terminate()
                _pyhttp_proc = None
            elif PYHTTP_PID_FILE.exists():
                try:
                    pid = int(PYHTTP_PID_FILE.read_text().strip())
                    _stop_by_pid(pid)
                except Exception:
                    pass
            try:
                PYHTTP_PID_FILE.unlink(missing_ok=True)
            except Exception:
                pass
            return {"ok": True, "message": f"Python-HTTP gestoppt." + (f" (PID {pid})" if pid else "")}

    pid = service_pid(sid)
    stop_cmd = cfg.get("stop_cmd")
    if stop_cmd:
        args = [a.replace("$PREFIX", str(PREFIX)).replace("$HOME", str(HOME)) for a in stop_cmd]
        rc, out, err = run_cmd(args, timeout=15)
        time.sleep(0.4)
        if not service_pid(sid):
            return {"ok": True, "message": f"{cfg['label']} gestoppt.\n{(out+err).strip()[:300]}"}
    if pid:
        if _stop_by_pid(pid):
            return {"ok": True, "message": f"{cfg['label']} gestoppt (PID {pid})."}
        return {"ok": False, "message": f"Konnte PID {pid} nicht beenden."}
    return {"ok": True, "message": f"{cfg['label']} lief nicht."}


def service_restart(sid: str) -> Dict[str, Any]:
    st = service_status(sid)
    stop_r = service_stop(sid)
    time.sleep(0.5)
    start_r = service_start(sid, bind=st.get("bind") or "127.0.0.1", port=st.get("port"))
    if start_r.get("ok"):
        return {"ok": True, "message": f"Neustart: {start_r.get('message')}"}
    return {"ok": False, "message": f"Stop: {stop_r.get('message')}\nStart: {start_r.get('message')}"}


def service_set_port(sid: str, port: int, bind: str = "127.0.0.1") -> Dict[str, Any]:
    if sid not in SERVICES:
        return {"ok": False, "message": "Unbekannter Dienst"}
    if not (1 <= port <= 65535):
        return {"ok": False, "message": "Port muss zwischen 1 und 65535 liegen"}
    if bind not in ("127.0.0.1", "0.0.0.0"):
        return {"ok": False, "message": "Bind nur 127.0.0.1 oder 0.0.0.0"}
    state = load_json(SERVER_STATE_FILE, {})
    svc = state.get(sid) or {}
    svc["port"] = port
    svc["bind"] = bind
    state[sid] = svc
    save_json(SERVER_STATE_FILE, state)
    # Hinweis: bei manchen Diensten muss die Config-Datei manuell angepasst werden
    msg = f"Port/Bind für {SERVICES[sid]['label']} gespeichert: {bind}:{port}."
    if SERVICES[sid].get("conf"):
        msg += " Bitte ggf. die Konfigurationsdatei anpassen und den Dienst neu starten."
    return {"ok": True, "message": msg}


def service_get_config(sid: str) -> Dict[str, Any]:
    cfg = SERVICES.get(sid)
    if not cfg or not cfg.get("conf"):
        return {"ok": False, "message": "Keine Konfigurationsdatei für diesen Dienst"}
    path = _expand(cfg["conf"])
    if not path.exists():
        return {"ok": False, "message": f"Datei nicht gefunden: {path}", "path": str(path)}
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
        if len(content) > 200_000:
            content = content[:200_000] + "\n\n… (abgeschnitten)"
        return {"ok": True, "path": str(path), "content": content}
    except Exception as e:
        return {"ok": False, "message": str(e), "path": str(path)}


def service_save_config(sid: str, content: str) -> Dict[str, Any]:
    cfg = SERVICES.get(sid)
    if not cfg or not cfg.get("conf"):
        return {"ok": False, "message": "Keine Konfigurationsdatei"}
    path = _expand(cfg["conf"])
    if not path.parent.exists():
        return {"ok": False, "message": f"Verzeichnis fehlt: {path.parent}"}
    # Sicherung
    bak = backup_file(path)
    try:
        path.write_text(content, encoding="utf-8")
    except Exception as e:
        return {"ok": False, "message": f"Schreiben fehlgeschlagen: {e}"}

    # Syntaxprüfung
    test_cmd = cfg.get("test_cmd")
    test_ok = True
    test_out = ""
    if test_cmd:
        args = [a.replace("$PREFIX", str(PREFIX)) for a in test_cmd]
        rc, out, err = run_cmd(args, timeout=15)
        test_out = (out + "\n" + err).strip()
        test_ok = rc == 0
        if not test_ok and bak and bak.exists():
            # zurückspielen
            try:
                shutil.copy2(bak, path)
                return {
                    "ok": False,
                    "message": f"Syntaxfehler – Konfiguration wurde zurückgesetzt.\n\n{test_out[:800]}",
                    "backup": str(bak),
                }
            except Exception:
                pass
    msg = f"Konfiguration gespeichert."
    if bak:
        msg += f"\nSicherung: {bak.name}"
    if test_cmd:
        msg += f"\nSyntaxprüfung: {'OK' if test_ok else 'FEHLER'}\n{test_out[:500]}"
    return {"ok": test_ok, "message": msg, "backup": str(bak) if bak else None}


def service_logs(sid: str, lines: int = 80) -> Dict[str, Any]:
    cfg = SERVICES.get(sid)
    if not cfg:
        return {"ok": False, "message": "Unbekannter Dienst"}
    logs = cfg.get("logs") or []
    if not logs:
        # Versuch journal / logcat nicht – Termux hat oft keine
        return {"ok": True, "log": "(Keine Logdatei konfiguriert für diesen Dienst)", "path": None}
    parts = []
    used = None
    for lp in logs:
        p = _expand(lp)
        if p.exists():
            parts.append(f"===== {p.name} =====\n{read_tail(p, lines)}")
            used = str(p)
    if not parts:
        return {"ok": True, "log": "(Logdateien nicht gefunden: " + ", ".join(str(_expand(x)) for x in logs) + ")", "path": None}
    return {"ok": True, "log": "\n\n".join(parts), "path": used}


# ---------------------------------------------------------------------------
# HTML (eingebettet) – inkl. Server-Tab
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Modul 2: System
# ---------------------------------------------------------------------------

def system_info() -> Dict[str, Any]:
    info: Dict[str, Any] = {}
    # RAM
    try:
        mem = Path("/proc/meminfo").read_text()
        def _kb(key: str) -> Optional[int]:
            for line in mem.splitlines():
                if line.startswith(key):
                    return int(line.split()[1])
            return None
        total = _kb("MemTotal:")
        avail = _kb("MemAvailable:") or _kb("MemFree:")
        info["ram"] = {
            "total_mb": round(total / 1024, 1) if total else None,
            "available_mb": round(avail / 1024, 1) if avail else None,
            "used_mb": round((total - avail) / 1024, 1) if total and avail else None,
        }
    except Exception:
        info["ram"] = {"total_mb": None, "available_mb": None, "used_mb": None, "note": "nicht verfügbar"}

    # Disk (Home + PREFIX)
    def disk_usage(path: Path) -> Dict[str, Any]:
        try:
            u = shutil.disk_usage(str(path))
            return {
                "total_mb": round(u.total / 1024 / 1024, 1),
                "used_mb": round(u.used / 1024 / 1024, 1),
                "free_mb": round(u.free / 1024 / 1024, 1),
                "path": str(path),
            }
        except Exception:
            return {"total_mb": None, "used_mb": None, "free_mb": None, "path": str(path), "note": "nicht verfügbar"}

    info["disk_home"] = disk_usage(HOME)
    info["disk_prefix"] = disk_usage(PREFIX)

    # Uptime
    try:
        up = float(Path("/proc/uptime").read_text().split()[0])
        days = int(up // 86400)
        hours = int((up % 86400) // 3600)
        mins = int((up % 3600) // 60)
        info["uptime"] = f"{days}d {hours}h {mins}m"
        info["uptime_sec"] = int(up)
    except Exception:
        info["uptime"] = "nicht verfügbar"
        info["uptime_sec"] = None

    # IP addresses
    ips = []
    try:
        rc, out, _ = run_cmd(["ip", "-4", "-o", "addr", "show"], timeout=5)
        if rc != 0:
            rc, out, _ = run_cmd(["ifconfig"], timeout=5)
        for line in out.splitlines():
            line = line.strip()
            if "inet " in line:
                # extract IPv4
                m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", line)
                if m and not m.group(1).startswith("127."):
                    ips.append(m.group(1))
    except Exception:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ips.append(s.getsockname()[0])
            s.close()
        except Exception:
            pass
    info["ips"] = ips or ["nicht verfügbar"]

    # Battery via termux-api
    battery = {"status": "nicht verfügbar"}
    if which("termux-battery-status"):
        rc, out, err = run_cmd(["termux-battery-status"], timeout=8)
        if rc == 0 and out.strip():
            try:
                battery = json.loads(out)
            except Exception:
                battery = {"raw": out.strip()[:200]}
        else:
            battery = {"status": "Termux:API nicht erreichbar", "hint": "pkg install termux-api"}
    else:
        battery = {"status": "nicht verfügbar", "hint": "pkg install termux-api"}
    info["battery"] = battery

    return info


def system_processes(q: str = "") -> Dict[str, Any]:
    procs = []
    rc, out, err = run_cmd(["ps", "-A", "-o", "pid,user,pcpu,pmem,args"], timeout=10)
    if rc != 0:
        # Fallback
        rc, out, err = run_cmd(["ps", "aux"], timeout=10)
    q = (q or "").lower().strip()
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        if q and q not in line.lower():
            continue
        parts = line.split(None, 4)
        if len(parts) >= 5:
            try:
                pid = int(parts[0])
            except ValueError:
                # ps aux format: USER PID ...
                try:
                    pid = int(parts[1])
                    parts = [parts[1], parts[0]] + parts[2:]
                except Exception:
                    continue
            procs.append({
                "pid": pid,
                "user": parts[1] if len(parts) > 1 else "",
                "cpu": parts[2] if len(parts) > 2 else "",
                "mem": parts[3] if len(parts) > 3 else "",
                "cmd": (parts[4] if len(parts) > 4 else "")[:120],
            })
        if len(procs) >= 200:
            break
    return {"processes": procs}


def system_kill(pid: int) -> Dict[str, Any]:
    if not isinstance(pid, int) or pid < 100:
        return {"ok": False, "message": "Ungültige PID (System-PIDs < 100 sind geschützt)"}
    if hasattr(os, "getuid"):
        try:
            if Path(f"/proc/{pid}").stat().st_uid != os.getuid():
                return {"ok": False, "message": "Nur eigene Prozesse dürfen beendet werden"}
        except FileNotFoundError:
            return {"ok": True, "message": f"PID {pid} existiert nicht (mehr)"}
        except Exception:
            pass
    # Don't kill ourselves
    if pid == os.getpid():
        return {"ok": False, "message": "Eigenen Prozess kann nicht beendet werden"}
    try:
        os.kill(pid, signal.SIGTERM)
        time.sleep(0.3)
        if is_process_running(pid):
            os.kill(pid, signal.SIGKILL)
        return {"ok": True, "message": f"PID {pid} beendet"}
    except ProcessLookupError:
        return {"ok": True, "message": f"PID {pid} existiert nicht (mehr)"}
    except PermissionError:
        return {"ok": False, "message": f"Keine Berechtigung für PID {pid}"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def system_largest_packages(limit: int = 20) -> Dict[str, Any]:
    items = []
    # dpkg-query if available
    if which("dpkg-query"):
        rc, out, _ = run_cmd(["dpkg-query", "-Wf", "${Installed-Size}\t${Package}\n"], timeout=30)
        rows = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) == 2:
                try:
                    kb = int(parts[0] or 0)
                    rows.append({"name": parts[1], "size_kb": kb, "size_mb": round(kb / 1024, 2)})
                except Exception:
                    pass
        rows.sort(key=lambda x: x["size_kb"], reverse=True)
        items = rows[:limit]
    elif which("pkg"):
        # fallback: list installed without sizes
        rc, out, _ = run_cmd(["pkg", "list-installed"], timeout=30)
        for line in out.splitlines()[:limit]:
            name = line.split("/")[0].strip()
            if name:
                items.append({"name": name, "size_kb": None, "size_mb": None})
    return {"packages": items}


def system_largest_files(root: Optional[str] = None, limit: int = 30) -> Dict[str, Any]:
    base = Path(root) if root else HOME
    try:
        base = base.resolve()
    except Exception:
        return {"ok": False, "message": "Ungültiger Pfad", "files": []}
    # Jail
    if not _path_allowed(base):
        return {"ok": False, "message": "Pfad nicht erlaubt", "files": []}
    files = []
    try:
        for dirpath, dirnames, filenames in os.walk(str(base)):
            # skip huge/system dirs
            dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", "node_modules", ".cache")]
            for fn in filenames:
                fp = Path(dirpath) / fn
                try:
                    st = fp.stat()
                    if st.st_size > 100_000:  # only >100KB
                        files.append({"path": str(fp), "size_mb": round(st.st_size / 1024 / 1024, 2), "size": st.st_size})
                except Exception:
                    pass
            if len(files) > 2000:
                break
        files.sort(key=lambda x: x["size"], reverse=True)
        return {"ok": True, "files": files[:limit]}
    except Exception as e:
        return {"ok": False, "message": str(e), "files": []}


# ---------------------------------------------------------------------------
# Modul 3: Dateimanager (Jail: HOME + ~/storage)
# ---------------------------------------------------------------------------

def _path_allowed(path: Path) -> bool:
    try:
        rp = path.resolve()
    except Exception:
        return False
    for root in ALLOWED_ROOTS:
        try:
            rp.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _safe_path(user_path: str, must_exist: bool = False) -> Tuple[Optional[Path], Optional[str]]:
    """Resolve user path inside jail. Rejects .. escape, symlinks outside."""
    if not user_path or user_path.strip() == "":
        user_path = str(HOME)
    # no null bytes
    if "\x00" in user_path:
        return None, "Ungültiger Pfad"
    p = Path(user_path)
    if not p.is_absolute():
        p = HOME / p
    try:
        # resolve without following final symlink for existence check carefully
        rp = p.resolve(strict=False)
    except Exception:
        return None, "Pfad auflösen fehlgeschlagen"
    if not _path_allowed(rp):
        return None, "Zugriff verweigert (nur Home und ~/storage)"
    # Reject if any symlink component leads outside
    try:
        cur = Path(rp.anchor)
        for part in rp.parts[1:]:
            cur = cur / part
            if cur.is_symlink():
                target = cur.resolve()
                if not _path_allowed(target):
                    return None, "Symlink außerhalb des erlaubten Bereichs"
    except Exception:
        return None, "Symlink-Prüfung fehlgeschlagen"
    if must_exist and not rp.exists():
        return None, "Pfad existiert nicht"
    return rp, None


def fm_list(path: str) -> Dict[str, Any]:
    rp, err = _safe_path(path or str(HOME))
    if err:
        return {"ok": False, "message": err}
    if not rp.is_dir():
        return {"ok": False, "message": "Kein Verzeichnis"}
    entries = []
    try:
        for child in sorted(rp.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            try:
                st = child.lstat()
                entries.append({
                    "name": child.name,
                    "path": str(child),
                    "is_dir": child.is_dir() and not child.is_symlink(),
                    "is_link": child.is_symlink(),
                    "size": st.st_size if not child.is_dir() else None,
                    "mtime": int(st.st_mtime),
                })
            except Exception:
                entries.append({"name": child.name, "path": str(child), "is_dir": False, "error": True})
        return {"ok": True, "path": str(rp), "entries": entries, "parent": str(rp.parent) if _path_allowed(rp.parent) else None}
    except PermissionError:
        return {"ok": False, "message": "Keine Berechtigung"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def fm_read(path: str, max_bytes: int = 200_000) -> Dict[str, Any]:
    rp, err = _safe_path(path, must_exist=True)
    if err:
        return {"ok": False, "message": err}
    if not rp.is_file():
        return {"ok": False, "message": "Keine Datei"}
    try:
        data = rp.read_bytes()
        if len(data) > max_bytes:
            return {"ok": False, "message": f"Datei zu groß (>{max_bytes} Bytes). Zum Bearbeiten verkleinern."}
        # try text
        try:
            text = data.decode("utf-8")
            return {"ok": True, "path": str(rp), "content": text, "encoding": "utf-8"}
        except UnicodeDecodeError:
            b64 = base64.b64encode(data).decode("ascii")
            return {"ok": True, "path": str(rp), "content": b64, "encoding": "base64", "binary": True}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def fm_write(path: str, content: str) -> Dict[str, Any]:
    rp, err = _safe_path(path)
    if err:
        return {"ok": False, "message": err}
    if rp.exists() and rp.is_dir():
        return {"ok": False, "message": "Pfad ist ein Verzeichnis"}
    try:
        rp.parent.mkdir(parents=True, exist_ok=True)
        if not _path_allowed(rp.parent.resolve()):
            return {"ok": False, "message": "Elternverzeichnis nicht erlaubt"}
        rp.write_text(content, encoding="utf-8")
        return {"ok": True, "message": f"Gespeichert: {rp}"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def fm_mkdir(path: str) -> Dict[str, Any]:
    rp, err = _safe_path(path)
    if err:
        return {"ok": False, "message": err}
    try:
        rp.mkdir(parents=True, exist_ok=False)
        return {"ok": True, "message": f"Ordner erstellt: {rp}"}
    except FileExistsError:
        return {"ok": False, "message": "Existiert bereits"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def fm_rename(src: str, dst: str) -> Dict[str, Any]:
    s, err = _safe_path(src, must_exist=True)
    if err:
        return {"ok": False, "message": err}
    d, err = _safe_path(dst)
    if err:
        return {"ok": False, "message": err}
    try:
        s.rename(d)
        return {"ok": True, "message": f"Umbenannt nach {d}"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def fm_delete(path: str) -> Dict[str, Any]:
    """Move to trash instead of permanent delete."""
    rp, err = _safe_path(path, must_exist=True)
    if err:
        return {"ok": False, "message": err}
    if rp == HOME or rp == STORAGE_DIR:
        return {"ok": False, "message": "Root-Ordner kann nicht gelöscht werden"}
    try:
        ts = time.strftime("%Y%m%d-%H%M%S")
        dest = TRASH_DIR / f"{ts}_{rp.name}"
        # avoid collision
        n = 1
        while dest.exists():
            dest = TRASH_DIR / f"{ts}_{n}_{rp.name}"
            n += 1
        shutil.move(str(rp), str(dest))
        # meta
        meta = {"original": str(rp), "deleted_at": ts}
        (dest.parent / (dest.name + ".meta.json")).write_text(json.dumps(meta), encoding="utf-8")
        return {"ok": True, "message": f"In Papierkorb verschoben: {dest.name}"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def fm_search(root: str, query: str, limit: int = 50) -> Dict[str, Any]:
    rp, err = _safe_path(root or str(HOME))
    if err:
        return {"ok": False, "message": err, "results": []}
    q = (query or "").lower().strip()
    if not q or len(q) < 2:
        return {"ok": False, "message": "Suchbegriff zu kurz", "results": []}
    results = []
    try:
        for dirpath, dirnames, filenames in os.walk(str(rp)):
            dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", "node_modules")]
            for name in dirnames + filenames:
                if q in name.lower():
                    fp = str(Path(dirpath) / name)
                    results.append(fp)
                    if len(results) >= limit:
                        return {"ok": True, "results": results}
    except Exception as e:
        return {"ok": False, "message": str(e), "results": results}
    return {"ok": True, "results": results}


def fm_zip(paths: List[str], out_name: str) -> Dict[str, Any]:
    if not paths:
        return {"ok": False, "message": "Keine Pfade"}
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", out_name or "archive.zip")
    if not safe_name.endswith(".zip"):
        safe_name += ".zip"
    out_path = HOME / safe_name
    if not _path_allowed(out_path):
        return {"ok": False, "message": "Ziel nicht erlaubt"}
    try:
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in paths[:50]:
                rp, err = _safe_path(p, must_exist=True)
                if err or not rp:
                    continue
                if rp.is_file():
                    zf.write(rp, arcname=rp.name)
                elif rp.is_dir():
                    for dirpath, _, filenames in os.walk(str(rp)):
                        for fn in filenames:
                            fp = Path(dirpath) / fn
                            arc = str(fp.relative_to(rp.parent))
                            # prevent path traversal in archive names
                            if ".." in Path(arc).parts:
                                continue
                            zf.write(fp, arcname=arc)
        return {"ok": True, "message": f"ZIP erstellt: {out_path}", "path": str(out_path)}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def fm_unzip(path: str, dest: Optional[str] = None) -> Dict[str, Any]:
    rp, err = _safe_path(path, must_exist=True)
    if err:
        return {"ok": False, "message": err}
    if not zipfile.is_zipfile(rp):
        return {"ok": False, "message": "Keine gültige ZIP-Datei"}
    target_dir = rp.parent if not dest else _safe_path(dest)[0]
    if target_dir is None:
        return {"ok": False, "message": "Ziel ungültig"}
    if not _path_allowed(target_dir):
        return {"ok": False, "message": "Ziel nicht erlaubt"}
    try:
        with zipfile.ZipFile(rp, "r") as zf:
            infos = zf.infolist()
            if len(infos) > 10000 or sum(i.file_size for i in infos) > 500_000_000:
                return {"ok": False, "message": "ZIP zu groß (max. 10000 Einträge / 500 MB entpackt)"}
            for info in infos:
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    return {"ok": False, "message": f"Symlink in ZIP blockiert: {info.filename}"}
                name = info.filename
                # block path traversal
                if name.startswith("/") or ".." in Path(name).parts:
                    return {"ok": False, "message": f"Unsicherer ZIP-Eintrag blockiert: {name}"}
                dest_path = (target_dir / name).resolve()
                if not _path_allowed(dest_path):
                    return {"ok": False, "message": f"Eintrag würde Jail verlassen: {name}"}
            zf.extractall(target_dir)
        return {"ok": True, "message": f"Entpackt nach {target_dir}"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


# ---------------------------------------------------------------------------
# Modul 4: Backup
# ---------------------------------------------------------------------------

def backup_create(include_packages: bool = True, folders: Optional[List[str]] = None, include_keys: bool = False) -> Dict[str, Any]:
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = f"pkgdash-backup-{ts}.zip"
    out = BACKUP_DIR / name
    manifest: Dict[str, Any] = {"created": ts, "packages": {}, "folders": [], "keys": include_keys}
    try:
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if include_packages:
                for mgr in detect_managers():
                    cfg = MANAGERS[mgr]
                    try:
                        rc, stdout, _ = run_cmd(cfg["list"](), timeout=60)
                        pkg_list = parse_list_output(mgr, stdout)
                        names = [p["name"] for p in pkg_list if p.get("name")]
                        manifest["packages"][mgr] = names
                        zf.writestr(f"packages/{mgr}.txt", "\n".join(names))
                    except Exception as e:
                        manifest["packages"][mgr] = [f"ERROR: {e}"]
            for folder in (folders or [])[:20]:
                rp, err = _safe_path(folder, must_exist=True)
                if err or not rp:
                    continue
                # skip private keys unless allowed
                for dirpath, dirnames, filenames in os.walk(str(rp)):
                    for fn in filenames:
                        fp = Path(dirpath) / fn
                        low = fn.lower()
                        if not include_keys and (low.endswith(".pem") or low.endswith("_rsa") or low == "id_rsa" or low == "id_ed25519" or ".ssh" in str(fp)):
                            continue
                        try:
                            arc = f"files/{fp.relative_to(HOME)}" if str(fp).startswith(str(HOME)) else f"files/{fp.name}"
                            if ".." in Path(arc).parts:
                                continue
                            zf.write(fp, arcname=arc)
                        except Exception:
                            pass
                manifest["folders"].append(str(rp))
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        return {"ok": True, "message": f"Backup erstellt: {name}", "path": str(out), "manifest": manifest}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def backup_list() -> Dict[str, Any]:
    items = []
    for f in sorted(BACKUP_DIR.glob("*.zip"), reverse=True):
        try:
            st = f.stat()
            items.append({"name": f.name, "path": str(f), "size_mb": round(st.st_size / 1024 / 1024, 2), "mtime": int(st.st_mtime)})
        except Exception:
            pass
    return {"backups": items}


def backup_preview(name: str) -> Dict[str, Any]:
    safe = Path(name).name
    path = BACKUP_DIR / safe
    if not path.exists() or not zipfile.is_zipfile(path):
        return {"ok": False, "message": "Backup nicht gefunden"}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()[:200]
            manifest = {}
            if "manifest.json" in zf.namelist():
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        return {"ok": True, "files": names, "manifest": manifest}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def backup_restore(name: str, restore_packages: bool = False, restore_files: bool = True, selected: Optional[List[str]] = None) -> Dict[str, Any]:
    safe = Path(name).name
    path = BACKUP_DIR / safe
    if not path.exists():
        return {"ok": False, "message": "Backup nicht gefunden"}
    messages = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > 10000 or sum(i.file_size for i in infos) > 500_000_000:
                return {"ok": False, "message": "Backup zu groß (max. 10000 Einträge / 500 MB entpackt)"}
            if any((i.external_attr >> 16) & 0o170000 == 0o120000 for i in infos):
                return {"ok": False, "message": "Symlink im Backup blockiert"}
            members = selected if selected else zf.namelist()
            if restore_files:
                for m in members:
                    if m.startswith("files/"):
                        if ".." in Path(m).parts or m.startswith("/"):
                            continue
                        target = HOME / Path(m).relative_to("files")
                        if not _path_allowed(target):
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(m) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        messages.append(f"Datei: {target}")
            if restore_packages:
                for m in members:
                    if m.startswith("packages/") and m.endswith(".txt"):
                        mgr = Path(m).stem
                        content = zf.read(m).decode("utf-8", errors="replace")
                        pkgs = [x.strip() for x in content.splitlines() if x.strip() and not x.startswith("ERROR")]
                        ok_c = 0
                        for pkg in pkgs[:50]:
                            r = pkg_action(mgr if mgr in MANAGERS else "pkg", pkg, "install")
                            if r.get("ok"):
                                ok_c += 1
                        messages.append(f"Pakete {mgr}: {ok_c}/{len(pkgs)}")
        return {"ok": True, "message": "Wiederherstellung:\n" + "\n".join(messages[:30])}
    except Exception as e:
        return {"ok": False, "message": str(e)}


# ---------------------------------------------------------------------------
# Modul 5: Git
# ---------------------------------------------------------------------------

def git_available() -> bool:
    return which("git") is not None


def git_run(args: List[str], cwd: str) -> Tuple[int, str, str]:
    return run_cmd(["git"] + args, timeout=120, cwd=cwd)


def git_clone(url: str, dest: str) -> Dict[str, Any]:
    if not git_available():
        return {"ok": False, "message": missing_msg("git", "pkg install git")}
    url = (url or "").strip()
    if not re.match(r"^(https://|git@[A-Za-z0-9.-]+:|ssh://)", url):
        return {"ok": False, "message": "Nur https://, git@host: oder ssh:// URLs erlaubt"}
    if any(c in url for c in " \t\r\n;|&$`\\'\"<>") or url.startswith("-"):
        return {"ok": False, "message": "Ungültige URL"}
    dest_path = Path(dest) if dest else HOME / Path(url.rstrip("/").split("/")[-1].replace(".git", ""))
    if not dest_path.is_absolute():
        dest_path = HOME / dest_path
    rp, err = _safe_path(str(dest_path))
    if err:
        return {"ok": False, "message": err}
    if rp.exists():
        return {"ok": False, "message": "Ziel existiert bereits"}
    rc, out, err = git_run(["clone", "--depth", "1", "--", url, str(rp)], cwd=str(HOME))
    text = (out + "\n" + err).strip()
    return {"ok": rc == 0, "message": text[:1500] or ("OK" if rc == 0 else "Fehler"), "path": str(rp)}


def git_status(path: str) -> Dict[str, Any]:
    if not git_available():
        return {"ok": False, "message": missing_msg("git", "pkg install git")}
    rp, err = _safe_path(path or str(HOME), must_exist=True)
    if err:
        return {"ok": False, "message": err}
    rc, out, err_s = git_run(["status", "--porcelain", "-b"], cwd=str(rp))
    branch = ""
    rc2, out2, _ = git_run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=str(rp))
    if rc2 == 0:
        branch = out2.strip()
    return {"ok": rc == 0, "branch": branch, "status": out.strip(), "message": err_s.strip() if rc != 0 else ""}


def git_pull(path: str) -> Dict[str, Any]:
    if not git_available():
        return {"ok": False, "message": missing_msg("git", "pkg install git")}
    rp, err = _safe_path(path or str(HOME), must_exist=True)
    if err:
        return {"ok": False, "message": err}
    rc, out, err_s = git_run(["pull", "--ff-only"], cwd=str(rp))
    return {"ok": rc == 0, "message": (out + "\n" + err_s).strip()[:1500]}


def git_commit(path: str, message: str) -> Dict[str, Any]:
    if not git_available():
        return {"ok": False, "message": missing_msg("git", "pkg install git")}
    rp, err = _safe_path(path or str(HOME), must_exist=True)
    if err:
        return {"ok": False, "message": err}
    msg = (message or "").strip()
    if not msg or len(msg) > 500:
        return {"ok": False, "message": "Commit-Message fehlt oder zu lang"}
    git_run(["add", "-A"], cwd=str(rp))
    rc, out, err_s = git_run(["commit", "-m", msg], cwd=str(rp))
    return {"ok": rc == 0, "message": (out + "\n" + err_s).strip()[:1500]}


def git_push(path: str) -> Dict[str, Any]:
    if not git_available():
        return {"ok": False, "message": missing_msg("git", "pkg install git")}
    rp, err = _safe_path(path or str(HOME), must_exist=True)
    if err:
        return {"ok": False, "message": err}
    rc, out, err_s = git_run(["push"], cwd=str(rp))
    return {"ok": rc == 0, "message": (out + "\n" + err_s).strip()[:1500]}


def git_branch(path: str, name: Optional[str] = None, switch: bool = False) -> Dict[str, Any]:
    if not git_available():
        return {"ok": False, "message": missing_msg("git", "pkg install git")}
    rp, err = _safe_path(path or str(HOME), must_exist=True)
    if err:
        return {"ok": False, "message": err}
    if name and switch:
        if not re.match(r"^[a-zA-Z0-9._/-]+$", name):
            return {"ok": False, "message": "Ungültiger Branch-Name"}
        rc, out, err_s = git_run(["checkout", name], cwd=str(rp))
        return {"ok": rc == 0, "message": (out + "\n" + err_s).strip()[:800]}
    rc, out, err_s = git_run(["branch", "-a"], cwd=str(rp))
    return {"ok": rc == 0, "branches": out.strip(), "message": err_s.strip()}


def git_log(path: str, n: int = 15) -> Dict[str, Any]:
    if not git_available():
        return {"ok": False, "message": missing_msg("git", "pkg install git")}
    rp, err = _safe_path(path or str(HOME), must_exist=True)
    if err:
        return {"ok": False, "message": err}
    rc, out, err_s = git_run(["log", f"-{min(n,50)}", "--oneline", "--decorate"], cwd=str(rp))
    return {"ok": rc == 0, "log": out.strip(), "message": err_s.strip()}


# ---------------------------------------------------------------------------
# Modul 6: Automatisierung (cronie + Skripte)
# ---------------------------------------------------------------------------

def auto_scripts_list() -> Dict[str, Any]:
    items = []
    for f in sorted(SCRIPTS_DIR.glob("*")):
        if f.is_file():
            items.append({"name": f.name, "path": str(f), "size": f.stat().st_size})
    return {"scripts": items}


def auto_script_read(name: str) -> Dict[str, Any]:
    safe = Path(name).name
    path = SCRIPTS_DIR / safe
    if not path.exists():
        return {"ok": False, "message": "Skript nicht gefunden"}
    try:
        return {"ok": True, "name": safe, "content": path.read_text(encoding="utf-8", errors="replace")}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def auto_script_save(name: str, content: str) -> Dict[str, Any]:
    safe = Path(name).name
    if not re.match(r"^[a-zA-Z0-9._-]+$", safe):
        return {"ok": False, "message": "Ungültiger Skriptname"}
    path = SCRIPTS_DIR / safe
    try:
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)
        return {"ok": True, "message": f"Gespeichert: {safe}"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def auto_script_delete(name: str) -> Dict[str, Any]:
    safe = Path(name).name
    path = SCRIPTS_DIR / safe
    if path.exists():
        path.unlink()
        return {"ok": True, "message": "Gelöscht"}
    return {"ok": False, "message": "Nicht gefunden"}


def auto_script_run(name: str) -> Dict[str, Any]:
    safe = Path(name).name
    path = SCRIPTS_DIR / safe
    if not path.exists():
        return {"ok": False, "message": "Skript nicht gefunden"}
    rc, out, err = run_cmd(["bash", str(path)], timeout=120, cwd=str(HOME))
    log_line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {safe} rc={rc}\n"
    try:
        with open(AUTO_LOG, "a", encoding="utf-8") as f:
            f.write(log_line + (out or "")[:500] + "\n")
    except Exception:
        pass
    # Notification
    _notify(f"Skript {safe}", "OK" if rc == 0 else f"Fehler rc={rc}")
    return {"ok": rc == 0, "message": (out + "\n" + err).strip()[:2000], "rc": rc}


def _notify(title: str, body: str) -> None:
    if which("termux-notification"):
        run_cmd(["termux-notification", "--title", title[:40], "--content", body[:100]], timeout=5)


def auto_cron_list() -> Dict[str, Any]:
    if not which("crontab"):
        return {"ok": False, "message": missing_msg("cronie", "pkg install cronie\ncrond"), "jobs": []}
    rc, out, err = run_cmd(["crontab", "-l"], timeout=10)
    jobs = []
    if rc == 0:
        for i, line in enumerate(out.splitlines()):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            jobs.append({"id": i, "line": line})
    return {"ok": True, "jobs": jobs, "raw": out}


def auto_cron_add(schedule: str, command: str) -> Dict[str, Any]:
    if not which("crontab"):
        return {"ok": False, "message": missing_msg("cronie", "pkg install cronie")}
    schedule = (schedule or "").strip()
    command = (command or "").strip()
    # basic validation: 5 fields
    parts = schedule.split()
    if len(parts) != 5:
        return {"ok": False, "message": "Zeitplan braucht 5 Felder (min hour dom month dow)"}
    if not command or any(c in command for c in "\n\r;"):
        # allow simple commands; block multiline
        if "\n" in command or "\r" in command:
            return {"ok": False, "message": "Ungültiger Befehl"}
    # read existing
    rc, out, _ = run_cmd(["crontab", "-l"], timeout=10)
    lines = out.splitlines() if rc == 0 else []
    new_line = f"{schedule} {command}"
    lines.append(new_line)
    text = "\n".join(lines) + "\n"
    # install via stdin
    try:
        r = subprocess.run(["crontab", "-"], input=text, capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return {"ok": True, "message": f"Job hinzugefügt:\n{new_line}"}
        return {"ok": False, "message": (r.stderr or r.stdout or "Fehler")[:500]}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def auto_cron_delete(line_text: str) -> Dict[str, Any]:
    if not which("crontab"):
        return {"ok": False, "message": missing_msg("cronie", "pkg install cronie")}
    rc, out, _ = run_cmd(["crontab", "-l"], timeout=10)
    if rc != 0:
        return {"ok": False, "message": "Keine Crontab"}
    lines = [ln for ln in out.splitlines() if ln.strip() != line_text.strip()]
    text = "\n".join(lines) + "\n"
    try:
        r = subprocess.run(["crontab", "-"], input=text, capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return {"ok": True, "message": "Job gelöscht"}
        return {"ok": False, "message": (r.stderr or "Fehler")[:400]}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def auto_log_tail(n: int = 50) -> Dict[str, Any]:
    if not AUTO_LOG.exists():
        return {"ok": True, "log": "(noch keine Einträge)"}
    return {"ok": True, "log": read_tail(AUTO_LOG, n)}


def dashboard_data() -> Dict[str, Any]:
    installed = None
    if katalog_sources is not None:
        try: installed = len(katalog_sources.load_installed_names())
        except Exception: pass
    updates = None
    try:
        cache = HOME / ".termux-katalog" / "apt_cache.json"
        if cache.exists():
            data = json.loads(cache.read_text(encoding="utf-8"))
            updates = sum(1 for x in data.get("packages", []) if x.get("has_update"))
    except Exception:
        pass
    services = all_service_status()
    return {"version": VERSION, "managers": detect_managers(),
            "installed_count": installed, "updates_count": updates,
            "system": system_info(),
            "services_running": sum(1 for x in services if x.get("running")),
            "services_total": len(services),
            "backups_count": len(backup_list().get("backups", [])),
            "events_unread": (features.list_events()["unread"]
                              if features is not None else 0)}

def _ver_tuple(v: str):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)

def update_check() -> Dict[str, Any]:
    url = load_settings().get("update_url") or ""
    if not url:
        if features is not None:
            return features.self_update_check()
        return {"ok": False, "message": "Keine Update-URL in den Einstellungen hinterlegt."}
    if not url.startswith("https://"):
        return {"ok": False, "message": "Update-URL muss https:// sein."}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"PkgDash/{VERSION}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read(65536).decode("utf-8", "replace")
        latest = ""
        try:
            latest = str(json.loads(raw).get("version") or "")
        except Exception:
            m = re.search(r"\d+\.\d+\.\d+", raw)
            latest = m.group(0) if m else ""
        if not latest:
            return {"ok": False, "message": "Keine Version in der Antwort gefunden."}
        newer = _ver_tuple(latest) > _ver_tuple(VERSION)
        return {"ok": True, "version": VERSION, "latest": latest, "update_available": newer,
                "message": (f"Update verfügbar: v{latest} (installiert v{VERSION})." if newer
                            else f"PkgDash ist aktuell (v{VERSION}).")}
    except Exception as e:
        return {"ok": False, "message": f"Update-Prüfung fehlgeschlagen: {e}"}

def backup_schedule() -> Dict[str, Any]:
    script = "#!/data/data/com.termux/files/usr/bin/bash\n# PkgDash tägliches Backup\n"
    script += f"cd {HOME} && python3 -c \"import pkgdash; print(pkgdash.backup_create(True, [], False))\" >> {AUTO_LOG} 2>&1\n"
    r = auto_script_save("pkgdash-backup.sh", script)
    if not r.get("ok"):
        return r
    cmd = f"bash {SCRIPTS_DIR}/pkgdash-backup.sh"
    existing = auto_cron_list()
    if existing.get("ok") and any(cmd in (j.get("line") or "") for j in existing.get("jobs", [])):
        return {"ok": True, "message": "Tägliches Backup ist bereits eingerichtet (06:00)."}
    r = auto_cron_add("0 6 * * *", cmd)
    if r.get("ok"):
        r["message"] = "Tägliches Backup um 06:00 eingerichtet (cronie muss laufen: crond)."
    return r

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<title>PkgDash</title>
<style>
:root {
  --bg: #f0f4f8; --card: #fff; --text: #1a1a2e; --muted: #64748b;
  --accent: #2563eb; --accent-h: #1d4ed8; --danger: #dc2626;
  --ok: #16a34a; --border: #e2e8f0; --input: #f8fafc;
  --shadow: 0 1px 3px rgba(0,0,0,.08);
}
[data-theme="dark"] {
  --bg: #0f172a; --card: #1e293b; --text: #f1f5f9; --muted: #94a3b8;
  --accent: #3b82f6; --accent-h: #60a5fa; --danger: #f87171;
  --ok: #4ade80; --border: #334155; --input: #0f172a;
  --shadow: 0 1px 3px rgba(0,0,0,.35);
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg); color: var(--text); line-height: 1.45;
  min-height: 100vh; padding-bottom: 70px;
}
header {
  background: var(--card); border-bottom: 1px solid var(--border);
  padding: 10px 14px; position: sticky; top: 0; z-index: 50;
  display: flex; align-items: center; justify-content: space-between;
  box-shadow: var(--shadow);
}
header h1 { font-size: 1.2rem; font-weight: 700; }
.theme-btn {
  background: none; border: 1px solid var(--border); border-radius: 8px;
  padding: 5px 9px; color: var(--text); cursor: pointer; font-size: 1.05rem;
}
nav {
  display: flex; gap: 3px; overflow-x: auto; padding: 7px 10px;
  background: var(--card); border-bottom: 1px solid var(--border);
  position: sticky; top: 48px; z-index: 40;
  -webkit-overflow-scrolling: touch;
}
nav button {
  flex-shrink: 0; background: transparent; border: none;
  padding: 7px 12px; border-radius: 18px; color: var(--muted);
  font-size: .88rem; cursor: pointer; white-space: nowrap;
}
nav button.active { background: var(--accent); color: #fff; }
main { padding: 14px; max-width: 720px; margin: 0 auto; }
.card {
  background: var(--card); border-radius: 12px; padding: 14px;
  margin-bottom: 14px; box-shadow: var(--shadow); border: 1px solid var(--border);
}
.card h2 { font-size: 1.05rem; margin-bottom: 10px; }
.row { display: flex; gap: 7px; flex-wrap: wrap; margin-bottom: 10px; align-items: center; }
input[type="text"], input[type="search"], input[type="number"], select, textarea {
  background: var(--input); border: 1px solid var(--border); border-radius: 8px;
  padding: 9px 11px; color: var(--text); font-size: .95rem; width: 100%;
}
textarea { min-height: 180px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .8rem; }
input:focus, select:focus, textarea:focus { outline: 2px solid var(--accent); outline-offset: -1px; }
.btn {
  background: var(--accent); color: #fff; border: none; border-radius: 8px;
  padding: 9px 14px; font-size: .92rem; cursor: pointer; white-space: nowrap;
}
.btn:active { background: var(--accent-h); }
.btn:disabled { opacity: .45; cursor: not-allowed; }
.btn-danger { background: var(--danger); }
.btn-outline {
  background: transparent; border: 1px solid var(--border); color: var(--text);
}
.btn-sm { padding: 5px 9px; font-size: .82rem; }
.pkg-list { list-style: none; }
.pkg-item {
  display: flex; align-items: center; gap: 8px;
  padding: 9px 0; border-bottom: 1px solid var(--border);
}
.pkg-item:last-child { border-bottom: none; }
.pkg-item input[type="checkbox"] { width: 17px; height: 17px; flex-shrink: 0; }
.pkg-name { font-weight: 600; flex: 1; word-break: break-all; font-size: .92rem; }
.pkg-ver { color: var(--muted); font-size: .8rem; }
.tabs { display: flex; gap: 4px; margin-bottom: 10px; flex-wrap: wrap; }
.tab {
  padding: 5px 11px; border-radius: 8px; border: 1px solid var(--border);
  background: transparent; color: var(--muted); cursor: pointer; font-size: .82rem;
}
.tab.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.msg { padding: 10px; border-radius: 8px; margin-bottom: 10px; font-size: .88rem; }
.msg-info { background: #eff6ff; color: #1e40af; }
.msg-error { background: #fef2f2; color: #991b1b; }
.msg-ok { background: #f0fdf4; color: #166534; }
[data-theme="dark"] .msg-info { background: #1e3a5f; color: #93c5fd; }
[data-theme="dark"] .msg-error { background: #450a0a; color: #fca5a5; }
[data-theme="dark"] .msg-ok { background: #14532d; color: #86efac; }
#terminal-wrap { display: none; flex-direction: column; height: calc(100vh - 130px); }
#terminal-out {
  flex: 1; background: #0d1117; color: #c9d1d9;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: .78rem; padding: 10px; overflow-y: auto;
  border-radius: 8px 8px 0 0; white-space: pre-wrap; word-break: break-all;
}
#terminal-in {
  display: flex; background: #161b22; border-radius: 0 0 8px 8px;
  border-top: 1px solid #30363d;
}
#term-cmd {
  flex: 1; background: transparent; border: none; color: #c9d1d9;
  font-family: inherit; font-size: .82rem; padding: 11px; outline: none;
}
#term-run, #term-cancel {
  background: #238636; color: #fff; border: none; padding: 0 14px; cursor: pointer;
}
#term-cancel { background: #da3633; display: none; }
.hidden { display: none !important; }

.badge-official { background: #dbeafe; color: #1e40af; }
.badge-third { background: #fef3c7; color: #92400e; }
[data-theme="dark"] .badge-official { background: #1e3a5f; color: #93c5fd; }
[data-theme="dark"] .badge-third { background: #422006; color: #fcd34d; }
.kat-tile {
  background: var(--card); border: 1px solid var(--border); border-radius: 10px;
  padding: 10px; cursor: pointer; min-height: 96px; display: flex; flex-direction: column; gap: 4px;
}
.kat-tile .kn { font-weight: 650; font-size: .88rem; word-break: break-all; }
.kat-tile .ks { font-size: .75rem; color: var(--muted); flex: 1;
  overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }

.footer-note { text-align: center; color: var(--muted); font-size: .75rem; margin-top: 20px; }
.cwd { font-size: .75rem; color: var(--muted); margin-bottom: 6px; }
.svc-card { margin-bottom: 12px; }
.svc-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
.badge {
  display: inline-block; padding: 2px 8px; border-radius: 999px;
  font-size: .72rem; font-weight: 600;
}
.badge-run { background: #dcfce7; color: #166534; }
.badge-stop { background: #fee2e2; color: #991b1b; }
.badge-miss { background: #f1f5f9; color: #64748b; }
[data-theme="dark"] .badge-run { background: #14532d; color: #86efac; }
[data-theme="dark"] .badge-stop { background: #450a0a; color: #fca5a5; }
[data-theme="dark"] .badge-miss { background: #1e293b; color: #94a3b8; }
.log-box {
  background: #0d1117; color: #c9d1d9; font-family: ui-monospace, monospace;
  font-size: .75rem; padding: 10px; border-radius: 8px; max-height: 260px;
  overflow: auto; white-space: pre-wrap; word-break: break-all;
}
.warn-box {
  background: #fff7ed; color: #9a3412; border: 1px solid #fdba74;
  padding: 10px; border-radius: 8px; font-size: .85rem; margin-bottom: 10px;
}
[data-theme="dark"] .warn-box { background: #431407; color: #fdba74; border-color: #9a3412; }
</style>
</head>
<body>
<header>
  <h1>📦 PkgDash <span style="font-size:.75rem;color:var(--muted)">v%%VERSION%%</span></h1>
  <button class="theme-btn" id="themeToggle" title="Theme">🌙</button>
</header>
<nav id="nav">
  <button data-page="home" class="active">Übersicht</button>
  <button data-page="packages">Pakete</button>
  <button data-page="katalog">Katalog</button>
  <button data-page="terminal" id="nav-term" class="hidden">Terminal</button>
  <button data-page="server">Server</button>
  <button data-page="system">System</button>
  <button data-page="files">Dateien</button>
  <button data-page="backup">Backup</button>
  <button data-page="git">Git</button>
  <button data-page="auto">Auto</button>
  <button data-page="settings">Einstellungen</button>
</nav>
<main id="main">
  <div id="page-home">
    <div class="card"><h2>Übersicht</h2><div id="dash-cards" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px"></div>
    <div class="row" style="margin-top:10px"><button class="btn btn-sm btn-outline" id="dash-refresh">Aktualisieren</button>
    <button class="btn btn-sm btn-outline" id="dash-update-check">Auf Updates prüfen</button></div>
    <div id="dash-msg"></div></div>
  </div>
  <div id="page-settings" class="hidden">
    <div class="card"><h2>Einstellungen</h2>
      <label style="font-size:.85rem">Port (wirkt beim nächsten Start)</label>
      <input type="number" id="set-port" min="1024" max="65535">
      <label style="font-size:.85rem">Design</label>
      <select id="set-theme"><option value="dark">Dunkel</option><option value="light">Hell</option></select>
      <label style="font-size:.85rem">Update-Prüf-URL (https, JSON mit {"version":"x.y.z"} oder Text)</label>
      <input type="text" id="set-update-url" placeholder="https://…/version.json">
      <p style="font-size:.82rem;color:var(--muted);margin:8px 0">Bind-Adresse bleibt aus Sicherheitsgründen 127.0.0.1 (nur dieses Gerät).</p>
      <div class="row"><button class="btn btn-sm" id="set-save">Speichern</button>
      <button class="btn btn-sm btn-danger" id="set-newkey">Neuen Zugangsschlüssel erzeugen</button></div>
      <div id="set-msg"></div>
    </div>
  </div>
  <div id="page-packages" class="hidden">
    <div class="card">
      <h2>Paket-Manager</h2>
      <div class="tabs" id="mgr-tabs"></div>
      <div class="row">
        <input type="search" id="pkg-search" placeholder="Paket suchen…" style="flex:1">
        <button class="btn" id="btn-search">Suchen</button>
      </div>
      <div class="row">
        <button class="btn btn-sm btn-outline" id="btn-outdated">Veraltet</button>
        <button class="btn btn-sm btn-outline" id="btn-installed">Installiert</button>
        <button class="btn btn-sm btn-outline" id="btn-favs">Favoriten</button>
        <button class="btn btn-sm btn-outline" id="btn-sets">Sets</button>
        <button class="btn btn-sm btn-outline" id="btn-cache">Cache leeren</button>
      </div>
      <div id="pkg-msg"></div>
      <div class="row" id="bulk-actions" style="display:none">
        <button class="btn btn-sm" id="btn-bulk-install">Ausgewählte installieren</button>
        <button class="btn btn-sm btn-danger" id="btn-bulk-remove">Ausgewählte entfernen</button>
      </div>
      <ul class="pkg-list" id="pkg-list"></ul>
    </div>
    <div class="card hidden" id="pkg-detail">
      <h2 id="detail-name"></h2>
      <pre id="detail-info" style="white-space:pre-wrap;font-size:.82rem;max-height:280px;overflow:auto;background:var(--input);padding:10px;border-radius:8px"></pre>
      <div class="row" style="margin-top:10px">
        <button class="btn" id="btn-install">Installieren</button>
        <button class="btn btn-danger" id="btn-remove">Entfernen</button>
        <button class="btn btn-outline" id="btn-update">Aktualisieren</button>
        <button class="btn btn-outline" id="btn-fav-toggle">★ Favorit</button>
      </div>
    </div>
  </div>


  <div id="page-katalog" class="hidden">
    <div class="card">
      <h2>Termux-Katalog</h2>
      <p style="font-size:.85rem;color:var(--muted);margin-bottom:10px">
        Shop-Ansicht aller apt-Pakete. Offline-Cache unter ~/.termux-katalog/
      </p>
      <div class="row">
        <input type="search" id="kat-q" placeholder="Im Katalog suchen…" style="flex:1">
        <button class="btn" id="kat-search">Suchen</button>
        <button class="btn btn-sm btn-outline" id="kat-refresh">↻</button>
      </div>
      <div class="row">
        <select id="kat-cat" style="flex:1"><option value="">Kategorie</option></select>
        <select id="kat-src" style="flex:1"><option value="">Quelle</option></select>
        <select id="kat-sort" style="flex:1">
          <option value="name">Name</option>
          <option value="size">Größe</option>
          <option value="category">Kategorie</option>
        </select>
        <button class="btn btn-sm btn-outline" id="kat-inst">Nur installiert</button>
        <button class="btn btn-sm btn-outline" id="kat-favs">★ Favoriten</button>
      </div>
      <div id="kat-msg"></div>
      <div id="kat-grid" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px"></div>
      <div class="row" style="justify-content:center;margin-top:12px">
        <button class="btn btn-sm btn-outline" id="kat-prev">Zurück</button>
        <span id="kat-page" style="font-size:.85rem;color:var(--muted)">–</span>
        <button class="btn btn-sm btn-outline" id="kat-next">Weiter</button>
      </div>
    </div>
    <div class="card hidden" id="kat-detail">
      <button class="btn btn-sm btn-outline" id="kat-back">← Zurück</button>
      <h2 id="kat-d-name" style="margin-top:10px"></h2>
      <div id="kat-d-badges" style="margin:6px 0"></div>
      <p id="kat-d-short" style="color:var(--muted);font-size:.9rem"></p>
      <p id="kat-d-meta" style="font-size:.82rem;color:var(--muted)"></p>
      <pre id="kat-d-desc" style="white-space:pre-wrap;font-size:.85rem;max-height:220px;overflow:auto;background:var(--input);padding:10px;border-radius:8px;margin:10px 0"></pre>
      <div class="cmd-box" id="kat-d-cmd" style="background:var(--input);padding:10px;border-radius:8px;font-family:monospace;font-size:.8rem;margin-bottom:10px"></div>
      <div class="row" id="kat-d-actions" style="margin-bottom:10px">
        <button class="btn" id="kat-install">Installieren</button>
        <button class="btn btn-outline" id="kat-update">Aktualisieren</button>
        <button class="btn btn-danger" id="kat-remove">Entfernen</button>
        <button class="btn btn-outline" id="kat-fav">★ Favorit</button>
      </div>
      <div id="kat-d-action-msg"></div>
      <div id="kat-d-deps" style="display:flex;flex-wrap:wrap;gap:6px"></div>
      <div class="row" style="margin-top:10px">
        <a id="kat-d-home" href="#" target="_blank" rel="noopener" class="btn btn-sm btn-outline hidden">Projektseite</a>
      </div>
    </div>
  </div>

  <div id="page-terminal" class="hidden">
    <div class="cwd" id="term-cwd"></div>
    <div id="terminal-wrap" style="display:flex">
      <div id="terminal-out"></div>
      <div id="terminal-in">
        <input type="text" id="term-cmd" placeholder="Befehl eingeben…" autocomplete="off" spellcheck="false">
        <button id="term-run">▶</button>
        <button id="term-cancel">■</button>
      </div>
    </div>
    <div class="card" style="margin-top:12px">
      <h2>Gespeicherte Befehle</h2>
      <div class="row">
        <input type="text" id="save-cmd-name" placeholder="Name" style="max-width:110px">
        <input type="text" id="save-cmd-value" placeholder="Befehl" style="flex:1">
        <button class="btn btn-sm" id="btn-save-cmd">Speichern</button>
      </div>
      <ul class="pkg-list" id="saved-cmds"></ul>
    </div>
  </div>

  <!-- SERVER -->
  <div id="page-server" class="hidden">
    <div class="card">
      <h2>Dienste</h2>
      <p style="font-size:.85rem;color:var(--muted);margin-bottom:10px">
        Standardmäßig nur 127.0.0.1. Freigabe im WLAN nur nach Warnung.
      </p>
      <div id="svc-msg"></div>
      <div id="svc-list"></div>
    </div>
    <div class="card hidden" id="svc-detail">
      <h2 id="svc-detail-title">Dienst</h2>
      <div class="row">
        <button class="btn btn-sm" id="svc-start">Start</button>
        <button class="btn btn-sm btn-danger" id="svc-stop">Stopp</button>
        <button class="btn btn-sm btn-outline" id="svc-restart">Neustart</button>
        <button class="btn btn-sm btn-outline" id="svc-logs-btn">Logs</button>
        <button class="btn btn-sm btn-outline" id="svc-conf-btn">Konfiguration</button>
      </div>
      <div class="row">
        <label style="font-size:.85rem">Port</label>
        <input type="number" id="svc-port" min="1" max="65535" style="width:100px">
        <label style="font-size:.85rem">Bind</label>
        <select id="svc-bind" style="width:130px">
          <option value="127.0.0.1">127.0.0.1</option>
          <option value="0.0.0.0">0.0.0.0 (WLAN)</option>
        </select>
        <button class="btn btn-sm" id="svc-port-save">Speichern</button>
      </div>
      <div id="svc-wlan-warn" class="warn-box hidden">
        <strong>Achtung:</strong> 0.0.0.0 macht den Dienst im gesamten WLAN erreichbar.
        Nur verwenden, wenn du die Risiken kennst (Passwörter, Firewall, etc.).
      </div>
      <div id="svc-log-wrap" class="hidden">
        <h3 style="font-size:.95rem;margin:10px 0 6px">Live-Logs</h3>
        <div class="log-box" id="svc-log"></div>
        <button class="btn btn-sm btn-outline" id="svc-log-refresh" style="margin-top:6px">Aktualisieren</button>
      </div>
      <div id="svc-conf-wrap" class="hidden">
        <h3 style="font-size:.95rem;margin:10px 0 6px">Konfiguration <span id="svc-conf-path" style="font-size:.75rem;color:var(--muted)"></span></h3>
        <textarea id="svc-conf-text"></textarea>
        <div class="row" style="margin-top:8px">
          <button class="btn btn-sm" id="svc-conf-save">Speichern (mit Backup + Prüfung)</button>
        </div>
      </div>
    </div>
  </div>

  <div id="page-system" class="hidden">
    <div class="card">
      <h2>Systemübersicht</h2>
      <div id="sys-info" class="msg msg-info">Lade…</div>
      <button class="btn btn-sm btn-outline" id="sys-refresh">Aktualisieren</button>
    </div>
    <div class="card">
      <h2>Prozesse</h2>
      <div class="row">
        <input type="search" id="proc-q" placeholder="Filtern…" style="flex:1">
        <button class="btn btn-sm" id="proc-search">Suchen</button>
      </div>
      <ul class="pkg-list" id="proc-list"></ul>
    </div>
    <div class="card">
      <h2>Größte Pakete</h2>
      <button class="btn btn-sm btn-outline" id="sys-pkgs">Laden</button>
      <ul class="pkg-list" id="big-pkgs"></ul>
    </div>
    <div class="card">
      <h2>Größte Dateien (Home)</h2>
      <button class="btn btn-sm btn-outline" id="sys-files">Laden</button>
      <ul class="pkg-list" id="big-files"></ul>
    </div>
  </div>

  <div id="page-files" class="hidden">
    <div class="card">
      <h2>Dateimanager</h2>
      <div class="row">
        <input type="text" id="fm-path" style="flex:1" placeholder="Pfad">
        <button class="btn btn-sm" id="fm-go">Öffnen</button>
        <button class="btn btn-sm btn-outline" id="fm-up">↑</button>
      </div>
      <div class="row">
        <input type="search" id="fm-search" placeholder="Suchen…" style="flex:1">
        <button class="btn btn-sm btn-outline" id="fm-search-btn">Suchen</button>
        <button class="btn btn-sm btn-outline" id="fm-newfile">Neue Datei</button>
        <button class="btn btn-sm btn-outline" id="fm-newdir">Neuer Ordner</button>
      </div>
      <div id="fm-msg"></div>
      <ul class="pkg-list" id="fm-list"></ul>
    </div>
    <div class="card hidden" id="fm-editor">
      <h2 id="fm-edit-title">Editor</h2>
      <textarea id="fm-content" style="min-height:240px"></textarea>
      <div class="row" style="margin-top:8px">
        <button class="btn btn-sm" id="fm-save">Speichern</button>
        <button class="btn btn-sm btn-outline" id="fm-download">Download</button>
      </div>
    </div>
  </div>

  <div id="page-backup" class="hidden">
    <div class="card">
      <h2>Backup erstellen</h2>
      <label style="font-size:.9rem"><input type="checkbox" id="bk-pkgs" checked> Paketlisten</label><br>
      <label style="font-size:.9rem"><input type="checkbox" id="bk-keys"> Private Schlüssel (.ssh) einschließen</label>
      <div class="row" style="margin-top:8px">
        <input type="text" id="bk-folders" placeholder="Ordner (kommagetrennt, relativ zu Home)" style="flex:1">
        <button class="btn" id="bk-create">Sichern</button>
        <button class="btn btn-sm btn-outline" id="bk-schedule">Täglich 06:00 sichern (Cron)</button>
      </div>
      <div id="bk-msg"></div>
    </div>
    <div class="card">
      <h2>Vorhandene Backups</h2>
      <button class="btn btn-sm btn-outline" id="bk-refresh">Aktualisieren</button>
      <ul class="pkg-list" id="bk-list"></ul>
      <pre id="bk-preview" class="log-box hidden" style="margin-top:10px"></pre>
    </div>
  </div>

  <div id="page-git" class="hidden">
    <div class="card">
      <h2>Git</h2>
      <div class="row">
        <input type="text" id="git-path" placeholder="Repo-Pfad (z.B. ~/projekt)" style="flex:1">
        <button class="btn btn-sm" id="git-status">Status</button>
      </div>
      <div class="row">
        <input type="text" id="git-url" placeholder="Clone-URL (https://…)" style="flex:1">
        <input type="text" id="git-dest" placeholder="Zielordner" style="max-width:120px">
        <button class="btn btn-sm" id="git-clone">Klonen</button>
      </div>
      <div class="row">
        <button class="btn btn-sm btn-outline" id="git-pull">Pull</button>
        <button class="btn btn-sm btn-outline" id="git-push">Push</button>
        <button class="btn btn-sm btn-outline" id="git-log">Log</button>
        <button class="btn btn-sm btn-outline" id="git-branches">Branches</button>
      </div>
      <div class="row">
        <input type="text" id="git-msg" placeholder="Commit-Message" style="flex:1">
        <button class="btn btn-sm" id="git-commit">Commit</button>
      </div>
      <div class="row">
        <input type="text" id="git-branch" placeholder="Branch-Name" style="flex:1">
        <button class="btn btn-sm btn-outline" id="git-checkout">Checkout</button>
      </div>
      <div id="git-msg-box"></div>
      <pre id="git-out" class="log-box"></pre>
    </div>
  </div>

  <div id="page-auto" class="hidden">
    <div class="card">
      <h2>Skript-Bibliothek</h2>
      <div class="row">
        <input type="text" id="sc-name" placeholder="Name (z.B. backup.sh)" style="max-width:160px">
        <button class="btn btn-sm" id="sc-new">Neu/Laden</button>
        <button class="btn btn-sm btn-outline" id="sc-run">Ausführen</button>
        <button class="btn btn-sm btn-danger" id="sc-del">Löschen</button>
      </div>
      <textarea id="sc-content" placeholder="#!/data/data/com.termux/files/usr/bin/bash"></textarea>
      <div class="row" style="margin-top:8px">
        <button class="btn btn-sm" id="sc-save">Speichern</button>
      </div>
      <ul class="pkg-list" id="sc-list"></ul>
      <div id="sc-msg"></div>
    </div>
    <div class="card">
      <h2>Cron-Jobs (cronie)</h2>
      <div class="row">
        <input type="text" id="cron-sched" placeholder="0 6 * * *" style="max-width:140px">
        <input type="text" id="cron-cmd" placeholder="Befehl oder Skript-Pfad" style="flex:1">
        <button class="btn btn-sm" id="cron-add">Hinzufügen</button>
      </div>
      <button class="btn btn-sm btn-outline" id="cron-refresh">Jobs laden</button>
      <ul class="pkg-list" id="cron-list"></ul>
      <div id="cron-msg"></div>
    </div>
    <div class="card">
      <h2>Protokoll</h2>
      <button class="btn btn-sm btn-outline" id="auto-log-btn">Aktualisieren</button>
      <pre id="auto-log" class="log-box"></pre>
    </div>
  </div>
</main>
<div class="footer-note">PkgDash · Nur 127.0.0.1 · Schlüsselgeschützt</div>

<script>
const KEY = "%%KEY%%";
const HAS_TERM = %%HAS_TERM%%;
let currentMgr = null;
let selectedPkgs = new Set();
let currentPkg = null;
let termHistory = [];
let termHistIdx = -1;
let currentSvc = null;

const theme = localStorage.getItem("pkgdash-theme") || "%%THEME%%";
document.documentElement.setAttribute("data-theme", theme);
document.getElementById("themeToggle").textContent = theme === "dark" ? "☀️" : "🌙";
document.getElementById("themeToggle").onclick = () => {
  const t = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", t);
  localStorage.setItem("pkgdash-theme", t);
  document.getElementById("themeToggle").textContent = t === "dark" ? "☀️" : "🌙";
};

if (HAS_TERM) document.getElementById("nav-term").classList.remove("hidden");
document.querySelectorAll("nav button").forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll("nav button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    document.querySelectorAll("main > div").forEach(p => p.classList.add("hidden"));
    document.getElementById("page-" + btn.dataset.page).classList.remove("hidden");
    if (btn.dataset.page === "terminal") document.getElementById("term-cmd").focus();
    if (btn.dataset.page === "server") loadServices();
    if (btn.dataset.page === "katalog") katSearch();
    if (btn.dataset.page === "system") loadSystem();
    if (btn.dataset.page === "files") fmOpen(document.getElementById("fm-path").value || "");
    if (btn.dataset.page === "backup") loadBackups();
    if (btn.dataset.page === "auto") { loadScripts(); loadCron(); }
    if (btn.dataset.page === "home") loadDashboard();
    if (btn.dataset.page === "settings") loadSettings();
  };
});

async function api(path, opts = {}) {
  const headers = Object.assign({"X-PkgDash-Key": KEY}, opts.headers || {});
  const r = await fetch(path, Object.assign({}, opts, {headers}));
  if (r.status === 401) { alert("Ungültiger Schlüssel – Seite neu laden"); throw new Error("auth"); }
  if (r.status === 403) { alert("Zugriff verweigert"); throw new Error("forbidden"); }
  const ct = r.headers.get("content-type") || "";
  if (ct.includes("application/json")) return r.json();
  return r.text();
}

function esc(x) { return String(x ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
function showMsg(el, text, type = "info") {
  el.innerHTML = text ? `<div class="msg msg-${type}" style="white-space:pre-wrap">${esc(text)}</div>` : "";
}

/* ---- Packages (Etappe 1) ---- */
async function loadManagers() {
  const data = await api("/api/managers");
  const tabs = document.getElementById("mgr-tabs");
  tabs.innerHTML = "";
  if (!data.managers.length) {
    showMsg(document.getElementById("pkg-msg"), "Keine Paket-Manager gefunden. In Termux ist „pkg“ Standard.", "error");
    return;
  }
  data.managers.forEach((m, i) => {
    const b = document.createElement("button");
    b.className = "tab" + (i === 0 ? " active" : "");
    b.textContent = m;
    b.onclick = () => {
      document.querySelectorAll("#mgr-tabs .tab").forEach(t => t.classList.remove("active"));
      b.classList.add("active");
      currentMgr = m;
      selectedPkgs.clear();
      updateBulk();
      document.getElementById("pkg-list").innerHTML = "";
      document.getElementById("pkg-detail").classList.add("hidden");
      document.getElementById("pkg-msg").innerHTML = "";
    };
    tabs.appendChild(b);
  });
  currentMgr = data.managers[0];
}
function updateBulk() {
  document.getElementById("bulk-actions").style.display = selectedPkgs.size ? "flex" : "none";
}
function renderPkgList(items) {
  const ul = document.getElementById("pkg-list");
  ul.innerHTML = "";
  if (!items || !items.length) {
    ul.innerHTML = "<li style='color:var(--muted);padding:12px 0'>Keine Treffer</li>";
    return;
  }
  items.forEach(p => {
    const name = typeof p === "string" ? p : (p.name || p);
    const ver = typeof p === "object" ? (p.version || "") : "";
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `
      <input type="checkbox" data-name="${name}" ${selectedPkgs.has(name) ? "checked" : ""}>
      <span class="pkg-name">${name}</span>
      ${ver ? `<span class="pkg-ver">${ver}</span>` : ""}
      <button class="btn btn-sm btn-outline" data-info="${name}">Info</button>`;
    li.querySelector("input").onchange = e => {
      if (e.target.checked) selectedPkgs.add(name); else selectedPkgs.delete(name);
      updateBulk();
    };
    li.querySelector("[data-info]").onclick = () => showDetail(name);
    ul.appendChild(li);
  });
}
async function showDetail(name) {
  currentPkg = name;
  showMsg(document.getElementById("pkg-msg"), "Lade Info…");
  const data = await api(`/api/pkg/info?mgr=${encodeURIComponent(currentMgr)}&name=${encodeURIComponent(name)}`);
  document.getElementById("detail-name").textContent = name;
  document.getElementById("detail-info").textContent = data.info || data.message || "Keine Info";
  document.getElementById("pkg-detail").classList.remove("hidden");
  document.getElementById("pkg-detail").scrollIntoView({behavior:"smooth"});
  document.getElementById("pkg-msg").innerHTML = "";
}
document.getElementById("btn-search").onclick = async () => {
  const q = document.getElementById("pkg-search").value.trim();
  if (!q) return;
  showMsg(document.getElementById("pkg-msg"), "Suche…");
  try {
    const data = await api(`/api/pkg/search?mgr=${encodeURIComponent(currentMgr)}&q=${encodeURIComponent(q)}`);
    if (data.error) showMsg(document.getElementById("pkg-msg"), data.error, "error");
    else {
      showMsg(document.getElementById("pkg-msg"), `${data.results.length} Treffer`, "ok");
      renderPkgList(data.results);
    }
  } catch (e) {
    showMsg(document.getElementById("pkg-msg"), "Fehler: " + e.message, "error");
  }
};
document.getElementById("pkg-search").onkeydown = e => { if (e.key === "Enter") document.getElementById("btn-search").click(); };
document.getElementById("btn-installed").onclick = async () => {
  showMsg(document.getElementById("pkg-msg"), "Lade installierte Pakete…");
  const data = await api(`/api/pkg/list?mgr=${encodeURIComponent(currentMgr)}`);
  if (data.error) showMsg(document.getElementById("pkg-msg"), data.error, "error");
  else {
    showMsg(document.getElementById("pkg-msg"), `${data.packages.length} installiert`, "ok");
    renderPkgList(data.packages);
  }
};
document.getElementById("btn-outdated").onclick = async () => {
  showMsg(document.getElementById("pkg-msg"), "Prüfe auf Updates…");
  const data = await api(`/api/pkg/outdated?mgr=${encodeURIComponent(currentMgr)}`);
  if (data.error) showMsg(document.getElementById("pkg-msg"), data.error, "error");
  else {
    showMsg(document.getElementById("pkg-msg"), `${data.packages.length} veraltet`, data.packages.length ? "info" : "ok");
    renderPkgList(data.packages);
  }
};
document.getElementById("btn-favs").onclick = async () => {
  const data = await api("/api/favorites");
  const list = (data.favorites || []).filter(f => f.mgr === currentMgr).map(f => f.name);
  showMsg(document.getElementById("pkg-msg"), `${list.length} Favoriten`, "info");
  renderPkgList(list);
};
document.getElementById("btn-sets").onclick = async () => {
  const data = await api("/api/sets");
  const ul = document.getElementById("pkg-list");
  ul.innerHTML = "";
  if (!(data.sets || []).length) {
    showMsg(document.getElementById("pkg-msg"), "Keine Sets.", "info");
    return;
  }
  showMsg(document.getElementById("pkg-msg"), "", "info");
  data.sets.forEach(s => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `<span class="pkg-name">${esc(s.name)}</span>
      <span class="pkg-ver">${(s.packages||[]).length} Pakete</span>
      <button class="btn btn-sm" data-set="${s.name}">Installieren</button>`;
    li.querySelector("button").onclick = () => installSet(s.name);
    ul.appendChild(li);
  });
};
document.getElementById("btn-cache").onclick = async () => {
  if (!confirm("Paket-Cache wirklich leeren?")) return;
  showMsg(document.getElementById("pkg-msg"), "Leere Cache…");
  const data = await api(`/api/pkg/cache?mgr=${encodeURIComponent(currentMgr)}`, {method:"POST"});
  showMsg(document.getElementById("pkg-msg"), data.message || "Fertig", data.ok ? "ok" : "error");
};
document.getElementById("btn-install").onclick = () => doAction("install");
document.getElementById("btn-remove").onclick = () => {
  if (!confirm(`„${currentPkg}“ wirklich entfernen?`)) return;
  doAction("remove");
};
document.getElementById("btn-update").onclick = () => doAction("update");
document.getElementById("btn-fav-toggle").onclick = async () => {
  await api("/api/favorites", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({mgr: currentMgr, name: currentPkg, action: "toggle"})
  });
  alert("Favorit aktualisiert");
};
async function doAction(action) {
  if (!currentPkg) return;
  showMsg(document.getElementById("pkg-msg"), action + "…");
  const data = await api("/api/pkg/action", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({mgr: currentMgr, name: currentPkg, action})
  });
  showMsg(document.getElementById("pkg-msg"), data.message || (data.ok ? "OK" : "Fehler"), data.ok ? "ok" : "error");
}
document.getElementById("btn-bulk-install").onclick = async () => {
  if (!selectedPkgs.size) return;
  if (!confirm(selectedPkgs.size + " Pakete installieren?")) return;
  showMsg(document.getElementById("pkg-msg"), "Installiere…");
  const data = await api("/api/pkg/bulk", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({mgr: currentMgr, names: [...selectedPkgs], action: "install"})
  });
  showMsg(document.getElementById("pkg-msg"), data.message, data.ok ? "ok" : "error");
};
document.getElementById("btn-bulk-remove").onclick = async () => {
  if (!selectedPkgs.size) return;
  if (!confirm(selectedPkgs.size + " Pakete wirklich entfernen?")) return;
  showMsg(document.getElementById("pkg-msg"), "Entferne…");
  const data = await api("/api/pkg/bulk", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({mgr: currentMgr, names: [...selectedPkgs], action: "remove"})
  });
  showMsg(document.getElementById("pkg-msg"), data.message, data.ok ? "ok" : "error");
};
async function installSet(name) {
  if (!confirm("Set „" + name + "“ installieren?")) return;
  showMsg(document.getElementById("pkg-msg"), "Installiere Set…");
  const data = await api("/api/sets/install", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({name})
  });
  showMsg(document.getElementById("pkg-msg"), data.message, data.ok ? "ok" : "error");
}

/* ---- Terminal ---- */
if (HAS_TERM) {
  const out = document.getElementById("terminal-out");
  const inp = document.getElementById("term-cmd");
  function appendOut(t) {
    out.textContent += t;
    out.scrollTop = out.scrollHeight;
  }
  async function refreshCwd() {
    try {
      const d = await api("/api/terminal/cwd");
      document.getElementById("term-cwd").textContent = "📁 " + (d.cwd || "");
    } catch(e) {}
  }
  refreshCwd();
  document.getElementById("term-run").onclick = runTerm;
  inp.onkeydown = e => {
    if (e.key === "Enter") runTerm();
    if (e.key === "ArrowUp") {
      e.preventDefault();
      if (termHistIdx < termHistory.length - 1) {
        termHistIdx++;
        inp.value = termHistory[termHistory.length - 1 - termHistIdx] || "";
      }
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (termHistIdx > 0) {
        termHistIdx--;
        inp.value = termHistory[termHistory.length - 1 - termHistIdx] || "";
      } else { termHistIdx = -1; inp.value = ""; }
    }
  };
  async function runTerm() {
    const cmd = inp.value.trim();
    if (!cmd) return;
    termHistory.push(cmd);
    if (termHistory.length > 100) termHistory.shift();
    termHistIdx = -1;
    appendOut("$ " + cmd + "\n");
    inp.value = "";
    document.getElementById("term-run").style.display = "none";
    document.getElementById("term-cancel").style.display = "block";
    try {
      const data = await api("/api/terminal", {
        method: "POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({cmd})
      });
      appendOut((data.output || "") + (data.error ? "\n[stderr] " + data.error : "") + "\n");
      if (data.cwd) document.getElementById("term-cwd").textContent = "📁 " + data.cwd;
    } catch (e) {
      appendOut("[Fehler] " + e.message + "\n");
    }
    document.getElementById("term-run").style.display = "block";
    document.getElementById("term-cancel").style.display = "none";
  }
  document.getElementById("term-cancel").onclick = async () => {
    await api("/api/terminal/cancel", {method:"POST"});
    appendOut("\n^C (abgebrochen)\n");
    document.getElementById("term-run").style.display = "block";
    document.getElementById("term-cancel").style.display = "none";
  };
  async function loadSaved() {
    const data = await api("/api/terminal/saved");
    const ul = document.getElementById("saved-cmds");
    ul.innerHTML = "";
    (data.commands || []).forEach(c => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = `<span class="pkg-name">${esc(c.name)}</span>
        <span class="pkg-ver">${c.cmd}</span>
        <button class="btn btn-sm" data-run>▶</button>
        <button class="btn btn-sm btn-danger" data-del>✕</button>`;
      li.querySelector("[data-run]").onclick = () => { inp.value = c.cmd; runTerm(); };
      li.querySelector("[data-del]").onclick = async () => {
        if (!confirm("Löschen?")) return;
        await api("/api/terminal/saved", {
          method: "POST",
          headers: {"Content-Type":"application/json"},
          body: JSON.stringify({action:"delete", name: c.name})
        });
        loadSaved();
      };
      ul.appendChild(li);
    });
  }
  document.getElementById("btn-save-cmd").onclick = async () => {
    const name = document.getElementById("save-cmd-name").value.trim();
    const cmd = document.getElementById("save-cmd-value").value.trim();
    if (!name || !cmd) return;
    await api("/api/terminal/saved", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({action:"add", name, cmd})
    });
    document.getElementById("save-cmd-name").value = "";
    document.getElementById("save-cmd-value").value = "";
    loadSaved();
  };
  loadSaved();
}

/* ---- Server-Modul ---- */
async function loadServices() {
  const data = await api("/api/server/status");
  const box = document.getElementById("svc-list");
  box.innerHTML = "";
  (data.services || []).forEach(s => {
    const div = document.createElement("div");
    div.className = "svc-card card";
    div.style.padding = "12px";
    let badge = s.installed
      ? (s.running ? '<span class="badge badge-run">läuft</span>' : '<span class="badge badge-stop">gestoppt</span>')
      : '<span class="badge badge-miss">nicht installiert</span>';
    div.innerHTML = `
      <div class="svc-head">
        <strong style="flex:1">${s.label}</strong>
        ${badge}
        ${s.running && s.pid ? '<span class="pkg-ver">PID '+s.pid+'</span>' : ''}
        ${s.port ? '<span class="pkg-ver">'+s.bind+':'+s.port+'</span>' : ''}
      </div>
      ${!s.installed && s.install_how ? '<pre style="font-size:.78rem;color:var(--muted);white-space:pre-wrap;margin-bottom:8px">'+s.install_how+'</pre>' : ''}
      <button class="btn btn-sm btn-outline" data-sid="${s.id}">Details</button>
    `;
    div.querySelector("button").onclick = () => openSvc(s.id);
    box.appendChild(div);
  });
}

async function openSvc(sid) {
  currentSvc = sid;
  const data = await api("/api/server/status?id=" + encodeURIComponent(sid));
  const s = data.service || data;
  document.getElementById("svc-detail").classList.remove("hidden");
  document.getElementById("svc-detail-title").textContent = s.label || sid;
  document.getElementById("svc-port").value = s.port || "";
  document.getElementById("svc-bind").value = s.bind || "127.0.0.1";
  document.getElementById("svc-log-wrap").classList.add("hidden");
  document.getElementById("svc-conf-wrap").classList.add("hidden");
  document.getElementById("svc-wlan-warn").classList.add("hidden");
  document.getElementById("svc-detail").scrollIntoView({behavior:"smooth"});
  showMsg(document.getElementById("svc-msg"), "", "info");
}

document.getElementById("svc-bind").onchange = () => {
  const v = document.getElementById("svc-bind").value;
  document.getElementById("svc-wlan-warn").classList.toggle("hidden", v !== "0.0.0.0");
};

document.getElementById("svc-start").onclick = async () => {
  if (!currentSvc) return;
  const bind = document.getElementById("svc-bind").value;
  const port = parseInt(document.getElementById("svc-port").value, 10) || undefined;
  if (bind === "0.0.0.0") {
    if (!confirm("WARNUNG: Der Dienst wird im gesamten WLAN erreichbar.\nWirklich fortfahren?")) return;
  }
  showMsg(document.getElementById("svc-msg"), "Starte…");
  const data = await api("/api/server/start", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({id: currentSvc, bind, port})
  });
  showMsg(document.getElementById("svc-msg"), data.message, data.ok ? "ok" : "error");
  loadServices();
};
document.getElementById("svc-stop").onclick = async () => {
  if (!currentSvc) return;
  if (!confirm("Dienst wirklich stoppen?")) return;
  showMsg(document.getElementById("svc-msg"), "Stoppe…");
  const data = await api("/api/server/stop", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({id: currentSvc})
  });
  showMsg(document.getElementById("svc-msg"), data.message, data.ok ? "ok" : "error");
  loadServices();
};
document.getElementById("svc-restart").onclick = async () => {
  if (!currentSvc) return;
  showMsg(document.getElementById("svc-msg"), "Neustart…");
  const data = await api("/api/server/restart", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({id: currentSvc})
  });
  showMsg(document.getElementById("svc-msg"), data.message, data.ok ? "ok" : "error");
  loadServices();
};
document.getElementById("svc-port-save").onclick = async () => {
  if (!currentSvc) return;
  const bind = document.getElementById("svc-bind").value;
  const port = parseInt(document.getElementById("svc-port").value, 10);
  if (bind === "0.0.0.0" && !confirm("WLAN-Freigabe (0.0.0.0) wirklich speichern?")) return;
  const data = await api("/api/server/port", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({id: currentSvc, port, bind})
  });
  showMsg(document.getElementById("svc-msg"), data.message, data.ok ? "ok" : "error");
};
document.getElementById("svc-logs-btn").onclick = async () => {
  if (!currentSvc) return;
  document.getElementById("svc-log-wrap").classList.remove("hidden");
  document.getElementById("svc-conf-wrap").classList.add("hidden");
  const data = await api("/api/server/logs?id=" + encodeURIComponent(currentSvc));
  document.getElementById("svc-log").textContent = data.log || data.message || "";
};
document.getElementById("svc-log-refresh").onclick = () => document.getElementById("svc-logs-btn").click();
document.getElementById("svc-conf-btn").onclick = async () => {
  if (!currentSvc) return;
  document.getElementById("svc-conf-wrap").classList.remove("hidden");
  document.getElementById("svc-log-wrap").classList.add("hidden");
  const data = await api("/api/server/config?id=" + encodeURIComponent(currentSvc));
  if (!data.ok) {
    showMsg(document.getElementById("svc-msg"), data.message || "Keine Config", "error");
    document.getElementById("svc-conf-wrap").classList.add("hidden");
    return;
  }
  document.getElementById("svc-conf-path").textContent = data.path || "";
  document.getElementById("svc-conf-text").value = data.content || "";
};
document.getElementById("svc-conf-save").onclick = async () => {
  if (!currentSvc) return;
  if (!confirm("Konfiguration speichern?\nEs wird eine Sicherungskopie angelegt und (falls möglich) die Syntax geprüft.")) return;
  const content = document.getElementById("svc-conf-text").value;
  showMsg(document.getElementById("svc-msg"), "Speichere…");
  const data = await api("/api/server/config", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({id: currentSvc, content})
  });
  showMsg(document.getElementById("svc-msg"), data.message, data.ok ? "ok" : "error");
};


/* ---- System ---- */
async function loadSystem() {
  const data = await api("/api/system/info");
  const r = data.ram || {};
  const bat = data.battery || {};
  let batStr = bat.percentage != null ? (bat.percentage + "% " + (bat.status || "")) : (bat.status || bat.hint || "n/v");
  document.getElementById("sys-info").innerHTML = `
    <strong>RAM:</strong> ${r.used_mb ?? "n/v"} / ${r.total_mb ?? "n/v"} MB frei ${r.available_mb ?? "n/v"}<br>
    <strong>Speicher Home:</strong> ${data.disk_home?.used_mb ?? "n/v"} / ${data.disk_home?.total_mb ?? "n/v"} MB<br>
    <strong>Laufzeit:</strong> ${data.uptime || "n/v"}<br>
    <strong>IP:</strong> ${(data.ips || []).join(", ")}<br>
    <strong>Akku:</strong> ${batStr}
  `;
}
document.getElementById("sys-refresh").onclick = loadSystem;
document.getElementById("proc-search").onclick = async () => {
  const q = document.getElementById("proc-q").value;
  const data = await api("/api/system/processes?q=" + encodeURIComponent(q));
  const ul = document.getElementById("proc-list");
  ul.innerHTML = "";
  (data.processes || []).forEach(p => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `<span class="pkg-name">${p.pid} ${esc(p.cmd)}</span>
      <span class="pkg-ver">CPU ${p.cpu} MEM ${p.mem}</span>
      <button class="btn btn-sm btn-danger" data-pid="${p.pid}">Kill</button>`;
    li.querySelector("button").onclick = async () => {
      if (!confirm("PID " + p.pid + " beenden?")) return;
      const r = await api("/api/system/kill", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({pid: p.pid})});
      alert(r.message);
      document.getElementById("proc-search").click();
    };
    ul.appendChild(li);
  });
};
document.getElementById("sys-pkgs").onclick = async () => {
  const data = await api("/api/system/largest-packages");
  const ul = document.getElementById("big-pkgs");
  ul.innerHTML = "";
  (data.packages || []).forEach(p => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `<span class="pkg-name">${esc(p.name)}</span><span class="pkg-ver">${p.size_mb != null ? p.size_mb + " MB" : "?"}</span>`;
    ul.appendChild(li);
  });
};
document.getElementById("sys-files").onclick = async () => {
  const data = await api("/api/system/largest-files");
  const ul = document.getElementById("big-files");
  ul.innerHTML = "";
  (data.files || []).forEach(f => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `<span class="pkg-name">${esc(f.path)}</span><span class="pkg-ver">${f.size_mb} MB</span>`;
    ul.appendChild(li);
  });
};

/* ---- Files ---- */
let fmCurrent = "";
async function fmOpen(path) {
  const data = await api("/api/files/list?path=" + encodeURIComponent(path || ""));
  if (!data.ok) { showMsg(document.getElementById("fm-msg"), data.message, "error"); return; }
  fmCurrent = data.path;
  document.getElementById("fm-path").value = data.path;
  const ul = document.getElementById("fm-list");
  ul.innerHTML = "";
  (data.entries || []).forEach(e => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    const icon = e.is_dir ? "📁" : (e.is_link ? "🔗" : "📄");
    li.innerHTML = `<span class="pkg-name">${icon} ${esc(e.name)}</span>
      <span class="pkg-ver">${e.size != null ? e.size : ""}</span>
      <button class="btn btn-sm btn-outline" data-act="open">Öffnen</button>
      <button class="btn btn-sm btn-danger" data-act="del">🗑</button>`;
    li.querySelector('[data-act="open"]').onclick = () => {
      if (e.is_dir) fmOpen(e.path);
      else fmEdit(e.path);
    };
    li.querySelector('[data-act="del"]').onclick = async () => {
      if (!confirm("„" + e.name + "“ in Papierkorb?")) return;
      const r = await api("/api/files/delete", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path: e.path})});
      showMsg(document.getElementById("fm-msg"), r.message, r.ok ? "ok" : "error");
      fmOpen(fmCurrent);
    };
    ul.appendChild(li);
  });
}
document.getElementById("fm-go").onclick = () => fmOpen(document.getElementById("fm-path").value);
document.getElementById("fm-up").onclick = () => {
  const p = document.getElementById("fm-path").value.replace(/\/$/, "");
  const parent = p.split("/").slice(0, -1).join("/") || "/";
  fmOpen(parent);
};
document.getElementById("fm-search-btn").onclick = async () => {
  const q = document.getElementById("fm-search").value;
  const data = await api("/api/files/search?path=" + encodeURIComponent(fmCurrent) + "&q=" + encodeURIComponent(q));
  const ul = document.getElementById("fm-list");
  ul.innerHTML = "";
  (data.results || []).forEach(path => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `<span class="pkg-name">${esc(path)}</span><button class="btn btn-sm btn-outline">Öffnen</button>`;
    li.querySelector("button").onclick = () => fmEdit(path);
    ul.appendChild(li);
  });
};
async function fmEdit(path) {
  const data = await api("/api/files/read?path=" + encodeURIComponent(path));
  if (!data.ok) { alert(data.message); return; }
  if (data.binary) { alert("Binärdatei"); return; }
  document.getElementById("fm-editor").classList.remove("hidden");
  document.getElementById("fm-edit-title").textContent = path;
  document.getElementById("fm-content").value = data.content || "";
  document.getElementById("fm-editor").dataset.path = path;
}
document.getElementById("fm-save").onclick = async () => {
  const path = document.getElementById("fm-editor").dataset.path;
  const content = document.getElementById("fm-content").value;
  const r = await api("/api/files/write", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path, content})});
  showMsg(document.getElementById("fm-msg"), r.message, r.ok ? "ok" : "error");
};
document.getElementById("fm-newfile").onclick = async () => {
  const name = prompt("Dateiname:");
  if (!name) return;
  const path = fmCurrent.replace(/\/$/, "") + "/" + name;
  const r = await api("/api/files/write", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path, content: ""})});
  showMsg(document.getElementById("fm-msg"), r.message, r.ok ? "ok" : "error");
  fmOpen(fmCurrent);
};
document.getElementById("fm-newdir").onclick = async () => {
  const name = prompt("Ordnername:");
  if (!name) return;
  const path = fmCurrent.replace(/\/$/, "") + "/" + name;
  const r = await api("/api/files/mkdir", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path})});
  showMsg(document.getElementById("fm-msg"), r.message, r.ok ? "ok" : "error");
  fmOpen(fmCurrent);
};
document.getElementById("fm-download").onclick = () => {
  const path = document.getElementById("fm-editor").dataset.path;
  if (path) window.open("/api/files/download?path=" + encodeURIComponent(path) + "&key=" + encodeURIComponent(KEY), "_blank");
};

/* ---- Backup ---- */
async function loadBackups() {
  const data = await api("/api/backup/list");
  const ul = document.getElementById("bk-list");
  ul.innerHTML = "";
  (data.backups || []).forEach(b => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `<span class="pkg-name">${esc(b.name)}</span><span class="pkg-ver">${b.size_mb} MB</span>
      <button class="btn btn-sm btn-outline" data-a="prev">Inhalt</button>
      <button class="btn btn-sm" data-a="rest">Wiederherstellen</button>`;
    li.querySelector('[data-a="prev"]').onclick = async () => {
      const d = await api("/api/backup/preview?name=" + encodeURIComponent(b.name));
      const pre = document.getElementById("bk-preview");
      pre.classList.remove("hidden");
      pre.textContent = JSON.stringify(d.manifest || d.files, null, 2);
    };
    li.querySelector('[data-a="rest"]').onclick = async () => {
      if (!confirm("Backup wiederherstellen?")) return;
      const pkgs = confirm("Auch Pakete installieren?");
      const r = await api("/api/backup/restore", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({name: b.name, restore_packages: pkgs, restore_files: true})});
      showMsg(document.getElementById("bk-msg"), r.message, r.ok ? "ok" : "error");
    };
    ul.appendChild(li);
  });
}
document.getElementById("bk-refresh").onclick = loadBackups;
document.getElementById("bk-create").onclick = async () => {
  const folders = document.getElementById("bk-folders").value.split(",").map(s => s.trim()).filter(Boolean);
  showMsg(document.getElementById("bk-msg"), "Erstelle Backup…");
  const r = await api("/api/backup/create", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({
    include_packages: document.getElementById("bk-pkgs").checked,
    include_keys: document.getElementById("bk-keys").checked,
    folders
  })});
  showMsg(document.getElementById("bk-msg"), r.message, r.ok ? "ok" : "error");
  loadBackups();
};

/* ---- Git ---- */
function gitPath() { return document.getElementById("git-path").value.trim(); }
function gitShow(r) {
  showMsg(document.getElementById("git-msg-box"), r.message || "", r.ok ? "ok" : "error");
  document.getElementById("git-out").textContent = r.status || r.log || r.branches || r.message || "";
}
document.getElementById("git-status").onclick = async () => gitShow(await api("/api/git/status?path=" + encodeURIComponent(gitPath())));
document.getElementById("git-clone").onclick = async () => {
  const r = await api("/api/git/clone", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({url: document.getElementById("git-url").value, dest: document.getElementById("git-dest").value})});
  gitShow(r);
  if (r.path) document.getElementById("git-path").value = r.path;
};
document.getElementById("git-pull").onclick = async () => gitShow(await api("/api/git/pull", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path: gitPath()})}));
document.getElementById("git-push").onclick = async () => gitShow(await api("/api/git/push", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path: gitPath()})}));
document.getElementById("git-log").onclick = async () => gitShow(await api("/api/git/log?path=" + encodeURIComponent(gitPath())));
document.getElementById("git-branches").onclick = async () => gitShow(await api("/api/git/branch?path=" + encodeURIComponent(gitPath())));
document.getElementById("git-commit").onclick = async () => {
  const r = await api("/api/git/commit", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path: gitPath(), message: document.getElementById("git-msg").value})});
  gitShow(r);
};
document.getElementById("git-checkout").onclick = async () => {
  const r = await api("/api/git/branch", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path: gitPath(), name: document.getElementById("git-branch").value, switch: true})});
  gitShow(r);
};

/* ---- Auto ---- */
async function loadScripts() {
  const data = await api("/api/auto/scripts");
  const ul = document.getElementById("sc-list");
  ul.innerHTML = "";
  (data.scripts || []).forEach(s => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `<span class="pkg-name">${esc(s.name)}</span><button class="btn btn-sm btn-outline">Laden</button>`;
    li.querySelector("button").onclick = async () => {
      document.getElementById("sc-name").value = s.name;
      const d = await api("/api/auto/scripts/read?name=" + encodeURIComponent(s.name));
      document.getElementById("sc-content").value = d.content || "";
    };
    ul.appendChild(li);
  });
}
document.getElementById("sc-save").onclick = async () => {
  const r = await api("/api/auto/scripts/save", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({name: document.getElementById("sc-name").value, content: document.getElementById("sc-content").value})});
  showMsg(document.getElementById("sc-msg"), r.message, r.ok ? "ok" : "error");
  loadScripts();
};
document.getElementById("sc-run").onclick = async () => {
  if (!confirm("Skript ausführen?")) return;
  const r = await api("/api/auto/scripts/run", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({name: document.getElementById("sc-name").value})});
  showMsg(document.getElementById("sc-msg"), r.message, r.ok ? "ok" : "error");
};
document.getElementById("sc-del").onclick = async () => {
  if (!confirm("Skript löschen?")) return;
  const r = await api("/api/auto/scripts/delete", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({name: document.getElementById("sc-name").value})});
  showMsg(document.getElementById("sc-msg"), r.message, r.ok ? "ok" : "error");
  loadScripts();
};
document.getElementById("sc-new").onclick = () => {
  document.getElementById("sc-content").value = "#!/data/data/com.termux/files/usr/bin/bash\nset -e\necho Hallo von PkgDash\n";
};
async function loadCron() {
  const data = await api("/api/auto/cron");
  const ul = document.getElementById("cron-list");
  ul.innerHTML = "";
  if (data.message && !(data.jobs||[]).length) showMsg(document.getElementById("cron-msg"), data.message, "error");
  (data.jobs || []).forEach(j => {
    const li = document.createElement("li");
    li.className = "pkg-item";
    li.innerHTML = `<span class="pkg-name">${esc(j.line)}</span><button class="btn btn-sm btn-danger">✕</button>`;
    li.querySelector("button").onclick = async () => {
      if (!confirm("Job löschen?")) return;
      const r = await api("/api/auto/cron/delete", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({line: j.line})});
      showMsg(document.getElementById("cron-msg"), r.message, r.ok ? "ok" : "error");
      loadCron();
    };
    ul.appendChild(li);
  });
}
document.getElementById("cron-refresh").onclick = loadCron;
document.getElementById("cron-add").onclick = async () => {
  const r = await api("/api/auto/cron/add", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({schedule: document.getElementById("cron-sched").value, command: document.getElementById("cron-cmd").value})});
  showMsg(document.getElementById("cron-msg"), r.message, r.ok ? "ok" : "error");
  loadCron();
};
document.getElementById("auto-log-btn").onclick = async () => {
  const d = await api("/api/auto/log");
  document.getElementById("auto-log").textContent = d.log || "";
};



/* ---- Termux-Katalog (integriert) ---- */
let katPage = 1, katInstOnly = false, katFavOnly = false;
function katBadge(p) {
  let s = p.official ? '<span class="badge badge-official">Offiziell</span>' : '<span class="badge badge-third">Drittanbieter</span>';
  if (p.installed) s += ' <span class="badge badge-ok">installiert</span>';
  return s;
}
function katTile(p) {
  const d = document.createElement("div");
  d.className = "kat-tile";
  d.innerHTML = '<div class="kn">'+esc(p.name)+'</div><div class="ks">'+esc(p.short||"")+'</div><div style="font-size:.7rem;color:var(--muted)">'+katBadge(p)+' '+esc(p.version||"")+(p.favorite?' ★':'')+'</div>';
  d.onclick = () => katOpen(p.name);
  return d;
}
async function katSearch() {
  const q = document.getElementById("kat-q").value.trim();
  const cat = document.getElementById("kat-cat").value;
  const src = document.getElementById("kat-src").value;
  const sort = document.getElementById("kat-sort").value;
  const params = new URLSearchParams({page: String(katPage), per_page: "24", sort});
  if (q) params.set("q", q);
  if (cat) params.set("category", cat);
  if (src) params.set("source", src);
  if (katInstOnly) params.set("installed", "1");
  if (katFavOnly) params.set("favorites", "1");
  showMsg(document.getElementById("kat-msg"), "Lade…");
  try {
    const data = await api("/api/katalog/search?" + params.toString());
    if (data.error && !data.results) {
      showMsg(document.getElementById("kat-msg"), data.error, "error");
      return;
    }
    showMsg(document.getElementById("kat-msg"), (data.total||0)+" Treffer"+(data.from_cache?" (Cache)":"")+(data.warning?" · "+data.warning:""), "ok");
    const grid = document.getElementById("kat-grid");
    grid.innerHTML = "";
    (data.results||[]).forEach(p => grid.appendChild(katTile(p)));
    document.getElementById("kat-page").textContent = "Seite "+data.page+" / "+data.pages;
    const catSel = document.getElementById("kat-cat");
    if (data.categories && catSel.options.length <= 1) {
      data.categories.forEach(c => { const o=document.createElement("option"); o.value=c; o.textContent=c; catSel.appendChild(o); });
    }
    const srcSel = document.getElementById("kat-src");
    if (data.sources && srcSel.options.length <= 1) {
      data.sources.forEach(s => { const o=document.createElement("option"); o.value=s; o.textContent=s; srcSel.appendChild(o); });
    }
  } catch(e) {
    showMsg(document.getElementById("kat-msg"), "Fehler: "+e.message, "error");
  }
}
async function katOpen(name) {
  document.getElementById("kat-detail").classList.remove("hidden");
  document.getElementById("kat-d-name").textContent = name;
  document.getElementById("kat-d-short").textContent = "Lade…";
  try {
    const data = await api("/api/katalog/package?name="+encodeURIComponent(name));
    if (!data.ok || !data.package) {
      document.getElementById("kat-d-short").textContent = data.error || "Nicht gefunden";
      return;
    }
    const p = data.package;
    document.getElementById("kat-d-name").textContent = p.name;
    document.getElementById("kat-d-badges").innerHTML = katBadge(p);
    document.getElementById("kat-d-short").textContent = p.short || "";
    document.getElementById("kat-d-meta").textContent = "Version: "+(p.version||"unbekannt")+" · Größe: "+(p.size||"unbekannt")+" · Quelle: "+(p.source||"unbekannt")+" · "+(p.category||"");
    document.getElementById("kat-d-desc").textContent = p.description || "unbekannt";
    document.getElementById("kat-d-cmd").textContent = p.install_cmd || "unbekannt";
    window._katCurrent = p;
    if (window.katExtras) window.katExtras(p);
    document.getElementById("kat-d-action-msg").innerHTML = "";
    const deps = document.getElementById("kat-d-deps");
    deps.innerHTML = "";
    (p.depends||[]).forEach(d => {
      const sp = document.createElement("span");
      sp.className = "badge";
      sp.style.cursor = "pointer";
      sp.textContent = d;
      sp.onclick = () => katOpen(d);
      deps.appendChild(sp);
    });
    const a = document.getElementById("kat-d-home");
    if (p.homepage) { a.href = p.homepage; a.textContent = p.homepage; a.classList.remove("hidden"); }
    else a.classList.add("hidden");
    document.getElementById("kat-detail").scrollIntoView({behavior:"smooth"});
  } catch(e) {
    document.getElementById("kat-d-short").textContent = e.message;
  }
}
document.getElementById("kat-search").onclick = () => { katPage = 1; katSearch(); };
document.getElementById("kat-q").onkeydown = e => { if (e.key==="Enter") { katPage=1; katSearch(); } };
document.getElementById("kat-prev").onclick = () => { if (katPage>1) { katPage--; katSearch(); } };
document.getElementById("kat-next").onclick = () => { katPage++; katSearch(); };
document.getElementById("kat-cat").onchange = () => { katPage=1; katSearch(); };
document.getElementById("kat-src").onchange = () => { katPage=1; katSearch(); };
document.getElementById("kat-sort").onchange = () => { katPage=1; katSearch(); };
document.getElementById("kat-inst").onclick = () => {
  katInstOnly = !katInstOnly;
  document.getElementById("kat-inst").classList.toggle("active", katInstOnly);
  katPage=1; katSearch();
};
document.getElementById("kat-favs").onclick = () => { katFavOnly = !katFavOnly; document.getElementById("kat-favs").classList.toggle("active", katFavOnly); katPage=1; katSearch(); };
document.getElementById("kat-fav").onclick = async () => { const p = window._katCurrent; if (!p) return;
  await api("/api/favorites", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({mgr:"katalog", name:p.name, action:"toggle"})});
  katSearch(); };
document.getElementById("kat-back").onclick = () => document.getElementById("kat-detail").classList.add("hidden");

async function katDoAction(action) {
  const p = window._katCurrent;
  if (!p || !p.name) return;
  const labels = {install: "installieren", update: "aktualisieren", remove: "entfernen"};
  if (action === "remove" && !confirm("„" + p.name + "“ wirklich entfernen?")) return;
  if (action === "install" && !confirm("„" + p.name + "“ installieren?\n\n" + (p.install_cmd || ""))) return;
  if (action === "update" && !confirm("„" + p.name + "“ aktualisieren?")) return;
  showMsg(document.getElementById("kat-d-action-msg"), labels[action] + "…");
  document.getElementById("kat-install").disabled = true;
  document.getElementById("kat-update").disabled = true;
  document.getElementById("kat-remove").disabled = true;
  try {
    const data = await api("/api/katalog/action", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name: p.name, action: action, source: p.source || "apt"})
    });
    showMsg(document.getElementById("kat-d-action-msg"), data.message || (data.ok ? "OK" : "Fehler"), data.ok ? "ok" : "error");
    if (data.ok) {
      // Status neu laden
      await katOpen(p.name);
    }
  } catch (e) {
    showMsg(document.getElementById("kat-d-action-msg"), e.message, "error");
  }
  document.getElementById("kat-install").disabled = false;
  document.getElementById("kat-update").disabled = false;
  document.getElementById("kat-remove").disabled = false;
}
document.getElementById("kat-install").onclick = () => katDoAction("install");
document.getElementById("kat-update").onclick = () => katDoAction("update");
document.getElementById("kat-remove").onclick = () => katDoAction("remove");

document.getElementById("kat-refresh").onclick = async () => {
  if (!confirm("Katalog neu von apt aufbauen?")) return;
  showMsg(document.getElementById("kat-msg"), "Aktualisiere…");
  const r = await api("/api/katalog/refresh");
  showMsg(document.getElementById("kat-msg"), (r.count||0)+" Pakete", r.ok!==false?"ok":"error");
  katPage=1; katSearch();
};


async function loadDashboard() {
  const box = document.getElementById("dash-cards");
  try {
    const d = await api("/api/dashboard");
    const cards = [
      ["Version", "v" + d.version], ["Manager", (d.managers||[]).join(", ") || "–"],
      ["Installierte Pakete", d.installed_count ?? "–"], ["Updates verfügbar", d.updates_count ?? "–"],
      ["RAM frei", d.system?.ram?.available_mb != null ? d.system.ram.available_mb + " MB" : "–"],
      ["Speicher frei", d.system?.disk_home?.free_mb != null ? Math.round(d.system.disk_home.free_mb) + " MB" : "–"],
      ["Akku", d.system?.battery?.percentage != null ? d.system.battery.percentage + " %" : (d.system?.battery?.status || "–")],
      ["Uptime", d.system?.uptime || "–"], ["Dienste laufen", d.services_running + " / " + d.services_total],
      ["Backups", d.backups_count],
    ];
    box.innerHTML = "";
    cards.forEach(([k,v]) => { const div=document.createElement("div"); div.className="kat-tile";
      const a=document.createElement("div"); a.className="ks"; a.textContent=k;
      const b=document.createElement("div"); b.className="kn"; b.textContent=String(v);
      div.append(a,b); box.appendChild(div); });
  } catch(e) { showMsg(document.getElementById("dash-msg"), e.message, "error"); }
}
document.getElementById("dash-refresh").onclick = loadDashboard;
document.getElementById("dash-update-check").onclick = async () => {
  const r = await api("/api/update-check");
  showMsg(document.getElementById("dash-msg"), r.message || "", r.ok ? "ok" : "error");
};
async function loadSettings() {
  const d = await api("/api/settings");
  document.getElementById("set-port").value = d.settings.port;
  document.getElementById("set-theme").value = d.settings.theme;
  document.getElementById("set-update-url").value = d.settings.update_url || "";
}
document.getElementById("set-save").onclick = async () => {
  const r = await api("/api/settings", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({
    port: Number(document.getElementById("set-port").value),
    theme: document.getElementById("set-theme").value,
    update_url: document.getElementById("set-update-url").value})});
  showMsg(document.getElementById("set-msg"), r.message || "", r.ok ? "ok" : "error");
  if (r.ok) { localStorage.setItem("pkgdash-theme", r.settings.theme); document.documentElement.setAttribute("data-theme", r.settings.theme); }
};
document.getElementById("set-newkey").onclick = async () => {
  if (!confirm("Neuen Zugangsschlüssel erzeugen? Der alte wird sofort ungültig.")) return;
  const r = await api("/api/settings/new-key", {method:"POST", headers:{"Content-Type":"application/json"}, body:"{}"});
  showMsg(document.getElementById("set-msg"), r.message || "", r.ok ? "ok" : "error");
};
document.getElementById("bk-schedule").onclick = async () => {
  const r = await api("/api/backup/schedule", {method:"POST", headers:{"Content-Type":"application/json"}, body:"{}"});
  showMsg(document.getElementById("bk-msg"), r.message || "", r.ok ? "ok" : "error");
};
loadDashboard();
loadManagers();
</script>
<script src="/pkgdash_ui.js"></script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTTP-Handler
# ---------------------------------------------------------------------------

LOGIN_PAGE = """<!DOCTYPE html><html lang="de"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PkgDash – Anmeldung</title>
<style>body{font-family:system-ui,sans-serif;background:#0f172a;color:#f1f5f9;display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0}
.card{background:#1e293b;padding:24px;border-radius:12px;max-width:340px;width:90%}
input{width:100%;padding:10px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#f1f5f9;box-sizing:border-box}
button{width:100%;padding:10px;margin-top:10px;border:0;border-radius:8px;background:#3b82f6;color:#fff;font-size:1rem}</style></head>
<body><form class="card" method="post" action="/login">
<h1>📦 PkgDash</h1><p>Zugangsschlüssel eingeben (steht in ~/.pkgdash/access_key)
oder mit Benutzername und Passwort anmelden.</p>
<input type="password" name="key" autocomplete="current-password" autofocus
 placeholder="Zugangsschlüssel">
<p style="text-align:center;color:#94a3b8;margin:12px 0 6px">– oder –</p>
<input type="text" name="user" autocomplete="username" placeholder="Benutzername"
 style="margin-bottom:8px">
<input type="password" name="password" autocomplete="current-password" placeholder="Passwort">
<button type="submit">Anmelden</button></form></body></html>"""

if features is not None:
    features.init(sys.modules[__name__])


class Handler(BaseHTTPRequestHandler):
    server_version = f"PkgDash/{VERSION}"
    has_terminal = False
    _failures: Dict[str, list] = {}

    def log_message(self, fmt: str, *args) -> None:
        # Query-String (enthält ggf. Schlüssel) nie ins Log schreiben
        msg = fmt % args
        msg = re.sub(r"key=[^\s&\"]+", "key=***", msg)
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), msg))

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        hostname = host.rsplit(":", 1)[0].strip("[]") if not host.startswith("[") else host.split("]")[0].strip("[]")
        return hostname in ("127.0.0.1", "localhost", "::1")

    def _presented_key(self) -> str:
        key = self.headers.get("X-PkgDash-Key", "")
        if key:
            return key
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            part = part.strip()
            if part.startswith("pkgdash_key="):
                return part.split("=", 1)[1]
        qs = parse_qs(urlparse(self.path).query)
        return (qs.get("key") or [""])[0]

    def _key_valid(self, key: str) -> bool:
        return bool(key) and secrets.compare_digest(key, ACCESS_KEY)

    def _session_token(self) -> str:
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            part = part.strip()
            if part.startswith("pkgdash_session="):
                return part.split("=", 1)[1]
        return ""

    def _auth_info(self) -> Optional[Dict[str, Any]]:
        """{'user','role'} oder None. Schlüssel-Login = Admin."""
        if self._key_valid(self._presented_key()):
            return {"user": "key", "role": "admin"}
        if features is not None:
            sess = features.session_role(self._session_token())
            if sess:
                return {"user": sess.get("user", ""), "role": sess.get("role", "readonly")}
        return None

    def _auth_role(self) -> Optional[str]:
        info = self._auth_info()
        return info["role"] if info else None

    def _auth_user(self) -> Optional[str]:
        info = self._auth_info()
        return info["user"] if info else None

    def _rate_limited(self) -> bool:
        now = time.time()
        fails = [t for t in self._failures.get(self.client_address[0], []) if now - t < 300]
        self._failures[self.client_address[0]] = fails
        return len(fails) >= 20

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")

    def _check_auth(self) -> bool:
        if not self._host_ok():
            self.send_error(403, "Host nicht erlaubt")
            return False
        if self.command == "POST":
            origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
            if origin:
                oh = urlparse(origin).hostname or ""
                if oh not in ("127.0.0.1", "localhost", "::1"):
                    self.send_error(403, "Origin nicht erlaubt")
                    return False
        if self._rate_limited():
            self.send_error(429, "Zu viele Fehlversuche – 5 Minuten warten")
            return False
        if self._auth_info() is None:
            self._failures.setdefault(self.client_address[0], []).append(time.time())
            body = b"Unauthorized - falscher oder fehlender Schluessel"
            self.send_response(401)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)
            return False
        return True

    def _set_session_cookie_and_redirect(self, token: str) -> None:
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie",
                         f"pkgdash_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800")
        self._security_headers()
        self.end_headers()

    def _set_key_cookie_and_redirect(self) -> None:
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie",
                         f"pkgdash_key={ACCESS_KEY}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000")
        self._security_headers()
        self.end_headers()

    def _json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Any:
        try:
            length = int(self.headers.get("Content-Length", 0))
        except Exception:
            return {}
        if length <= 0 or length > 2_000_000:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        # Freigabe-Link: einziger unauthentifizierter Endpunkt (nur eine Datei)
        if path.startswith("/share/") and features is not None:
            if not self._host_ok():
                self.send_error(403, "Host nicht erlaubt")
                return
            if self._rate_limited():
                self.send_error(429, "Zu viele Versuche")
                return
            token = path[len("/share/"):]
            if features.resolve_share(token, count=False) is None:
                self._failures.setdefault(self.client_address[0], []).append(time.time())
                self.send_error(404, "Freigabe nicht gefunden oder abgelaufen")
                return
            features.serve_share(self, token)
            return

        if path in ("/", "/index.html"):
            if not self._host_ok():
                self.send_error(403, "Host nicht erlaubt")
                return
            qs0 = parse_qs(parsed.query)
            if (qs0.get("key") or [""])[0]:
                if self._key_valid((qs0.get("key") or [""])[0]):
                    self._set_key_cookie_and_redirect()
                else:
                    self._failures.setdefault(self.client_address[0], []).append(time.time())
                    self.send_error(401, "Falscher Schlüssel")
                return
            if self._auth_info() is None:
                self._html(LOGIN_PAGE)
                return
            html = (HTML_PAGE.replace("%%KEY%%", "")
                    .replace("%%VERSION%%", VERSION)
                    .replace("%%THEME%%", load_settings()["theme"])
                    .replace("%%HAS_TERM%%", "true" if self.has_terminal else "false"))
            self._html(html)
            return

        if not self._check_auth():
            return

        qs = parse_qs(parsed.query)

        if path == "/pkgdash_ui.js":
            js_path = Path(__file__).resolve().parent / "pkgdash_ui.js"
            try:
                body = js_path.read_bytes()
            except Exception:
                self.send_error(404, "pkgdash_ui.js fehlt")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        if features is not None and features.handle_get(self, path, qs):
            return

        if path == "/api/dashboard":
            self._json(200, dashboard_data())
            return
        if path == "/api/settings":
            self._json(200, {"settings": load_settings(), "version": VERSION})
            return
        if path == "/api/update-check":
            self._json(200, update_check())
            return
        if path == "/api/managers":
            self._json(200, {"managers": detect_managers()})
            return

        if path == "/api/pkg/search":
            mgr = (qs.get("mgr") or [""])[0]
            q = (qs.get("q") or [""])[0].strip()
            if not q or mgr not in MANAGERS:
                self._json(400, {"error": "Parameter fehlen"})
                return
            cfg = MANAGERS[mgr]
            if not cfg["detect"]():
                self._json(200, {"error": missing_msg(mgr, cfg["install_how"]), "results": []})
                return
            builder = cfg.get("search")
            if not builder or builder(q) is None:
                if mgr == "pip":
                    self._json(200, {"results": [q] if valid_pkg_name(q) else []})
                    return
                self._json(200, {"error": f"Suche für {mgr} nicht verfügbar", "results": []})
                return
            rc, out, err = run_cmd(builder(q), timeout=60)
            results = parse_search_output(mgr, out + "\n" + err, q)
            self._json(200, {"results": results})
            return

        if path == "/api/pkg/info":
            mgr = (qs.get("mgr") or [""])[0]
            name = (qs.get("name") or [""])[0]
            self._json(200, pkg_action(mgr, name, "info"))
            return

        if path == "/api/pkg/list":
            mgr = (qs.get("mgr") or [""])[0]
            if mgr not in MANAGERS:
                self._json(400, {"error": "Unbekannter Manager"})
                return
            cfg = MANAGERS[mgr]
            if not cfg["detect"]():
                self._json(200, {"error": missing_msg(mgr, cfg["install_how"]), "packages": []})
                return
            args = cfg["list"]()
            rc, out, err = run_cmd(args, timeout=90)
            pkgs = parse_list_output(mgr, out)
            self._json(200, {"packages": pkgs})
            return

        if path == "/api/pkg/outdated":
            mgr = (qs.get("mgr") or [""])[0]
            if mgr not in MANAGERS:
                self._json(400, {"error": "Unbekannter Manager"})
                return
            cfg = MANAGERS[mgr]
            if not cfg["detect"]():
                self._json(200, {"error": missing_msg(mgr, cfg["install_how"]), "packages": []})
                return
            builder = cfg.get("outdated")
            if not builder or builder() is None:
                self._json(200, {"packages": [], "error": f"Outdated für {mgr} nicht unterstützt"})
                return
            rc, out, err = run_cmd(builder(), timeout=90)
            pkgs = parse_list_output(mgr, out + "\n" + err)
            pkgs = [p for p in pkgs if p.get("name") and p["name"] not in ("Listing...", "Package")]
            self._json(200, {"packages": pkgs})
            return

        if path == "/api/favorites":
            self._json(200, {"favorites": load_json(FAVORITES_FILE, [])})
            return

        if path == "/api/sets":
            if features is not None:
                self._json(200, features.list_sets())
            else:
                self._json(200, {"sets": load_json(SETS_FILE, [])})
            return

        if path == "/api/terminal/cwd" and self.has_terminal:
            self._json(200, {"cwd": _term_cwd})
            return

        if path == "/api/terminal/saved" and self.has_terminal:
            self._json(200, {"commands": load_json(SAVED_CMDS_FILE, [])})
            return

        # ---- Server API GET ----
        if path == "/api/server/status":
            sid = (qs.get("id") or [""])[0]
            if sid:
                if sid not in SERVICES:
                    self._json(404, {"error": "Unbekannter Dienst"})
                    return
                self._json(200, {"service": service_status(sid)})
            else:
                self._json(200, {"services": all_service_status()})
            return

        if path == "/api/server/logs":
            sid = (qs.get("id") or [""])[0]
            self._json(200, service_logs(sid))
            return

        if path == "/api/server/config":
            sid = (qs.get("id") or [""])[0]
            self._json(200, service_get_config(sid))
            return

        if path == "/api/system/info":
            self._json(200, system_info())
            return
        if path == "/api/system/processes":
            q = (qs.get("q") or [""])[0]
            self._json(200, system_processes(q))
            return
        if path == "/api/system/largest-packages":
            self._json(200, system_largest_packages())
            return
        if path == "/api/system/largest-files":
            self._json(200, system_largest_files())
            return
        if path == "/api/files/list":
            self._json(200, fm_list((qs.get("path") or [""])[0]))
            return
        if path == "/api/files/read":
            self._json(200, fm_read((qs.get("path") or [""])[0]))
            return
        if path == "/api/files/search":
            self._json(200, fm_search((qs.get("path") or [""])[0], (qs.get("q") or [""])[0]))
            return
        if path == "/api/files/download":
            rp, err = _safe_path((qs.get("path") or [""])[0], must_exist=True)
            if err or not rp or not rp.is_file():
                self.send_error(404, err or "Nicht gefunden")
                return
            try:
                safe_name = re.sub(r'[^A-Za-z0-9._-]', "_", rp.name)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
                self.send_header("Content-Length", str(rp.stat().st_size))
                self._security_headers()
                self.end_headers()
                with open(rp, "rb") as fh:
                    shutil.copyfileobj(fh, self.wfile, length=65536)
            except Exception as e:
                self.send_error(500, str(e))
            return
        if path == "/api/backup/list":
            self._json(200, backup_list())
            return
        if path == "/api/backup/preview":
            self._json(200, backup_preview((qs.get("name") or [""])[0]))
            return
        if path == "/api/git/status":
            self._json(200, git_status((qs.get("path") or [""])[0]))
            return
        if path == "/api/git/log":
            self._json(200, git_log((qs.get("path") or [""])[0]))
            return
        if path == "/api/git/branch":
            self._json(200, git_branch((qs.get("path") or [""])[0]))
            return
        if path == "/api/auto/scripts":
            self._json(200, auto_scripts_list())
            return
        if path == "/api/auto/scripts/read":
            self._json(200, auto_script_read((qs.get("name") or [""])[0]))
            return
        if path == "/api/auto/cron":
            self._json(200, auto_cron_list())
            return
        if path == "/api/auto/log":
            self._json(200, auto_log_tail())
            return


        # ---- Termux-Katalog API ----
        if path == "/api/katalog/search":
            if katalog_sources is None:
                self._json(500, {"ok": False, "error": "sources.py fehlt"})
                return
            q = (qs.get("q") or [""])[0]
            category = (qs.get("category") or [""])[0]
            source = (qs.get("source") or [""])[0]
            installed = (qs.get("installed") or [""])[0] in ("1", "true", "yes")
            fav_only = (qs.get("favorites") or [""])[0] in ("1", "true", "yes")
            fav_names = {f.get("name") for f in load_json(FAVORITES_FILE, []) if f.get("mgr") in ("katalog", "pkg", "apt")}
            sort = (qs.get("sort") or ["name"])[0]
            try:
                page = int((qs.get("page") or ["1"])[0])
            except Exception:
                page = 1
            try:
                per_page = int((qs.get("per_page") or ["24"])[0])
            except Exception:
                per_page = 24
            self._json(200, katalog_sources.search_packages(
                query=q, category=category, source=source,
                installed_only=installed, sort=sort, page=page, per_page=per_page,
                favorites=fav_names, favorites_only=fav_only,
            ))
            return
        if path == "/api/katalog/package":
            if katalog_sources is None:
                self._json(500, {"ok": False, "error": "sources.py fehlt"})
                return
            name = (qs.get("name") or [""])[0].strip()
            if not katalog_sources.valid_pkg_name(name):
                self._json(400, {"ok": False, "error": "Ungültiger Paketname"})
                return
            pkg = katalog_sources.get_package(name)
            if not pkg:
                self._json(404, {"ok": False, "error": "Paket nicht gefunden"})
                return
            self._json(200, {"ok": True, "package": pkg})
            return
        if path == "/api/katalog/refresh":
            if katalog_sources is None:
                self._json(500, {"ok": False, "error": "sources.py fehlt"})
                return
            data = katalog_sources.build_apt_catalog(force=True)
            self._json(200, {"ok": data.get("ok", True), "count": data.get("count", 0), "error": data.get("error")})
            return
        if path == "/api/katalog/categories":
            if katalog_sources is None:
                self._json(500, {"categories": []})
                return
            self._json(200, {"categories": katalog_sources.list_categories()})
            return

        self.send_error(404, "Nicht gefunden")

    def do_POST(self) -> None:
        if urlparse(self.path).path == "/login":
            if not self._host_ok() or self._rate_limited():
                self.send_error(403, "Nicht erlaubt")
                return
            try:
                length = min(int(self.headers.get("Content-Length", 0)), 10000)
            except Exception:
                length = 0
            form = parse_qs(self.rfile.read(length).decode("utf-8", "replace")) if length > 0 else {}
            if self._key_valid((form.get("key") or [""])[0]):
                self._set_key_cookie_and_redirect()
                return
            user = (form.get("user") or [""])[0].strip()
            password = (form.get("password") or [""])[0]
            role = features.verify_user(user, password) if (features is not None and user) else None
            if role:
                token = features.create_session(user, role)
                self._set_session_cookie_and_redirect(token)
                return
            self._failures.setdefault(self.client_address[0], []).append(time.time())
            self.send_error(401, "Falscher Schlüssel oder falsche Zugangsdaten")
            return
        if not self._check_auth():
            return

        parsed = urlparse(self.path)
        path = parsed.path
        body = self._read_json()

        if path == "/api/logout":
            if features is not None:
                features.destroy_session(self._session_token())
            body_out = json.dumps({"ok": True, "message": "Abgemeldet."}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body_out)))
            self.send_header("Set-Cookie", "pkgdash_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
            self.send_header("Set-Cookie", "pkgdash_key=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
            self._security_headers()
            self.end_headers()
            self.wfile.write(body_out)
            return

        # Nur-Lesen-Rolle: keine mutierenden Aktionen (serverseitig)
        if self._auth_role() == "readonly":
            self._json(403, {"ok": False,
                             "message": "Nur-Lesen-Benutzer dürfen keine Änderungen vornehmen."})
            return

        if features is not None and features.handle_post(self, path, body):
            return

        if path == "/api/settings":
            try:
                saved = save_settings(body)
            except ValueError as e:
                self._json(400, {"ok": False, "message": str(e)})
                return
            self._json(200, {"ok": True, "settings": saved,
                             "message": "Einstellungen gespeichert (Port wirkt beim nächsten Start)."})
            return
        if path == "/api/settings/new-key":
            if not self._key_valid(self._presented_key()):
                self._json(403, {"ok": False,
                                 "message": "Neuen Schlüssel nur per Schlüssel-Login erzeugen."})
                return
            global ACCESS_KEY
            ACCESS_KEY = secrets.token_urlsafe(32)
            try:
                KEY_FILE.write_text(ACCESS_KEY, encoding="utf-8")
                KEY_FILE.chmod(0o600)
            except Exception:
                pass
            body_out = json.dumps({"ok": True, "message":
                "Neuer Schlüssel erzeugt und als Cookie gesetzt. Er steht auch in ~/.pkgdash/access_key."}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body_out)))
            self.send_header("Set-Cookie",
                             f"pkgdash_key={ACCESS_KEY}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000")
            self._security_headers()
            self.end_headers()
            self.wfile.write(body_out)
            return
        if path == "/api/backup/schedule":
            self._json(200, backup_schedule())
            return
        if path == "/api/pkg/action":
            self._json(200, pkg_action(body.get("mgr", ""), body.get("name", ""), body.get("action", "")))
            return

        if path == "/api/pkg/bulk":
            mgr = body.get("mgr", "")
            names = body.get("names") or []
            action = body.get("action", "install")
            if action not in ("install", "remove"):
                self._json(400, {"ok": False, "message": "Nur install/remove erlaubt"})
                return
            ok_count = 0
            messages = []
            for n in names[:30]:
                if not valid_pkg_name(n):
                    messages.append(f"{n}: ungültiger Name")
                    continue
                r = pkg_action(mgr, n, action)
                if r.get("ok"):
                    ok_count += 1
                messages.append(f"{n}: {'OK' if r.get('ok') else r.get('message', 'Fehler')[:80]}")
            self._json(200, {
                "ok": ok_count > 0,
                "message": f"{ok_count}/{len(names)} erfolgreich\n\n" + "\n".join(messages[:15]),
            })
            return

        if path == "/api/pkg/cache":
            qs = parse_qs(parsed.query)
            mgr = (qs.get("mgr") or [body.get("mgr", "")])[0]
            if mgr not in MANAGERS:
                self._json(400, {"ok": False, "message": "Unbekannter Manager"})
                return
            cfg = MANAGERS[mgr]
            if not cfg["detect"]():
                self._json(200, {"ok": False, "message": missing_msg(mgr, cfg["install_how"])})
                return
            builder = cfg.get("cache")
            if not builder or builder() is None:
                self._json(200, {"ok": False, "message": f"Cache-Leeren für {mgr} nicht unterstützt"})
                return
            rc, out, err = run_cmd(builder(), timeout=60)
            self._json(200, {
                "ok": rc == 0,
                "message": (out + err).strip()[:800] or ("Cache geleert" if rc == 0 else "Fehler"),
            })
            return

        if path == "/api/favorites":
            favs = load_json(FAVORITES_FILE, [])
            mgr = body.get("mgr", "")
            name = body.get("name", "")
            action = body.get("action", "toggle")
            if not valid_pkg_name(name) or not mgr:
                self._json(400, {"ok": False})
                return
            existing = next((f for f in favs if f.get("mgr") == mgr and f.get("name") == name), None)
            if action == "toggle":
                if existing:
                    favs = [f for f in favs if not (f.get("mgr") == mgr and f.get("name") == name)]
                else:
                    favs.append({"mgr": mgr, "name": name})
            save_json(FAVORITES_FILE, favs)
            self._json(200, {"ok": True, "favorites": favs})
            return

        if path == "/api/sets/install":
            if features is not None:
                self._json(200, features.install_set(body.get("name", "")))
            else:
                self._json(200, {"ok": False, "message": "pkgdash_features.py fehlt"})
            return

        # ---- Server POST ----
        if path == "/api/server/start":
            sid = body.get("id", "")
            bind = body.get("bind") or "127.0.0.1"
            port = body.get("port")
            try:
                port = int(port) if port is not None else None
            except Exception:
                port = None
            result = service_start(sid, bind=bind, port=port)
            if features is not None and result.get("ok"):
                features.note_service_action(sid, "start")
            self._json(200, result)
            return

        if path == "/api/server/stop":
            result = service_stop(body.get("id", ""))
            if features is not None and result.get("ok"):
                features.note_service_action(body.get("id", ""), "stop")
            self._json(200, result)
            return

        if path == "/api/server/restart":
            self._json(200, service_restart(body.get("id", "")))
            return

        if path == "/api/server/port":
            sid = body.get("id", "")
            try:
                port = int(body.get("port"))
            except Exception:
                self._json(400, {"ok": False, "message": "Ungültiger Port"})
                return
            bind = body.get("bind") or "127.0.0.1"
            self._json(200, service_set_port(sid, port, bind))
            return

        if path == "/api/server/config":
            sid = body.get("id", "")
            content = body.get("content")
            if content is None:
                self._json(400, {"ok": False, "message": "Kein Inhalt"})
                return
            if len(content) > 500_000:
                self._json(400, {"ok": False, "message": "Konfiguration zu groß"})
                return
            self._json(200, service_save_config(sid, content))
            return


        if path == "/api/katalog/action":
            if katalog_sources is None:
                self._json(500, {"ok": False, "message": "sources.py fehlt"})
                return
            name = (body.get("name") or "").strip()
            action = (body.get("action") or "").strip()
            if action not in ("install", "remove", "update"):
                self._json(400, {"ok": False, "message": "Ungültige Aktion"})
                return
            if not katalog_sources.valid_pkg_name(name):
                self._json(400, {"ok": False, "message": "Ungültiger Paketname"})
                return
            pkg = katalog_sources.get_package(name) or {}
            source = pkg.get("source") or "apt"
            if source in ("github", "addon", "proot", "katalog"):
                self._json(200, {"ok": False, "message":
                    "Manueller Katalog-Eintrag – bitte Installationsbefehl im Terminal ausführen:\n"
                    + (pkg.get("install_cmd") or "kein Befehl hinterlegt")})
                return
            mgr = {"pypi": "pip", "npm": "npm"}.get(source)
            if not mgr:
                mgr = "pkg" if "pkg" in detect_managers() else ("apt" if "apt" in detect_managers() else "")
            if not mgr:
                self._json(200, {"ok": False, "message": "Kein passender Paket-Manager gefunden"})
                return
            result = pkg_action(mgr, name, action)
            self._json(200, result)
            return

        if path == "/api/system/kill":
            try:
                pid = int(body.get("pid"))
            except Exception:
                self._json(400, {"ok": False, "message": "Ungueltige PID"})
                return
            self._json(200, system_kill(pid))
            return
        if path == "/api/files/write":
            self._json(200, fm_write(body.get("path", ""), body.get("content", "")))
            return
        if path == "/api/files/mkdir":
            self._json(200, fm_mkdir(body.get("path", "")))
            return
        if path == "/api/files/delete":
            self._json(200, fm_delete(body.get("path", "")))
            return
        if path == "/api/files/rename":
            self._json(200, fm_rename(body.get("src", ""), body.get("dst", "")))
            return
        if path == "/api/files/zip":
            self._json(200, fm_zip(body.get("paths") or [], body.get("out_name") or "archive.zip"))
            return
        if path == "/api/files/unzip":
            self._json(200, fm_unzip(body.get("path", ""), body.get("dest")))
            return
        if path == "/api/backup/create":
            result = backup_create(
                include_packages=bool(body.get("include_packages", True)),
                folders=body.get("folders") or [],
                include_keys=bool(body.get("include_keys", False)),
            )
            if features is not None and result.get("ok"):
                features.add_event("backup", "Backup erstellt",
                                   result.get("message", ""))
            self._json(200, result)
            return
        if path == "/api/backup/restore":
            self._json(200, backup_restore(
                body.get("name", ""),
                restore_packages=bool(body.get("restore_packages")),
                restore_files=bool(body.get("restore_files", True)),
                selected=body.get("selected"),
            ))
            return
        if path == "/api/git/clone":
            self._json(200, git_clone(body.get("url", ""), body.get("dest", "")))
            return
        if path == "/api/git/pull":
            self._json(200, git_pull(body.get("path", "")))
            return
        if path == "/api/git/push":
            self._json(200, git_push(body.get("path", "")))
            return
        if path == "/api/git/commit":
            self._json(200, git_commit(body.get("path", ""), body.get("message", "")))
            return
        if path == "/api/git/branch":
            self._json(200, git_branch(body.get("path", ""), body.get("name"), bool(body.get("switch"))))
            return
        if path == "/api/auto/scripts/save":
            self._json(200, auto_script_save(body.get("name", ""), body.get("content", "")))
            return
        if path == "/api/auto/scripts/run":
            self._json(200, auto_script_run(body.get("name", "")))
            return
        if path == "/api/auto/scripts/delete":
            self._json(200, auto_script_delete(body.get("name", "")))
            return
        if path == "/api/auto/cron/add":
            self._json(200, auto_cron_add(body.get("schedule", ""), body.get("command", "")))
            return
        if path == "/api/auto/cron/delete":
            self._json(200, auto_cron_delete(body.get("line", "")))
            return

        # ---- Terminal ----
        if not self.has_terminal:
            if path.startswith("/api/terminal"):
                self.send_error(404, "Terminal nicht aktiv (starte mit --terminal)")
                return

        global _term_proc, _term_cwd

        if path == "/api/terminal":
            cmd = (body.get("cmd") or "").strip()
            if not cmd:
                self._json(400, {"error": "Leerer Befehl"})
                return
            if len(cmd) > 4000:
                self._json(400, {"error": "Befehl zu lang"})
                return
            if cmd == "cd" or cmd.startswith("cd "):
                target = cmd[3:].strip() or str(HOME)
                target = os.path.expanduser(target)
                if not os.path.isabs(target):
                    target = os.path.normpath(os.path.join(_term_cwd, target))
                if os.path.isdir(target):
                    _term_cwd = target
                    self._json(200, {"output": "", "cwd": _term_cwd})
                else:
                    self._json(200, {"output": "", "error": f"Verzeichnis nicht gefunden: {target}", "cwd": _term_cwd})
                return
            with _term_lock:
                if _term_proc and _term_proc.poll() is None:
                    self._json(200, {"error": "Es läuft bereits ein Befehl. Zuerst abbrechen."})
                    return
                try:
                    _term_proc = subprocess.Popen(
                        cmd,
                        shell=True,
                        cwd=_term_cwd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        preexec_fn=os.setsid if hasattr(os, "setsid") else None,
                    )
                    try:
                        out, _ = _term_proc.communicate(timeout=120)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(os.getpgid(_term_proc.pid), signal.SIGTERM)
                        except Exception:
                            _term_proc.terminate()
                        out = "(Zeitüberschreitung – Prozess beendet)\n"
                    _term_proc = None
                except Exception as e:
                    _term_proc = None
                    self._json(200, {"output": "", "error": str(e), "cwd": _term_cwd})
                    return
            self._json(200, {"output": out or "", "cwd": _term_cwd})
            return

        if path == "/api/terminal/cancel":
            with _term_lock:
                if _term_proc and _term_proc.poll() is None:
                    try:
                        os.killpg(os.getpgid(_term_proc.pid), signal.SIGTERM)
                    except Exception:
                        _term_proc.terminate()
                    _term_proc = None
            self._json(200, {"ok": True})
            return

        if path == "/api/terminal/saved":
            cmds = load_json(SAVED_CMDS_FILE, [])
            action = body.get("action")
            if action == "add":
                name = (body.get("name") or "").strip()[:60]
                cmd = (body.get("cmd") or "").strip()[:500]
                if name and cmd:
                    cmds = [c for c in cmds if c.get("name") != name]
                    cmds.append({"name": name, "cmd": cmd})
                    save_json(SAVED_CMDS_FILE, cmds)
            elif action == "delete":
                name = body.get("name", "")
                cmds = [c for c in cmds if c.get("name") != name]
                save_json(SAVED_CMDS_FILE, cmds)
            self._json(200, {"ok": True, "commands": cmds})
            return

        self.send_error(404, "Nicht gefunden")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="PkgDash – Termux Web-Dashboard")
    parser.add_argument("--port", type=int, default=0, help="Port (Standard: Einstellung oder 8765)")
    parser.add_argument("--terminal", action="store_true", help="Web-Terminal aktivieren")
    parser.add_argument("--key", type=str, default="", help="Eigenen Zugangsschlüssel setzen")
    args = parser.parse_args()

    global ACCESS_KEY
    if args.key:
        ACCESS_KEY = args.key

    Handler.has_terminal = args.terminal

    port = args.port or load_settings()["port"]
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((HOST, port))
    except OSError:
        print(f"Port {port} belegt – versuche {port+1}")
        port += 1

    server = ThreadingHTTPServer((HOST, port), Handler)
    if features is not None:
        features.start_monitor()

    print()
    print("=" * 50)
    print(f"  PkgDash v{VERSION} gestartet")
    print("=" * 50)
    print(f"  URL:     http://127.0.0.1:{port}/?key={ACCESS_KEY}")
    print(f"  Schlüssel: {ACCESS_KEY}")
    print(f"  Terminal:  {'JA' if args.terminal else 'nein (mit --terminal starten)'}")
    print(f"  Daten:     {DATA_DIR}")
    print()
    print("  Im Browser (oder mit termux-open) öffnen.")
    print("  Nur von diesem Gerät erreichbar (127.0.0.1).")
    print("  Beenden mit Ctrl+C")
    print("=" * 50)
    print()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBeendet.")
        server.server_close()


if __name__ == "__main__":
    main()
