#!/usr/bin/env python3
"""
MegaSearch Crawler (Version 2)
==============================

Findet öffentlich gepostete MEGA- und drload-Links und pflegt daraus den
Suchindex. Läuft automatisch in GitHub Actions (siehe .github/workflows/crawl.yml).

Quellen, in dieser Reihenfolge:
 1. Common Crawl  – freies Archiv mit Milliarden Webseiten. Pro Lauf werden
    zufällige Archivdateien (WET = Seitentext, WAT = Links) nach MEGA-Links
    durchsucht.
 2. Archiv        – ergiebige Websites gezielt im Common-Crawl-Index
    nachschlagen und nur deren einzelne Seiten laden.
 3. Fundseiten    – Seiten, auf denen Links gefunden wurden, werden live
    erneut besucht (aktuelle Links, Nachbarseiten, Folgeseiten).
 4. seeds.txt     – eigene Startadressen.
 5. MEGA-API      – prüft Links mit Schlüssel: Name, Größe, Ordnerinhalt,
    online/offline.

Regeln: robots.txt wird beachtet, pro Website höchstens eine Anfrage je
1,5 Sekunden, Common Crawl wird bei Überlastung (503) langsamer abgefragt.
Nicht jugendfreie Inhalte und Einträge aus blocklist.txt werden verworfen.
"""
import argparse
import base64
import gzip
import html
import json
import os
import random
import re
import struct
import sys
import threading
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from urllib import robotparser
from urllib.parse import urljoin, urlparse, urldefrag

import requests

try:
    from Crypto.Cipher import AES  # pycryptodome
except Exception:  # ohne pycryptodome keine Namen, Rest funktioniert
    AES = None

import common as C

ROOT = os.path.dirname(os.path.abspath(__file__))


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# ---------------- Einstellungen (per Umgebungsvariable änderbar) ----------------
OUT = os.environ.get("MEGA_OUT", os.path.join(ROOT, "out"))
STATE = os.path.join(OUT, "state")
TIME_BUDGET = env_int("TIME_BUDGET", 50 * 60)        # Gesamtzeit je Lauf
CC_BUDGET = env_int("CC_BUDGET", 23 * 60)            # davon Common Crawl
DEEP_BUDGET = env_int("DEEP_BUDGET", 5 * 60)         # ergiebige Websites im Archiv
REVISIT_BUDGET = env_int("REVISIT_BUDGET", 12 * 60)  # Fundseiten erneut besuchen (ergiebigste Quelle)
SEED_BUDGET = env_int("SEED_BUDGET", 2 * 60)         # seeds.txt
MEGA_BUDGET = env_int("MEGA_BUDGET", 9 * 60)         # MEGA-Prüfungen
CC_WORKERS = env_int("CC_WORKERS", 3)
CC_MAX_FILES = env_int("CC_MAX_FILES", 250)          # Rücksicht auf Common Crawl
CC_OLDER_SHARE = 0.25                                # Anteil älterer Crawls
SITE_WORKERS = env_int("SITE_WORKERS", 12)
DEEP_HOSTS = env_int("DEEP_HOSTS", 15)               # Websites je Lauf im Archiv
DEEP_PAGES = env_int("DEEP_PAGES", 120)              # Seiten je Website
DEEP_WORKERS = env_int("DEEP_WORKERS", 6)
DEEP_BLOCKS = env_int("DEEP_BLOCKS", 3)               # Index-Blöcke je Website (je ~3000 Einträge)
DEEP_MIN_SCORE = env_int("DEEP_MIN_SCORE", 3)        # so viele brauchbare Links muss eine Website schon haben
MAX_API_CHECKS = env_int("MAX_API_CHECKS", 6000)
FILE_BATCH = env_int("FILE_BATCH", 20)              # Datei-Links je MEGA-Anfrage
MAX_ENTRIES = env_int("MAX_ENTRIES", 200000)
CC_INDEX = os.environ.get("CC_INDEX", "https://index.commoncrawl.org/collinfo.json")
CC_DATA = os.environ.get("CC_DATA", "https://data.commoncrawl.org/")
# Riesige Plattformen: gezieltes Nachschlagen bringt dort nichts
BIG_SITES = {"reddit.com", "twitter.com", "x.com", "facebook.com", "youtube.com", "google.com", "github.com",
             "archive.org", "t.me", "telegram.me", "vk.com", "ok.ru", "pastebin.com", "wikipedia.org",
             "discord.com", "instagram.com", "tiktok.com", "mega.nz", "mega.io", "linkedin.com", "pinterest.com"}
MEGA_API = os.environ.get("MEGA_API", "https://g.api.mega.co.nz/cs")
UA = "MegaSearchBot/2.0 (+https://gu67wymu.github.io/Mega/)"
SITE_DELAY = 1.5
PAGES_PER_HOST = 12

SKIP_EXT = re.compile(r"\.(jpe?g|png|gif|webp|svg|ico|css|js|json|xml|mp4|mp3|zip|rar|7z|pdf|exe|apk|dmg|iso|woff2?|ttf|avi|mkv)(\?|$)", re.I)
SKIP_PATH = re.compile(r"(login|logout|signin|signup|register|account|cart|checkout|wp-admin|wp-login|/feed|/tag/|/search|/share|mailto:|javascript:|#)", re.I)
HREF_RX = re.compile(r"""href\s*=\s*["']([^"'#][^"']*)["']""", re.I)
TITLE_RX = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
TAG_RX = re.compile(r"<head.*?</head>|<script.*?</script>|<style.*?</style>|<[^>]+>", re.I | re.S)
HIT_RXB = re.compile(rb"mega(?:\.co)?\.(?:nz|app)(?:/|\\/)|drload\.com(?:/|\\/)")
URI_RXB = re.compile(rb"WARC-Target-URI: *(\S+)")

_print_lock = threading.Lock()


def log(*a):
    with _print_lock:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


def new_session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "de,en;q=0.8"})
    a = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32)
    s.mount("https://", a)
    s.mount("http://", a)
    return s


# ==========================================================================
# Index (alle bekannten Links)
# ==========================================================================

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


# ==========================================================================
# Webseiten abrufen (mit robots.txt und Wartezeit je Website)
# ==========================================================================

class Fetcher:
    def __init__(self):
        self.session = new_session()
        self.robots = {}
        self.lock = threading.Lock()

    def _robots(self, url):
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        with self.lock:
            rp = self.robots.get(base)
        if rp is not None:
            return rp
        rp = robotparser.RobotFileParser()
        try:
            r = self.session.get(base + "/robots.txt", timeout=12)
            if r.status_code in (401, 403):
                rp.disallow_all = True
            elif r.status_code >= 400:
                rp.allow_all = True
            else:
                rp.parse(r.text.splitlines())
        except requests.RequestException:
            rp.disallow_all = True  # nicht erreichbar: Website überspringen
        with self.lock:
            self.robots[base] = rp
        return rp

    def allowed(self, url):
        try:
            return self._robots(url).can_fetch(UA, url)
        except Exception:
            return False

    def delay(self, url):
        try:
            d = self._robots(url).crawl_delay(UA)
            return min(max(float(d), SITE_DELAY), 10.0) if d else SITE_DELAY
        except Exception:
            return SITE_DELAY

    def get(self, url):
        try:
            r = self.session.get(url, timeout=(10, 20), allow_redirects=True, stream=True)
        except requests.RequestException:
            return None, None
        try:
            if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
                return None, None
            body = r.raw.read(3_000_000, decode_content=True)
            enc = r.encoding or "utf-8"
            try:
                text = body.decode(enc, "replace")
            except LookupError:
                text = body.decode("utf-8", "replace")
            return r.url, text
        except Exception:
            return None, None
        finally:
            r.close()


def extract_from_html(page_html):
    """Links mit Umfeldtext aus einer HTML-Seite."""
    m = TITLE_RX.search(page_html)
    title = C.squash(html.unescape(m.group(1)), 200) if m else ""
    raw = html.unescape(page_html)
    text = re.sub(r"\s+", " ", html.unescape(TAG_RX.sub(" ", page_html)))
    links = {}
    for host, typ, lid, key, s, e in C.find_links(raw):
        i = text.find(lid)
        ctx = C.context_around(text, i, i + len(lid)) if i >= 0 else ""
        k = (host, typ, lid)
        if k not in links or (key and not links[k][3]):
            links[k] = (host, typ, lid, key, ctx)
    return title, list(links.values())


def same_host(a, b):
    ha = urlparse(a).netloc.lower().removeprefix("www.")
    hb = urlparse(b).netloc.lower().removeprefix("www.")
    return ha == hb


def crawl_hosts(fetcher, index, tasks, deadline, stats, via, max_pages_per_host=PAGES_PER_HOST, follow=True, on_found=None):
    """tasks: {host: [(url, depth, prefix)]}. Jede Website wird nacheinander
    mit Wartezeit abgearbeitet, mehrere Websites parallel."""
    def work(host, queue):
        pages = links = new = blocked = 0
        seen = {u for u, _, _ in queue}
        q = deque(queue)
        last = 0.0
        while q and pages < max_pages_per_host and time.time() < deadline:
            url, depth, prefix = q.popleft()
            if not fetcher.allowed(url):
                blocked += 1
                continue
            wait_s = fetcher.delay(url) - (time.time() - last)
            if wait_s > 0:
                time.sleep(wait_s)
            last = time.time()
            final, body = fetcher.get(url)
            if not body:
                continue
            pages += 1
            title, found = extract_from_html(body)
            for link in found:
                links += 1
                if index.merge(link, final, title, via):
                    new += 1
            if found and on_found:
                on_found(final, len(found))
            if follow and depth > 0:
                for href in HREF_RX.findall(body):
                    nxt = urldefrag(urljoin(final, html.unescape(href)))[0]
                    if (not nxt.startswith("http") or nxt in seen or SKIP_EXT.search(nxt)
                            or SKIP_PATH.search(nxt) or not same_host(nxt, final)):
                        continue
                    if prefix and not urlparse(nxt).path.startswith(prefix):
                        continue
                    seen.add(nxt)
                    q.append((nxt, depth - 1, prefix))
        return host, pages, links, new, blocked

    hosts = list(tasks.items())
    if not hosts:
        return
    with ThreadPoolExecutor(SITE_WORKERS) as ex:
        futs = [ex.submit(work, h, q) for h, q in hosts]
        for f in futs:
            try:
                host, pages, links, new, blocked = f.result()
            except Exception as exc:
                log("Website-Fehler", type(exc).__name__)
                continue
            stats["hosts"] += 1
            stats["pages"] += pages
            stats["links"] += links
            stats["new"] += new
            stats["blocked"] += blocked


# ==========================================================================
# Common Crawl
# ==========================================================================

class SlowDown(Exception):
    pass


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


# ==========================================================================
# Archiv: ergiebige Websites gezielt im Common-Crawl-Index nachschlagen
# ==========================================================================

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


# ==========================================================================
# MEGA-API
# ==========================================================================

def b64d(s):
    s = s.replace("-", "+").replace("_", "/").replace(",", "")
    return base64.b64decode(s + "=" * (-len(s) % 4))


def a32(b):
    return struct.unpack(">%dI" % (len(b) // 4), b)


def file_aes_key(k32):
    k = a32(k32)
    return struct.pack(">4I", k[0] ^ k[4], k[1] ^ k[5], k[2] ^ k[6], k[3] ^ k[7])


def dec_attr(at_b64, aes_key):
    try:
        data = b64d(at_b64)
        if not data or len(data) % 16:
            return None
        raw = AES.new(aes_key, AES.MODE_CBC, b"\0" * 16).decrypt(data).rstrip(b"\0")
        if not raw.startswith(b"MEGA{"):
            return None
        return json.loads(raw[4:].decode("utf-8", "ignore"))
    except Exception:
        return None


def node_name(node, share_key):
    """Name eines Knotens in einem freigegebenen Ordner entschlüsseln."""
    k = node.get("k") or ""
    for part in k.split("/"):
        if ":" not in part:
            continue
        try:
            enc = b64d(part.split(":", 1)[1])
        except Exception:
            continue
        if len(enc) not in (16, 32):
            continue
        dec = AES.new(share_key, AES.MODE_ECB).decrypt(enc)
        attr = dec_attr(node.get("a") or "", file_aes_key(dec) if len(dec) == 32 else dec)
        if attr and attr.get("n"):
            return str(attr["n"])[:180]
    return None


class TempError(Exception):
    pass


# -6 bei öffentlichen Links: Konto wegen Verstoß gegen MEGAs Regeln gesperrt
# (MEGA-SDK: "Terms of Service breached") – der Link ist dauerhaft tot.
OFFLINE_CODES = {-6, -8, -9, -11, -16}
GLOBAL_TEMP_CODES = {-3, -4}        # MEGA bittet, langsamer zu machen
ENTRY_TEMP_CODES = {-18, -19}       # nur dieser Link gerade nicht abrufbar


class Mega:
    def __init__(self):
        self.session = new_session()
        self.seq = random.randint(1, 1 << 30)

    def post(self, payloads, folder=None):
        """Eine Anfrage mit einem oder mehreren Befehlen; Antwort roh (Liste oder Fehlerzahl)."""
        self.seq += 1
        url = f"{MEGA_API}?id={self.seq}" + (f"&n={folder}" if folder else "")
        try:
            r = self.session.post(url, data=json.dumps(payloads), timeout=60,
                                  headers={"Content-Type": "application/json"})
        except requests.RequestException as exc:
            raise TempError(type(exc).__name__)
        if r.status_code in (402, 429, 500, 502, 503, 504, 509):
            raise TempError(f"HTTP {r.status_code}")
        r.raise_for_status()
        res = r.json()
        if isinstance(res, int) and res in GLOBAL_TEMP_CODES:
            raise TempError(f"MEGA {res}")
        return res

    def call(self, payload, folder=None):
        res = self.post([payload], folder)
        if isinstance(res, list):
            res = res[0] if res else -9
        if isinstance(res, int) and res in GLOBAL_TEMP_CODES:
            raise TempError(f"MEGA {res}")
        return res

    def check_files(self, entries, finish):
        """Prüft viele Datei-Links mit einer einzigen Anfrage (MEGA erlaubt Befehlslisten).
        Gibt die Links zurück, für die MEGA "später nochmal" gemeldet hat."""
        res = self.post([{"a": "g", "p": e["id"]} for e in entries])
        if not (isinstance(res, list) and len(res) == len(entries)):
            if len(entries) > 1:          # Bündel abgelehnt – dann einzeln
                retry = []
                for e in entries:
                    try:
                        self._finish_file(e, self.call({"a": "g", "p": e["id"]}), finish)
                    except TempError:
                        retry.append(e)
                    time.sleep(0.5)
                return retry
            res = [res[0] if isinstance(res, list) and res else res if isinstance(res, int) else -9]
        retry = []
        for e, r in zip(entries, res):
            if isinstance(r, int) and r in GLOBAL_TEMP_CODES:
                retry.append(e)
            else:
                self._finish_file(e, r, finish)
        return retry

    def _finish_file(self, e, res, finish):
        try:
            finish(e, self.apply_file(e, res, C.now_iso()))
        except Exception as exc:
            log("MEGA-Fehler", e["id"], type(exc).__name__, str(exc)[:120])
            e["checked"] = C.now_iso()
            finish(e, "errors")

    def apply_file(self, e, res, ts):
        if isinstance(res, int):
            return self._offline(e, res, ts)
        if not isinstance(res, dict):
            return self._offline(e, -2, ts)
        key = b64d(e["key"])
        e["size"] = res.get("s")
        name = None
        if AES and len(key) == 32 and res.get("at"):
            attr = dec_attr(res["at"], file_aes_key(key))
            name = attr.get("n") if attr else None
        if AES and not name:
            return self._badkey(e, ts)
        if name:
            e["name"] = str(name)[:200]
            e["cat"] = C.cat_of_name(e["name"])
        return self._online(e, ts)

    def check(self, e):
        key = b64d(e["key"])
        ts = C.now_iso()
        if e["t"] == "file":
            return self.apply_file(e, self.call({"a": "g", "p": e["id"]}), ts)
        else:
            res = self.call({"a": "f", "c": 1, "ca": 1, "r": 1}, folder=e["id"])
            if isinstance(res, int):
                return self._offline(e, res, ts)
            nodes = [n for n in (res.get("f") or []) if isinstance(n, dict)]
            handles = {n.get("h") for n in nodes}
            root = next((n for n in nodes if n.get("t") == 1 and n.get("p") not in handles), None)
            files = [n for n in nodes if n.get("t") == 0]
            e["files"] = len(files)
            e["size"] = sum(int(n.get("s") or 0) for n in files)
            if AES and len(key) == 16 and nodes:
                named = {}
                for n in ([root] if root else []) + nodes[:800]:
                    h = n.get("h")
                    if h in named:
                        continue
                    nm = node_name(n, key)
                    if nm:
                        named[h] = nm
                if not named:
                    return self._badkey(e, ts)
                root_h = root.get("h") if root else None
                if root_h in named:
                    e["name"] = named[root_h]
                names = []
                for n in nodes:
                    nm = named.get(n.get("h"))
                    if nm and n.get("h") != root_h and nm not in names:
                        names.append(nm)
                    if len(names) >= 60:
                        break
                file_names = [named[n.get("h")] for n in files if n.get("h") in named]
                e["names"] = names
                e["exts"] = C.ext_summary(file_names)
                e["cat"] = C.cat_of_names(file_names) if file_names else C.guess_cat(e.get("name"), e.get("ctx"))
        return self._online(e, ts)

    @staticmethod
    def _online(e, ts):
        e["status"] = "online"
        e.pop("off_since", None)
        e.pop("err", None)
        e["checked"] = ts
        return "online"

    @staticmethod
    def _offline(e, code, ts):
        if code in OFFLINE_CODES:
            e["status"] = "offline"
            e.setdefault("off_since", ts)
        else:
            e["status"] = e.get("status") or "unknown"
            e["err"] = code
        e["checked"] = ts
        return e["status"]

    @staticmethod
    def _badkey(e, ts):
        e["status"] = "badkey"
        e.setdefault("off_since", ts)
        e["checked"] = ts
        return "badkey"


def needs_check(e):
    if e["h"] != "mega" or not e.get("key"):
        return False
    age = C.age_days(e.get("checked"))
    st = e.get("status")
    if st == "online":
        return age > 7
    if st in ("offline", "badkey"):
        return age > 30
    return age > 1


def run_mega(index, deadline, stats):
    todo = [e for e in index.items.values() if needs_check(e)]
    fresh = sorted((e for e in todo if not e.get("checked")), key=lambda e: e.get("found", ""), reverse=True)
    old = sorted((e for e in todo if e.get("checked")), key=lambda e: e.get("checked", ""))
    todo = (fresh + old)[:MAX_API_CHECKS]
    stats["queue"] = len(todo)
    # Arbeitspakete: Datei-Links gebündelt (eine Anfrage für viele), Ordner einzeln
    units, batch = [], []
    for e in todo:
        if e["t"] == "file":
            batch.append(e)
            if len(batch) >= FILE_BATCH:
                units.append(batch)
                batch = []
        else:
            units.append([e])
    if batch:
        units.append(batch)

    def finish(e, res):
        stats[res] = stats.get(res, 0) + 1
        stats["checked"] += 1
        if C.entry_blocked(e, index.blocklist):
            index.items.pop(e["k"], None)
            index.dropped += 1

    api = Mega()
    reasons = Counter()
    pause = 1.0          # Abstand zwischen Anfragen, wird bei Bremsen größer
    failed_in_row = 0    # Pakete, die trotz Wartens gar nicht abgefragt werden konnten
    for unit in units:
        if time.time() > deadline:
            break
        pending = list(unit)
        for attempt in range(4):
            try:
                if pending[0]["t"] == "file":
                    pending = api.check_files(pending, finish)
                else:
                    finish(pending[0], api.check(pending[0]))
                    pending = []
                if not pending:
                    break
                raise TempError("MEGA -3 (einzelne Links)")
            except TempError as exc:
                reasons[str(exc)] += 1
                stats["retries"] += 1
                if sum(reasons.values()) <= 10:
                    log("MEGA bremst:", exc, "– warte")
                pause = min(pause * 1.5, 6.0)
                wait_s = min(4 * 3 ** attempt, 60)
                if time.time() + wait_s > deadline:
                    break
                time.sleep(wait_s)
            except Exception as exc:
                reasons[type(exc).__name__] += 1
                log("MEGA-Fehler", pending[0]["id"], type(exc).__name__, str(exc)[:120])
                for e in pending:
                    e["checked"] = C.now_iso()
                    finish(e, "errors")
                pending = []
                break
        if pending and len(pending) == len(unit):
            failed_in_row += 1
            if failed_in_row >= 3:
                log("MEGA-API bremst dauerhaft – Prüfungen für diesen Lauf beendet")
                break
        else:
            failed_in_row = 0
            pause = max(1.0, pause * 0.9)
        time.sleep(pause)
    stats["reasons"] = dict(reasons)


# ==========================================================================
# Fundseiten merken
# ==========================================================================

class Pages:
    """Merkt sich Seiten mit Links (zum erneuten Besuch) und ergiebige Websites."""

    def __init__(self, blocklist=None):
        self.blocklist = blocklist
        self.pages = C.read_json(os.path.join(STATE, "pages.json"), {}) or {}
        self.hosts = C.read_json(os.path.join(STATE, "hosts.json"), {}) or {}
        self.lock = threading.Lock()
        if blocklist and blocklist.domains:          # gesperrte Websites nie wieder besuchen
            for url in [u for u in self.pages if self.blocked(urlparse(u).netloc)]:
                del self.pages[url]
            for h in [h for h in self.hosts if self.blocked(h)]:
                del self.hosts[h]

    def blocked(self, host):
        return bool(self.blocklist and self.blocklist.blocks_host(host))

    def add(self, url, n):
        host = urlparse(url).netloc.lower().removeprefix("www.")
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


# ==========================================================================
# Ablauf
# ==========================================================================

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default=os.environ.get("MODE", "crawl"), choices=["crawl", "deploy"])
    args = ap.parse_args()

    t_start = time.time()
    end = t_start + TIME_BUDGET
    os.makedirs(STATE, exist_ok=True)
    blocklist = C.Blocklist(os.path.join(ROOT, "blocklist.txt"))
    index = Index(blocklist)
    index.load()
    early = index.purge()          # Gesperrtes sofort entfernen, bevor irgendetwas davon ausgeht
    if early:
        log(f"{early} Einträge entfernt (Sperrliste, Jugendschutz oder lange tot)")
    before = len(index.items)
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
