"""
Jugendschutz und Sperrliste
===========================

  is_adult()       erkennt eindeutig nicht jugendfreie Inhalte an Begriffen in
                   Name, Titel, Text und Dateinamen. Solche Links werden nie
                   aufgenommen – weder vom Crawler noch von der Suchseite.
  Blocklist        liest blocklist.txt: gesperrte Websites, Wörter, Link-IDs
  entry_blocked()  prüft einen Eintrag gegen beides
"""
import re

from texte import TOKEN_RX, fold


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
