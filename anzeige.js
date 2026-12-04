/* Anzeige
   -------
   Wird als letzte Datei geladen.
   - Ergebniskarten: Name, Größe, Status, Fundstelle, Knöpfe
   - Filter: Ordner/Dateien, Kategorien, tote Links, Sortierung
   - Statistik "So wächst der Index"
   - Start: Knöpfe verbinden, Index laden, erste Suche ausführen,
     danach eine kleine Runde Nachsuche (nachsuche.js) */

// ---------- Karten ----------
const ICONS = {
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  video: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9l5 3-5 3z" fill="currentColor"/>',
  audio: '<path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>',
  doc: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
  archive: '<rect x="3" y="4" width="18" height="5" rx="1"/><path d="M5 9v10h14V9M10 13h4"/>',
  software: '<rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 21h8M8 10l2 2-2 2M12 14h4"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 17l-5-5-9 8"/>',
  other: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/>',
};
function icon(d) {
  const p = d.t === 'folder' ? ICONS.folder : (ICONS[d.c] || ICONS.other);
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + p + '</svg>';
}
function linkOf(d) {
  const dom = d.h === 'drload' ? 'drload.com' : 'mega.nz';
  return `https://${dom}/${d.t}/${encodeURIComponent(d.i)}` + (d.k && /^[A-Za-z0-9_-]+$/.test(d.k) ? '#' + d.k : '');
}
function titleOf(d) {
  return d.n || d.T || (d.t === 'folder' ? 'MEGA-Ordner ' : 'MEGA-Datei ') + d.i;
}
function card(d) {
  const el = document.createElement('article');
  el.className = 'card';
  const ic = document.createElement('div');
  ic.className = 'ic';
  ic.innerHTML = icon(d);
  const dot = document.createElement('span');
  dot.className = 'dot' + (d.s === 'online' ? ' on' : (d.s === 'offline' || d.s === 'badkey') ? ' off' : '');
  dot.title = d.s === 'online' ? 'Online geprüft' : d.s === 'offline' ? 'Offline / gelöscht' : d.s === 'badkey' ? 'Schlüssel ungültig' : 'Noch nicht geprüft';
  ic.appendChild(dot);

  const body = document.createElement('div');
  body.className = 'body';
  const tt = document.createElement('div');
  tt.className = 'tt';
  tt.innerHTML = hl(titleOf(d));
  body.appendChild(tt);
  const bits = [d.t === 'folder' ? 'Ordner' : 'Datei'];
  if (d.fc != null && d.t === 'folder') bits.push(nf(d.fc) + (d.fc === 1 ? ' Datei' : ' Dateien'));
  if (d.z) bits.push(fmtSize(d.z));
  if (d.E && d.E.length) bits.push(d.E.slice(0, 3).map(([e, c]) => e.toUpperCase() + (c > 1 ? ' ×' + c : '')).join(', '));
  if (d.c && d.c !== 'other') bits.push(CAT_LABEL[d.c]);
  if (d.h === 'drload') bits.push('drload');
  if (d.s === 'online') bits.push('online');
  if (d.f) bits.push('gefunden ' + fmtDate(d.f));
  const sub = document.createElement('div');
  sub.className = 'sub';
  sub.textContent = bits.join(' · ');
  if (d.u && /^https?:\/\//.test(d.u)) {
    sub.append(' · ');
    const a = document.createElement('a');
    a.href = d.u; a.target = '_blank'; a.rel = 'noopener noreferrer nofollow';
    a.textContent = 'Quelle: ' + hostOf(d.u);
    sub.appendChild(a);
  }
  body.appendChild(sub);
  const ctxText = d.x || (d.n && d.T && d.T !== d.n ? d.T : '');
  if (ctxText) {
    const c = document.createElement('div');
    c.className = 'ctx';
    c.innerHTML = hl(ctxText);
    body.appendChild(c);
  }
  let warn = '';
  if (d.s === 'offline') warn = 'Dieser Link ist offline oder wurde gelöscht.';
  else if (d.s === 'badkey') warn = 'Der gepostete Schlüssel passt nicht – der Link lässt sich so nicht öffnen.';
  else if (d.h === 'mega' && !d.k) warn = 'Ohne Schlüssel gepostet – MEGA fragt beim Öffnen danach (steht evtl. in der Quelle).';
  if (warn) { const w = document.createElement('div'); w.className = 'warn'; w.textContent = warn; body.appendChild(w); }

  const row = document.createElement('div');
  row.className = 'linkrow';
  let content = null;
  if (d.N && d.N.length) {
    const b = document.createElement('button');
    b.type = 'button';
    const count = d.fc != null ? nf(d.fc) + (d.fc === 1 ? ' Datei' : ' Dateien') : d.N.length;
    b.textContent = 'Inhalt anzeigen (' + count + ')';
    b.setAttribute('aria-expanded', 'false');
    b.onclick = () => {
      if (!content) {
        content = document.createElement('ul');
        content.className = 'content';
        d.N.forEach(n => { const li = document.createElement('li'); li.innerHTML = hl(n); content.appendChild(li); });
        if (d.fc && d.fc > d.N.length) { const li = document.createElement('li'); li.textContent = '… und ' + nf(d.fc - d.N.length) + ' weitere'; content.appendChild(li); }
        el.appendChild(content);
        content.hidden = true;
      }
      content.hidden = !content.hidden;
      b.setAttribute('aria-expanded', String(!content.hidden));
      b.textContent = (content.hidden ? 'Inhalt anzeigen (' : 'Inhalt ausblenden (') + count + ')';
    };
    row.appendChild(b);
  }
  const hide = document.createElement('button');
  hide.type = 'button';
  hide.textContent = 'Ausblenden';
  hide.onclick = () => {
    hidden.add(d.i);
    try { localStorage.setItem('msHidden', JSON.stringify([...hidden])); } catch (e) {}
    el.remove();
    $('unhideWrap').hidden = false;
    toast('Ausgeblendet');
  };
  row.appendChild(hide);
  body.appendChild(row);

  const acts = document.createElement('div');
  acts.className = 'acts';
  const open = document.createElement('a');
  open.className = 'open';
  open.href = linkOf(d);
  open.target = '_blank';
  open.rel = 'noopener noreferrer';
  open.textContent = 'Öffnen';
  const copy = document.createElement('button');
  copy.type = 'button';
  copy.className = 'small';
  copy.textContent = 'Link kopieren';
  copy.onclick = async () => {
    const url = linkOf(d);
    try { await navigator.clipboard.writeText(url); toast('Link kopiert'); }
    catch (e) {
      const ta = document.createElement('textarea'); ta.value = url; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); toast('Link kopiert'); } catch (x) { toast('Kopieren nicht möglich'); }
      ta.remove();
    }
  };
  acts.append(open, copy);
  el.append(ic, body, acts);
  return el;
}

let toastT;
function toast(t) { const el = $('toast'); el.textContent = t; el.classList.add('show'); clearTimeout(toastT); toastT = setTimeout(() => el.classList.remove('show'), 1600); }

// ---------- Filter ----------
function renderKinds() {
  const box = $('kinds'); box.innerHTML = '';
  KINDS.forEach(k => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'chip'; b.textContent = k.l;
    b.setAttribute('aria-pressed', String(st.kind === k.id));
    b.onclick = () => { st.kind = k.id; renderKinds(); execute(); };
    box.appendChild(b);
  });
}
function renderCats(counts) {
  const box = $('cats'); box.innerHTML = '';
  CATS.slice(1).concat('other').forEach(c => {
    const i = CATS.indexOf(c);
    const n = counts ? counts[i] : 0;
    if (!n && st.cat !== c) return;
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'chip';
    b.setAttribute('aria-pressed', String(st.cat === c));
    b.append(CAT_LABEL[c] + ' ');
    const s = document.createElement('small'); s.textContent = nf(n); b.appendChild(s);
    b.onclick = () => { st.cat = st.cat === c ? '' : c; execute(); };
    box.appendChild(b);
  });
}
function toggle(id, prop) {
  $(id).onclick = () => { st[prop] = !st[prop]; $(id).setAttribute('aria-pressed', String(st[prop])); execute(); };
}

// ---------- Statistik ----------
async function loadStats() {
  let s = null;
  for (const url of ['data/stats.json', RAW + 'stats.json']) { try { s = await getJSON(url, true); break; } catch (e) {} }
  if (!s || !s.run) return;
  const box = $('stats'); box.textContent = '';
  const kp = document.createElement('div'); kp.className = 'kpis';
  const add = (v, l) => { const k = document.createElement('div'); k.className = 'kpi'; const b = document.createElement('b'); b.textContent = v; const sp = document.createElement('span'); sp.textContent = l; k.append(b, sp); kp.appendChild(k); };
  add(nf(s.total), 'Links im Index');
  add(nf(s.openable), 'direkt öffnbar');
  add(nf(s.added), 'neu im letzten Lauf');
  if (s.cc) add(nf(s.cc.pages), 'Webseiten im letzten Lauf durchsucht');
  box.appendChild(kp);
  const h = (s.history || []).slice(-30);
  if (h.length > 1) {
    const max = Math.max(...h.map(x => x.total || 0), 1);
    const bars = document.createElement('div'); bars.className = 'bars';
    h.forEach(x => { const d = document.createElement('div'); d.style.height = Math.max(2, (x.total || 0) / max * 100) + '%'; d.title = fmtDateTime(x.run) + ': ' + nf(x.total) + ' Links'; bars.appendChild(d); });
    box.appendChild(bars);
    const cap = document.createElement('p'); cap.textContent = 'Links im Index über die letzten ' + h.length + ' Läufe'; box.appendChild(cap);
  }
  const p = document.createElement('p');
  const cc = s.cc || {}, mg = s.mega || {}, rv = s.revisit || {}, dp = s.deep || {};
  p.textContent = `Letzter Lauf ${fmtDateTime(s.run)}: ${nf(cc.files)} Archivdateien von Common Crawl (${nf(cc.pages)} Seiten, ${nf(cc.links)} Links)` +
    (dp.pages ? `, ${nf(dp.pages)} Seiten von ${nf(dp.hosts)} ergiebigen Websites gezielt im Archiv gelesen (${nf(dp.links)} Links)` : '') +
    `, ${nf(rv.pages)} Fundseiten live besucht, ${nf(mg.checked)} Links bei MEGA geprüft (${nf(mg.online)} online, ${nf(mg.offline)} offline).`;
  box.appendChild(p);
}

// ---------- Start ----------
$('f').addEventListener('submit', e => { e.preventDefault(); clearTimeout(window._t); execute(); $('q').blur(); });
$('q').addEventListener('input', () => { clearTimeout(window._t); window._t = setTimeout(execute, 250); });
$('sort').addEventListener('change', () => { st.sort = $('sort').value; execute(); });
$('more').addEventListener('click', () => showMore(run, false));
$('digBtn').addEventListener('click', () => nachsuche(true));
$('unhideWrap').hidden = !hidden.size;
$('unhide').addEventListener('click', () => { hidden.clear(); try { localStorage.removeItem('msHidden'); } catch (e) {} $('unhideWrap').hidden = true; execute(); });
toggle('optDead', 'dead'); toggle('optNokey', 'nokey');
renderKinds(); renderCats(null);

(async () => {
  const filterLaden = loadFilterRules();          // FILTER: Wortliste filter_woerter.txt
  const pre = new URLSearchParams(location.search).get('q');
  if (pre) $('q').value = pre;
  try { IDX = await loadFull(); } catch (e) { IDX = null; }
  if (!IDX) {
    IDX = await loadLite();
    if (IDX && IDX.n) {
      const note = $('note');
      note.hidden = false;
      note.textContent = `Eingeschränkter Modus: durchsucht werden die neuesten ${nf(IDX.n)} öffnbaren Links` + (IDX.total ? ` von ${nf(IDX.total)}` : '') + '. Der volle Index erscheint, sobald GitHub Pages auf „GitHub Actions“ umgestellt ist.';
    }
  }
  if (!IDX) { IDX = {mode: 'lite', n: 0, docs: []}; $('meta').textContent = 'Noch kein Index vorhanden.'; }
  else $('meta').textContent = nf(IDX.n) + ' Links im Index' + (IDX.updated ? ' · aktualisiert ' + fmtDateTime(IDX.updated) : '');
  await filterLaden;
  await execute();
  loadStats();
  await pruneFound();
  renderFresh();
  nachsuche(false);          // bei jedem Laden eine kleine Runde Nachsuche
})();
