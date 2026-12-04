"""
Quelle 3: Fundseiten
====================

Merkt sich jede Seite, auf der ein Link gefunden wurde, und jede Website, die
viele Links liefert. In jedem Lauf werden diese Seiten erneut besucht – dort
kommen oft neue Links dazu (neue Beiträge, Folgeseiten). Websites aus
blocklist.txt werden nie besucht.

Außerdem liest load_seeds() eigene Startadressen aus seeds.txt.
"""
import os
import threading
from urllib.parse import urlparse

import common as C
from einstellungen import STATE


class Pages:
    """Merkt sich Seiten mit Links (zum erneuten Besuch) und ergiebige Websites."""

    def __init__(self, blocklist=None):
        self.blocklist = blocklist
        self.pages = C.read_json(os.path.join(STATE, "pages.json"), {}) or {}
        self.hosts = C.read_json(os.path.join(STATE, "hosts.json"), {}) or {}
        self.lock = threading.Lock()
        # FILTER: gesperrte Websites aus den gemerkten Fundseiten entfernen und nie wieder besuchen
        if blocklist and blocklist.domains:
            for url in [u for u in self.pages if self.blocked(urlparse(u).netloc)]:
                del self.pages[url]
            for h in [h for h in self.hosts if self.blocked(h)]:
                del self.hosts[h]

    def blocked(self, host):
        return bool(self.blocklist and self.blocklist.blocks_host(host))

    def add(self, url, n):
        host = urlparse(url).netloc.lower().removeprefix("www.")
        # FILTER: Seiten gesperrter Websites nicht merken
        if not host or self.blocked(host):
            return
        with self.lock:
            p = self.pages.setdefault(url, {"n": 0, "found": C.now_iso()})
            p["n"] = max(p["n"], n)
            h = self.hosts.setdefault(host, {"links": 0, "pages": 0})
            h["links"] += n
            h["pages"] += 1

    def save(self):
        pages = sorted(self.pages.items(), key=lambda kv: (kv[1].get("visited") is None, kv[1].get("found", "")), reverse=True)[:6000]
        hosts = sorted(self.hosts.items(), key=lambda kv: kv[1]["links"], reverse=True)[:3000]
        C.write_json(os.path.join(STATE, "pages.json"), dict(pages))
        C.write_json(os.path.join(STATE, "hosts.json"), dict(hosts))

    def revisit_tasks(self, limit_hosts=400):
        """Unbesuchte Fundseiten zuerst, dann länger nicht besuchte, gruppiert nach Website."""
        cand = []
        for url, p in self.pages.items():
            age = C.age_days(p.get("visited"))
            if age < 3:
                continue
            host = urlparse(url).netloc.lower().removeprefix("www.")
            score = self.hosts.get(host, {}).get("links", 0) + p.get("n", 0) * 2 + (50 if not p.get("visited") else 0)
            cand.append((score, url, host))
        cand.sort(reverse=True)
        tasks = {}
        for score, url, host in cand:
            if host not in tasks and len(tasks) >= limit_hosts:
                continue
            q = tasks.setdefault(host, [])
            if len(q) < 4:
                path = urlparse(url).path
                prefix = "/" + path.strip("/").split("/")[0] + "/" if path.strip("/") else ""
                q.append((url, 1, prefix))
        # ergiebige Websites zusätzlich von der Startseite aus erkunden
        for host, h in sorted(self.hosts.items(), key=lambda kv: kv[1]["links"], reverse=True)[:40]:
            if h["links"] >= 5 and C.age_days(h.get("explored")) > 2:
                tasks.setdefault(host, []).append((f"https://{host}/", 2, ""))
                h["explored"] = C.now_iso()
        return tasks

    def mark_visited(self, tasks):
        ts = C.now_iso()
        for host, q in tasks.items():
            for url, _, _ in q:
                if url in self.pages:
                    self.pages[url]["visited"] = ts


def load_seeds(path):
    tasks = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if not line:
                    continue
                url = line if line.startswith("http") else "https://" + line.rstrip("/*") + "/"
                host = urlparse(url).netloc.lower().removeprefix("www.")
                tasks.setdefault(host, []).append((url, 2, ""))
    except FileNotFoundError:
        pass
    return tasks
