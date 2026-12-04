"""
Einstellungen und Grundwerkzeuge des Crawlers
=============================================

Hier steht alles, was man am Crawler einstellen kann: vor allem, wie viel Zeit
jeder Teil pro Lauf bekommt und wie viel er höchstens tun darf. Jede Zahl lässt
sich auch ohne Code-Änderung über eine Umgebungsvariable mit gleichem Namen
überschreiben (z. B. TIME_BUDGET=1800 für einen kürzeren Lauf).

Außerdem:
  log()          schreibt eine Zeile mit Uhrzeit ins Protokoll des Laufs
  new_session()  Internetverbindung, die sich als "MegaSearchBot" ausweist
  SlowDown       Signal "die Gegenseite ist überlastet – lieber aufhören"
"""
import os
import re
import threading
import time

import requests


ROOT = os.path.dirname(os.path.abspath(__file__))


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# ---------------- Einstellungen (per Umgebungsvariable änderbar) ----------------
OUT = os.environ.get("MEGA_OUT", os.path.join(ROOT, "out"))
STATE = os.path.join(OUT, "state")
TIME_BUDGET = env_int("TIME_BUDGET", 25 * 60)        # Gesamtzeit je Lauf (Lauf jede Stunde)
CC_BUDGET = env_int("CC_BUDGET", 8 * 60)             # davon Common Crawl
DEEP_BUDGET = env_int("DEEP_BUDGET", 4 * 60)         # ergiebige Websites im Archiv
REVISIT_BUDGET = env_int("REVISIT_BUDGET", 6 * 60)   # Fundseiten erneut besuchen (ergiebigste Quelle)
SEED_BUDGET = env_int("SEED_BUDGET", 1 * 60)         # seeds.txt
MEGA_BUDGET = env_int("MEGA_BUDGET", 4 * 60)         # MEGA-Prüfungen (mindestens; nutzt auch die Restzeit)
CC_WORKERS = env_int("CC_WORKERS", 3)
CC_MAX_FILES = env_int("CC_MAX_FILES", 45)           # je Lauf – Rücksicht auf Common Crawl (≈1000 am Tag)
CC_OLDER_SHARE = 0.25                                # Anteil älterer Crawls
SITE_WORKERS = env_int("SITE_WORKERS", 12)
DEEP_HOSTS = env_int("DEEP_HOSTS", 5)                # Websites je Lauf im Archiv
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


class SlowDown(Exception):
    pass
