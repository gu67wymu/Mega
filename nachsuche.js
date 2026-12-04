/* Nachsuche: weitere Links direkt im Browser suchen
   -------------------------------------------------
   Bei jedem Neuladen der Seite (kleine Runde) und mit dem Knopf
   "Weitere Links suchen" (größere Runde) sucht die Seite selbst weiter:
   1. Websites wählen, von denen die angezeigten Treffer stammen
   2. im Verzeichnis von Common Crawl die archivierten Seiten dieser Websites
      nachschlagen – mit kleinen Teil-Downloads, wie quelle_archiv.py
   3. jedes Mal ein paar noch nicht gelesene Seiten laden und MEGA-Links mit
      Schlüssel herausholen – wie linkerkennung.py
   4. nur Links behalten, die noch nicht im Index sind, und sie wie die
      Live-Prüfung bei MEGA prüfen (Name, Größe, online)
   Funde werden in diesem Browser gespeichert und über den Treffern gezeigt.
   Es gilt derselbe FILTER wie im Crawler: filter_woerter.txt und blocklist.txt. */

const CC = 'https://data.commoncrawl.org/';
const DIG_BIG = ['reddit.com', 'twitter.com', 'x.com', 'facebook.com', 'youtube.com', 'google.com', 'github.com',
  'archive.org', 't.me', 'telegram.me', 'vk.com', 'ok.ru', 'pastebin.com', 'wikipedia.org', 'discord.com',
  'instagram.com', 'tiktok.com', 'mega.nz', 'mega.io', 'linkedin.com', 'pinterest.com'];
const FOUND_MAX = 400;      // so viele Funde merkt sich der Browser
const DIG_HOSTS_MAX = 20;   // so viele Websites (Seitenlisten) merkt er sich
let found = [];             // Funde, neueste zuerst
let digState = {};          // je Website: archivierte Seiten und wie weit gelesen
let digBusy = false;
let blockRules = null;
let freshAll = false;
const idSets = new Map();
try { found = JSON.parse(localStorage.getItem('msFound') || '[]'); } catch (e) {}
try { digState = JSON.parse(localStorage.getItem('msDig') || '{}'); } catch (e) {}
const saveFound = () => { try { localStorage.setItem('msFound', JSON.stringify(found.slice(0, FOUND_MAX))); } catch (e) {} };
const saveDig = () => { try { localStorage.setItem('msDig', JSON.stringify(digState)); } catch (e) {} };
const pause = ms => new Promise(ok => setTimeout(ok, ms));
const setDigInfo = t => { $('digInfo').textContent = t; };

// ---------- Links in einer Seite finden (wie linkerkennung.py) ----------
const MEGA_RX = /(?:https?:\/+)?(?:www\.)?mega(?:\.co)?\.(?:nz|app)\/(?:(file|folder)\/([A-Za-z0-9_-]{8})(?![A-Za-z0-9_-])(?:(?:#|%23)([A-Za-z0-9_-]{16,90}))?|#(F?)!([A-Za-z0-9_-]{8})(?:!([A-Za-z0-9_-]{16,90}))?)/g;
const DRLOAD_RX = /(?:https?:\/+)?(?:www\.)?drload\.com\/(file|folder)\/([A-Za-z0-9_-]{4,64})/g;
const URL_RX = /(?:https?:\/+|www\.)\S+/gi;
const KEYFRAG_RX = /(?:(?<=\s)|^)[#!]?[A-Za-z0-9_-]{22,90}(?=\s|$)|[#!][A-Za-z0-9_-]{16,90}/g;
const KEY_NEAR_RX = /(?:key|schl(?:u|ü|ue)ssel|clave|chave|cl[eé]|decrypt\w*|entschl\w*)\s*(?:key)?\s*[:=\-–]?\s*[!#]?([A-Za-z0-9_-]{22,90})/i;
const KEY_LEN = {folder: 22, file: 43};
const TAGS_RX = /<head[\s\S]*?<\/head>|<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>|<[^>]+>/gi;
const cleanKey = (typ, k) => k && k.length >= KEY_LEN[typ] ? k.slice(0, KEY_LEN[typ]) : '';
const squash = (s, n) => { s = String(s || '').replace(/\s+/g, ' ').replace(/^[\s\-|:·•,;]+|[\s\-|:·•,;]+$/g, ''); return s.length <= n ? s : s.slice(0, n - 1).trimEnd() + '…'; };
function unent(s) {
  return String(s || '').replace(/&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos|nbsp);/gi, (m, e) => {
    e = e.toLowerCase();
    if (e[0] !== '#') return {amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' '}[e];
    try { return String.fromCodePoint(e[1] === 'x' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10)); } catch (x) { return m; }
  });
}
function findMegaLinks(text) {
  const out = new Map();
  for (const m of text.matchAll(MEGA_RX)) {
    const typ = m[1] || (m[4] === 'F' ? 'folder' : 'file');
    const id = m[2] || m[5];
    let key = cleanKey(typ, m[3] || m[6] || '');
    if (!key) {
      const end = m.index + m[0].length;
      const near = KEY_NEAR_RX.exec(text.slice(end, end + 260));
      if (near) key = cleanKey(typ, near[1]);
    }
    const k = typ + ':' + id;
    if (!out.has(k) || (key && !out.get(k).key)) out.set(k, {typ, id, key});
  }
  return [...out.values()];
}
function contextAround(text, i, len) {
  const a = Math.max(0, i - 180), b = Math.min(text.length, i + len + 90);
  const s = (text.slice(a, i) + ' ' + text.slice(i + len, b))
    .replace(MEGA_RX, ' ').replace(DRLOAD_RX, ' ').replace(URL_RX, ' ').replace(KEYFRAG_RX, ' ');
  return squash(s, 260);
}
function extractPage(html, url) {
  const title = squash(unent((/<title[^>]*>([\s\S]*?)<\/title>/i.exec(html) || [])[1] || ''), 200);
  const text = unent(html.replace(TAGS_RX, ' ')).replace(/\s+/g, ' ');
  const links = [];
  for (const l of findMegaLinks(unent(html))) {
    if (!l.key) continue;                       // ohne Schlüssel nicht zu öffnen
    const i = text.indexOf(l.id);
    links.push({typ: l.typ, id: l.id, key: l.key, u: url, T: title, x: i >= 0 ? contextAround(text, i, l.id.length) : ''});
  }
  return {title, links};
}

// ---------- FILTER: Sperrliste blocklist.txt (Regel 5 in filter.py) ----------
async function loadBlockRules() {
  if (blockRules) return blockRules;
  const r = {ids: new Set(), domains: [], words: []};
  try {
    const res = await fetch('blocklist.txt', {cache: 'no-cache'});
    if (res.ok) for (let line of (await res.text()).split('\n')) {
      line = line.split('#')[0].trim();
      if (!line) continue;
      if (/^[A-Za-z0-9_-]{8}$/.test(line) || /^(mega|drload):(file|folder):[A-Za-z0-9_-]+$/.test(line)) r.ids.add(line.split(':').pop());
      else if (line.includes('.') && !line.includes(' ')) r.domains.push(line.toLowerCase().replace(/^www\./, ''));
      else r.words.push(fold(line));
    }
  } catch (e) {}
  return (blockRules = r);
}
const hostIn = (h, list) => list.some(d => h === d || h.endsWith('.' + d));
// FILTER: der ganze Filter für einen Fund – Regeln 1–4 (looksAdult) und Regel 5 (blocklist.txt)
function entryBlocked(d) {
  if (blockRules.ids.has(d.i) || hostIn(hostOf(d.u), blockRules.domains)) return true;
  const s = fold([d.n, d.T, d.x, (d.N || []).join(' ')].join(' '));
  return blockRules.words.some(w => s.includes(w)) || looksAdult([d.n || '', d.T || '', d.x || ''], d.N || []);
}

// ---------- Archiv von Common Crawl lesen (wie quelle_archiv.py) ----------
const dec = new TextDecoder();
async function ccRange(path, a, b) {
  const r = await fetch(CC + path, {headers: {Range: `bytes=${a}-${b}`}});
  if (r.status !== 206) throw new Error('HTTP ' + r.status);
  return {buf: new Uint8Array(await r.arrayBuffer()), cr: r.headers.get('content-range') || ''};
}
const gunzip = async u8 => new Uint8Array(await new Response(new Blob([u8]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer());
const idxPath = (crawl, name) => `cc-index/collections/${crawl}/indexes/${name}`;
const surt = h => h.toLowerCase().split(':')[0].replace(/^www\./, '').replace(/\.+$/, '').split('.').reverse().join(',') + ')/';

async function clusterSize(crawl) {
  let c = {};
  try { c = JSON.parse(localStorage.getItem('msCC') || '{}'); } catch (e) {}
  if (c.crawl === crawl && c.size) return c.size;
  const {cr} = await ccRange(idxPath(crawl, 'cluster.idx'), 0, 0);
  const size = parseInt(cr.split('/').pop(), 10);
  if (!size) throw new Error('Größe unbekannt');
  try { localStorage.setItem('msCC', JSON.stringify({crawl, size})); } catch (e) {}
  return size;
}
// Binärsuche im Inhaltsverzeichnis (cluster.idx): welche Index-Blöcke gehören zur Website?
async function findBlocks(crawl, prefix, maxBlocks) {
  const path = idxPath(crawl, 'cluster.idx');
  const size = await clusterSize(crawl);
  let lo = 0, hi = size;
  while (hi - lo > 16384) {
    const mid = Math.floor((lo + hi) / 2);
    const line = dec.decode((await ccRange(path, mid, Math.min(size - 1, mid + 4095))).buf).split('\n')[1];
    const key = line ? line.split(' ')[0] : null;
    if (key !== null && key < prefix) lo = mid; else hi = mid;
  }
  const lines = dec.decode((await ccRange(path, lo, Math.min(size - 1, hi + 16383))).buf).split('\n').slice(lo ? 1 : 0);
  const recs = [];
  for (const l of lines) {
    const p = l.split('\t');
    if (p.length >= 4) recs.push({key: p[0].split(' ')[0], file: p[1], off: +p[2], len: +p[3]});
  }
  let start = -1;
  for (let i = 0; i < recs.length && recs[i].key < prefix; i++) start = i;
  const out = [];
  for (let i = Math.max(0, start); i < recs.length && out.length < maxBlocks; i++) {
    if (i > start && !recs[i].key.startsWith(prefix)) break;
    out.push(recs[i]);
  }
  return out;
}
// Liste der archivierten Seiten einer Website – einmal holen, dann Stück für Stück lesen
async function hostPages(crawl, host) {
  const old = digState[host];
  if (old && old.crawl === crawl) return old;
  const prefix = surt(host);
  const caps = new Map();
  for (const b of await findBlocks(crawl, prefix, 2)) {
    const txt = dec.decode(await gunzip((await ccRange(idxPath(crawl, b.file), b.off, b.off + b.len - 1)).buf));
    for (const line of txt.split('\n')) {
      if (!line.startsWith(prefix)) continue;
      try {
        const j = JSON.parse(line.slice(line.indexOf('{')));
        if (String(j.status) !== '200' || !String(j['mime-detected'] || j.mime || '').includes('html')) continue;
        if (/\.(jpe?g|png|gif|webp|svg|css|js|json|xml|pdf|zip|rar|mp3|mp4)(\?|$)/i.test(j.url)) continue;
        if (!caps.has(j.url)) caps.set(j.url, [j.url, j.filename, +j.offset, +j.length]);
      } catch (e) {}
    }
  }
  const cands = [...caps.values()];
  for (let i = cands.length - 1; i > 0; i--) { const k = Math.floor(Math.random() * (i + 1)); [cands[i], cands[k]] = [cands[k], cands[i]]; }
  const s = {crawl, at: Date.now(), cands: cands.slice(0, 200), pos: 0};
  digState[host] = s;
  const hosts = Object.keys(digState).sort((a, b) => digState[b].at - digState[a].at);
  hosts.slice(DIG_HOSTS_MAX).forEach(h => delete digState[h]);
  saveDig();
  return s;
}
async function readPage(file, off, len) {
  const raw = dec.decode(await gunzip((await ccRange(file, off, off + len - 1)).buf));
  const a = raw.indexOf('\r\n\r\n');                 // Ende des Archiv-Kopfs
  const b = raw.indexOf('\r\n\r\n', a + 4);          // Ende des HTTP-Kopfs
  return b > 0 ? raw.slice(b + 4) : '';
}

// ---------- Welche Funde sind wirklich neu? ----------
async function knownIds(ids) {
  if (IDX.mode !== 'full') { const all = new Set(IDX.docs.map(d => d.i)); return new Set(ids.filter(id => all.has(id))); }
  const need = [...new Set(ids.map(id => ALPH.indexOf(id[0])))].filter(k => k >= 0 && !idSets.has(k));
  await Promise.all(need.map(async k => {
    let set = new Set();
    try { const r = await fetch(IDX.base + 'ids/' + k + '.txt'); if (r.ok) set = new Set((await r.text()).split('\n')); } catch (e) {}
    idSets.set(k, set);
  }));
  return new Set(ids.filter(id => (idSets.get(ALPH.indexOf(id[0])) || new Set()).has(id)));
}
// Funde, die der Crawler inzwischen in den Index aufgenommen hat, nicht doppelt zeigen
async function pruneFound() {
  if (!found.length || !IDX || !IDX.n) return;
  const known = await knownIds(found.map(d => d.i));
  if (known.size) { found = found.filter(d => !known.has(d.i)); saveFound(); }
}

// ---------- Ablauf einer Runde ----------
async function digHosts(limit) {
  const count = new Map();
  const nums = results.length ? results.slice(0, 60) : Array.from({length: Math.min(60, IDX.n)}, (_, i) => i);
  for (const n of nums) {
    let d = null;
    try { d = await getDoc(n); } catch (e) {}
    const h = d && hostOf(d.u);
    if (!h || hostIn(h, DIG_BIG) || hostIn(h, blockRules.domains)) continue;   // FILTER: gesperrte Websites auslassen
    const s = digState[h];
    if (s && s.pos >= s.cands.length) continue;      // diese Website ist schon ganz gelesen
    count.set(h, (count.get(h) || 0) + 1);
  }
  return [...count.entries()].sort((a, b) => b[1] - a[1]).slice(0, limit).map(x => x[0]);
}

async function nachsuche(big) {
  if (digBusy || !IDX || !IDX.n) return;
  if (!('DecompressionStream' in window)) { setDigInfo('Dein Browser kann das Archiv nicht lesen – bitte aktualisieren.'); return; }
  if (!filterRules) { setDigInfo('Filter-Wortliste nicht geladen – Nachsuche ausgesetzt.'); return; }   // FILTER
  digBusy = true;
  const btn = $('digBtn');
  btn.disabled = true;
  const p = {hosts: 0, of: 0, pages: 0};
  const progress = () => setDigInfo(`Sucht weitere Links … Website ${p.hosts} von ${p.of} · ${nf(p.pages)} Seiten gelesen`);
  try {
    await loadBlockRules();
    const stats = await getJSON('data/stats.json');
    const crawl = stats && stats.cc && stats.cc.crawl;
    if (!crawl) throw new Error('kein Archiv');
    const hosts = await digHosts(big ? 4 : 2);
    if (!hosts.length) { setDigInfo('Die Websites dieser Treffer sind schon durchsucht – mit einer anderen Suche geht es weiter.'); return; }
    p.of = hosts.length;
    const links = new Map();
    for (const host of hosts) {
      p.hosts++;
      progress();
      let s;
      try { s = await hostPages(crawl, host); } catch (e) { continue; }
      const take = s.cands.slice(s.pos, s.pos + (big ? 12 : 6));
      s.pos += take.length;
      saveDig();
      let next = 0;
      const worker = async () => {
        while (next < take.length) {
          const [url, file, off, len] = take[next++];
          try {
            const page = extractPage(await readPage(file, off, len), url);
            p.pages++;
            progress();
            if (looksAdult([page.title, url], [])) continue;   // FILTER: Seiten mit nicht jugendfreiem Titel überspringen
            page.links.forEach(l => { if (!links.has(l.id)) links.set(l.id, l); });
          } catch (e) {}
        }
      };
      await Promise.all([worker(), worker(), worker()]);
    }
    // nur neue Links, die noch nicht im Index und nicht schon gemerkt sind
    const seen = new Set(found.map(d => d.i));
    const ids = [...links.keys()].filter(id => !seen.has(id));
    const known = await knownIds(ids);
    const today = new Date().toISOString().slice(0, 10);
    const fresh = ids.filter(id => !known.has(id)).map(id => {
      const l = links.get(id);
      return {t: l.typ, h: 'mega', i: l.id, k: l.key, c: 'other', f: today, u: l.u, T: l.T, x: l.x};
    }).filter(d => !entryBlocked(d));
    // bei MEGA prüfen: Dateien bis zu 20 auf einmal, Ordner einzeln
    const files = fresh.filter(d => d.t === 'file'), folders = fresh.filter(d => d.t === 'folder');
    const checked = [];
    for (let i = 0; i < files.length; i += 20) {
      const part = files.slice(i, i + 20);
      let res;
      try { res = await liveCheckFiles(part); } catch (e) { res = part.map(() => undefined); }
      part.forEach((d, j) => checked.push(res[j] ? applyLive(d, res[j]) : d));
      await pause(300);
    }
    for (const d of folders) {
      let r;
      try { r = await liveCheck(d); } catch (e) { r = undefined; }
      checked.push(r ? applyLive(d, r) : d);
      await pause(300);
    }
    const keep = checked.filter(d => !entryBlocked(d));
    found = [...keep, ...found].slice(0, FOUND_MAX);
    saveFound();
    const alive = keep.filter(d => d.s !== 'offline' && d.s !== 'badkey').length;
    setDigInfo(`${nf(p.pages)} Seiten gelesen – ` + (alive ? `${nf(alive)} ${alive === 1 ? 'neuer Link' : 'neue Links'} gefunden` : 'diesmal keine neuen Links'));
    renderFresh();
  } catch (e) {
    setDigInfo('Das Archiv ist gerade nicht erreichbar – später nochmal versuchen.');
  } finally {
    digBusy = false;
    btn.disabled = false;
  }
}

// ---------- Funde über den Treffern zeigen ----------
function renderFresh() {
  const box = $('fresh');
  const want = found.filter(d => {
    if (hidden.has(d.i)) return false;
    if (st.kind === 'drload' || (st.kind === 'folder' && d.t !== 'folder') || (st.kind === 'file' && d.t !== 'file')) return false;
    if (st.cat && d.c !== st.cat) return false;
    if (!st.dead && (d.s === 'offline' || d.s === 'badkey')) return false;
    if (terms.length) {
      const s = fold([d.n, d.T, d.x, (d.N || []).join(' ')].join(' '));
      if (!terms.every(t => s.includes(t))) return false;
    }
    return true;
  });
  box.textContent = '';
  box.hidden = !want.length;
  if (!want.length) return;
  const head = document.createElement('p');
  head.className = 'freshHead';
  head.textContent = `Neu gefunden (${nf(want.length)}) – noch nicht im Index, in diesem Browser gespeichert`;
  box.appendChild(head);
  const show = freshAll ? want : want.slice(0, 10);
  show.forEach(d => { const el = card(d); box.appendChild(el); if (needsLive(d)) enqueueLive(d, el); });
  if (want.length > show.length) {
    const more = document.createElement('button');
    more.type = 'button';
    more.className = 'ghost';
    more.textContent = `Alle ${nf(want.length)} neuen Links zeigen`;
    more.onclick = () => { freshAll = true; renderFresh(); };
    box.appendChild(more);
  }
}
