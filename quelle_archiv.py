"""
Quelle 2: Archiv-Suche für ergiebige Websites
=============================================

Websites, auf denen schon viele brauchbare Links gefunden wurden, werden gezielt
im Archiv von Common Crawl nachgeschlagen:

  1. pick_hosts()  wählt die ergiebigsten Websites (jede höchstens alle 3 Wochen)
  2. captures()    sucht im Verzeichnis des Archivs alle gespeicherten Seiten
                   dieser Website – mit kleinen Teil-Downloads statt ganzer Dateien
  3. record()      lädt genau diese einzelnen Seiten aus dem Archiv
  4. dive()        liest bis zu 120 Seiten je Website und sammelt die Links
"""
import gzip
import json
import random
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import common as C
from einstellungen import BIG_SITES, CC_DATA, DEEP_BLOCKS, DEEP_HOSTS, DEEP_MIN_SCORE, DEEP_PAGES, DEEP_WORKERS, SKIP_EXT, SlowDown, log, new_session
from webseiten import extract_from_html


def surt_host(host):
    """beispiel.blogspot.com -> com,blogspot,beispiel)/  (Schlüsselform des Common-Crawl-Index)"""
    host = host.lower().split(":")[0].removeprefix("www.").strip(".")
    return ",".join(reversed(host.split("."))) + ")/"


def warc_html(data):
    """HTML-Text aus einem einzelnen (gzip-)WARC-Datensatz."""
    raw = gzip.decompress(data)
    _, _, rest = raw.partition(b"\r\n\r\n")          # WARC-Kopf
    head, _, body = rest.partition(b"\r\n\r\n")      # HTTP-Kopf
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except OSError:
            pass
    m = re.search(rb"charset=[\"']?([A-Za-z0-9_-]+)", head)
    enc = m.group(1).decode() if m else "utf-8"
    try:
        return body.decode(enc, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


class Archive:
    """Ergiebige Websites gezielt im Common-Crawl-Archiv durchsuchen. Statt des
    oft überlasteten Index-Servers wird der Index selbst gelesen (cluster.idx +
    cdx-Blöcke auf data.commoncrawl.org) – mit kleinen Range-Anfragen."""

    def __init__(self, cc, index, pages):
        self.cc = cc
        self.index = index
        self.pages = pages
        self.session = new_session()
        self.sizes = {}

    def pick_hosts(self):
        """Websites mit den meisten brauchbaren (nicht toten) Links, die länger nicht dran waren."""
        score, sections = Counter(), {}
        for e in list(self.index.items.values()):
            if e.get("status") in ("offline", "badkey"):
                continue
            seen = set()
            for src in e.get("src") or []:
                u = urlparse(src)
                h = u.netloc.lower().removeprefix("www.")
                if not h or h in seen:
                    continue
                seen.add(h)
                score[h] += 2 if e.get("status") == "online" else 1
                seg = u.path.strip("/").split("/")[0] if u.path.count("/") >= 2 else ""
                sections.setdefault(h, Counter())[seg] += 1
        picked = []
        for h, sc in score.most_common():
            if sc < DEEP_MIN_SCORE or ":" in h or any(h == b or h.endswith("." + b) for b in BIG_SITES):
                continue
            # FILTER: gesperrte Websites (blocklist.txt) nicht im Archiv durchsuchen
            if self.pages.blocked(h):
                continue
            info = self.pages.hosts.get(h) or {}
            if info.get("deep_poor") or C.age_days(info.get("deep")) < 21:
                continue
            picked.append((h, sections.get(h, Counter())))
            if len(picked) >= DEEP_HOSTS:
                break
        return picked

    # ---- Index lesen ----
    def _range(self, path, a, b):
        r = self.session.get(CC_DATA + path, timeout=(20, 60), headers={"Range": f"bytes={a}-{b}"})
        if r.status_code in (429, 500, 502, 503, 504):
            raise SlowDown(f"HTTP {r.status_code}")
        if r.status_code != 206:
            raise ValueError(f"HTTP {r.status_code} {path}")
        return r.content, r.headers.get("Content-Range", "")

    @staticmethod
    def idx(cid, name):
        return f"cc-index/collections/{cid}/indexes/{name}"

    def blocks(self, cid, prefix, max_blocks=DEEP_BLOCKS):
        """Index-Blöcke, in denen Schlüssel mit diesem SURT-Anfang stehen (Binärsuche in cluster.idx)."""
        path = self.idx(cid, "cluster.idx")
        if cid not in self.sizes:
            _, cr = self._range(path, 0, 0)
            self.sizes[cid] = int(cr.rsplit("/", 1)[1])
        size = self.sizes[cid]
        lo, hi = 0, size
        while hi - lo > 65536:
            mid = (lo + hi) // 2
            data, _ = self._range(path, mid, min(size - 1, mid + 8191))
            lines = data.split(b"\n")
            key = lines[1].split(b" ")[0].decode("utf-8", "replace") if len(lines) > 1 and lines[1] else None
            if key is not None and key < prefix:
                lo = mid
            else:
                hi = mid
        data, _ = self._range(path, lo, min(size - 1, lo + 262143))
        recs = []
        for raw in data.split(b"\n")[(0 if lo == 0 else 1):]:
            parts = raw.decode("utf-8", "replace").split("\t")
            if len(parts) < 4:
                continue
            try:
                recs.append((parts[0].split(" ")[0], parts[1], int(parts[2]), int(parts[3])))
            except ValueError:
                continue
        start = -1
        for i, rec in enumerate(recs):
            if rec[0] < prefix:
                start = i
            else:
                break
        out = []
        for i in range(max(0, start), len(recs)):
            if i > start and not recs[i][0].startswith(prefix):
                break
            out.append(recs[i])
            if len(out) >= max_blocks:
                break
        return out

    def captures(self, cid, prefix):
        out = []
        for _, fname, off, length in self.blocks(cid, prefix):
            raw, _ = self._range(self.idx(cid, fname), off, off + length - 1)
            for line in gzip.decompress(raw).decode("utf-8", "replace").splitlines():
                if not line.startswith(prefix):
                    continue
                try:
                    j = json.loads(line[line.index("{"):])
                    if str(j.get("status")) != "200" or "html" not in (j.get("mime-detected") or j.get("mime") or ""):
                        continue
                    out.append((j["url"], j["filename"], int(j["offset"]), int(j["length"])))
                except (ValueError, KeyError, TypeError):
                    continue
        return out

    def record(self, filename, offset, length):
        data, _ = self._range(filename, offset, offset + length - 1)
        return warc_html(data)

    def dive(self, host, sections, cids, deadline, st):
        """Bis zu DEEP_PAGES archivierte Seiten einer Website nach Links durchsuchen."""
        base = surt_host(host)
        top = [seg for seg, _ in sections.most_common(1) if seg]
        prefixes = [base + top[0].lower() + "/"] if top else []
        prefixes.append(base)
        caps = {}
        for cid in cids[:2]:
            for pre in prefixes:
                if time.time() > deadline or len(caps) >= DEEP_PAGES:
                    break
                st["queries"] += 1
                try:
                    found = self.captures(cid, pre)
                except (ValueError, OSError) as exc:      # z. B. Index eines Crawls fehlt
                    log("Archiv-Index", cid, type(exc).__name__, str(exc)[:80])
                    continue
                for u, fn, off, ln in found:
                    caps.setdefault(u, (fn, off, ln))
            if len(caps) >= DEEP_PAGES:
                break
        cand = [(u, v) for u, v in caps.items() if u not in self.pages.pages and not SKIP_EXT.search(u)]
        random.shuffle(cand)
        cand = cand[:DEEP_PAGES]

        def work(item):
            u, (fn, off, ln) = item
            if time.time() > deadline:
                return None
            body = self.record(fn, off, ln)
            title, found = extract_from_html(body)
            # FILTER: Seiten mit nicht jugendfreiem Titel überspringen
            if not found or C.is_adult([title, u]):
                return u, 0, 0
            new = sum(1 for link in found if self.index.merge(link, u, title, "deep"))
            self.pages.add(u, len(found))
            return u, len(found), new

        pages_n = links_n = 0
        slow = 0
        with ThreadPoolExecutor(DEEP_WORKERS) as ex:
            for f in [ex.submit(work, c) for c in cand]:
                try:
                    res = f.result()
                except SlowDown:
                    slow += 1
                    continue
                except Exception:
                    st["errors"] += 1
                    continue
                if res is None:
                    continue
                pages_n += 1
                links_n += res[1]
                st["new"] += res[2]
        st["pages"] += pages_n
        st["links"] += links_n
        st["hosts"] += 1
        info = self.pages.hosts.setdefault(host, {"links": 0, "pages": 0})
        info["deep"] = C.now_iso()
        info["deep_pages"] = info.get("deep_pages", 0) + pages_n
        info["deep_links"] = info.get("deep_links", 0) + links_n
        if info["deep_pages"] >= 60 and info["deep_links"] == 0:
            info["deep_poor"] = True                 # bringt nichts – künftig auslassen
        log(f"Archiv {host}: {len(caps)} Seiten im Index, {pages_n} gelesen, {links_n} Links")
        if slow > 3:
            raise SlowDown("Archiv überlastet")

    def run(self, deadline, st):
        cids = self.cc.crawls()
        if not cids:
            return
        for host, sections in self.pick_hosts():
            if time.time() > deadline - 20:
                break
            try:
                self.dive(host, sections, cids, deadline, st)
            except SlowDown:
                log("Common Crawl überlastet – Archiv-Suche für diesen Lauf beendet")
                break
            except Exception as exc:
                st["errors"] += 1
                log("Archiv-Fehler", host, type(exc).__name__, str(exc)[:120])
