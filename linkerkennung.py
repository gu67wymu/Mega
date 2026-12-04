"""
MEGA- und drload-Links in Texten erkennen
=========================================

find_links() findet in beliebigem Text Links wie
    https://mega.nz/file/ABCDEFGH#schlüssel   oder   https://mega.nz/folder/…
samt Schlüssel – auch alte Schreibweisen (#F!…!…) und Schlüssel, die erst
danach im Text stehen ("Key: …"). Ohne Schlüssel lässt sich ein MEGA-Link
nicht öffnen.

context_around() schneidet den Text rund um den Link aus (ohne Links und
Schlüssel), damit man in der Suche sieht, worum es geht.
"""
import re


MEGA_PATTERN = (
    r"(?:https?:/+)?(?:www\.)?mega(?:\.co)?\.(?:nz|app)/"
    r"(?:(file|folder)/([A-Za-z0-9_-]{8})(?![A-Za-z0-9_-])(?:(?:#|%23)([A-Za-z0-9_-]{16,90}))?"
    r"|#(F?)!([A-Za-z0-9_-]{8})(?:!([A-Za-z0-9_-]{16,90}))?)"
)
MEGA_RX = re.compile(MEGA_PATTERN)
DRLOAD_RX = re.compile(r"(?:https?:/+)?(?:www\.)?drload\.com/(file|folder)/([A-Za-z0-9_-]{4,64})")
URL_RX = re.compile(r"(?:https?:/+|www\.)\S+", re.I)
KEY_LEN = {"folder": 22, "file": 43}


def clean_key(typ, key):
    """MEGA-Schlüssel haben feste Längen (Ordner 22, Datei 43 Zeichen).
    Zu kurze sind abgeschnitten und unbrauchbar, zu lange hängen an Text."""
    if not key:
        return ""
    n = KEY_LEN[typ]
    return key[:n] if len(key) >= n else ""


KEY_NEAR_RX = re.compile(
    r"(?:key|schl(?:u|ü|ue)ssel|clave|chave|cl[eé]|decrypt\w*|entschl\w*)\s*(?:key)?\s*[:=\-–]?\s*[!#]?([A-Za-z0-9_-]{22,90})",
    re.I,
)


def key_near(text, end, typ):
    """Manche posten den Schlüssel getrennt („Key: …“) direkt hinter dem Link."""
    m = KEY_NEAR_RX.search(text, end, min(len(text), end + 260))
    return clean_key(typ, m.group(1)) if m else ""


def find_links(text):
    """Liefert (host, typ, id, key, start, ende) für jeden Link im Text."""
    for m in MEGA_RX.finditer(text):
        typ = m.group(1) or ("folder" if m.group(4) == "F" else "file")
        lid = m.group(2) or m.group(5)
        key = clean_key(typ, m.group(3) or m.group(6) or "") or key_near(text, m.end(), typ)
        yield "mega", typ, lid, key, m.start(), m.end()
    for m in DRLOAD_RX.finditer(text):
        yield "drload", m.group(1), m.group(2), "", m.start(), m.end()


def entry_key(host, typ, lid):
    return f"{host}:{typ}:{lid}"


def link_url(e):
    dom = "drload.com" if e["h"] == "drload" else "mega.nz"
    return f"https://{dom}/{e['t']}/{e['id']}" + (f"#{e['key']}" if e.get("key") else "")


def squash(s, n=260):
    s = re.sub(r"\s+", " ", s or "").strip(" -|:·•,;")
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def context_around(text, start, end, before=180, after=90):
    a = max(0, start - before)
    b = min(len(text), end + after)
    snippet = text[a:start] + " " + text[end:b]
    snippet = MEGA_RX.sub(" ", snippet)
    snippet = DRLOAD_RX.sub(" ", snippet)
    snippet = URL_RX.sub(" ", snippet)
    snippet = KEYFRAG_RX.sub(" ", snippet)
    return squash(snippet)


KEYFRAG_RX = re.compile(r"(?:(?<=\s)|^)[#!]?[A-Za-z0-9_-]{22,90}(?=\s|$)|[#!][A-Za-z0-9_-]{16,90}")
