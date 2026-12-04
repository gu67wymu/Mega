"""
Gemeinsame Bausteine für MegaSearch (Crawler und Suchindex).

- Erkennen von MEGA- und drload-Links in Text
- Textnormalisierung und Wortzerlegung (identisch zur Suchseite)
- Kategorien aus Dateiendungen
- Jugendschutz- und Sperrfilter
- Lesen/Schreiben des Zustands
"""
import gzip
import json
import os
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone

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
# Links
# --------------------------------------------------------------------------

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


# --------------------------------------------------------------------------
# Normalisierung und Wörter (muss zur Suchseite passen!)
# --------------------------------------------------------------------------

TOKEN_RX = re.compile(r"[^\W_]+", re.UNICODE)

STOPWORDS = set("""
http https www com net org html htm php asp aspx index
mega nz co app io folder file files link links download downloads descargar telecharger
the and of to in for on with by from at is are be or as it this that an a
de la le el en y los las del et les des un une du au por para con se es
der die das und mit von im zu auf ein eine den dem ist fur für oder als bei
""".split())


def fold(s):
    """Kleinschreibung ohne Akzente: „Café Über“ -> „cafe uber“.
    Entspricht in der Suchseite: normalize('NFKD').replace(/\\p{M}/gu,'').toLowerCase()"""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.category(c).startswith("M"))
    return s.lower()


def tokens(s):
    out = []
    for t in TOKEN_RX.findall(fold(s)):
        if 2 <= len(t) <= 40 and t not in STOPWORDS:
            out.append(t)
    return out


# --------------------------------------------------------------------------
# Kategorien
# --------------------------------------------------------------------------

CATS = ["other", "video", "audio", "doc", "archive", "software", "image"]
EXT_CAT = {}
for _cat, _exts in {
    "video": "mp4 mkv avi mov wmv m4v webm ts flv mpg mpeg 3gp vob m2ts",
    "audio": "mp3 flac wav m4a aac ogg opus wma alac aiff aif ape mid midi",
    "doc": "pdf epub mobi azw azw3 doc docx odt rtf txt ppt pptx xls xlsx csv cbz cbr djvu",
    "archive": "zip rar 7z tar gz tgz bz2 xz",
    "software": "exe msi apk xapk dmg pkg iso img appimage deb rpm jar",
    "image": "jpg jpeg png gif webp bmp tif tiff heic psd cr2 nef arw",
}.items():
    for _e in _exts.split():
        EXT_CAT[_e] = _cat

EXT_RX = re.compile(r"\.([A-Za-z0-9]{1,8})$")
EXT_MENTION_RX = re.compile(r"(?<![A-Za-z0-9])\.?(" + "|".join(sorted(EXT_CAT, key=len, reverse=True)) + r")(?![A-Za-z0-9])", re.I)


def ext_of(name):
    m = EXT_RX.search((name or "").strip())
    return m.group(1).lower() if m else ""


def cat_of_name(name):
    return EXT_CAT.get(ext_of(name), "other")


def cat_of_names(names):
    c = Counter(EXT_CAT.get(ext_of(n)) for n in names)
    c.pop(None, None)
    return c.most_common(1)[0][0] if c else "other"


def guess_cat(*texts):
    """Grobe Kategorie aus Erwähnungen wie „FLAC“, „.pdf“, „mp4“ im Umfeld."""
    c = Counter()
    for t in texts:
        for m in EXT_MENTION_RX.finditer(t or ""):
            c[EXT_CAT[m.group(1).lower()]] += 1
    return c.most_common(1)[0][0] if c else "other"


def ext_summary(names, top=4):
    c = Counter(ext_of(n) for n in names if ext_of(n))
    return [[e, n] for e, n in c.most_common(top)]


# --------------------------------------------------------------------------
# Jugendschutz- und Sperrfilter
# Nicht jugendfreie Inhalte werden grundsätzlich nicht aufgenommen.
# --------------------------------------------------------------------------

ADULT_STRONG_PARTS = (
    "porn", "hentai", "onlyfans", "nsfw", "fansly", "chaturbate", "stripchat",
    "xvideos", "xhamster", "brazzers", "camgirl", "nacktbild", "nacktfoto",
    "sexvideo", "sextape", "nopor", "rule34",
    "adult game", "adultgame", "18adult", "[adult]", "milfzone", "f95zone", "masturbat",
)
ADULT_STRONG_WORDS = {"xxx", "r18", "18plus", "порно", "порнуха"}
ADULT_WEAK_WORDS = {
    "sex", "sexo", "seks", "nude", "nudes", "naked", "nudity", "nackt", "nackte",
    "erotic", "erotica", "erotik", "erotico", "erotica", "boobs", "tits", "titties",
    "pussy", "milf", "fetish", "bdsm", "blowjob", "handjob", "anal", "cumshot",
    "creampie", "gangbang", "threesome", "desnuda", "desnudas", "desnudo", "pelada",
    "peladas", "lewd", "секс", "голые", "эротика",
}
YOUTH_WORDS = {
    "teen", "teens", "teenager", "young", "child", "children", "kid", "kids", "minor",
    "minors", "underage", "school", "schoolgirl", "schoolboy", "girl", "girls", "boy",
    "boys", "baby", "jung", "kinder", "kind", "schuler", "schulerin", "madchen", "junge",
}


def _words(texts):
    w = set()
    for t in texts:
        if t:
            w.update(TOKEN_RX.findall(fold(t)))
    return w


def is_adult(main_texts, extra_texts=()):
    """main_texts: Name, Titel, Umfeld, Quelle. extra_texts: Dateinamen im Ordner.
    Starke Begriffe zählen überall, schwache nur im Haupttext."""
    allf = " ".join(fold(t) for t in list(main_texts) + list(extra_texts) if t)
    if any(p in allf for p in ADULT_STRONG_PARTS):
        return True
    if "18+" in allf or "+18" in allf:
        return True
    w_all = _words(list(main_texts) + list(extra_texts))
    if w_all & ADULT_STRONG_WORDS:
        return True
    w_main = _words(main_texts)
    weak = w_main & ADULT_WEAK_WORDS
    if len(weak) >= 2:
        return True
    if weak and (w_all & YOUTH_WORDS):
        return True
    return False


class Blocklist:
    """blocklist.txt: je Zeile eine MEGA/drload-ID, eine Domain (mit Punkt)
    oder ein Wort. Zeilen mit # sind Kommentare."""

    def __init__(self, path):
        self.ids, self.domains, self.words = set(), set(), set()
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.split("#", 1)[0].strip()
                    if not line:
                        continue
                    if re.fullmatch(r"[A-Za-z0-9_-]{8}", line) or re.fullmatch(r"(mega|drload):(file|folder):[A-Za-z0-9_-]+", line):
                        self.ids.add(line.split(":")[-1])
                    elif "." in line and " " not in line:
                        self.domains.add(line.lower().removeprefix("www."))
                    else:
                        self.words.add(fold(line))
        except FileNotFoundError:
            pass

    def blocks_host(self, host):
        host = (host or "").lower().removeprefix("www.")
        return any(host == d or host.endswith("." + d) for d in self.domains)

    def blocks(self, e):
        if e.get("id") in self.ids:
            return True
        for s in e.get("src", []):
            host = re.sub(r"^https?://(www\.)?", "", s.lower()).split("/")[0]
            if any(host == d or host.endswith("." + d) for d in self.domains):
                return True
        if self.words:
            text = fold(" ".join([e.get("name") or "", e.get("st") or "", e.get("ctx") or "", " ".join(e.get("names") or [])]))
            if any(w in text for w in self.words):
                return True
        return False


def entry_blocked(e, blocklist=None):
    main = [e.get("name"), e.get("st"), e.get("ctx")] + list(e.get("src") or [])
    if is_adult(main, e.get("names") or []):
        return True
    return bool(blocklist and blocklist.blocks(e))


# --------------------------------------------------------------------------
# Zustand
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
