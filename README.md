# MegaSearch

Eigene Suchmaschine für öffentlich geteilte MEGA- und drload-Links.
Suchseite: https://gu67wymu.github.io/Mega/

## So funktioniert es

Alle 6 Stunden startet auf GitHub automatisch der Crawler (`.github/workflows/crawl.yml`):

1. **Common Crawl** – durchsucht zufällige Dateien des freien Webarchivs (Milliarden Seiten) nach MEGA-Links.
2. **Archiv** – schlägt Websites, auf denen schon viele Links gefunden wurden, gezielt im Common-Crawl-Index nach und lädt nur deren einzelne Seiten.
3. **Fundseiten** – besucht Seiten, auf denen Links gefunden wurden, erneut (aktuelle Links, Folgeseiten).
4. **seeds.txt** – eigene Startadressen.
5. **MEGA-Prüfung** – holt für Links mit Schlüssel Name, Größe und Ordnerinhalt und prüft, ob sie noch online sind (bis zu 20 Links pro Anfrage). Links, deren Konto MEGA gesperrt hat, gelten als tot.

Die Suchseite prüft außerdem Links, die der Crawler noch nicht geschafft hat, direkt beim Anzeigen bei MEGA (Name, Größe, online/tot) und korrigiert einfache Tippfehler.

Danach baut `searchindex.py` einen in kleine Stücke geteilten Suchindex. Die Suchseite lädt pro Suche nur die nötigen Stücke – deshalb bleibt sie auch mit sehr vielen Links am iPhone schnell.

Der Index liegt im Zweig `megadata` (wird bei jedem Lauf ersetzt, damit das Repo nicht wächst).

## Dateien

| Datei | Zweck |
|---|---|
| `index.html` | Suchseite |
| `linkfinder.html` | Live-Suche über Google |
| `crawler.py` | Crawler |
| `searchindex.py` | baut den Suchindex |
| `common.py` | gemeinsame Bausteine |
| `seeds.txt` | eigene Startadressen (konkrete Foren, Blogs, `https://t.me/s/KANAL`) |
| `blocklist.txt` | Links, Websites oder Wörter, die nie aufgenommen werden |
| `.github/workflows/crawl.yml` | Zeitplan und Ablauf |

## Einstellungen

- **Einmalig:** Settings → Pages → Source: **GitHub Actions**. Erst dann ist der volle Index online.
- **Manuell starten:** Actions → „MegaSearch Crawler“ → Run workflow.
- robots.txt wird beachtet. Nicht jugendfreie Inhalte werden nicht aufgenommen.
