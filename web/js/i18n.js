// 中文 / 英文切換。程式裡一律寫中文；切到英文時，畫面上的文字在顯示前照 en.js 的對照表換成英文
// （包含伺服器傳回的訊息）。en.js 有沒有缺漏由 tools/i18n.py 檢查，缺的話不會上傳。
let saved = null;
try { saved = localStorage.getItem('www.lang'); } catch { /* ignore */ }
export const lang = saved === 'zh' || saved === 'en' ? saved : (navigator.languages || [navigator.language]).some((l) => /^zh/i.test(l)) ? 'zh' : 'en';
export const en = lang === 'en';
export const locale = en ? 'en-US' : 'zh-TW';
export function setLang(v) {
  try { localStorage.setItem('www.lang', v); } catch { /* ignore */ }
  location.reload();
}

const HAN = /[\u3400-\u9fff]/;
let exact = new Map(), patterns = [], places = {};
const done = new Map();                                    // 換過的文字記起來，同樣的不用再找一次

/** 「共 {} 張」→ 比對用的規則；{} 是會變的部分 */
function compile(key, out) {
  const free = out.startsWith('*');                       // * 開頭：{} 可以是任何文字（例如人名）
  const parts = key.split('{}'), han = parts.join('').match(/[\u3400-\u9fff]/g)?.length || 0;
  const hole = han > 2 || free ? '([\\s\\S]*?)' : '([^\\u3400-\\u9fff]*?)';     // 字太少的規則只接受數字，才不會動到人名、檔名
  return { re: new RegExp(`^${parts.map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join(hole)}$`), free, out: free ? out.slice(1) : out, size: parts.join('').length, holes: parts.length };
}

/** {0}、{1}…＝第幾個變動的部分；{0s}＝不是 1 的時候加 s */
function fill(out, vals) {
  return out.replace(/\{(\d)(s?)\}/g, (_, i, s) => (s ? (vals[i]?.trim() === '1' ? '' : 's') : tr(vals[i] ?? '')));
}

export function tr(text) {
  if (!en || !text || !HAN.test(text)) return text;
  if (done.has(text)) return done.get(text);
  const [, head, core, tail] = text.match(/^(\s*)([\s\S]*?)(\s*)$/);
  let out = exact.get(core);
  let maybe = null;                                        // 換完還有中文的：先留著，有更好的就不用它
  const good = (t) => { if (!HAN.test(t)) return true; maybe ??= t; return false; };
  if (out == null) {
    for (const p of patterns) {
      const m = core.match(p.re), t = m && fill(p.out, m.slice(1));
      if (m && (p.free || good(t))) { out = t; break; }
    }
  }
  if (out == null) {                                       // 好幾行、好幾項合在一起的：拆開來各自換
    for (const [sep, join] of [['\n', '\n'], ['　·　', ' · '], ['、', ', '], ['　', '  ']]) {
      if (core.includes(sep)) { const t = core.split(sep).map(tr).join(join); if (good(t)) out = t; break; }
    }
  }
  if (out == null) {                                       // 「清楚的臉 8」：文字加數量
    const m = core.match(/^(\D*?)(\s*[\d,]+)$/);
    if (m && exact.has(m[1])) out = exact.get(m[1]) + m[2];
  }
  out ??= maybe;
  out = out == null ? text : head + out + tail;
  if (done.size > 5000) done.clear();
  done.set(text, out);
  return out;
}

/** 地名（資料庫裡存中文）→ 英文 */
export const place = (name) => (en && places[name]) || name;
export async function loadPlaces() {
  if (!en) return;
  try { places = await (await fetch('/api/places/en', { headers: libHeader() })).json(); } catch { /* 沒有就顯示中文 */ }
}
const libHeader = () => { const id = localStorage.getItem('www.lib'); return id ? { 'X-Library': id } : {}; };

const ATTRS = ['title', 'aria-label', 'placeholder', 'alt'];
const mine = new WeakMap();                                // 自己換過的，不要再換第二次
function fixText(node) {
  const v = node.data;
  if (!HAN.test(v) || mine.get(node) === v || node.parentElement?.closest('[translate=no], script, style')) return;
  const t = tr(v);
  mine.set(node, t);
  if (t !== v) node.data = t;
}
function fixAttrs(el) {
  for (const a of ATTRS) {
    const v = el.getAttribute(a);
    if (v && HAN.test(v) && !el.closest('[translate=no]')) { const t = tr(v); if (t !== v) el.setAttribute(a, t); }
  }
}
function fixTree(root) {
  if (root.nodeType === 3) { fixText(root); return; }
  if (root.nodeType !== 1) return;
  fixAttrs(root);
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) n.nodeType === 3 ? fixText(n) : fixAttrs(n);
}

if (en) {
  const { default: table } = await import('./en.js');
  exact = new Map(Object.entries(table).filter(([k]) => !k.includes('{}')));
  patterns = Object.entries(table).filter(([k]) => k.includes('{}')).map(([k, v]) => compile(k, v)).sort((a, b) => b.size - a.size || a.holes - b.holes);
  document.documentElement.lang = 'en';
  new MutationObserver((list) => {
    for (const m of list) {
      if (m.type === 'childList') m.addedNodes.forEach(fixTree);
      else if (m.type === 'attributes') fixAttrs(m.target);
      else fixText(m.target);
    }
  }).observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  await loadPlaces();
  fixTree(document.documentElement);
}
