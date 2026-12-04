"""
Gemeinsame Bausteine (für Crawler und Suchindex)
================================================

Sammelstelle: Diese Datei bindet texte.py, linkerkennung.py, kategorien.py und
schutz.py ein, damit alle anderen Teile alles einfach über "C.<name>" erreichen
(z. B. C.find_links). Selbst enthält sie nur:

  now_iso, age_days       Zeitangaben
  read_json, write_json   gespeicherte Daten lesen und schreiben
  is_openable             lässt sich der Link direkt öffnen?
  compact_doc             die kurze Form eines Eintrags für die Suchseite
"""
import gzip
import json
import os
from datetime import datetime, timezone

from texte import (  # noqa: F401 – weitergereicht
    TOKEN_RX, STOPWORDS, fold, tokens,
)
from linkerkennung import (  # noqa: F401 – weitergereicht
    MEGA_PATTERN, MEGA_RX, DRLOAD_RX, URL_RX, KEY_LEN, KEY_NEAR_RX, KEYFRAG_RX, clean_key,
    key_near, find_links, entry_key, link_url, squash, context_around,
)
from kategorien import (  # noqa: F401 – weitergereicht
    CATS, EXT_CAT, EXT_RX, EXT_MENTION_RX, ext_of, cat_of_name, cat_of_names, guess_cat,
    ext_summary,
)
from schutz import (  # noqa: F401 – weitergereicht
    ADULT_STRONG_PARTS, ADULT_STRONG_WORDS, ADULT_WEAK_WORDS, YOUTH_WORDS, is_adult,
    Blocklist, entry_blocked,
)

# Alles, was andere Dateien über C.<name> benutzen dürfen:
__all__ = [
    "TOKEN_RX", "STOPWORDS", "fold", "tokens", "MEGA_PATTERN", "MEGA_RX", "DRLOAD_RX",
    "URL_RX", "KEY_LEN", "KEY_NEAR_RX", "KEYFRAG_RX", "clean_key", "key_near", "find_links",
    "entry_key", "link_url", "squash", "context_around", "CATS", "EXT_CAT", "EXT_RX",
    "EXT_MENTION_RX", "ext_of", "cat_of_name", "cat_of_names", "guess_cat", "ext_summary",
    "ADULT_STRONG_PARTS", "ADULT_STRONG_WORDS", "ADULT_WEAK_WORDS", "YOUTH_WORDS",
    "is_adult", "Blocklist", "entry_blocked", "now_iso", "parse_iso", "age_days",
    "read_json", "write_json", "is_openable", "compact_doc",
]


# --------------------------------------------------------------------------
# Zeit
# --------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(s):
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def age_days(s):
    d = parse_iso(s) if s else None
    if not d:
        return 1e9
    return (datetime.now(timezone.utc) - d).total_seconds() / 86400


# --------------------------------------------------------------------------
# Gespeicherte Daten
# --------------------------------------------------------------------------

def read_json(path, default=None):
    try:
        if path.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return json.load(f)
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError, EOFError):
        return default


def write_json(path, data, compact=True):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    kw = {"ensure_ascii": False, "separators": (",", ":")} if compact else {"ensure_ascii": False, "indent": 1}
    if path.endswith(".gz"):
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
            json.dump(data, f, **kw)
    else:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, **kw)
    os.replace(tmp, path)


def is_openable(e):
    """Kann der Link direkt geöffnet werden?"""
    if e.get("status") in ("offline", "badkey"):
        return False
    return e["h"] == "drload" or bool(e.get("key"))


def compact_doc(e, max_names=12):
    """Kompakte Darstellung eines Eintrags für die Suchseite."""
    d = {"t": e["t"], "h": e["h"], "i": e["id"]}
    if e.get("key"):
        d["k"] = e["key"]
    if e.get("name"):
        d["n"] = e["name"]
    if e.get("size"):
        d["z"] = e["size"]
    if e.get("files") is not None and e["t"] == "folder":
        d["fc"] = e["files"]
    if e.get("status"):
        d["s"] = e["status"]
    d["c"] = e.get("cat") or "other"
    d["f"] = (e.get("found") or "")[:10]
    src = next((s for s in e.get("src") or [] if s.startswith("http")), "")
    if src:
        d["u"] = src
    if e.get("st"):
        d["T"] = e["st"][:160]
    if e.get("ctx"):
        d["x"] = e["ctx"][:260]
    if e.get("names"):
        d["N"] = [n[:120] for n in e["names"][:max_names]]
    if e.get("exts"):
        d["E"] = e["exts"]
    return d
