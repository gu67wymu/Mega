# MegaSearch

Eigene Suchmaschine für öffentlich geteilte MEGA- und drload-Links.
Suchseite: https://gu67wymu.github.io/Mega/

## So funktioniert es

```
Internet ──► Crawler ──► Zweig "megadata" ──► Suchindex ──► Suchseite
            (GitHub)     (alle Links)         (Stücke)      (GitHub Pages)
```

Etwa jede Stunde läuft auf GitHub der Crawler (`.github/workflows/crawl.yml`). Jeder Lauf startet am Ende selbst den nächsten, weil GitHubs Zeitplan viele Läufe auslässt:

1. **Common Crawl** – durchsucht zufällige Dateien des freien Webarchivs (Milliarden Seiten) nach MEGA-Links.
2. **Archiv** – schlägt Websites, auf denen schon viele Links gefunden wurden, gezielt im Common-Crawl-Archiv nach und lädt nur deren einzelne Seiten.
3. **Fundseiten** – besucht Seiten, auf denen Links gefunden wurden, erneut (aktuelle Links, Folgeseiten).
4. **seeds.txt** – eigene Startadressen.
5. **MEGA-Prüfung** – holt für Links mit Schlüssel Name, Größe und Ordnerinhalt und prüft, ob sie noch online sind (bis zu 20 Links pro Anfrage). Links, deren Konto MEGA gesperrt hat, gelten als tot.

Danach baut `searchindex.py` einen in kleine Stücke geteilten Suchindex. Die Suchseite lädt pro Suche nur die nötigen Stücke – deshalb bleibt sie auch mit sehr vielen Links am iPhone schnell. Links, die der Crawler noch nicht geprüft hat, fragt die Suchseite beim Anzeigen selbst bei MEGA ab. Bei jedem Laden und mit dem Knopf „Weitere Links suchen“ liest die Suchseite außerdem selbst weitere archivierte Seiten der Websites, von denen die Treffer stammen; neue Funde werden im Browser gespeichert und über den Treffern gezeigt.

Der Index liegt im Zweig `megadata` (wird bei jedem Lauf ersetzt, damit das Repo nicht wächst).

## So ist der Code aufgebaut

Jede Datei ist ein Bereich und erklärt oben in ein paar Sätzen, was sie macht. Am besten in dieser Reihenfolge lesen:

### 1. Der Crawler (läuft auf GitHub)

| Datei | Was sie macht |
|---|---|
| [crawler.py](crawler.py) | **Start hier:** Ablauf eines Laufs – ruft die Quellen nacheinander auf |
| [einstellungen.py](einstellungen.py) | alle Einstellungen: Zeit je Schritt, Grenzen, Adressen |
| [quelle_commoncrawl.py](quelle_commoncrawl.py) | Quelle 1: Archivdateien von Common Crawl durchsuchen |
| [quelle_archiv.py](quelle_archiv.py) | Quelle 2: ergiebige Websites gezielt im Archiv nachschlagen |
| [fundseiten.py](fundseiten.py) | Quelle 3: Fundseiten merken und erneut besuchen, seeds.txt lesen |
| [webseiten.py](webseiten.py) | Webseiten höflich laden (robots.txt, Pausen) und Links herausholen |
| [mega_pruefung.py](mega_pruefung.py) | bei MEGA prüfen: online oder tot, Name, Größe, Ordnerinhalt |
| [linkspeicher.py](linkspeicher.py) | speichert alle gefundenen Links |

### 2. Gemeinsame Bausteine (Crawler und Suchindex)

| Datei | Was sie macht |
|---|---|
| [linkerkennung.py](linkerkennung.py) | erkennt MEGA- und drload-Links samt Schlüssel in Texten |
| [texte.py](texte.py) | vereinfacht Texte und zerlegt sie in Wörter (genau wie die Suchseite) |
| [kategorien.py](kategorien.py) | Dateiart aus der Endung: Video, Audio, Dokumente … |
| [filter.py](filter.py) | **Filter:** Jugendschutz und Sperrliste. Jede Stelle, an der er greift, ist im Code mit „FILTER“ markiert |
| [common.py](common.py) | Sammelstelle für alles oben, dazu Speichern und Zeitangaben |

### 3. Suchindex

| Datei | Was sie macht |
|---|---|
| [searchindex.py](searchindex.py) | baut aus den Links den Suchindex und stellt die Suchseite zusammen |

### 4. Die Suchseite (läuft im Browser)

| Datei | Was sie macht |
|---|---|
| [index.html](index.html) | Gerüst der Seite |
| [design.css](design.css) | Aussehen: Farben, Schriften, Abstände |
| [grundlagen.js](grundlagen.js) | Zustand der Seite, Texte vereinfachen, Formatierung |
| [suche.js](suche.js) | Index laden, suchen, Tippfehler korrigieren, sortieren |
| [livecheck.js](livecheck.js) | ungeprüfte Links direkt bei MEGA prüfen |
| [nachsuche.js](nachsuche.js) | „Weitere Links suchen“: bei jedem Laden und per Knopf selbst im Archiv weitersuchen |
| [anzeige.js](anzeige.js) | Ergebniskarten, Filter, Statistik, Start der Seite |

### 5. Ohne Programmieren anpassbar

| Datei | Was sie macht |
|---|---|
| [seeds.txt](seeds.txt) | eigene Startadressen (konkrete Foren, Blogs, `https://t.me/s/KANAL`) |
| [filter_woerter.txt](filter_woerter.txt) | Wörter für den Jugendschutz-Filter (gilt für Crawler und Suchseite) |
| [blocklist.txt](blocklist.txt) | Websites, Wörter oder Links, die nie aufgenommen werden |
| [.github/workflows/crawl.yml](.github/workflows/crawl.yml) | Zeitplan und Schritte auf GitHub |

### Sonstiges

| Datei | Was sie macht |
|---|---|
| [linkfinder.html](linkfinder.html) | alte Live-Suche über Google |
| [index3.html](index3.html) | leitet alte Lesezeichen auf die Suchseite um |
| `data/index.json` | Index der ersten Version (nur noch Reserve) |

## Einstellungen

- **Einmalig:** Settings → Pages → Source: **GitHub Actions**. Erst dann ist der volle Index online.
- **Manuell starten:** Actions → „MegaSearch Crawler“ → Run workflow.
- **Anhalten:** Actions → „MegaSearch Crawler“ → ··· → Disable workflow. Wieder an: Enable workflow, dann Run workflow.
- robots.txt wird beachtet. Nicht jugendfreie Inhalte werden nicht aufgenommen.
