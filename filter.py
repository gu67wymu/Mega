"""
FILTER – Jugendschutz und Sperrliste
====================================

Hier wird entschieden, ob ein gefundener Link in MegaSearch aufgenommen werden
darf. Die Regeln selbst stehen nicht im Code, sondern in zwei Textdateien, die
du direkt auf GitHub bearbeiten kannst:

  filter_woerter.txt   welche Begriffe als "nicht jugendfrei" gelten
  blocklist.txt        gesperrte Websites, Wörter und einzelne Links

So prüft der Filter einen Link (Name, Seitentitel, Text um den Link, Fundstelle,
bei Ordnern auch die Dateinamen):

  Regel 1  Kommt ein eindeutiger Wortteil vor (z. B. "porn")?             -> raus
  Regel 2  Kommt ein eindeutiges ganzes Wort vor (z. B. "xxx")?            -> raus
  Regel 3  Kommen zwei verschiedene zweideutige Wörter vor?                -> raus
  Regel 4  Ein zweideutiges Wort UND ein Wort für Kinder/Jugendliche?     -> raus
  Regel 5  Steht Website, Wort oder Link-ID in blocklist.txt?              -> raus

Wo der Filter benutzt wird, steht im Code jeweils ein Kommentar mit "FILTER" –
auf GitHub findest du alle Stellen, wenn du nach FILTER suchst:
  quelle_commoncrawl.py, quelle_archiv.py   Seitentitel beim Fund
  linkspeicher.py                           vor dem Aufnehmen und beim Aufräumen
  mega_pruefung.py                          sobald Name und Dateiliste bekannt sind
  fundseiten.py                             gesperrte Websites gar nicht besuchen
  searchindex.py                            beim Bauen des Suchindex noch einmal
  livecheck.js, nachsuche.js                auf der Suchseite (gleiche Wortliste)

Fehlt filter_woerter.txt, bricht der Crawler absichtlich ab: lieber gar nicht
suchen als ungefiltert.
"""
import os
import re

from texte import TOKEN_RX, fold

HIER = os.path.dirname(os.path.abspath(__file__))
WORTLISTE = os.path.join(HIER, "filter_woerter.txt")
ABSCHNITTE = ("eindeutige-teile", "eindeutige-woerter", "zweideutige-woerter", "kinder-jugend")


def lade_wortliste(path=WORTLISTE):
    """Liest filter_woerter.txt: Abschnitte "== name ==", darunter ein Begriff pro Zeile."""
    if not os.path.exists(path):                     # gewollt: ohne Wortliste kein Lauf
        raise SystemExit("FILTER: filter_woerter.txt fehlt – ohne Wortliste läuft MegaSearch absichtlich nicht.")
    liste = {name: set() for name in ABSCHNITTE}
    abschnitt = None
    with open(path, encoding="utf-8") as f:
        for zeile in f:
            zeile = zeile.split("#", 1)[0].strip()
            if not zeile:
                continue
            kopf = re.fullmatch(r"==\s*([\w-]+)\s*==", zeile)
            if kopf:
                abschnitt = kopf.group(1).lower()
                if abschnitt not in liste:
                    raise ValueError(f"filter_woerter.txt: unbekannter Abschnitt == {abschnitt} ==")
                continue
            if abschnitt is None:
                raise ValueError(f"filter_woerter.txt: Begriff vor dem ersten Abschnitt: {zeile}")
            liste[abschnitt].add(fold(zeile))
    return liste


_LISTE = lade_wortliste()
EINDEUTIGE_TEILE = tuple(sorted(_LISTE["eindeutige-teile"]))
EINDEUTIGE_WOERTER = _LISTE["eindeutige-woerter"]
ZWEIDEUTIGE_WOERTER = _LISTE["zweideutige-woerter"]
KINDER_JUGEND = _LISTE["kinder-jugend"]


def _woerter(texte):
    """Alle Wörter der Texte, vereinfacht (klein, ohne Akzente)."""
    w = set()
    for t in texte:
        if t:
            w.update(TOKEN_RX.findall(fold(t)))
    return w


def is_adult(main_texts, extra_texts=()):
    """True, wenn ein Link als nicht jugendfrei gilt (Regeln 1–4).
    main_texts:  Name, Seitentitel, Text um den Link, Fundstelle
    extra_texts: Dateinamen in einem Ordner (zählen für Regel 1, 2 und 4)"""
    alle = list(main_texts) + list(extra_texts)
    text = " ".join(fold(t) for t in alle if t)
    woerter = _woerter(alle)
    if any(teil in text for teil in EINDEUTIGE_TEILE):              # Regel 1
        return True
    if woerter & EINDEUTIGE_WOERTER:                                 # Regel 2
        return True
    zweideutig = _woerter(main_texts) & ZWEIDEUTIGE_WOERTER
    if len(zweideutig) >= 2:                                         # Regel 3
        return True
    if zweideutig and woerter & KINDER_JUGEND:                       # Regel 4
        return True
    return False


class Blocklist:
    """Regel 5 – blocklist.txt: je Zeile eine MEGA/drload-ID, eine Website (mit
    Punkt) oder ein Wort. Zeilen mit # sind Kommentare."""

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
        """Ist diese Website gesperrt (auch Unterseiten wie forum.beispiel.de)?"""
        host = (host or "").lower().removeprefix("www.")
        return any(host == d or host.endswith("." + d) for d in self.domains)

    def blocks(self, e):
        """Ist dieser Eintrag gesperrt – über ID, Website oder Wort?"""
        if e.get("id") in self.ids:
            return True
        for s in e.get("src", []):
            host = re.sub(r"^https?://(www\.)?", "", s.lower()).split("/")[0]
            if self.blocks_host(host):
                return True
        if self.words:
            text = fold(" ".join([e.get("name") or "", e.get("st") or "", e.get("ctx") or "", " ".join(e.get("names") or [])]))
            if any(w in text for w in self.words):
                return True
        return False


def entry_blocked(e, blocklist=None):
    """Der ganze Filter für einen gespeicherten Eintrag: Regeln 1–5."""
    main = [e.get("name"), e.get("st"), e.get("ctx")] + list(e.get("src") or [])
    if is_adult(main, e.get("names") or []):
        return True
    return bool(blocklist and blocklist.blocks(e))
