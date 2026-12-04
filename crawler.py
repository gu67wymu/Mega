#!/usr/bin/env python3
"""
MegaSearch Crawler – Ablauf eines Laufs
=======================================

Startet automatisch auf GitHub (siehe .github/workflows/crawl.yml) und geht
diese Schritte durch:

  1. Common Crawl durchsuchen       -> quelle_commoncrawl.py
  2. Archiv-Suche                   -> quelle_archiv.py
  3. Fundseiten erneut besuchen     -> fundseiten.py, webseiten.py
  4. eigene Startadressen           -> seeds.txt, webseiten.py
  5. Links bei MEGA prüfen          -> mega_pruefung.py

Danach wird alles gespeichert (linkspeicher.py) und eine Statistik geschrieben.
Die Suchseite baut anschließend searchindex.py. Alle Einstellungen stehen in
einstellungen.py.
"""
import argparse
import os
import sys
import time

try:
    from Crypto.Cipher import AES  # pycryptodome
except Exception:  # ohne pycryptodome keine Namen, Rest funktioniert
    AES = None

import common as C
from einstellungen import CC_BUDGET, DEEP_BUDGET, MEGA_BUDGET, OUT, REVISIT_BUDGET, ROOT, SEED_BUDGET, STATE, TIME_BUDGET, log
from linkspeicher import Index
from webseiten import Fetcher, crawl_hosts
from quelle_commoncrawl import CommonCrawl
from quelle_archiv import Archive
from mega_pruefung import run_mega
from fundseiten import Pages, load_seeds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default=os.environ.get("MODE", "crawl"), choices=["crawl", "deploy"])
    args = ap.parse_args()

    t_start = time.time()
    end = t_start + TIME_BUDGET
    os.makedirs(STATE, exist_ok=True)
    # FILTER: Sperrliste laden (die Wortliste lädt filter.py selbst)
    blocklist = C.Blocklist(os.path.join(ROOT, "blocklist.txt"))
    index = Index(blocklist)
    index.load()
    early = index.purge()          # Gesperrtes sofort entfernen, bevor irgendetwas davon ausgeht
    if early:
        log(f"{early} Einträge entfernt (Sperrliste, Jugendschutz oder lange tot)")
    cc_state = C.read_json(os.path.join(STATE, "cc.json"), {}) or {}
    pages = Pages(blocklist)
    prev_stats = C.read_json(os.path.join(OUT, "stats.json"), {}) or {}

    stats = {
        "run": C.now_iso(), "mode": args.mode,
        "cc": {"files": 0, "wet": 0, "wat": 0, "pages": 0, "links": 0, "mb": 0, "errors": 0},
        "deep": {"hosts": 0, "queries": 0, "pages": 0, "links": 0, "new": 0, "errors": 0},
        "revisit": {"hosts": 0, "pages": 0, "links": 0, "new": 0, "blocked": 0},
        "seeds": {"hosts": 0, "pages": 0, "links": 0, "new": 0, "blocked": 0},
        "mega": {"checked": 0, "online": 0, "offline": 0, "badkey": 0, "unknown": 0, "errors": 0, "retries": 0},
    }

    if args.mode == "crawl":
        # 1) Common Crawl
        cc = CommonCrawl(cc_state, index, pages.add)
        cc_end = min(end - (DEEP_BUDGET + REVISIT_BUDGET + SEED_BUDGET + MEGA_BUDGET), time.time() + CC_BUDGET)
        if cc_end > time.time() + 60:
            log("== Common Crawl ==")
            try:
                cc.run(cc_end, stats["cc"])
            except Exception as exc:
                log("Common Crawl abgebrochen:", type(exc).__name__, str(exc)[:200])
                stats["cc"]["error"] = type(exc).__name__
            log(f"Common Crawl: {stats['cc']['files']} Dateien, {stats['cc']['links']} Links")

        # 2) Ergiebige Websites gezielt im Archiv nachschlagen
        dp_end = min(end - (REVISIT_BUDGET + SEED_BUDGET + MEGA_BUDGET), time.time() + DEEP_BUDGET)
        if dp_end > time.time() + 45:
            log("== Archiv: ergiebige Websites ==")
            try:
                Archive(cc, index, pages).run(dp_end, stats["deep"])
            except Exception as exc:
                log("Archiv-Suche abgebrochen:", type(exc).__name__, str(exc)[:200])
            d = stats["deep"]
            log(f"Archiv: {d['hosts']} Websites, {d['pages']} Seiten, {d['links']} Links, {d['new']} neu")

        fetcher = Fetcher()
        # 3) Fundseiten erneut besuchen
        rv_end = min(end - (SEED_BUDGET + MEGA_BUDGET), time.time() + REVISIT_BUDGET)
        tasks = pages.revisit_tasks()
        if tasks and rv_end > time.time() + 30:
            log(f"== Fundseiten: {sum(len(q) for q in tasks.values())} Seiten auf {len(tasks)} Websites ==")
            crawl_hosts(fetcher, index, tasks, rv_end, stats["revisit"], "site", on_found=pages.add)
            pages.mark_visited(tasks)

        # 4) seeds.txt
        sd_end = min(end - MEGA_BUDGET, time.time() + SEED_BUDGET)
        seeds = load_seeds(os.path.join(ROOT, "seeds.txt"))
        if seeds and sd_end > time.time() + 20:
            log(f"== Seeds: {len(seeds)} Websites ==")
            crawl_hosts(fetcher, index, seeds, sd_end, stats["seeds"], "seed", max_pages_per_host=25, on_found=pages.add)

        # 5) MEGA prüfen
        mg_end = end                     # letzte Phase: nutzt die ganze restliche Zeit
        if AES is None:
            log("Hinweis: pycryptodome fehlt – Namen werden nicht entschlüsselt")
        log("== MEGA-Prüfung ==")
        run_mega(index, mg_end, stats["mega"])
        log(f"MEGA: {stats['mega']['checked']} geprüft")

    removed = index.purge()
    items = list(index.items.values())
    openable = sum(1 for e in items if C.is_openable(e))
    stats.update({
        "total": len(items),
        "openable": openable,
        "online": sum(1 for e in items if e.get("status") == "online"),
        "added": index.added,
        "removed": removed + index.dropped + early,
        "seconds": int(time.time() - t_start),
        "folders": sum(1 for e in items if e["t"] == "folder"),
    })
    hist = (prev_stats.get("history") or [])[-29:]
    if args.mode == "crawl":
        hist.append({"run": stats["run"], "added": index.added, "total": len(items), "openable": openable,
                     "cc_files": stats["cc"]["files"], "cc_links": stats["cc"]["links"],
                     "checked": stats["mega"]["checked"]})
    stats["history"] = hist
    stats["cc_crawls"] = {k: v.get("files", 0) for k, v in (cc_state.get("crawls") or {}).items()}

    index.save()
    C.write_json(os.path.join(STATE, "cc.json"), cc_state)
    pages.save()
    C.write_json(os.path.join(OUT, "stats.json"), stats, compact=False)

    import searchindex
    searchindex.write_lite(items, os.path.join(OUT, "lite.json"), stats)
    log(f"Fertig: {len(items)} Links ({index.added} neu, {openable} direkt öffnbar) in {stats['seconds']} s")


if __name__ == "__main__":
    sys.exit(main())
