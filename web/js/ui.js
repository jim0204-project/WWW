// 共用小工具：API、DOM、圖示、對話框、格式化
import { en, locale, place } from './i18n.js';
export { en, locale, place };

const ICONS = {
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.6-3.6 3.2-5.5 6.5-5.5s5.9 1.9 6.5 5.5"/><circle cx="17.5" cy="9" r="2.6"/><path d="M17.5 14.2c2.3.2 3.7 1.7 4.1 4.3"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 20.5c.8-4 3.9-6 8-6s7.2 2 8 6"/>',
  pin: '<path d="M12 21.5s7-6.2 7-11.8a7 7 0 1 0-14 0c0 5.600 7 11.800 7 11.800z"/><circle cx="12" cy="9.700" r="2.600"/>',
  tools: '<path d="M14.500 6.500a4 4 0 0 0 5 5l-9 9a2.500 2.500 0 0 1-3.500-3.500l9-9z"/><path d="M14.500 6.500 17 4l3 3-2.500 2.500"/>',
  gear: '<circle cx="12" cy="12" r="3.200"/><path d="M12 2.800v2.400M12 18.800v2.400M4.200 7.500l2.100 1.200M17.700 15.300l2.100 1.200M4.200 16.500l2.100-1.200M17.700 8.700l2.100-1.200"/><circle cx="12" cy="12" r="7.200"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  left: '<path d="M15 5l-7 7 7 7"/>',
  right: '<path d="M9 5l7 7-7 7"/>',
  down: '<path d="M5 9l7 7 7-7"/>',
  back: '<path d="M11 5l-7 7 7 7M4 12h16"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.500v.200"/>',
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  trash: '<path d="M4 7h16M9 7V4.500h6V7M6.500 7l1 13h9l1-13M10 11v6M14 11v6"/>',
  play: '<path d="M8 5v14l11-7z"/>',
  image: '<rect x="3" y="4.500" width="18" height="15" rx="2.500"/><circle cx="8.500" cy="10" r="1.700"/><path d="M4 18l5.500-5 4 3.500 2.500-2 4 3.500"/>',
  video: '<rect x="3" y="6" width="13" height="12" rx="2.500"/><path d="M16 10.500l5-3v9l-5-3z"/>',
  folder: '<path d="M3 7.500A2.500 2.500 0 0 1 5.500 5H10l2 2.500h6.500A2.500 2.500 0 0 1 21 10v7.500a2.500 2.500 0 0 1-2.500 2.500h-13A2.500 2.500 0 0 1 3 17.500z"/>',
  refresh: '<path d="M20 5v5h-5M4 19v-5h5"/><path d="M19.500 10A8 8 0 0 0 5.300 8M4.500 14a8 8 0 0 0 14.200 2"/>',
  check: '<path d="M5 12.500l4.500 4.500L19 7.500"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  map: '<path d="M9 4 3.500 6.500v13.500L9 17.500l6 2.500 5.500-2.500V4L15 6.500z"/><path d="M9 4v13.500M15 6.500V20"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  list: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.100M4 12h.100M4 18h.100"/>',
  qr: '<rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><path d="M14 14h2.500v2.500H14zM18 18h2v2h-2zM18 14h2M14 19.500h1.500"/>',
  link: '<path d="M10 14a4.500 4.500 0 0 0 6.400 0l3-3a4.500 4.500 0 0 0-6.400-6.400l-1.200 1.200"/><path d="M14 10a4.500 4.500 0 0 0-6.400 0l-3 3a4.500 4.500 0 0 0 6.400 6.400l1.200-1.200"/>',
  copy: '<rect x="8.500" y="8.500" width="11.500" height="11.500" rx="2.500"/><path d="M15.500 5.500V5A2 2 0 0 0 13.500 3H6a2 2 0 0 0-2 2v8.500a2 2 0 0 0 2 2h.500"/>',
  eye: '<path d="M2.500 12s3.500-6.500 9.500-6.500S21.500 12 21.500 12 18 18.500 12 18.500 2.500 12 2.500 12z"/><circle cx="12" cy="12" r="3"/>',
  eyeoff: '<path d="M4 4l16 16M9.900 5.800A9.800 9.800 0 0 1 12 5.500c6 0 9.500 6.500 9.500 6.500a17 17 0 0 1-3 3.700M6.300 7.700A16.500 16.500 0 0 0 2.500 12S6 18.500 12 18.500c1.300 0 2.500-.300 3.600-.800"/>',
  merge: '<path d="M6 4v5a6 6 0 0 0 6 6h6M18 4v5a6 6 0 0 1-2 4.500M15 12l3 3-3 3"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.500 6.500l4 4"/>',
  calendar: '<rect x="3.500" y="5" width="17" height="15.500" rx="2.500"/><path d="M3.500 10h17M8 3v4M16 3v4"/>',
  face: '<rect x="3.500" y="3.500" width="17" height="17" rx="5"/><path d="M9 10v.500M15 10v.500M8.500 14.500c1 1.300 2.200 2 3.500 2s2.500-.700 3.500-2"/>',
  dup: '<rect x="8" y="8" width="12" height="12" rx="2.500"/><rect x="4" y="4" width="12" height="12" rx="2.500"/>',
  big: '<path d="M4 20V10M10 20V4M16 20v-8M22 20H2"/>',
  sort: '<path d="M4 6h10M4 12h7M4 18h4M17 5v14M13.500 15.500 17 19l3.500-3.500"/>',
  undo: '<path d="M9 7 4 12l5 5"/><path d="M4 12h10.500a5.500 5.500 0 0 1 0 11H12"/>',
  phone: '<rect x="6.500" y="2.500" width="11" height="19" rx="2.800"/><path d="M11 18.500h2"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.600 3 3.800 6 3.800 9s-1.200 6-3.800 9c-2.600-3-3.800-6-3.800-9S9.400 6 12 3z"/>',
  search: '<circle cx="11" cy="11" r="6.500"/><path d="M16 16l4.500 4.500"/>',
  warn: '<path d="M12 3.500 2.500 20h19z"/><path d="M12 10v5M12 17.500v.200"/>',
  tag: '<path d="M4 4.500h7.500L20 13l-7 7-8.500-8.500z"/><circle cx="8.500" cy="8.500" r="1.400"/>',
  sync: '<path d="M4 9h14M14 5l4 4-4 4M20 15H6M10 11l-4 4 4 4"/>',
  power: '<path d="M12 3v9"/><path d="M6.500 6.500a8 8 0 1 0 11 0"/>',
};

export function icon(name) {
  return `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ''}</svg>`;
}

// 原生的 append / replaceChildren 會把 null 印成文字「null」，也不會攤平陣列；
// 這裡統一成跟 h() 一樣：略過空值、攤平陣列。
for (const name of ['append', 'prepend', 'replaceChildren']) {
  const orig = Element.prototype[name];
  Element.prototype[name] = function (...kids) {
    return orig.apply(this, kids.flat(3).filter((k) => k != null && k !== false));
  };
}

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'html') el.innerHTML = v;
    else if (k === 'style' && typeof v === 'object') {
      for (const [p, val] of Object.entries(v)) {
        if (val == null) continue;
        if (p.startsWith('--')) el.style.setProperty(p, val); else el.style[p] = val;
      }
    }
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(3)) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

// ---------------- 目前使用者（照片庫）：每台裝置各自記住
let savedLib = 0;
try { savedLib = Number(localStorage.getItem('www.lib')) || 0; } catch { /* ignore */ }
export const libId = savedLib;                 // 0 = 預設（第一位）
export function switchLibrary(id) {
  try { id ? localStorage.setItem('www.lib', id) : localStorage.removeItem('www.lib'); } catch { /* ignore */ }
  const section = location.hash.replace(/^#\/?/, '').split(/[/?]/)[0] || 'when';
  history.replaceState(null, '', `#/${section}`);
  location.reload();
}

// ---------------- API
function qs(params) {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v == null || v === '' || (Array.isArray(v) && !v.length)) continue;
    u.set(k, Array.isArray(v) ? v.join(',') : v);
  }
  const s = u.toString();
  return s ? `?${s}` : '';
}

export async function api(path, opts = {}) {
  if (libId) opts = { ...opts, headers: { ...opts.headers, 'X-Library': String(libId) } };
  const res = await fetch(path, opts);
  let data = null;
  try { data = await res.json(); } catch { /* 非 JSON */ }
  if (res.status === 410 && data?.code === 'no_library' && libId) switchLibrary(0);    // 這位使用者已被移除
  if (!res.ok) {
    const d = data && data.detail;
    throw Object.assign(new Error(typeof d === 'string' ? d : (Array.isArray(d) ? '輸入格式不正確' : `連線錯誤（${res.status}）`)), { status: res.status });
  }
  return data;
}
export const get = (path, params) => api(path + qs(params));
export const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });

// ---------------- 格式化
const WD = ['週日', '週一', '週二', '週三', '週四', '週五', '週六'];
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export const fmtMonth = (m) => (en ? MON[m - 1] : `${m}月`);
export const fmtYear = (y) => (en ? `${y}` : `${y}年`);
export const fmtYearMonth = (y, m) => (en ? `${MON[m - 1]} ${y}` : `${y}年${m}月`);
export const fmtMonthDay = (m, d) => (en ? `${MON[m - 1]} ${d}` : `${m}月${d}日`);
export function fmtDay(d) {               // 'YYYY-MM-DD'
  const [y, m, dd] = d.split('-').map(Number);
  const date = new Date(y, m - 1, dd);
  return en ? date.toLocaleDateString(locale, { weekday: 'short', year: 'numeric', month: 'short', day: 'numeric' }) : `${y}年${m}月${dd}日 ${WD[date.getDay()]}`;
}
export function fmtDateTime(s) {          // 'YYYY-MM-DD HH:MM:SS'
  if (!s) return '';
  return `${fmtDay(s.slice(0, 10))} ${s.slice(11, 16)}`;
}
export function fmtBytes(n) {
  if (n == null) return '';
  if (n < 1024) return `${n} B`;
  const u = ['KB', 'MB', 'GB', 'TB'];
  let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
  return `${n >= 100 ? n.toFixed(0) : n.toFixed(1)} ${u[i]}`;
}
export function fmtDur(s) {
  if (!s && s !== 0) return '';
  s = Math.round(s);
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  return hh ? `${hh}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${mm}:${String(ss).padStart(2, '0')}`;
}
export const num = (n) => Number(n || 0).toLocaleString(locale);
export function placeName(p) {
  if (!p) return '';
  const parts = [p.country];
  if (p.region && p.region !== p.country) parts.push(p.region);
  if (p.city && p.city !== p.region) parts.push(p.city);
  return en ? parts.filter(Boolean).map(place).reverse().join(', ') : parts.filter(Boolean).join(' ');
}
/** 電腦時間（秒）→「2026/12/24 19:05」；pad：月日補成兩位數，排在清單裡才會對齊 */
export function fmtStamp(t, pad = false) {
  const md = pad ? '2-digit' : 'numeric';
  return new Date(t * 1000).toLocaleString(en ? 'en-CA' : 'zh-TW', { year: 'numeric', month: md, day: md, hour: '2-digit', minute: '2-digit', hour12: false });
}
export const isMobile = () => matchMedia('(max-width: 860px)').matches;

// ---------------- 提示與對話框
export function toast(msg, type = '', action = null) {
  const t = h('div', { class: `toast ${type} ${action ? 'act' : ''}` }, msg,
    action ? h('button', { onclick: () => { t.remove(); action.onclick(); } }, action.label) : null);
  document.getElementById('toast-root').append(t);
  setTimeout(() => t.remove(), action ? 15000 : type === 'err' ? 5000 : 2600);
}
/** 執行 fn，失敗時把原因顯示給使用者；回傳是否成功 */
export async function attempt(fn) {
  try { await fn(); return true; } catch (e) { toast(e.message, 'err'); return false; }
}
/** 確認 / 排除臉之後的訊息：另外自動帶到幾張，並可復原 */
export function learnToast(r, msg) {
  const auto = [r.more ? `自動加入 ${num(r.more)} 張` : '', r.less ? `自動排除 ${num(r.less)} 張` : ''].filter(Boolean).join('、');
  document.querySelectorAll('#toast-root .toast button').forEach((b) => b.remove());   // 只有最近一次能復原
  toast(auto ? `${msg}，相似的臉另外${auto}` : msg, 'ok', r.undo ? { label: '復原', onclick: () => attempt(async () => {
    await post(`/api/faces/undo/${r.undo}`); toast('已復原', 'ok'); emit('people-changed', { undo: true });
  }) } : null);
}

export function modal({ title, body, actions = [], wide = false, onClose }) {
  const root = document.getElementById('overlay-root');
  const back = h('div', { class: 'modal-back' });
  const close = (val) => { back.remove(); document.removeEventListener('keydown', onKey, true); onClose && onClose(val); };
  const onKey = (e) => { if (e.key === 'Escape' && !back.hidden) { e.stopPropagation(); close(); } };
  const foot = h('footer', {}, actions.map((a) => h('button', {
    class: `btn ${a.cls || ''}`, onclick: async (e) => {
      const btn = e.currentTarget;
      if (!a.onclick) return close(a.value);
      btn.disabled = true;
      try { const r = await a.onclick(close); if (r !== false) close(r); } catch (err) { toast(err.message, 'err'); }
      btn.disabled = false;
    },
  }, a.label)));
  const box = h('div', { class: `modal ${wide ? 'wide' : ''}`, role: 'dialog', 'aria-modal': 'true' },
    h('header', {}, h('h3', {}, title), h('button', { class: 'btn ghost icon', 'aria-label': '關閉', onclick: () => close(), html: icon('x') })),
    h('div', { class: 'body' }, body),
    actions.length ? foot : null);
  back.append(box);
  back.addEventListener('mousedown', (e) => { if (e.target === back) close(); });
  document.addEventListener('keydown', onKey, true);
  root.append(back);
  return { close, box };
}

export function confirmDialog(title, text, { ok = '確定', cls = 'primary' } = {}) {
  return new Promise((resolve) => {
    modal({
      title, body: h('p', { style: { margin: '6px 0 4px', whiteSpace: 'pre-line' } }, text),
      actions: [{ label: '取消', value: false }, { label: ok, cls, value: true }],
      onClose: (v) => resolve(!!v),
    });
  });
}

export function promptDialog(title, { value = '', placeholder = '', hint = '', suggestions = [], ok = '確定' } = {}) {
  return new Promise((resolve) => {
    const listId = `dl${Math.random().toString(36).slice(2)}`;
    const input = h('input', { class: 'input', value, placeholder, list: listId, autocomplete: 'off', enterkeyhint: 'done' });
    const body = h('div', {}, hint ? h('p', { class: 'sub', style: { margin: '0 0 8px' } }, hint) : null, input,
      h('datalist', { id: listId }, suggestions.map((s) => h('option', { value: s }))));
    const m = modal({
      title, body,
      actions: [{ label: '取消', value: null }, { label: ok, cls: 'primary', onclick: () => input.value.trim() }],
      onClose: (v) => resolve(v || null),
    });
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && input.value.trim()) m.close(input.value.trim()); });
    setTimeout(() => { input.focus(); input.select(); }, 30);
  });
}

// 輕量事件匯流排（掃描完成、資料變動時通知各頁面）
const bus = new EventTarget();
export const on = (name, fn) => { bus.addEventListener(name, fn); return () => bus.removeEventListener(name, fn); };
export const emit = (name, detail) => bus.dispatchEvent(new CustomEvent(name, { detail }));

let leafletPromise = null;
export function loadLeaflet() {
  if (!leafletPromise) {
    leafletPromise = new Promise((resolve, reject) => {
      document.head.append(h('link', { rel: 'stylesheet', href: '/static/vendor/leaflet/leaflet.css' }));
      const s = h('script', { src: '/static/vendor/leaflet/leaflet.js' });
      s.onload = () => resolve(window.L);
      s.onerror = () => reject(new Error('地圖元件載入失敗'));
      document.head.append(s);
    });
  }
  return leafletPromise;
}
export const TILE_URL = 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png';
export const TILE_ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>';

// ---------------- 各頁共用的版面
/** 標題列；sub：標題下方的說明，right：右邊的按鈕 */
export const pageHead = (title, sub, ...right) => h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, h('span', { class: 'dot' }), title), sub), right);
export const spinCard = (text) => h('div', { class: 'card row' }, h('div', { class: 'spinner' }), text);
export const emptyBox = (ic, title, text) => h('div', { class: 'empty', html: `${icon(ic)}<h3>${title}</h3>${text ? `<div>${text}</div>` : ''}` });
export const stat = (value, label, color) => h('div', { class: 'stat' }, h('b', color ? { style: { color: `var(--${color})` } } : {}, value), h('span', {}, label));
export const progress = (percent) => h('div', { class: 'bar light' }, h('i', { style: { width: `${percent}%` } }));
export const switchBox = (checked, onchange, label) => h('label', { class: 'switch' }, h('input', { type: 'checkbox', 'aria-label': label, checked, onchange: (e) => onchange(e.target.checked) }), h('i'));
export const setRow = (title, text, ...right) => h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, title), h('p', {}, text)), right);
export const mosaic = (covers) => h('span', { class: `mosaic n${Math.min(4, covers.length)}` }, covers.map((id) => h('img', { src: `/thumb/${id}`, loading: 'lazy', alt: '' })));
/** 在照片上框出臉的位置（x、y、w、h 都是 0～1） */
export const boxStyle = (x, y, w, hh) => ({ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${hh * 100}%` });

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast('已複製', 'ok'); } catch { toast('請手動選取複製', 'err'); }
}

/** 分段切換鈕。options：[[值, 文字]…]；按下時呼叫 pick(值) */
export function segmented(options, value, pick) {
  const buttons = options.map(([v, t]) => h('button', { class: v === value ? 'on' : '', onclick: () => {
    buttons.forEach((b, i) => b.classList.toggle('on', options[i][0] === v)); pick(v);
  } }, t));
  return h('div', { class: 'seg' }, buttons);
}

/** 人物頭像（人物清單、挑選人物共用） */
export const personCard = (p, onclick, unnamed = h('span', { class: 'unnamed' }, '未命名'), attrs = {}) => h('div', { ...attrs, class: `person ${p.name ? 'named' : ''} ${attrs.class || ''}`, onclick },
  h('img', { class: 'avatar', src: `/face/${p.cover}`, loading: 'lazy', alt: '' }), p.name ? h('b', { translate: 'no' }, p.name) : unnamed, h('small', {}, `${num(p.count)} 張`));

/** 點選取：按住 Shift 選取從上次點的那個到這個的一整段。ids：畫面上的順序 */
export function rangeSelect(sel, ids, i, last, shift) {
  const add = !sel.has(ids[i]), [a, b] = shift && last >= 0 ? [Math.min(last, i), Math.max(last, i)] : [i, i];
  for (const id of ids.slice(a, b + 1)) add ? sel.add(id) : sel.delete(id);
}

// 凍結在頂端的區塊（標題、常用按鈕、篩選列）：往下捲也一直看得到
export function frozen(...els) {
  const el = h('div', { class: 'frozen' }, ...els);
  new ResizeObserver(() => el.parentElement?.style.setProperty('--frozen', `${el.offsetHeight}px`)).observe(el);
  return el;
}

// 詢問拍攝日期；回傳 "YYYY-MM-DDTHH:MM"，取消回傳 null
export function askDate(count, now = '') {
  return new Promise((resolve) => {
    const day = h('input', { class: 'input', type: 'date', value: now.slice(0, 10) });
    const time = h('input', { class: 'input', type: 'time', value: count === 1 ? now.slice(11, 16) : '' });
    modal({
      title: count === 1 ? '修改拍攝日期' : `修改 ${num(count)} 張的拍攝日期`,
      body: h('div', {}, h('div', { class: 'row' }, h('div', { class: 'grow' }, day), h('div', { class: 'grow' }, time)),
        h('p', { class: 'sub' }, '時間不確定可以留空（以中午 12:00 計）。原始檔不會被改寫，之後使用「整理資料夾」時會依這個日期分類與命名。')),
      actions: [{ label: '取消' }, { label: '儲存', cls: 'blue', onclick: (close) => {
        if (!day.value) { toast('請選擇日期', 'err'); return false; }
        resolve(`${day.value}T${time.value || '12:00'}`); return undefined;
      } }],
      onClose: () => resolve(null),
    });
  });
}
