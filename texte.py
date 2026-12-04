"""
Texte vereinfachen und in Wörter zerlegen
=========================================

Damit "Ökonomie", "Okonomie" und "OKONOMIE" gleich gefunden werden, wird jeder
Text vereinfacht: Akzente und Umlaut-Punkte weg, alles klein (fold). Danach
wird er in Wörter zerlegt (tokens) – ohne Füllwörter wie "und" oder "the".

Wichtig: Die Suchseite (grundlagen.js) macht genau dasselbe. Beide müssen
zusammenpassen, sonst findet die Suche Wörter nicht.
"""
import re
import unicodedata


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
