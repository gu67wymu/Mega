"""
Webseiten laden – höflich
=========================

Holt einzelne Webseiten und sucht darin nach MEGA-Links. Regeln dabei:
robots.txt jeder Website wird beachtet, und pro Website gibt es höchstens eine
Anfrage alle 1,5 Sekunden.

  Fetcher            lädt Seiten und hält die Regeln ein
  extract_from_html  holt Titel und Links aus einer Seite
  crawl_hosts        besucht viele Websites gleichzeitig und folgt dort
                     passenden Unterseiten (für Fundseiten und seeds.txt)
"""
import html
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from urllib import robotparser
from urllib.parse import urldefrag, urljoin, urlparse

import requests

import common as C
from einstellungen import HREF_RX, PAGES_PER_HOST, SITE_DELAY, SITE_WORKERS, SKIP_EXT, SKIP_PATH, TAG_RX, TITLE_RX, UA, log, new_session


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
