// 時地人 WWW 主程式：路由、導覽列、掃描狀態
import { h, en, icon, get, post, num, emit, on, toast, frozen, pageHead, emptyBox } from './ui.js';
import { MediaGrid, filterBar } from './grid.js';
import { openViewer } from './viewer.js';
import { selectMode } from './select.js';
import { searchView, searchBox } from './search.js';
import { memoryStrip, memoriesView } from './memories.js';
import { peopleView, personView, looseView } from './people.js';
import { categoriesView, categoryView } from './categories.js';
import { placesView } from './places.js';
import { toolsView } from './tools.js';
import { settingsView, connectView } from './settings.js';
import { drawLibButtons } from './libraries.js';

const view = document.getElementById('view');
const NAV = [
  { key: 'when', href: '#/when', label: '時間', en: en ? 'By date' : 'When', ic: 'clock', c: 'var(--blue)' },
  { key: 'where', href: '#/where', label: '地點', en: en ? 'On a map' : 'Where', ic: 'pin', c: 'var(--green)' },
  { key: 'who', href: '#/who', label: '人物', en: en ? 'People' : 'Who', ic: 'users', c: 'var(--orange)' },
  { key: 'category', href: '#/category', label: '分類', en: '截圖・發票・文件…', ic: 'tag', c: '#7C8CF8' },
  { key: 'tools', href: '#/tools', label: '工具', en: '整理・重複・備份', ic: 'tools', c: '#9AA6CF' },
  { key: 'settings', href: '#/settings', label: '設定', en: '資料夾・遠端連線', ic: 'gear', c: '#9AA6CF' },
];
let status = null, version = null, cleanup = null, routeNo = 0;

function drawNav(section) {
  document.body.dataset.section = section;
  document.getElementById('side-nav').replaceChildren(NAV.map((n, i) => [
    i === 4 ? h('div', { class: 'nav-sep' }) : null,
    h('a', { class: `nav-item ${n.key === section ? 'on' : ''}`, href: n.href, style: { '--c': n.c } },
      h('span', { class: 'chip', html: icon(n.ic) }), h('span', {}, n.label, h('small', {}, n.en))),
  ]));
  document.getElementById('tabbar').replaceChildren(NAV.map((n) =>
    h('a', { class: n.key === section ? 'on' : '', href: n.href, style: { '--c': n.key === 'tools' || n.key === 'settings' ? 'var(--navy)' : n.c }, html: `${icon(n.ic)}<span>${n.label}</span>` })));
  document.getElementById('topbar-title').textContent = section === 'when' ? '時地人' : (NAV.find((n) => n.key === section)?.label || '時地人');
}

// ---------------------------------------------------------------- 時間（When）
async function whenView(v) {
  const filters = {};
  const sub = h('p', {}, ' ');
  const selBtn = h('button', { class: 'btn' }), selBar = h('div', { class: 'stickybar' });
  const page = h('div', { class: 'page' },
    frozen(pageHead('時間', sub, h('div', { class: 'row headacts' }, searchBox(), selBtn))));
  v.replaceChildren(page);
  const bar = filterBar({ filters, onChange: (f) => {
    picking.stop(); grid.setFilters(f);
    strip.el.hidden = !!(f.kind || f.from || f.to || f.cc || f.place?.length || f.persons?.length);      // 篩選時只看結果
  } });
  page.firstChild.append(bar.el);
  const strip = memoryStrip(status);
  page.append(strip.el);
  const grid = new MediaGrid({
    host: page, scroller: v, filters,
    onCount: (n) => {
      bar.setCount(n);
      const c = status?.counts;
      sub.textContent = c && c.total ? `依拍攝時間排列　·　照片 ${num(c.images)}　影片 ${num(c.videos)}` : '依拍攝時間排列';
    },
    onOpen: (i) => openViewer(grid, i),
    empty: status && !status.photo_dir
      ? { title: '還沒有指定照片資料夾', text: '<a href="#/settings">前往設定</a> 選一個資料夾開始' }
      : (status && status.counts.total === 0 ? { title: '資料夾裡還沒有照片影片', text: '把檔案放進照片資料夾後會自動出現' } : null),
  });
  page.append(selBar);
  const picking = selectMode({ grid, button: selBtn, bar: selBar });
  await Promise.all([strip.draw(), grid.reload()]);
  return () => { strip.stop(); grid.destroy(); };
}

// ---------------------------------------------------------------- 路由
async function route() {
  const no = ++routeNo;
  const hash = location.hash.replace(/^#\/?/, '');
  const [path, query = ''] = hash.split('?');
  const parts = path.split('/').filter(Boolean);
  const params = Object.fromEntries(new URLSearchParams(query));
  let section = parts[0] || 'when';
  if (!status) { try { status = await get('/api/status'); } catch { /* 稍後重試 */ } }
  if (no !== routeNo) return;
  if (status && !status.photo_dir && !['settings', 'connect'].includes(section)) { location.hash = '#/settings'; return; }
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  view.scrollTop = 0;
  view.replaceChildren(h('div', { class: 'page' }, h('div', { class: 'spinner', style: { margin: '60px auto' } })));
  try {
    let c;
    if (section === 'who') c = parts[1] === 'loose' ? await looseView(view) : parts[1] ? await personView(view, Number(parts[1])) : await peopleView(view);
    else if (section === 'where') c = await placesView(view, params);
    else if (section === 'category') c = parts[1] ? await categoryView(view, parts[1]) : await categoriesView(view);
    else if (section === 'tools') c = await toolsView(view, parts.slice(1).join('/'));
    else if (section === 'search') { section = 'when'; c = await searchView(view, params); }
    else if (section === 'settings') c = await settingsView(view);
    else if (section === 'connect') { section = 'settings'; c = await connectView(view); }
    else { section = 'when'; c = parts[1] === 'today' ? await memoriesView(view, params) : await whenView(view); }
    if (no !== routeNo) { c && c(); return; }
    cleanup = c;
  } catch (e) {
    view.replaceChildren(h('div', { class: 'page' }, emptyBox('warn', '載入失敗', e.message)));
  }
  drawNav(section);
}
// ---------------------------------------------------------------- 手機：上下列固定
// iOS 26 的主畫面 App 會把可顯示的高度少算一截（約一個狀態列高），那一截完全不會畫出內容。
// 頁面本身夠高時 iOS 才會重新量到全高；在那之前，版面一律照實際看得到的高度排，底部列才不會被切掉。
function fitScreen() {
  const root = document.documentElement, tall = innerHeight >= innerWidth;
  const full = tall ? Math.max(screen.width, screen.height) : Math.min(screen.width, screen.height);
  const own = navigator.standalone === true;
  root.classList.toggle('ios-app', own);
  root.classList.toggle('short', own && full - innerHeight > 20);
  root.style.setProperty('--screen-h', `${full}px`);
}
fitScreen();
window.addEventListener('resize', fitScreen);
window.addEventListener('orientationchange', () => setTimeout(fitScreen, 300));
if (navigator.standalone === true) {
  const env = (side) => { const d = h('div', { style: { position: 'fixed', visibility: 'hidden', height: `env(safe-area-inset-${side}, 0px)` } }); document.body.append(d); const v = d.offsetHeight; d.remove(); return v; };
  const report = (when) => post('/api/screen', { when, screen: [screen.width, screen.height], inner: [innerWidth, innerHeight], safe: [env('top'), env('bottom')],
    bar: Math.round(document.getElementById('tabbar').getBoundingClientRect().bottom), doc: document.documentElement.scrollHeight }).catch(() => {});
  setTimeout(() => { window.scrollTo(0, 1); requestAnimationFrame(() => { window.scrollTo(0, 0); fitScreen(); }); }, 400);      // 輕推一下，讓 iOS 重新量
  setTimeout(() => report('開啟'), 2500);
  let sent = innerHeight;
  window.addEventListener('resize', () => setTimeout(() => { if (innerHeight !== sent) { sent = innerHeight; report('變動'); } }, 500));
}
document.addEventListener('focusout', () => setTimeout(() => { if (!document.activeElement?.matches('input, textarea')) window.scrollTo(0, 0); }, 60));   // 鍵盤收起後歸位
for (const el of document.querySelectorAll('.topbar, .tabbar')) el.addEventListener('touchmove', (e) => e.preventDefault(), { passive: false });

window.addEventListener('hashchange', route);
on('route-refresh', route);

// ---------------------------------------------------------------- 掃描狀態
const PHASE = { index: '掃描資料夾', meta: '讀取拍攝資訊', geo: '更新地名資料', process: '縮圖與人臉辨識', cluster: '人物分類', classify: '照片分類', hash: '比對重複檔案', text: '讀取圖片裡的文字' };
let lastKey = '', pollTimer = 0;
async function poll() {
  clearTimeout(pollTimer);
  let st;
  try { st = await get('/api/status'); } catch { pollTimer = setTimeout(poll, 5000); return; }
  status = st;
  if (version && st.version !== version && !document.querySelector('.viewer, .modal-back, .tile.sel, .facecell.sel') && !document.activeElement?.matches('input, textarea')) {
    location.reload(); return;                            // 電腦上的程式更新了 → 手機上開著的畫面也換成新版
  }
  version ||= st.version;
  drawLibButtons(st);
  const s = st.scan, busy = s.phase !== 'idle';
  const pct = s.total ? Math.min(100, s.done / s.total * 100) : (busy ? 8 : 0);
  const label = busy ? (s.message || PHASE[s.phase] || '處理中') : '';
  const card = document.getElementById('scan-card');
  if (!st.photo_dir) card.innerHTML = '<b>尚未設定資料夾</b><br>到「設定」選擇照片資料夾';
  else if (busy) card.innerHTML = `<b>${label}</b><br>${s.total ? `${num(s.done)} / ${num(s.total)}` : `${num(s.done)} 個檔案`}<div class="bar"><i style="width:${pct}%"></i></div>`;
  else card.innerHTML = `<b>${num(st.counts.total)} 個項目</b><br>照片 ${num(st.counts.images)}・影片 ${num(st.counts.videos)}${st.counts.copies ? `<br>重複的 ${num(st.counts.copies)} 份不顯示` : ''}${s.error ? `<br><span style="color:#FFB27A">${s.error}</span>` : ''}`;
  document.getElementById('topbar-bar').style.width = busy ? `${pct}%` : '0';       // 手機：頂端列下緣的細線；文字在設定頁
  const line = document.getElementById('scan-line');
  if (line) line.innerHTML = busy ? `<span class="spinner"></span>${label}${s.total ? ` ${Math.round(pct)}%` : ''}` : '';
  // 資料有變動（新增 / 刪除 / 掃描告一段落）時通知各頁面重新整理
  const key = `${st.counts.total}|${st.counts.copies}|${st.photo_dir}|${busy ? '' : st.counts.faces}`;
  if (lastKey && key !== lastKey) emit('library-changed');
  lastKey = key;
  pollTimer = setTimeout(poll, busy ? 2000 : 12000);
}
on('status-refresh', () => setTimeout(poll, 300));
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });

if ('serviceWorker' in navigator && window.isSecureContext) navigator.serviceWorker.register('/sw.js').catch(() => {});
window.addEventListener('unhandledrejection', (e) => { if (e.reason && e.reason.message) toast(e.reason.message, 'err'); });

// 手機頂端列的搜尋框：每一頁都在，點一下就到搜尋頁（鍵盤不會收掉）
document.getElementById('topback').innerHTML = icon('back');
document.getElementById('topsearch-ic').innerHTML = icon('search');
document.getElementById('topsearch').addEventListener('submit', (e) => { e.preventDefault(); document.activeElement?.blur(); });
for (const type of ['focus', 'input']) document.getElementById('topsearch-q').addEventListener(type, () => {
  if (location.hash.startsWith('#/search')) return;
  document.getElementById('topback').href = location.hash || '#/when';          // 返回時回到原本那一頁
  location.hash = '#/search';
});

drawNav('when');
poll().then(route);
