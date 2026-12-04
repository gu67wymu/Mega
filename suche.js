/* Suche
   -----
   1. Index laden: zuerst der volle Index (Ordner search/), sonst die kleine
      Notfall-Version data/lite.json
   2. Für jedes Suchwort nur das passende Wort-Stück laden (t/xx.json) und die
      Treffer mit Gewicht einsammeln (Name zählt mehr als Umgebungstext)
   3. Alle Wörter müssen vorkommen; sonst werden ähnliche Treffer gezeigt
   4. Tippfehler: Gibt es ein Wort gar nicht, wird das ähnlichste genommen
   5. Filter anwenden, sortieren, in Portionen à 20 anzeigen (showMore) */

// ---------- Index laden ----------
async function loadFull() {
  const cur = await getJSON('search/current.json', true);
  const base = 'search/' + cur.bid + '/';
  const meta = await getJSON(base + 'meta.json');
  const n = meta.n, fb = new Uint8Array(n), cb = new Uint8Array(n);
  for (let i = 0; i < n; i++) { fb[i] = ALPH.indexOf(meta.flags[i]); cb[i] = meta.cats.charCodeAt(i) - 48; }
  const sizes = meta.sizes ? meta.sizes.split(',').map(x => parseInt(x, 16) || 0) : [];
  if (meta.stop) STOP = new Set(meta.stop);
  return {mode: 'full', base, n, fb, cb, sizes, dps: meta.dps || 100, shards: new Set(meta.shards || []), split: meta.split || {}, updated: meta.updated};
}

function fromV1(e) {
  return {t: e.t, h: e.h, i: e.id, k: e.key || undefined, n: e.name, z: e.size, fc: e.files, s: e.status, c: 'other', f: (e.found || '').slice(0, 10), u: (e.src || [])[0], T: e.srcTitle, x: e.ctx};
}

async function loadLite() {
  let data = null;
  for (const url of ['data/lite.json', RAW + 'lite.json']) {
    try { data = await getJSON(url, true); if (data && data.items) break; } catch (e) { data = null; }
  }
  if (!data) {
    try { const v1 = await getJSON(RAW_MAIN + 'data/index.json', true); data = {items: (v1.items || []).map(fromV1), updated: v1.updated, total: v1.count}; } catch (e) {}
  }
  if (!data) return null;
  const docs = data.items;
  docs.forEach((d, i) => { d._n = i; d._s = ' ' + fold([d.n, d.T, d.x, (d.N || []).join(' '), d.i, CAT_LABEL[d.c] || '', d.t === 'folder' ? 'ordner' : 'datei'].join(' ')); });
  return {mode: 'lite', n: docs.length, docs, total: data.total, updated: data.updated};
}

// ---------- Suche: voller Index ----------
function shard(name) {
  if (!IDX.shards.has(name)) return Promise.resolve(null);
  if (!shardCache.has(name)) {
    shardCache.set(name, getJSON(IDX.base + 't/' + name + '.json').catch(e => { shardCache.delete(name); throw e; }));
  }
  return shardCache.get(name);
}
function shardsFor(tok) {
  const p = shardOf(tok);
  const sp = IDX.split[p];
  if (!sp) return [p];
  return cpLen(tok) >= 3 ? [[...tok].slice(0, 3).join('')] : sp;
}
async function postings(tok) {
  const m = new Map();
  for (const sh of await Promise.all(shardsFor(tok).map(shard))) {
    if (sh) addPostings(sh, tok, m);
  }
  return m;
}
function addPostings(sh, tok, m) {
  for (const t in sh) {
    if (!t.startsWith(tok)) continue;
    const exact = t === tok;
    let v = 0;
    for (const d of sh[t]) {
      v += d;
      const doc = Math.floor(v / 8), w = Math.max(1, (v % 8) - (exact ? 0 : 1));
      if (w > (m.get(doc) || 0)) m.set(doc, w);
    }
  }
}
// Tippfehler: ähnlichstes vorhandenes Wort aus demselben Index-Stück (kein Extra-Download)
function editDist(a, b, max) {
  const A = [...a], B = [...b];
  if (Math.abs(A.length - B.length) > max) return max + 1;
  let pp = null, p = Array.from({length: B.length + 1}, (_, j) => j);
  for (let i = 1; i <= A.length; i++) {
    const c = [i];
    let low = i;
    for (let j = 1; j <= B.length; j++) {
      let v = Math.min(p[j] + 1, c[j - 1] + 1, p[j - 1] + (A[i - 1] === B[j - 1] ? 0 : 1));
      if (i > 1 && j > 1 && A[i - 1] === B[j - 2] && A[i - 2] === B[j - 1]) v = Math.min(v, pp[j - 2] + 1);
      c.push(v);
      if (v < low) low = v;
    }
    if (low > max) return max + 1;
    pp = p; p = c;
  }
  return p[B.length];
}
async function suggest(tok) {
  const n = cpLen(tok);
  if (n < 4 || /^[0-9]+$/.test(tok)) return null;
  const max = n >= 8 ? 2 : 1;
  let best = null;
  for (const sh of await Promise.all(shardsFor(tok).map(shard))) {
    if (!sh) continue;
    for (const t in sh) {
      if (t === tok || Math.abs(cpLen(t) - n) > max) continue;
      const d = editDist(tok, t, max);
      if (d > max) continue;
      const df = sh[t].length;
      if (!best || d < best.d || (d === best.d && df > best.df)) best = {t, d, df};
    }
  }
  return best ? best.t : null;
}
function docShard(n) {
  const s = Math.floor(n / IDX.dps);
  if (!docCache.has(s)) docCache.set(s, getJSON(IDX.base + 'd/' + s + '.json').catch(e => { docCache.delete(s); throw e; }));
  return docCache.get(s).then(arr => arr[n % IDX.dps]);
}

function flagsOf(n) {
  if (IDX.mode === 'full') {
    const f = IDX.fb[n];
    return {folder: !!(f & 1), drl: !!(f & 2), key: !!(f & 4), st: (f >> 3) & 3, cat: IDX.cb[n], size: IDX.sizes[n] || 0};
  }
  const d = IDX.docs[n];
  const stc = d.s === 'online' ? 1 : d.s === 'offline' ? 2 : d.s === 'badkey' ? 3 : 0;
  return {folder: d.t === 'folder', drl: d.h === 'drload', key: d.h === 'drload' || !!d.k, st: stc, cat: Math.max(0, CATS.indexOf(d.c || 'other')), size: (d.z || 0) / 1048576};
}
function passBase(F) {
  if (st.kind === 'folder' && (!F.folder || F.drl)) return false;
  if (st.kind === 'file' && (F.folder || F.drl)) return false;
  if (st.kind === 'drload' && !F.drl) return false;
  return true;
}
function passOpts(F) {
  if (!st.dead && (F.st === 2 || F.st === 3)) return false;
  if (!st.nokey && !F.key) return false;
  return true;
}

async function execute() {
  const my = ++run;
  const q = $('q').value.trim();
  terms = [...new Set(toks(q))].slice(0, 8);
  fuzzy = false;
  corrected = '';
  if (terms.length) setStatus('Suche …');
  let scores = null;
  if (terms.length) {
    if (IDX.mode === 'full') {
      let maps;
      try { maps = await Promise.all(terms.map(postings)); }
      catch (e) { return reloadAndRetry(my); }
      if (my !== run) return;
      if (maps.some(m => !m.size)) {          // Wort kommt nicht vor: Tippfehler?
        try {
          const fixed = await Promise.all(terms.map(async (t, i) => maps[i].size ? t : (await suggest(t)) || t));
          if (my !== run) return;
          if (fixed.some((t, i) => t !== terms[i])) {
            maps = await Promise.all(fixed.map((t, i) => t === terms[i] ? maps[i] : postings(t)));
            if (my !== run) return;
            typed = q;
            terms = fixed;
            corrected = fixed.join(' ');
          }
        } catch (e) {}
      }
      maps.sort((a, b) => a.size - b.size);
      scores = new Map();
      for (const [d, w] of maps[0]) {
        let s = w, ok = true;
        for (let i = 1; i < maps.length; i++) { const x = maps[i].get(d); if (!x) { ok = false; break; } s += x; }
        if (ok) scores.set(d, s);
      }
      if (!scores.size && maps.length > 1) {
        fuzzy = true;
        for (const m of maps) for (const [d, w] of m) scores.set(d, (scores.get(d) || 0) + w);
      }
    } else {
      scores = new Map();
      const docs = IDX.docs;
      const match = (d, t) => d._s.includes(' ' + t) || d._s.includes(t);
      for (const d of docs) {
        let s = 0, all = true;
        for (const t of terms) {
          if (fold(d.n || '').includes(t)) s += 6;
          else if (match(d, t)) s += 2;
          else { all = false; break; }
        }
        if (all) scores.set(d._n, s);
      }
      if (!scores.size && terms.length > 1) {
        fuzzy = true;
        for (const d of docs) { let s = 0; for (const t of terms) if (d._s.includes(t)) s += 2; if (s) scores.set(d._n, s); }
      }
    }
  }
  // Filtern + Kategorien zählen
  const catCount = new Array(CATS.length).fill(0);
  const out = [];
  let skipped = 0;
  const consider = n => {
    const F = flagsOf(n);
    if (!passBase(F)) return;
    if (!passOpts(F)) { skipped++; return; }
    catCount[F.cat]++;
    if (st.cat && CATS[F.cat] !== st.cat) return;
    out.push(n);
  };
  if (scores) for (const n of scores.keys()) consider(n);
  else for (let n = 0; n < IDX.n; n++) consider(n);
  // Sortieren
  const sortMode = st.sort === 'rel' && !scores ? 'new' : st.sort;
  if (sortMode === 'new') out.sort((a, b) => a - b);
  else {
    const keyed = out.map(n => {
      const F = flagsOf(n);
      return [n, sortMode === 'size' ? F.size : scores.get(n) + (F.st === 1 ? 2 : 0) + (F.key ? 1 : 0)];
    });
    keyed.sort((a, b) => b[1] - a[1] || a[0] - b[0]);
    for (let i = 0; i < keyed.length; i++) out[i] = keyed[i][0];
  }
  results = out;
  st.shown = 0;
  hiddenCount = skipped;
  renderCats(catCount);
  $('list').innerHTML = '';
  await showMore(my, true);
  if (my === run) renderFresh();
  try {
    const u = new URL(location.href);
    q ? u.searchParams.set('q', q) : u.searchParams.delete('q');
    history.replaceState(null, '', u);
  } catch (e) {}
}

async function reloadAndRetry(my) {
  try { IDX = await loadFull(); shardCache.clear(); docCache.clear(); if (my === run) execute(); }
  catch (e) { setStatus('Der Index wird gerade aktualisiert. Bitte gleich noch einmal versuchen.'); }
}

function setStatus(t) { $('status').textContent = t; }

async function getDoc(n) {
  return IDX.mode === 'full' ? docShard(n) : IDX.docs[n];
}

async function showMore(my, first) {
  const list = $('list');
  if (!results.length) {
    list.innerHTML = '';
    const box = document.createElement('div');
    box.className = 'empty';
    if (!IDX.n) box.innerHTML = 'Der Index wird gerade aufgebaut. Der Crawler läuft jede Stunde – schau bald wieder vorbei.';
    else box.innerHTML = 'Keine Treffer. Probiere einen anderen oder englischen Begriff, weniger Filter oder die <a href="linkfinder.html">Live-Suche über Google</a>.';
    list.appendChild(box);
    updateStatus();
    $('more').hidden = true;
    return;
  }
  const skel = [];
  if (first) for (let i = 0; i < 3; i++) { const s = document.createElement('div'); s.className = 'skel'; list.appendChild(s); skel.push(s); }
  let added = 0;
  while (added < PAGE && st.shown < results.length) {
    const batch = results.slice(st.shown, st.shown + PAGE - added);
    st.shown += batch.length;
    let docs;
    try { docs = await Promise.all(batch.map(getDoc)); }
    catch (e) { skel.forEach(s => s.remove()); return reloadAndRetry(my); }
    if (my !== run) return;
    for (const d of docs) {
      if (!d || hidden.has(d.i)) continue;
      const el = card(d);
      list.appendChild(el);
      if (needsLive(d)) enqueueLive(d, el);
      added++;
    }
  }
  skel.forEach(s => s.remove());
  $('more').hidden = st.shown >= results.length;
  updateStatus();
}

function updateStatus() {
  let t = nf(results.length) + (results.length === 1 ? ' Treffer' : ' Treffer');
  if (!terms.length) t = nf(results.length) + ' Links' + (st.sort === 'size' ? ', größte zuerst' : ', neueste zuerst');
  if (hiddenCount) t += ` · ${nf(hiddenCount)} tote oder ohne Schlüssel ausgeblendet`;
  if (fuzzy) t += ' · keine exakten Treffer, ähnliche Ergebnisse';
  if (corrected) t = `Keine Treffer für „${typed}“ – zeige „${corrected}“ · ` + t;
  setStatus(t);
}
