// 工具「修正日期」：檔案裡沒有拍攝時間的照片，自動找回或整批指定日期
import { h, icon, get, post, num, toast, confirmDialog, emit, askDate, frozen } from './ui.js';
import { MediaGrid } from './grid.js';
import { openViewer } from './viewer.js';
import { pickFolder } from './libraries.js';

const SHOW = 60;

const day = (t) => t.slice(0, 16).replaceAll('-', '/');

// 可勾選的「原日期 → 新日期」清單
function fixList({ items, off, hint, apply, done }) {
  let shown = SHOW;
  const list = h('div', { class: 'datelist' }), bar = h('div', { class: 'stickybar' });
  const paint = () => {
    const on = items.filter((s) => !off.has(s.id));
    list.replaceChildren(...items.slice(0, shown).map((s) => h('label', { class: 'dateitem' },
      h('input', { type: 'checkbox', class: 'check', checked: !off.has(s.id), onchange: (e) => { e.target.checked ? off.delete(s.id) : off.add(s.id); paint(); } }),
      h('img', { src: `/thumb/${s.id}`, loading: 'lazy', alt: '', title: s.name }),
      s.from ? h('img', { src: `/thumb/${s.from}`, loading: 'lazy', alt: '', title: '照片庫裡有拍攝時間的同一張' }) : null,
      h('span', { class: 'grow' }, h('s', {}, day(s.now)), h('b', {}, day(s.to)), s.later ? h('small', { class: 'sub' }, '比現在的日期晚') : null))));
    if (items.length > shown) list.append(h('button', { class: 'btn', onclick: () => { shown += 300; paint(); } }, `再顯示更多（共 ${num(items.length)} 張）`));
    bar.replaceChildren(h('b', { class: 'grow' }, `已勾選 ${num(on.length)} / ${num(items.length)} 張`),
      h('button', { class: 'btn', onclick: () => { if (on.length) items.forEach((s) => off.add(s.id)); else off.clear(); paint(); } }, on.length ? '全部不選' : '全選'),
      h('button', { class: 'btn blue', disabled: !on.length, onclick: async () => {
        if (!await confirmDialog(`修正 ${num(on.length)} 張照片的日期？`, `${hint}原始檔不會被改寫，每張都可以在照片資訊裡還原。`, { ok: '修正', cls: 'blue' })) return;
        try { const r = await post(apply, { ids: on.map((s) => s.id) }); toast(`已修正 ${num(r.count)} 張`, 'ok'); emit('status-refresh'); done(); } catch (e) { toast(e.message, 'err'); }
      } }, '修正日期'));
  };
  paint();
  return h('div', {}, list, bar);
}

// 從 iCloud 匯出檔取回日期
function icloudCard(alive, changed) {
  const off = new Set();
  let timer = 0, seen = null;
  const path = h('input', { class: 'input', placeholder: '例如 C:\\iCloud匯出', spellcheck: 'false', 'aria-label': 'iCloud 匯出檔所在的資料夾' });
  const go = h('button', { class: 'btn blue', html: `${icon('search')}開始比對`, onclick: async () => {
    try { await post('/api/icloud/scan', { path: path.value }); seen = null; poll(); } catch (e) { toast(e.message, 'err'); }
  } });
  const out = h('div', { style: { marginTop: '12px' } });
  async function poll() {
    clearTimeout(timer);
    if (!alive()) return;
    let d;
    try { d = await get('/api/icloud'); } catch { timer = setTimeout(poll, 2000); return; }
    if (!alive()) return;
    if (!path.value) path.value = d.path || d.saved;
    const run = d.phase !== 'idle';
    go.disabled = run;
    if (run) {
      out.replaceChildren(h('b', {}, d.phase === 'read' ? '讀取匯出檔…' : '比對照片…'), h('p', { class: 'sub', style: { wordBreak: 'break-all' } }, `${d.message}　${num(d.done)}${d.total ? ` / ${num(d.total)}` : ' 個檔案'}`),
        h('div', { class: 'bar light' }, h('i', { style: { width: `${d.total ? Math.min(100, d.done / d.total * 100) : 5}%` } })),
        h('button', { class: 'btn sm', style: { marginTop: '10px' }, onclick: () => post('/api/icloud/cancel', {}) }, '取消'));
      timer = setTimeout(poll, 800);
      return;
    }
    const s = d.summary;
    if (s && seen !== d.path) { seen = d.path; off.clear(); d.items.filter((x) => x.later).forEach((x) => off.add(x.id)); }
    out.replaceChildren(...[
      d.error ? h('p', { class: 'warnline' }, d.error) : null,
      ...d.warnings.map((w) => h('p', { class: 'warnline' }, w)),
      s ? h('p', { class: 'sub' }, `匯出檔有 ${num(s.files)} 個照片影片。你有 ${num(s.guessed)} 個檔案沒有拍攝時間，其中 ${num(s.same)} 個在匯出檔裡找到相同的，${num(s.missing)} 個沒有找到${s.vague ? `，${num(s.vague)} 個因為同名而分不清日期` : ''}。`) : null,
      s?.bad ? h('p', { class: 'warnline' }, `清單裡有 ${num(s.bad)} 筆日期看不懂，已略過。例如：${s.bad_sample || '（空白）'}`) : null,
      s && !d.items.length ? h('b', {}, '沒有需要修正的日期。') : null,
      d.items.length ? fixList({ items: d.items, off, hint: '會改成 iCloud 記錄的日期。', apply: '/api/icloud/apply', done: changed }) : null,
    ].filter(Boolean));
  }
  poll();
  return { stop: () => clearTimeout(timer), el: h('div', { class: 'card' },
    h('p', { class: 'sub', style: { marginTop: 0 } }, '到 privacy.apple.com 申請 iCloud 照片的資料副本，下載後放在照片資料夾以外的地方，再選那個資料夾。ZIP 不用解壓縮，分批下載也可以先比對已經有的部分。檔案內容相同就會找到，檔名改過也沒關係。'),
    h('div', { class: 'row' }, h('div', { class: 'grow', style: { minWidth: '200px' } }, path),
      h('button', { class: 'btn', html: `${icon('folder')}瀏覽…`, onclick: async () => { const p = await pickFolder(path.value, '選擇 iCloud 匯出檔的資料夾'); if (p) path.value = p; } }), go), out) };
}

export async function datesTab(body) {
  let alive = true, cloud = null;
  const off = new Set();
  async function draw() {
    cloud?.stop();
    body.replaceChildren(h('div', { class: 'card row' }, h('div', { class: 'spinner' }), h('b', {}, '比對照片中，第一次約需一分鐘…')));
    let d;
    try { d = await get('/api/dates'); } catch (e) { body.replaceChildren(h('div', { class: 'card' }, e.message)); return; }
    if (!alive) return;
    cloud = icloudCard(() => alive, draw);
    body.replaceChildren(
      ...(d.auto ? [h('div', { class: 'card row' }, h('div', { class: 'grow' }, h('h2', {}, `已自動推算 ${num(d.auto)} 個的日期`), h('p', { class: 'sub', style: { margin: 0 } },
        '從 LINE、Threads、網頁存到手機的圖片沒有拍攝時間，匯入後會變成匯入當天。程式會依同一批匯入、前後相鄰的照片，推算它原本存進手機的時間，不需要手動處理。' + (d.rough ? `其中 ${num(d.rough)} 個線索不足，只能估到大約的日期（可能差到幾週），可以在「查看」裡手動改。` : ''))),
        h('a', { class: 'btn', href: '#/tools/dates/auto' }, '查看'))] : []),
      h('div', { class: 'card' }, h('h2', {}, '為什麼日期會錯？'), h('p', { class: 'sub', style: { margin: 0 } },
        `有 ${num(d.guessed)} 個檔案裡沒有拍攝時間（常見於從 LINE、網頁儲存的照片），只能依檔名或修改時間判斷，那往往是存檔的時間。`)),
      h('div', { class: 'sec-title' }, `自動找回　${num(d.suggest.length)}`, h('i')),
      d.suggest.length ? h('div', {}, h('p', { class: 'sub' }, '照片庫裡另有同一張、而且記有拍攝時間的檔案。左邊是要修正的，右邊是找到的那一張。'),
        fixList({ items: d.suggest, off, hint: '會改成另一張相同照片裡記錄的拍攝時間。', apply: '/api/dates/apply', done: draw }))
        : h('p', { class: 'sub' }, '目前沒有可以自動找回的照片。'),
      h('div', { class: 'sec-title' }, '從 iCloud 匯出檔取回', h('i')), cloud.el,
      h('div', { class: 'sec-title' }, `整批存檔　${num(d.batches.length)}`, h('i')),
      h('p', { class: 'sub' }, '這些照片都落在同一分鐘，多半是整批存檔的時間而不是拍攝時間。點進去可以選取並指定正確日期。'),
      h('div', { class: 'cats' }, d.batches.map((b) => h('a', { class: 'cat', href: `#/tools/dates/${b.t.replace(' ', 'T')}` },
        h('span', { class: `mosaic n${Math.min(4, b.covers.length)}` }, b.covers.map((id) => h('img', { src: `/thumb/${id}`, loading: 'lazy', alt: '' }))),
        h('b', {}, day(b.t)), h('small', {}, `${num(b.count)} 個`)))));
  }
  draw();
  return () => { alive = false; cloud?.stop(); };
}

export async function dateBatchView(view, t) {
  const auto = t === 'auto', batch = auto ? '' : t.replace('T', ' ');
  const page = h('div', { class: 'page' });
  view.replaceChildren(page);
  const sel = new Set();
  let ids = [];
  const count = h('span', { class: 'sub' }), all = h('button', { class: 'btn' }), fix = h('button', { class: 'btn blue' }), back = h('button', { class: 'btn' }, '還原成檔案時間');
  page.append(frozen(h('div', { class: 'page-head' }, h('div', { class: 'row' }, h('a', { class: 'btn icon', href: '#/tools/dates', 'aria-label': '回到修正日期', html: icon('back') }),
    h('h1', {}, auto ? '自動推算的日期' : batch.replaceAll('-', '/')), count), h('div', { class: 'row' }, all, fix, auto ? back : null))));
  const grid = new MediaGrid({ host: page, scroller: view, fixed: auto ? { src: 'auto' } : { batch }, headers: auto, rail: false, onOpen: (i) => openViewer(grid, i),
    empty: { title: '這一批都處理完了', text: '<a href="#/tools/dates">回到修正日期</a>' } });
  const paint = () => {
    const full = ids.length && sel.size === ids.length;
    count.textContent = `共 ${num(ids.length)} 個，點照片來選取`;
    all.textContent = full ? '取消全選' : '全選'; all.disabled = !ids.length;
    fix.textContent = sel.size ? `修改 ${num(sel.size)} 個的日期` : '修改日期'; fix.disabled = back.disabled = !sel.size;
  };
  const load = async () => { ids = (await get('/api/media/ids', grid.params())).ids.map((x) => x[0]); sel.clear(); grid.setSelecting(sel, paint); paint(); await grid.reload(true); };
  all.onclick = () => { if (sel.size === ids.length) sel.clear(); else ids.forEach((i) => sel.add(i)); grid.paintSelection(); paint(); };
  back.onclick = async () => {
    try { const r = await post('/api/dates/reset', { ids: [...sel] }); toast(`已還原 ${num(r.count)} 個，之後不會再自動推算`, 'ok'); await load(); } catch (e) { toast(e.message, 'err'); }
  };
  fix.onclick = async () => {
    const w = await askDate(sel.size, batch);
    if (!w) return;
    try { const r = await post('/api/dates/set', { ids: [...sel], when: w }); toast(`已修改 ${num(r.count)} 個的日期`, 'ok'); await load(); } catch (e) { toast(e.message, 'err'); }
  };
  await load();
  return () => grid.destroy();
}
