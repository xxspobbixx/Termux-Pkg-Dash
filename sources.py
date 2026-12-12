#!/usr/bin/env python3
"""
Termux-Katalog – Datenquellen (Etappe 1: apt)
Nur Python-Standardbibliothek.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HOME = Path.home()
DATA_DIR = HOME / ".termux-katalog"
DATA_DIR.mkdir(parents=True, exist_ok=True)
CACHE_FILE = DATA_DIR / "apt_cache.json"
CACHE_META = DATA_DIR / "apt_cache_meta.json"
KATALOG_FILE = Path(__file__).resolve().parent / "katalog.json"
# Cache bleibt unter ~/.termux-katalog

PKG_NAME_RE = re.compile(r"^@?[a-zA-Z0-9][a-zA-Z0-9+._@/-]*$")


def valid_pkg_name(name: str) -> bool:
    if not name or len(name) > 200:
        return False
    return bool(PKG_NAME_RE.match(name))


def which(cmd: str) -> Optional[str]:
    return shutil.which(cmd)


def run_cmd(args: List[str], timeout: int = 120) -> Tuple[int, str, str]:
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=os.environ.copy(),
        )
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "Zeitüberschreitung"
    except FileNotFoundError:
        return 127, "", f"Befehl nicht gefunden: {args[0]}"
    except Exception as e:
        return 1, "", str(e)


def missing_msg(prog: str, how: str) -> str:
    return f"„{prog}“ ist nicht installiert.\n\nInstallation:\n{how}"


# ---------------------------------------------------------------------------
# apt-Katalog
# ---------------------------------------------------------------------------

def parse_dumpavail(text: str) -> List[Dict[str, Any]]:
    """Parst apt-cache dumpavail / apt-cache show Ausgabe."""
    packages: List[Dict[str, Any]] = []
    current: Dict[str, Any] = {}
    last_key = ""

    def flush() -> None:
        nonlocal current
        if current.get("Package"):
            packages.append(current)
        current = {}

    for raw in text.splitlines():
        if not raw.strip():
            flush()
            last_key = ""
            continue
        if raw.startswith(" ") and last_key:
            # Fortsetzungszeile
            current[last_key] = (current.get(last_key) or "") + "\n" + raw.strip()
            continue
        if ":" not in raw:
            continue
        key, _, val = raw.partition(":")
        key = key.strip()
        val = val.strip()
        last_key = key
        if key == "Package":
            flush()
            current = {"Package": val}
        else:
            current[key] = val
    flush()
    return packages


def normalize_pkg(raw: Dict[str, Any], source: str = "apt") -> Dict[str, Any]:
    name = raw.get("Package") or raw.get("name") or ""
    size_raw = raw.get("Size") or raw.get("Installed-Size") or ""
    size_label = "unbekannt"
    size_bytes: Optional[int] = None
    try:
        if size_raw:
            n = int(str(size_raw).split()[0])
            # apt Size ist Bytes, Installed-Size oft KiB
            if raw.get("Size"):
                size_bytes = n
            else:
                size_bytes = n * 1024
            if size_bytes >= 1024 * 1024:
                size_label = f"{size_bytes / 1024 / 1024:.1f} MB"
            elif size_bytes >= 1024:
                size_label = f"{size_bytes / 1024:.0f} KB"
            else:
                size_label = f"{size_bytes} B"
    except Exception:
        pass

    section = raw.get("Section") or "unbekannt"
    # Kategorie grob aus Section
    category = section.split("/")[-1] if section else "sonstiges"
    category = category.lower()

    depends = raw.get("Depends") or raw.get("Pre-Depends") or ""
    dep_list = []
    if depends:
        for part in depends.split(","):
            dep = part.strip().split()[0] if part.strip() else ""
            dep = dep.split("|")[0].strip()
            if dep and valid_pkg_name(dep):
                dep_list.append(dep)

    homepage = raw.get("Homepage") or ""
    description = raw.get("Description") or raw.get("Description-de") or ""
    # Erste Zeile Kurzbeschreibung
    short = description.split("\n")[0].strip() if description else "keine Beschreibung"

    official = source in ("apt", "pkg", "x11-repo", "tur-repo", "root-repo")

    return {
        "id": f"{source}:{name}",
        "name": name,
        "version": raw.get("Version") or "unbekannt",
        "size": size_label,
        "size_bytes": size_bytes,
        "section": section,
        "category": category,
        "depends": dep_list[:40],
        "homepage": homepage if homepage.startswith(("https://","http://")) else "",
        "description": description[:4000] if description else "unbekannt",
        "short": short[:200],
        "source": source,
        "official": official,
        "install_cmd": f"pkg install {name}" if valid_pkg_name(name) else "",
        "installed": False,
        "has_update": False,
    }


def load_installed_names() -> set:
    names = set()
    if which("dpkg-query"):
        rc, out, _ = run_cmd(["dpkg-query", "-W", "-f=${Package}\n"], timeout=30)
        if rc == 0:
            for line in out.splitlines():
                n = line.strip()
                if n:
                    names.add(n)
    elif which("pkg"):
        rc, out, _ = run_cmd(["pkg", "list-installed"], timeout=60)
        for line in out.splitlines():
            n = line.split("/")[0].strip()
            if n:
                names.add(n)
    return names


def build_apt_catalog(force: bool = False) -> Dict[str, Any]:
    """Baut/lädt den apt-Katalog. Cache unter ~/.termux-katalog/."""
    meta = {}
    if CACHE_META.exists() and not force:
        try:
            meta = json.loads(CACHE_META.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
        age = time.time() - float(meta.get("ts", 0))
        if age < 6 * 3600 and CACHE_FILE.exists():  # 6 Stunden Cache
            try:
                data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
                data["from_cache"] = True
                data["cache_age_sec"] = int(age)
                return data
            except Exception:
                pass

    if not which("apt-cache") and not which("pkg"):
        # Offline: Cache nutzen falls vorhanden
        if CACHE_FILE.exists():
            try:
                data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
                data["from_cache"] = True
                data["offline"] = True
                data["warning"] = "apt-cache nicht verfügbar – zwischengespeicherter Katalog"
                return data
            except Exception:
                pass
        return {
            "ok": False,
            "packages": [],
            "error": missing_msg("apt-cache/pkg", "pkg update\n# Standard in Termux"),
        }

    packages: List[Dict[str, Any]] = []
    error = None

    if which("apt-cache"):
        rc, out, err = run_cmd(["apt-cache", "dumpavail"], timeout=180)
        if rc == 0 and out.strip():
            raw_list = parse_dumpavail(out)
            packages = [normalize_pkg(r, "apt") for r in raw_list if r.get("Package")]
        else:
            # Fallback: apt-cache search + show ist zu langsam; versuche dpkg
            error = (err or out or "dumpavail fehlgeschlagen")[:300]

    if not packages and which("pkg"):
        rc, out, err = run_cmd(["pkg", "list-all"], timeout=120)
        for line in out.splitlines():
            # name/repo version
            if "/" not in line:
                continue
            left, _, rest = line.partition("/")
            name = left.strip()
            if not valid_pkg_name(name):
                continue
            ver = rest.strip().split()[0] if rest.strip() else "unbekannt"
            packages.append(normalize_pkg({
                "Package": name,
                "Version": ver,
                "Description": "",
                "Section": "unknown",
            }, "pkg"))

    installed = load_installed_names()
    for p in packages:
        p["installed"] = p["name"] in installed

    # Deduplizieren nach Name (erste Quelle gewinnt)
    seen = set()
    unique = []
    for p in packages:
        if p["name"] in seen:
            continue
        seen.add(p["name"])
        unique.append(p)

    result = {
        "ok": True,
        "packages": unique,
        "count": len(unique),
        "from_cache": False,
        "ts": time.time(),
        "error": error,
    }

    try:
        CACHE_FILE.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        CACHE_META.write_text(json.dumps({"ts": result["ts"], "count": result["count"]}), encoding="utf-8")
    except Exception:
        pass

    return result


def get_catalog(force: bool = False) -> Dict[str, Any]:
    data = build_apt_catalog(force=force)
    # katalog.json (manuelle Einträge) mergen – Etappe 1: nur laden falls vorhanden
    extra = load_katalog_json()
    if extra:
        existing = {p["name"] for p in data.get("packages") or []}
        for e in extra:
            if e.get("name") and e["name"] not in existing:
                data.setdefault("packages", []).append(e)
        data["count"] = len(data.get("packages") or [])
    return data


def load_katalog_json() -> List[Dict[str, Any]]:
    if not KATALOG_FILE.exists():
        return []
    try:
        raw = json.loads(KATALOG_FILE.read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else raw.get("packages") or []
        out = []
        for it in items:
            if not isinstance(it, dict) or not it.get("name"):
                continue
            if not valid_pkg_name(it["name"]) and it.get("source") not in ("github", "pypi", "npm", "addon", "proot"):
                # externe Quellen in Etappe 3
                continue
            out.append({
                "id": it.get("id") or f"{it.get('source', 'extra')}:{it['name']}",
                "name": it["name"],
                "version": it.get("version") or "unbekannt",
                "size": it.get("size") or "unbekannt",
                "size_bytes": it.get("size_bytes"),
                "section": it.get("section") or "extra",
                "category": it.get("category") or "extra",
                "depends": it.get("depends") or [],
                "homepage": it.get("homepage") if str(it.get("homepage") or "").startswith(("https://","http://")) else "",
                "description": it.get("description") or "unbekannt",
                "short": it.get("short") or (it.get("description") or "unbekannt")[:200],
                "source": it.get("source") or "katalog",
                "official": bool(it.get("official", False)),
                "install_cmd": it.get("install_cmd") or "",
                "installed": False,
                "has_update": False,
                "examples": it.get("examples") or [],
                "image": it.get("image") if str(it.get("image") or "").startswith("https://") else "",
            })
        return out
    except Exception:
        return []


def get_package(name: str) -> Optional[Dict[str, Any]]:
    if not valid_pkg_name(name):
        return None
    # Zuerst Cache/Katalog
    data = get_catalog(force=False)
    for p in data.get("packages") or []:
        if p.get("name") == name:
            # Frische Details von apt-cache show wenn möglich
            detail = apt_show(name)
            if detail:
                p = {**p, **detail}
            return p
    # Direkt apt-cache show
    detail = apt_show(name)
    return detail


def apt_show(name: str) -> Optional[Dict[str, Any]]:
    if not valid_pkg_name(name):
        return None
    if not which("apt-cache"):
        return None
    rc, out, err = run_cmd(["apt-cache", "show", name], timeout=30)
    if rc != 0 or not out.strip():
        return None
    raw_list = parse_dumpavail(out)
    if not raw_list:
        return None
    pkg = normalize_pkg(raw_list[0], "apt")
    installed = load_installed_names()
    pkg["installed"] = pkg["name"] in installed
    return pkg


def search_packages(
    query: str = "",
    category: str = "",
    source: str = "",
    installed_only: bool = False,
    sort: str = "name",
    favorites: Optional[set] = None,
    favorites_only: bool = False,
    page: int = 1,
    per_page: int = 24,
) -> Dict[str, Any]:
    data = get_catalog(force=False)
    packages = list(data.get("packages") or [])

    q = (query or "").strip().lower()
    if q:
        packages = [
            p for p in packages
            if q in (p.get("name") or "").lower()
            or q in (p.get("short") or "").lower()
            or q in (p.get("description") or "").lower()
        ]

    if category:
        cat = category.lower()
        packages = [p for p in packages if (p.get("category") or "") == cat or (p.get("section") or "").lower().endswith(cat)]

    if source:
        packages = [p for p in packages if (p.get("source") or "") == source]

    if installed_only:
        packages = [p for p in packages if p.get("installed")]

    favs = favorites or set()
    for p in packages:
        p["favorite"] = p.get("name") in favs
    if favorites_only:
        packages = [p for p in packages if p.get("favorite")]

    if sort == "name":
        packages.sort(key=lambda p: (p.get("name") or "").lower())
    elif sort == "size":
        packages.sort(key=lambda p: p.get("size_bytes") or 0, reverse=True)
    elif sort == "category":
        packages.sort(key=lambda p: ((p.get("category") or ""), (p.get("name") or "")))

    total = len(packages)
    page = max(1, int(page or 1))
    per_page = min(48, max(6, int(per_page or 24)))
    start = (page - 1) * per_page
    end = start + per_page
    slice_ = packages[start:end]

    # Kategorien für Filter
    cats = sorted({(p.get("category") or "sonstiges") for p in (data.get("packages") or [])})
    sources = sorted({(p.get("source") or "apt") for p in (data.get("packages") or [])})

    return {
        "ok": True,
        "results": slice_,
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "categories": cats,
        "sources": sources,
        "from_cache": data.get("from_cache", False),
        "offline": data.get("offline", False),
        "warning": data.get("warning") or data.get("error"),
        "catalog_count": data.get("count", 0),
    }


def list_categories() -> List[Dict[str, Any]]:
    data = get_catalog(force=False)
    counts: Dict[str, int] = {}
    for p in data.get("packages") or []:
        c = p.get("category") or "sonstiges"
        counts[c] = counts.get(c, 0) + 1
    return [{"id": k, "name": k, "count": v} for k, v in sorted(counts.items(), key=lambda x: -x[1])]
