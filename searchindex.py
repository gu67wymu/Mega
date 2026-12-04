#!/usr/bin/env python3
"""
MegaSearch Suchindex
====================

Baut aus dem gespeicherten Link-Index (out/state/links.json.gz) einen
statischen, in kleine Stücke geteilten Suchindex für die Suchseite:

  search/current.json         -> welcher Stand aktuell ist
  search/<stand>/meta.json    -> Filterdaten (Typ, Status, Kategorie, Größe) für alle Links
  search/<stand>/t/<xx>.json  -> Wortlisten, nach den ersten zwei Buchstaben aufgeteilt
  search/<stand>/d/<n>.json   -> Anzeige-Daten, je 100 Links

Die Suchseite lädt pro Suche nur die wenigen Stücke, die sie braucht. So bleibt
die Suche auch bei Hunderttausenden Links auf dem iPhone schnell.

Aufruf im Workflow:
  python searchindex.py --out _site
"""
import argparse
import os
import re
import shutil
import time
from collections import defaultdict

import common as C

ROOT = os.path.dirname(os.path.abspath(__file__))
DOCS_PER_SHARD = 100
SPLIT_BYTES = 200_000
LITE_MAX = 4000
STATUS_CODE = {"online": 1, "offline": 2, "badkey": 3}
ALPH = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"
# Dateien der Suchseite, die mit veröffentlicht werden
SITE_FILES = ["index.html", "design.css", "grundlagen.js", "suche.js", "livecheck.js", "nachsuche.js",
              "anzeige.js", "filter_woerter.txt", "blocklist.txt", "index3.html", "linkfinder.html",
              "manifest.webmanifest",
              "icon.svg", "icon-192.png", "icon-512.png", "apple-touch-icon.png", "404.html"]
CAT_WORDS = {
    "video": "video videos film filme movie movies serie series",
    "audio": "audio musik music song songs album alben",
    "doc": "dokument dokumente document documents ebook ebooks buch bucher book books",
    "archive": "archiv archive",
    "software": "software programm programme app apps spiel spiele game games",
    "image": "bild bilder foto fotos image images",
}


def shard_of(tok):
    if re.match(r"[a-z0-9]{2}", tok):
        return tok[:2]
    return "u" + str(ord(tok[0]) % 64)


def flags_of(e):
    bits = (1 if e["t"] == "folder" else 0) | (2 if e["h"] == "drload" else 0)
    if e["h"] == "drload" or e.get("key"):
        bits |= 4
    bits |= STATUS_CODE.get(e.get("status"), 0) << 3
    return ALPH[bits]


def src_words(e):
    out = []
    for s in e.get("src") or []:
        host = re.sub(r"^https?://(www\.)?", "", s).split("/")[0]
        out.append(host.replace(".", " "))
    return " ".join(out)


def select_docs(items, blocklist):
    # FILTER: nur Einträge in den Suchindex, die der Filter durchlässt
    docs = [e for e in items if not C.entry_blocked(e, blocklist)]
    docs.sort(key=lambda e: e.get("found", ""), reverse=True)
    return docs


def build_full(items, out_dir, blocklist=None):
    docs = select_docs(items, blocklist)
    bid = time.strftime("b%Y%m%d%H%M%S", time.gmtime())
    base = os.path.join(out_dir, "search", bid)
    os.makedirs(os.path.join(base, "t"), exist_ok=True)
    os.makedirs(os.path.join(base, "d"), exist_ok=True)

    postings = defaultdict(dict)
    for i, e in enumerate(docs):
        fields = [
            (e.get("name"), 6),
            (" ".join(e.get("names") or []), 3),
            (e.get("st"), 2),
            (e.get("ctx"), 2),
            (src_words(e), 1),
            (e["id"], 1),
            (CAT_WORDS.get(e.get("cat"), ""), 1),
            ("ordner folder" if e["t"] == "folder" else "datei", 1),
            ("drload" if e["h"] == "drload" else "", 1),
        ]
        for text, w in fields:
            if not text:
                continue
            for t in set(C.tokens(text)):
                if postings[t].get(i, 0) < w:
                    postings[t][i] = w

    shards = defaultdict(dict)
    sizes = defaultdict(int)
    for tok, dm in postings.items():
        prev, arr = 0, []
        for d, w in sorted(dm.items()):
            v = d * 8 + w
            arr.append(v - prev)
            prev = v
        sh = shard_of(tok)
        shards[sh][tok] = arr
        sizes[sh] += len(tok) + 4 + 4 * len(arr)
    # Sehr große Stücke (häufige Anfänge wie „th“, „co“) nach drei Buchstaben weiter teilen
    split = {}
    for sh in [s for s in shards if len(s) == 2 and sizes[s] > SPLIT_BYTES]:
        parts = defaultdict(dict)
        for tok, arr in shards.pop(sh).items():
            parts[tok[:3] if len(tok) >= 3 else sh + "-"][tok] = arr
        for name, data in parts.items():
            shards[name] = data
        split[sh] = sorted(parts)
    for name, data in shards.items():
        C.write_json(os.path.join(base, "t", name + ".json"), data)

    for s in range(0, len(docs), DOCS_PER_SHARD):
        part = [C.compact_doc(e) for e in docs[s:s + DOCS_PER_SHARD]]
        C.write_json(os.path.join(base, "d", f"{s // DOCS_PER_SHARD}.json"), part)

    # Bekannte Link-IDs, nach dem ersten Zeichen auf 64 kleine Listen verteilt. Die
    # Nachsuche der Suchseite lädt nur die Listen, die sie braucht, und erkennt so,
    # welche ihrer Funde wirklich neu sind.
    os.makedirs(os.path.join(base, "ids"), exist_ok=True)
    by_first = defaultdict(list)
    for e in docs:
        by_first[max(ALPH.find(e["id"][:1]), 0)].append(e["id"])
    for k in range(len(ALPH)):
        with open(os.path.join(base, "ids", f"{k}.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(by_first.get(k, []))))

    meta = {
        "v": 2,
        "bid": bid,
        "n": len(docs),
        "updated": C.now_iso(),
        "dps": DOCS_PER_SHARD,
        "flags": "".join(flags_of(e) for e in docs),
        "cats": "".join(str(C.CATS.index(e.get("cat") or "other")) if (e.get("cat") or "other") in C.CATS else "0" for e in docs),
        "sizes": ",".join(format((e.get("size") or 0) >> 20, "x") for e in docs),
        "shards": sorted(shards),
        "split": split,
        "stop": sorted(C.STOPWORDS),
        "catnames": C.CATS,
    }
    C.write_json(os.path.join(base, "meta.json"), meta)
    C.write_json(os.path.join(out_dir, "search", "current.json"), {"bid": bid, "n": len(docs), "updated": meta["updated"]})
    return bid, len(docs), len(shards)


def write_lite(items, path, stats=None, blocklist=None):
    """Kleine Ersatzdatei (neueste öffnbare Links) für den Fall, dass der volle
    Index noch nicht veröffentlicht ist."""
    docs = [e for e in select_docs(items, blocklist) if C.is_openable(e)][:LITE_MAX]
    C.write_json(path, {
        "v": 2, "updated": C.now_iso(), "n": len(docs),
        "total": (stats or {}).get("total"), "items": [C.compact_doc(e, max_names=20) for e in docs],
    })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default=os.path.join(ROOT, "out"))
    ap.add_argument("--out", default=os.path.join(ROOT, "_site"))
    args = ap.parse_args()

    # FILTER: Sperrliste für den Suchindex laden
    blocklist = C.Blocklist(os.path.join(ROOT, "blocklist.txt"))
    data = C.read_json(os.path.join(args.state, "state", "links.json.gz"), {}) or {}
    items = data.get("items", [])
    if not items:
        old = C.read_json(os.path.join(ROOT, "data", "index.json"), {}) or {}
        items = old.get("items", [])
        for e in items:
            e.setdefault("st", e.pop("srcTitle", "") or "")

    if os.path.isdir(args.out):
        shutil.rmtree(args.out)
    os.makedirs(os.path.join(args.out, "data"), exist_ok=True)
    version = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    for f in SITE_FILES:
        p = os.path.join(ROOT, f)
        if not os.path.exists(p):
            continue
        if f.endswith(".html"):     # ?v=__BUILD__ -> Versionsnummer, damit Browser neue Dateien laden
            with open(p, encoding="utf-8") as src, open(os.path.join(args.out, f), "w", encoding="utf-8") as dst:
                dst.write(src.read().replace("__BUILD__", version))
        else:
            shutil.copy2(p, os.path.join(args.out, f))
    for f in ("stats.json", "lite.json"):
        p = os.path.join(args.state, f)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(args.out, "data", f))
    if not os.path.exists(os.path.join(args.out, "data", "lite.json")):
        write_lite(items, os.path.join(args.out, "data", "lite.json"), blocklist=blocklist)
    open(os.path.join(args.out, ".nojekyll"), "w").close()

    bid, n, nshards = build_full(items, args.out, blocklist)
    size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(args.out) for f in fs)
    print(f"Suchindex {bid}: {n} Links, {nshards} Wort-Stücke, {size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
