"""
Linkspeicher – das Gedächtnis des Crawlers
==========================================

Alle gefundenen Links liegen hier als Einträge: Art (Datei/Ordner), Schlüssel,
Name, Größe, Status (online/offline), Fundstellen und Textausschnitt.
Gespeichert wird in out/state/links.json.gz – auf GitHub im Zweig "megadata".

  load()   liest den Stand vom letzten Lauf
  merge()  nimmt einen gefundenen Link auf oder ergänzt einen bekannten
  purge()  entfernt Gesperrtes, lange tote und überzählige Einträge
  save()   schreibt alles zurück
"""
import os
import threading

import common as C
from einstellungen import MAX_ENTRIES, ROOT, STATE, log


class Index:
    def __init__(self, blocklist):
        self.items = {}
        self.lock = threading.Lock()
        self.blocklist = blocklist
        self.added = 0
        self.dropped = 0

    def load(self):
        path = os.path.join(STATE, "links.json.gz")
        data = C.read_json(path)
        if data is None and os.path.exists(path):
            # Lieber abbrechen als einen beschädigten Index zu überschreiben
            raise SystemExit("Index-Datei beschädigt – Lauf abgebrochen, nichts überschrieben")
        if data is None:
            # Übernahme aus Version 1 (data/index.json im Hauptzweig)
            old = C.read_json(os.path.join(ROOT, "data", "index.json"), {})
            for e in old.get("items", []):
                e["st"] = e.pop("srcTitle", "") or ""
                e["src"] = e.get("src") or []
                e["via"] = "v1"
                self.items[e["k"]] = e
            log(f"Index aus Version 1 übernommen: {len(self.items)} Einträge")
        else:
            self.items = {e["k"]: e for e in data.get("items", [])}
            log(f"Index geladen: {len(self.items)} Einträge")

    def save(self):
        items = sorted(self.items.values(), key=lambda e: e.get("found", ""), reverse=True)
        C.write_json(os.path.join(STATE, "links.json.gz"), {"updated": C.now_iso(), "count": len(items), "items": items})

    def merge(self, link, src, title, via):
        """link: (host, typ, id, key, ctx). Gibt True zurück, wenn neu."""
        host, typ, lid, key, ctx = link
        k = C.entry_key(host, typ, lid)
        ts = C.now_iso()
        with self.lock:
            e = self.items.get(k)
            new = e is None
            if new:
                e = {"k": k, "h": host, "t": typ, "id": lid, "key": "", "found": ts,
                     "src": [], "st": "", "ctx": "", "via": via}
            e["seen"] = ts
            if key and not e.get("key"):
                e["key"] = key
                e.pop("checked", None)
                if e.get("status") == "badkey":
                    e.pop("status", None)
            if ctx and len(ctx) > len(e.get("ctx") or ""):
                e["ctx"] = ctx
            if title and not e.get("st"):
                e["st"] = C.squash(title, 200)
            if src and src not in e["src"]:
                e["src"] = (e["src"] + [src])[-5:]
            if not e.get("cat") or e["cat"] == "other":
                if not e.get("names"):
                    e["cat"] = C.guess_cat(e.get("ctx"), e.get("st"))
            # FILTER: gesperrte oder nicht jugendfreie Links gar nicht erst aufnehmen
            if C.entry_blocked(e, self.blocklist):
                if not new:
                    self.items.pop(k, None)
                self.dropped += 1
                return False
            if new:
                self.items[k] = e
                self.added += 1
            return new

    def purge(self):
        """Gesperrte, lange tote und überzählige Einträge entfernen."""
        removed = 0
        for k, e in list(self.items.items()):
            dead = e.get("status") in ("offline", "badkey") and C.age_days(e.get("off_since") or e.get("checked")) > 60
            stale_nokey = e["h"] == "mega" and not e.get("key") and C.age_days(e.get("seen")) > 180
            # FILTER: beim Aufräumen alles entfernen, was der Filter (inzwischen) sperrt
            if dead or stale_nokey or C.entry_blocked(e, self.blocklist):
                del self.items[k]
                removed += 1
        if len(self.items) > MAX_ENTRIES:
            def value(e):
                return (C.is_openable(e), e.get("status") == "online", e.get("seen", ""))
            keep = sorted(self.items.values(), key=value, reverse=True)[:MAX_ENTRIES]
            removed += len(self.items) - len(keep)
            self.items = {e["k"]: e for e in keep}
        return removed
