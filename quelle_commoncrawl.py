"""
Quelle 1: Common Crawl
======================

Common Crawl ist ein freies Archiv mit Milliarden Webseiten, verteilt auf
zehntausende große Archivdateien. Jeder Lauf nimmt sich bis zu 250 davon vor
und durchsucht sie nach MEGA-Links:

  WAT-Dateien  enthalten die Links jeder Seite (ergiebiger, daher 3 von 4)
  WET-Dateien  enthalten den reinen Text jeder Seite

Welche Dateien schon gelesen wurden, merkt sich der Crawler, damit keine doppelt
drankommt. Meldet Common Crawl Überlastung, wird langsamer gemacht.
"""
import gzip
import json
import random
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import requests

import common as C
from einstellungen import CC_DATA, CC_INDEX, CC_MAX_FILES, CC_OLDER_SHARE, CC_WORKERS, HIT_RXB, SlowDown, URI_RXB, log, new_session


class CommonCrawl:
    PATTERN = ["wat", "wat", "wat", "wet"]  # WAT (Links) bringt im Test ~3x mehr Treffer pro Sekunde

    def __init__(self, state, index, on_page):
        self.state = state
        self.index = index
        self.on_page = on_page
        self.session = new_session()
        self.paths = {}
        self.fail_streak = 0
        self.lock = threading.Lock()

    def _get(self, url, stream=False, tries=6):
        delay = 5
        for _ in range(tries):
            try:
                r = self.session.get(url, stream=stream, timeout=(20, 120))
            except requests.RequestException:
                r = None
            if r is not None and r.status_code == 200:
                return r
            code = r.status_code if r is not None else 0
            if r is not None:
                r.close()
            if code in (403, 404):
                raise FileNotFoundError(f"{code} {url}")
            time.sleep(delay + random.random() * 2)
            delay = min(delay * 2, 90)
        raise SlowDown(url)

    def crawls(self):
        info = self.state.get("collinfo")
        if not info or C.age_days(info.get("at")) > 2:
            try:
                data = self._get(CC_INDEX, tries=3).json()
                ids = [c["id"] for c in data if str(c.get("id", "")).startswith("CC-MAIN-")]
                if ids:
                    info = {"at": C.now_iso(), "ids": ids[:12]}
                    self.state["collinfo"] = info
            except Exception as exc:
                log("Common Crawl: Liste nicht abrufbar:", type(exc).__name__)
        return (info or {}).get("ids", [])

    def file_list(self, cid, kind):
        key = (cid, kind)
        if key not in self.paths:
            r = self._get(f"{CC_DATA}crawl-data/{cid}/{kind}.paths.gz", tries=4)
            lines = gzip.decompress(r.content).decode().split()
            random.Random(f"{cid}:{kind}:megasearch").shuffle(lines)
            self.paths[key] = lines
        return self.paths[key]

    def next_task(self, cid):
        """Nächste Archivdatei (3x WAT, 1x WET)."""
        with self.lock:
            st = self.state.setdefault("crawls", {}).setdefault(cid, {"wet": 0, "wat": 0, "files": 0, "turn": 0})
            for _ in range(len(self.PATTERN)):   # ist eine Sorte aufgebraucht, die andere nehmen
                kind = self.PATTERN[st["turn"] % len(self.PATTERN)]
                st["turn"] += 1
                files = self.file_list(cid, kind)
                if st[kind] < len(files):
                    path = files[st[kind]]
                    st[kind] += 1
                    return kind, path
            return None

    # ---- Datei lesen ----
    def scan_file(self, kind, path):
        r = self._get(CC_DATA + path, stream=True)
        r.raw.decode_content = False
        gz = gzip.GzipFile(fileobj=r.raw)
        pages = hits = 0
        nbytes = 0
        buf = b""
        try:
            while True:
                chunk = gz.read(4 << 20)
                if not chunk:
                    break
                nbytes += len(chunk)
                buf += chunk
                cut = max(buf.rfind(b"WARC/1.0\r\n"), buf.rfind(b"WARC/1.1\r\n"))
                if cut <= 0:
                    if len(buf) > (96 << 20):
                        buf = buf[-(1 << 20):]
                    continue
                block, buf = buf[:cut], buf[cut:]
                pages += block.count(b"WARC-Target-URI:")
                if HIT_RXB.search(block):
                    hits += self.handle_block(block, kind)
            if buf:
                pages += buf.count(b"WARC-Target-URI:")
                if HIT_RXB.search(buf):
                    hits += self.handle_block(buf, kind)
        finally:
            r.close()
        return pages, hits, nbytes

    def handle_block(self, block, kind):
        found = 0
        for rec in re.split(rb"WARC/1\.[01]\r\n", block):
            if not rec or not HIT_RXB.search(rec):
                continue
            try:
                found += self.handle_record(rec, kind)
            except Exception as exc:
                log("Datensatz-Fehler", type(exc).__name__)
        return found

    def handle_record(self, rec, kind):
        head, _, body = rec.partition(b"\r\n\r\n")
        m = URI_RXB.search(head)
        uri = m.group(1).decode("utf-8", "replace") if m else ""
        if not uri.startswith("http"):
            return 0
        links, title = [], ""
        if kind == "wet":
            if b"conversion" not in head:
                return 0
            text = body.decode("utf-8", "replace")
            title = text.split("\n", 1)[0].strip()
            seen = {}
            for host, typ, lid, key, s, e in C.find_links(text):
                k = (host, typ, lid)
                if k in seen and (seen[k][3] or not key):
                    continue
                seen[k] = (host, typ, lid, key, C.context_around(text, s, e))
            links = list(seen.values())
        else:
            if b"metadata" not in head:
                return 0
            raw = body.strip()
            try:
                j = json.loads(raw.decode("utf-8", "replace"))
                hm = j["Envelope"]["Payload-Metadata"]["HTTP-Response-Metadata"].get("HTML-Metadata", {})
                title = ((hm.get("Head") or {}).get("Title") or "").strip()
                seen = {}
                for L in hm.get("Links") or []:
                    url = L.get("url") or ""
                    anchor = C.squash(" ".join(filter(None, [L.get("text"), L.get("title"), L.get("alt")])), 200)
                    for host, typ, lid, key, s, e in C.find_links(url):
                        k = (host, typ, lid)
                        if k in seen and (seen[k][3] or not key):
                            continue
                        seen[k] = (host, typ, lid, key, anchor)
                links = list(seen.values())
            except (ValueError, KeyError, TypeError, AttributeError):
                text = raw.replace(b"\\/", b"/").decode("utf-8", "replace")
                links = [(h, t, i, k, "") for h, t, i, k, _, _ in C.find_links(text)]
        # FILTER: Seiten mit nicht jugendfreiem Titel oder Adresse überspringen
        if C.is_adult([title, uri]):
            return 0
        new = 0
        for link in links:
            if self.index.merge(link, uri, title, "cc"):
                new += 1
        if links:
            self.on_page(uri, len(links))
        return len(links)

    # ---- Ablauf ----
    def run(self, deadline, stats):
        ids = self.crawls()
        if not ids:
            stats["error"] = "keine Crawl-Liste"
            return
        stats["crawl"] = ids[0]
        avg = 60.0  # geschätzte Sekunden je Datei
        t_files = []
        submitted = 0

        def job():
            cid = ids[0]
            if len(ids) > 1 and random.random() < CC_OLDER_SHARE:
                cid = random.choice(ids[1:6])
            task = self.next_task(cid)
            if task is None:
                return None
            kind, path = task
            t0 = time.time()
            pages, hits, nbytes = self.scan_file(kind, path)
            return kind, pages, hits, nbytes, time.time() - t0

        with ThreadPoolExecutor(CC_WORKERS) as ex:
            running = set()
            stop = False
            while True:
                while (not stop and len(running) < CC_WORKERS and submitted < CC_MAX_FILES
                       and time.time() + avg * 1.1 < deadline):
                    running.add(ex.submit(job))
                    submitted += 1
                if not running:
                    break
                done, running = wait(running, return_when=FIRST_COMPLETED)
                for f in done:
                    try:
                        res = f.result()
                    except SlowDown:
                        stats["errors"] += 1
                        self.fail_streak += 1
                        log("Common Crawl überlastet – Pause")
                        time.sleep(30)
                        continue
                    except Exception as exc:
                        stats["errors"] += 1
                        self.fail_streak += 1
                        log("Common Crawl Fehler:", type(exc).__name__, str(exc)[:120])
                        continue
                    if res is None:
                        stop = True
                        continue
                    kind, pages, hits, nbytes, secs = res
                    self.fail_streak = 0
                    t_files.append(secs)
                    avg = sum(t_files[-6:]) / len(t_files[-6:])
                    stats["files"] += 1
                    stats[kind] += 1
                    stats["pages"] += pages
                    stats["links"] += hits
                    stats["mb"] += nbytes // (1 << 20)
                    log(f"CC {kind}: {pages} Seiten, {hits} Links, {secs:.0f}s")
                if self.fail_streak >= 6:
                    stop = True
        for cid, st in (self.state.get("crawls") or {}).items():
            st["files"] = st.get("wet", 0) + st.get("wat", 0)
