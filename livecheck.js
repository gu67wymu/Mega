/* Live-Prüfung direkt bei MEGA
   ---------------------------
   Links, die der Crawler noch nicht geprüft hat, fragt die Seite beim Anzeigen
   selbst bei MEGA ab – bis zu 20 auf einmal – und entschlüsselt mit dem
   Schlüssel aus dem Link Namen, Größe und Ordnerinhalt (wie mega_pruefung.py).
   Ergebnisse merkt sich der Browser 2 Tage. Auch hier gilt der FILTER:
   dieselbe Wortliste filter_woerter.txt und dieselben Regeln wie filter.py. */

// ---------- Live-Prüfung bei MEGA (direkt im Browser) ----------
// Links, die der Crawler noch nicht prüfen konnte, werden beim Anzeigen
// direkt bei MEGA abgefragt: Name, Größe, Ordnerinhalt, online/offline.
const MEGA_API = 'https://g.api.mega.co.nz/cs';
const LIVE_TTL = 2 * 86400e3;
let liveCache = {};
try { liveCache = JSON.parse(localStorage.getItem('msLive') || '{}'); } catch (e) {}
function saveLive() {
  try {
    const ks = Object.keys(liveCache);
    if (ks.length > 900) ks.sort((a, b) => liveCache[a].at - liveCache[b].at).slice(0, ks.length - 700).forEach(k => delete liveCache[k]);
    localStorage.setItem('msLive', JSON.stringify(liveCache));
  } catch (e) {}
}
const b64u = s => {
  s = String(s).replace(/-/g, '+').replace(/_/g, '/').replace(/,/g, '');
  while (s.length % 4) s += '=';
  const bin = atob(s), out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
};
const aesKey = raw => crypto.subtle.importKey('raw', raw, 'AES-CBC', false, ['encrypt', 'decrypt']);
async function cbcNoPad(key, data) {
  // WebCrypto erwartet PKCS#7-Auffüllung: passenden Block anhängen, damit sie gültig ist
  const last = data.slice(data.length - 16);
  const pad = new Uint8Array(await crypto.subtle.encrypt({name: 'AES-CBC', iv: last}, key, new Uint8Array(16).fill(16))).slice(0, 16);
  const ext = new Uint8Array(data.length + 16);
  ext.set(data); ext.set(pad, data.length);
  return new Uint8Array(await crypto.subtle.decrypt({name: 'AES-CBC', iv: new Uint8Array(16)}, key, ext));
}
async function ecb(key, data) {
  const out = new Uint8Array(data.length);
  for (let i = 0; i < data.length; i += 16) out.set(await cbcNoPad(key, data.slice(i, i + 16)), i);
  return out;
}
const halfXor = k32 => { const k = new Uint8Array(16); for (let i = 0; i < 16; i++) k[i] = k32[i] ^ k32[i + 16]; return k; };
async function decAttr(at, keyBytes) {
  try {
    const data = b64u(at || '');
    if (!data.length || data.length % 16) return null;
    const plain = await cbcNoPad(await aesKey(keyBytes), data);
    const txt = new TextDecoder().decode(plain).replace(/\0+$/, '');
    return txt.startsWith('MEGA{') ? JSON.parse(txt.slice(4)) : null;
  } catch (e) { return null; }
}
async function megaCall(payload, folder) {
  const r = await fetch(MEGA_API + '?id=' + Math.floor(Math.random() * 1e9) + (folder ? '&n=' + encodeURIComponent(folder) : ''),
    {method: 'POST', body: JSON.stringify([payload]), headers: {'Content-Type': 'application/json'}});
  if (!r.ok) throw new Error('HTTP ' + r.status);
  let res = await r.json();
  if (Array.isArray(res)) res = res.length ? res[0] : -9;
  return res;
}
const OFFLINE = [-6, -8, -9, -11, -16];  // -6: Konto von MEGA gesperrt
const BUSY = [-3, -4];                    // MEGA bittet um Geduld – später nochmal
const codeResult = c => OFFLINE.includes(c) ? {s: 'offline'} : BUSY.includes(c) ? undefined : null;
async function fileResult(d, res) {
  try {
    if (typeof res === 'number') return codeResult(res);
    if (!res || typeof res !== 'object') return null;
    const key = b64u(d.k);
    const attr = key.length === 32 && res.at ? await decAttr(res.at, halfXor(key)) : null;
    return attr && attr.n ? {s: 'online', n: String(attr.n), z: res.s} : {s: 'badkey', z: res.s};
  } catch (e) { return null; }
}
// Viele Datei-Links mit einer einzigen Anfrage prüfen (MEGA erlaubt Befehlslisten)
async function liveCheckFiles(list) {
  const r = await fetch(MEGA_API + '?id=' + Math.floor(Math.random() * 1e9),
    {method: 'POST', body: JSON.stringify(list.map(d => ({a: 'g', p: d.i}))), headers: {'Content-Type': 'application/json'}});
  if (!r.ok) throw new Error('HTTP ' + r.status);
  const res = await r.json();
  if (Array.isArray(res) && res.length === list.length) return Promise.all(list.map((d, i) => fileResult(d, res[i])));
  if (list.length === 1) return [await fileResult(list[0], Array.isArray(res) ? (res.length ? res[0] : -9) : res)];
  if (typeof res === 'number' && BUSY.includes(res)) return list.map(() => undefined);
  const out = [];
  for (const d of list) { try { out.push(await liveCheck(d)); } catch (e) { out.push(undefined); } }
  return out;
}
async function liveCheck(d) {
  if (d.t === 'file') return fileResult(d, await megaCall({a: 'g', p: d.i}));
  const key = b64u(d.k);
  const res = await megaCall({a: 'f', c: 1, ca: 1, r: 1}, d.i);
  if (typeof res === 'number') return codeResult(res);
  const nodes = (res.f || []).filter(n => n && typeof n === 'object');
  const handles = new Set(nodes.map(n => n.h));
  const root = nodes.find(n => n.t === 1 && !handles.has(n.p));
  const files = nodes.filter(n => n.t === 0);
  const size = files.reduce((a, n) => a + (Number(n.s) || 0), 0);
  if (key.length !== 16) return {s: 'online', fc: files.length, z: size};
  const sk = await aesKey(key);
  const nodeName = async n => {
    for (const part of String(n.k || '').split('/')) {
      const i = part.indexOf(':');
      if (i < 0) continue;
      let enc;
      try { enc = b64u(part.slice(i + 1)); } catch (e) { continue; }
      if (enc.length !== 16 && enc.length !== 32) continue;
      const dec = await ecb(sk, enc);
      const attr = await decAttr(n.a, dec.length === 32 ? halfXor(dec) : dec);
      if (attr && attr.n) return String(attr.n);
    }
    return null;
  };
  const rootName = root ? await nodeName(root) : null;
  const names = [];
  for (const n of nodes.slice(0, 80)) {
    if (n === root) continue;
    const nm = await nodeName(n);
    if (nm && !names.includes(nm)) names.push(nm);
    if (names.length >= 40) break;
  }
  if (!rootName && !names.length && nodes.length) return {s: 'badkey', fc: files.length, z: size};
  return {s: 'online', n: rootName, fc: files.length, z: size, N: names};
}
const EXT_CAT = {};
Object.entries({video: 'mp4 mkv avi mov wmv m4v webm ts flv mpg mpeg 3gp vob m2ts', audio: 'mp3 flac wav m4a aac ogg opus wma alac aiff aif ape mid midi', doc: 'pdf epub mobi azw azw3 doc docx odt rtf txt ppt pptx xls xlsx csv cbz cbr djvu', archive: 'zip rar 7z tar gz tgz bz2 xz', software: 'exe msi apk xapk dmg pkg iso img appimage deb rpm jar', image: 'jpg jpeg png gif webp bmp tif tiff heic psd cr2 nef arw'}).forEach(([c, l]) => l.split(' ').forEach(e => EXT_CAT[e] = c));
const extOf = n => { const m = /\.([A-Za-z0-9]{1,8})$/.exec(String(n || '').trim()); return m ? m[1].toLowerCase() : ''; };
function catOfNames(list) {
  const c = {};
  list.forEach(n => { const k = EXT_CAT[extOf(n)]; if (k) c[k] = (c[k] || 0) + 1; });
  const best = Object.entries(c).sort((a, b) => b[1] - a[1])[0];
  return best ? best[0] : null;
}
function applyLive(d, r) {
  const o = Object.assign({}, d, {_live: true, s: r.s});
  if (r.n) o.n = r.n;
  if (r.z) o.z = r.z;
  if (r.fc != null) o.fc = r.fc;
  if (r.N && r.N.length) {
    o.N = r.N;
    const ex = {};
    r.N.forEach(n => { const e = extOf(n); if (e) ex[e] = (ex[e] || 0) + 1; });
    o.E = Object.entries(ex).sort((a, b) => b[1] - a[1]).slice(0, 4);
  }
  const cat = d.t === 'file' ? EXT_CAT[extOf(o.n)] : (r.N ? catOfNames(r.N) : null);
  if (cat) o.c = cat;
  return o;
}
// ---------- FILTER (Jugendschutz) ----------
// Dieselben Regeln wie filter.py, mit derselben Wortliste filter_woerter.txt.
// Gilt für Namen, die erst hier im Browser sichtbar werden.
let filterRules = null;
async function loadFilterRules() {
  const abschnitt = {'eindeutige-teile': 'teile', 'eindeutige-woerter': 'woerter', 'zweideutige-woerter': 'zweideutig', 'kinder-jugend': 'jugend'};
  const r = {teile: [], woerter: new Set(), zweideutig: new Set(), jugend: new Set()};
  try {
    const res = await fetch('filter_woerter.txt', {cache: 'no-cache'});
    if (!res.ok) return null;
    let cur = null;
    for (let line of (await res.text()).split('\n')) {
      line = line.split('#')[0].trim();
      if (!line) continue;
      const kopf = /^==\s*([\w-]+)\s*==$/.exec(line);
      if (kopf) { cur = abschnitt[kopf[1].toLowerCase()] || null; continue; }
      if (!cur) continue;
      if (cur === 'teile') r.teile.push(fold(line)); else r[cur].add(fold(line));
    }
  } catch (e) { return null; }
  return (filterRules = r);
}
function looksAdult(main, extra) {
  if (!filterRules) return true;                     // ohne Wortliste nichts Neues zeigen
  const R = filterRules;
  const all = fold([...main, ...extra].join(' '));
  const woerter = new Set(all.match(/[\p{L}\p{N}]+/gu) || []);
  if (R.teile.some(t => all.includes(t))) return true;                          // Regel 1
  if ([...woerter].some(w => R.woerter.has(w))) return true;                    // Regel 2
  const zweideutig = new Set((fold(main.join(' ')).match(/[\p{L}\p{N}]+/gu) || []).filter(w => R.zweideutig.has(w)));
  if (zweideutig.size >= 2) return true;                                         // Regel 3
  return zweideutig.size > 0 && [...woerter].some(w => R.jugend.has(w));         // Regel 4
}
const liveQueue = [];
let liveBusy = false;
function needsLive(d) {
  if (!filterRules) return false;                    // FILTER: ohne Wortliste keine Live-Prüfung
  return d.h === 'mega' && d.k && !d._live && (!d.s || d.s === 'unknown' || (!d.n && d.s === 'online'));
}
function enqueueLive(d, el) {
  const c = liveCache[d.i];
  if (c && Date.now() - c.at < LIVE_TTL) {
    if (c.r && looksAdult([c.r.n || '', d.T || '', d.x || ''], c.r.N || [])) { el.remove(); return; }
    if (c.r) el.replaceWith(card(applyLive(d, c.r)));
    return;
  }
  const sub = el.querySelector('.sub');
  if (sub) { const p = document.createElement('span'); p.className = 'chk'; p.textContent = ' · wird geprüft …'; sub.appendChild(p); }
  liveQueue.push([d, el]);
  if (!liveBusy) runLive();
}
function showLive(d, el, r) {
  if (r !== undefined) liveCache[d.i] = {at: Date.now(), r};
  if (r && looksAdult([r.n || '', d.T || '', d.x || ''], r.N || [])) {
    hidden.add(d.i);
    if (el.isConnected) el.remove();
    return;
  }
  if (!el.isConnected) return;
  if (r) el.replaceWith(card(applyLive(d, r)));
  else { const p = el.querySelector('.chk'); if (p) p.remove(); }
}
async function runLive() {
  liveBusy = true;
  while (liveQueue.length) {
    // bis zu 20 Datei-Links gemeinsam, Ordner einzeln
    let group = [];
    if (liveQueue[0][0].t === 'file') {
      for (let i = 0; i < liveQueue.length && group.length < 20;) {
        if (liveQueue[i][0].t === 'file') group.push(liveQueue.splice(i, 1)[0]); else i++;
      }
    } else group = [liveQueue.shift()];
    group = group.filter(([, el]) => el.isConnected);
    if (!group.length) continue;
    let results;
    try {
      results = group[0][0].t === 'file' ? await liveCheckFiles(group.map(g => g[0])) : [await liveCheck(group[0][0])];
    } catch (e) { results = group.map(() => undefined); }
    group.forEach(([d, el], i) => showLive(d, el, results[i]));
    saveLive();
    await new Promise(res => setTimeout(res, 300));
  }
  liveBusy = false;
}
