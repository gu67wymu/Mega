"""
MEGA-Prüfung
============

Fragt bei MEGA nach, ob ein Link noch funktioniert, und holt mit dem Schlüssel
aus dem Link Namen, Größe und bei Ordnern die Dateiliste. Bei MEGA sind die
Namen verschlüsselt; entschlüsselt wird hier mit AES.

  - bis zu 20 Datei-Links in einer Anfrage, Ordner einzeln
  - bremst MEGA (Fehler -3 oder -4), wartet der Crawler automatisch
  - -6, -8, -9, -11, -16 bedeuten: Link tot (z. B. Konto von MEGA gesperrt)
  - neue Links kommen zuerst dran, danach die am längsten nicht geprüften
"""
import base64
import json
import random
import struct
import time
from collections import Counter

import requests

try:
    from Crypto.Cipher import AES  # pycryptodome
except Exception:  # ohne pycryptodome keine Namen, Rest funktioniert
    AES = None

import common as C
from einstellungen import FILE_BATCH, MAX_API_CHECKS, MEGA_API, log, new_session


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
        # FILTER: jetzt sind Name und Dateiliste bekannt – noch einmal prüfen, sonst entfernen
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
