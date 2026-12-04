"""
Dateiarten erkennen
===================

Ordnet Dateien anhand ihrer Endung einer Kategorie zu: Video, Audio,
Dokumente, Archive, Software, Bilder oder Sonstiges. Bei Ordnern zählt die Art,
die darin am häufigsten vorkommt. Kennt man den Namen noch nicht, rät
guess_cat() aus dem Text rund um den Link ("FLAC", ".pdf", "mp4" …).
"""
import re
from collections import Counter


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
