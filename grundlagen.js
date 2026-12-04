/* Grundlagen der Suchseite
   ------------------------
   Wird als erste Datei geladen. Enthält:
   - Zustand der Seite: welche Filter gerade gewählt sind, was gefunden wurde
   - woher die Daten kommen (GitHub Pages bzw. der Zweig "megadata")
   - Texte vereinfachen wie im Crawler (fold, toks) – muss zu texte.py passen
   - kleine Helfer: Treffer hervorheben, Größe/Datum/Zahlen formatieren */

const $ = id => document.getElementById(id);
const CATS = ['other','video','audio','doc','archive','software','image'];
const CAT_LABEL = {video:'Video',audio:'Audio',doc:'Dokumente',archive:'Archive',software:'Software',image:'Bilder',other:'Sonstiges'};
const KINDS = [{id:'all',l:'Alle'},{id:'folder',l:'Ordner'},{id:'file',l:'Dateien'},{id:'drload',l:'drload'}];
const ALPH = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_';
const PAGE = 20;
const DEFAULT_STOP = 'http https www com net org html htm php asp aspx index mega nz co app io folder file files link links download downloads descargar telecharger the and of to in for on with by from at is are be or as it this that an a de la le el en y los las del et les des un une du au por para con se es der die das und mit von im zu auf ein eine den dem ist fur für oder als bei';
const st = {kind:'all', cat:'', dead:false, nokey:false, sort:'rel', shown:0};
let STOP = new Set(DEFAULT_STOP.split(' '));
let IDX = null, run = 0, results = [], terms = [], fuzzy = false, hiddenCount = 0, corrected = '', typed = '';
const shardCache = new Map(), docCache = new Map();
let hidden = new Set();
try { hidden = new Set(JSON.parse(localStorage.getItem('msHidden') || '[]')); } catch (e) {}

// ---------- Herkunft der Daten ----------
const host = location.hostname;
const OWNER = host.endsWith('.github.io') ? host.split('.')[0] : 'gu67wymu';
const REPO = host.endsWith('.github.io') ? (location.pathname.split('/').filter(Boolean)[0] || 'Mega') : 'Mega';
const RAW = `https://raw.githubusercontent.com/${OWNER}/${REPO}/megadata/`;
const RAW_MAIN = `https://raw.githubusercontent.com/${OWNER}/${REPO}/main/`;
$('runsLink').href = `https://github.com/${OWNER}/${REPO}/actions`;

async function getJSON(url, fresh) {
  const r = await fetch(fresh ? url + (url.includes('?') ? '&' : '?') + 't=' + Date.now() : url, fresh ? {cache: 'no-store'} : {});
  if (!r.ok) throw new Error(String(r.status));
  return r.json();
}

// ---------- Normalisierung (wie im Crawler) ----------
const fold = s => String(s || '').normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase();
const cpLen = t => [...t].length;
const toks = s => (fold(s).match(/[\p{L}\p{N}]+/gu) || []).filter(t => { const n = cpLen(t); return n >= 2 && n <= 40 && !STOP.has(t); });
const shardOf = t => /^[a-z0-9]{2}/.test(t) ? t.slice(0, 2) : 'u' + (t.codePointAt(0) % 64);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function hl(text) {
  const s = String(text || '');
  if (!terms.length) return esc(s);
  return s.split(/([\p{L}\p{N}]+)/u).map(part => {
    const f = fold(part);
    return f && terms.some(t => f.startsWith(t)) ? '<mark>' + esc(part) + '</mark>' : esc(part);
  }).join('');
}
const fmtSize = b => { if (!b) return ''; const u = ['B','KB','MB','GB','TB']; let i = 0; b = Number(b); while (b >= 1024 && i < 4) { b /= 1024; i++; } return (i ? b.toLocaleString('de-DE', {maximumFractionDigits: 1}) : b) + ' ' + u[i]; };
const fmtDate = s => { if (!s) return ''; const d = new Date(s); return isNaN(d) ? s : d.toLocaleDateString('de-DE', {day: '2-digit', month: '2-digit', year: 'numeric'}); };
const fmtDateTime = s => { const d = new Date(s); return isNaN(d) ? '' : d.toLocaleString('de-DE', {dateStyle: 'medium', timeStyle: 'short'}); };
const nf = n => Number(n || 0).toLocaleString('de-DE');
const hostOf = u => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch (e) { return ''; } };
