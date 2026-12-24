// 工具：整理資料夾（年 / 月 + 改名）、重複項目、大檔案
import { h, icon, get, post, num, fmtBytes, fmtDur, fmtDateTime, toast, confirmDialog, emit, frozen } from './ui.js';
import { openViewer, staticSource } from './viewer.js';
import { syncTab } from './sync.js';
import { datesTab, dateBatchView } from './dates.js';

const toItem = (it) => [it.id, it.kind, it.taken_at, it.w, it.h, it.dur];

export async function toolsView(view, sub) {
  if (sub?.startsWith('dates/')) return dateBatchView(view, decodeURIComponent(sub.slice(6)));
  const tab = ['organize', 'dates', 'dupes', 'large', 'sync'].includes(sub) ? sub : 'organize';
  const body = h('div');
  const page = h('div', { class: 'page' },
    frozen(h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, h('span', { class: 'dot' }), '工具'), h('p', {}, '整理資料夾結構、清掉重複與佔空間的檔案、同步備份。'))),
    h('div', { class: 'tabs' }, [['organize', '整理資料夾', 'sort', 'var(--blue)'], ['dates', '修正日期', 'calendar', 'var(--blue)'], ['dupes', '重複項目', 'dup', 'var(--orange)'], ['large', '大檔案', 'big', 'var(--green)'], ['sync', '同步備份', 'sync', 'var(--navy)']]
      .map(([k, t, ic, c]) => h('a', { class: `tab ${tab === k ? 'on' : ''}`, style: { '--c': c }, href: `#/tools/${k}`, html: `${icon(ic)}${t}` })))),
    body);
  view.replaceChildren(page);
  const tabs = page.querySelector('.tabs'), cur = tabs.querySelector('.on');
  tabs.scrollLeft = cur.offsetLeft + cur.offsetWidth - tabs.clientWidth - tabs.offsetLeft;
  if (tab === 'organize') return organizeTab(body);
  if (tab === 'dates') return datesTab(body);
  if (tab === 'dupes') return dupesTab(body, view);
  if (tab === 'sync') return syncTab(body);
  return largeTab(body);
}

// ---------------------------------------------------------------- 整理資料夾
async function organizeTab(body) {
  let alive = true, timer = 0, includeEstimated = true;
  const out = h('div');
  const chk = h('input', { type: 'checkbox', class: 'check', checked: true, onchange: () => { includeEstimated = chk.checked; out.replaceChildren(); } });
  const st0 = await get('/api/status');
  body.replaceChildren(
    h('div', { class: 'card' },
      h('h2', {}, '依拍攝時間整理資料夾'),
      h('p', { class: 'sub', style: { marginTop: 0 } }, `把「${st0.photo_dir || '（尚未設定）'}」裡所有照片影片搬到「年 / 月」資料夾，並以拍攝時間重新命名為「年_月_日_時_分」。`),
      h('div', { class: 'tree', html:
`<b>2026</b>
 ├─ <b>11</b>
 │   └─ 2026_11_03_09_15.jpg
 └─ <b>12</b>
     ├─ 2026_12_22_22_43.jpg          ← 這一分鐘只有一個檔案
     ├─ 2026_12_24_19_05_01.jpg       ← 同一分鐘有多個檔案時加上 _01、_02 …
     ├─ 2026_12_24_19_05_02.mov
     └─ 2026_12_24_19_05_03.heic` }),
      h('ul', { class: 'sub', style: { margin: '12px 0 0', paddingLeft: '20px' } },
        h('li', {}, '只會「搬移與改名」，不會刪除、也不會覆蓋任何檔案。'),
        h('li', {}, '人物命名、縮圖等資料會跟著檔案走，不需要重新辨識。'),
        h('li', {}, '整理後如果不滿意，可以按「復原上次整理」把所有檔案搬回原位。'),
        h('li', {}, '非照片影片的檔案（文件等）不會被移動；搬空的資料夾會自動移除。')),
      h('label', { class: 'row', style: { marginTop: '14px', cursor: 'pointer' } }, chk,
        h('span', {}, '沒有拍攝時間資訊的檔案，也用「檔案修改時間」一起整理', st0.counts.undated ? h('span', { class: 'badge orange', style: { marginLeft: '8px' } }, `${num(st0.counts.undated)} 個`) : null)),
      h('div', { class: 'row', style: { marginTop: '14px' } },
        h('button', { class: 'btn blue', onclick: () => preview(), html: `${icon('eye')}預覽整理結果` }),
        h('button', { class: 'btn', id: 'undo-btn', onclick: () => undo(), html: `${icon('undo')}復原上次整理`, hidden: true }))),
    out);
  const undoBtn = body.querySelector('#undo-btn');

  async function preview() {
    out.replaceChildren(h('div', { class: 'card row' }, h('div', { class: 'spinner' }), '計算中…'));
    try {
      const p = await post('/api/organize/preview', { include_estimated: includeEstimated });
      if (!alive) return;
      const card = h('div', { class: 'card' },
        h('h2', {}, '預覽'),
        h('div', { class: 'stats' },
          h('div', { class: 'stat' }, h('b', { style: { color: 'var(--blue)' } }, num(p.to_move)), h('span', {}, '個檔案會被搬移 / 改名')),
          h('div', { class: 'stat' }, h('b', {}, num(p.unchanged)), h('span', {}, '個已在正確位置')),
          h('div', { class: 'stat' }, h('b', { style: { color: 'var(--orange)' } }, num(p.estimated)), h('span', {}, '個使用檔案修改時間')),
          p.skipped ? h('div', { class: 'stat' }, h('b', {}, num(p.skipped)), h('span', {}, '個略過不動')) : null,
          h('div', { class: 'stat' }, h('b', { style: { color: 'var(--green)' } }, num(p.by_year.length)), h('span', {}, `個年份（${p.by_year.length ? `${p.by_year[p.by_year.length - 1][0]}–${p.by_year[0][0]}` : '-'}）`))));
      if (p.to_move) {
        card.append(
          h('div', { class: 'scrollbox' }, h('table', { class: 'tbl' },
            h('thead', {}, h('tr', {}, h('th', {}, '目前位置'), h('th', {}, '整理後'))),
            h('tbody', {}, p.samples.map((m) => h('tr', {}, h('td', {}, m.old), h('td', { class: 'new' }, m.new)))))),
          p.to_move > p.samples.length ? h('p', { class: 'sub' }, `以上顯示前 ${p.samples.length} 筆，其餘 ${num(p.to_move - p.samples.length)} 筆規則相同。`) : null,
          h('div', { class: 'row', style: { marginTop: '14px' } },
            h('button', { class: 'btn blue', onclick: () => apply(p.to_move), html: `${icon('check')}開始整理 ${num(p.to_move)} 個檔案` })));
      } else card.append(h('p', {}, '所有檔案都已經整理好了，不需要搬移。'));
      out.replaceChildren(card);
    } catch (e) { out.replaceChildren(h('div', { class: 'card' }, h('span', { class: 'badge red' }, '無法預覽'), ` ${e.message}`)); }
  }

  async function apply(n) {
    if (!await confirmDialog('開始整理資料夾？', `將搬移並重新命名 ${num(n)} 個檔案。\n整理期間請不要手動搬動這個資料夾裡的檔案。\n完成後隨時可以按「復原上次整理」還原。`, { ok: '開始整理', cls: 'blue' })) return;
    try { await post('/api/organize/apply', { include_estimated: includeEstimated }); poll(); } catch (e) { toast(e.message, 'err'); }
  }
  async function undo() {
    if (!await confirmDialog('復原上次整理？', '會把上一次整理搬移的檔案全部搬回原本的位置與檔名。', { ok: '復原', cls: 'orange' })) return;
    try { await post('/api/organize/undo'); poll(); } catch (e) { toast(e.message, 'err'); }
  }

  async function poll() {
    clearTimeout(timer);
    if (!alive) return;
    let s;
    try { s = await get('/api/organize/status'); } catch { timer = setTimeout(poll, 1500); return; }
    if (!alive) return;
    undoBtn.hidden = !s.last_batch || s.running;
    if (s.last_batch && !s.running) undoBtn.title = `上次整理：${new Date(s.last_batch.ts * 1000).toLocaleString('zh-TW')}，共 ${s.last_batch.count} 個檔案`;
    if (s.running) {
      const pct = s.total ? s.done / s.total : 0;
      out.replaceChildren(h('div', { class: 'card' }, h('h2', {}, s.action === 'undo' ? '復原中…' : '整理中…'),
        h('p', {}, `${num(s.done)} / ${num(s.total)}`), h('div', { class: 'bar light' }, h('i', { style: { width: `${pct * 100}%` } }))));
      timer = setTimeout(poll, 600);
    } else if (s.finished_at && s.summary && poll.wasRunning) {
      const sm = s.summary;
      out.replaceChildren(h('div', { class: 'card' },
        h('h2', {}, s.action === 'undo' ? '已復原' : '整理完成'),
        h('p', {}, s.action === 'undo' ? `已把 ${num(sm.restored)} 個檔案搬回原位。` : `已搬移 / 改名 ${num(sm.moved)} 個檔案${sm.removed_dirs ? `，並移除 ${num(sm.removed_dirs)} 個空資料夾` : ''}。`),
        s.errors.length ? h('div', {}, h('span', { class: 'badge red' }, `${s.errors.length} 個未處理`), h('div', { class: 'scrollbox', style: { marginTop: '8px', padding: '8px 10px', fontSize: '13px' } }, s.errors.map((e) => h('div', {}, e)))) : null));
      emit('library-changed'); emit('status-refresh');
    }
    poll.wasRunning = s.running;
  }
  poll.wasRunning = false;
  poll();
  return () => { alive = false; clearTimeout(timer); };
}

// ---------------------------------------------------------------- 重複項目
async function dupesTab(body, view) {
  let alive = true, mode = 'exact';
  const sel = new Set();
  const out = h('div');
  const seg = h('div', { class: 'seg' });
  const drawSeg = () => seg.replaceChildren(...[['exact', '完全相同'], ['similar', '畫面相似']].map(([v, t]) =>
    h('button', { class: mode === v ? 'on' : '', onclick: () => { mode = v; sel.clear(); drawSeg(); load(); } }, t)));
  drawSeg();
  body.replaceChildren(h('div', { class: 'row', style: { marginBottom: '12px' } }, seg,
    h('span', { class: 'sub grow' }, '「完全相同」是內容一模一樣的檔案；「畫面相似」是同一張照片的縮小、轉存或重新壓縮版本。')), out);

  async function load() {
    out.replaceChildren(h('div', { class: 'card row' }, h('div', { class: 'spinner' }), '比對中…'));
    let d;
    try { d = await get('/api/dupes', { mode }); } catch (e) { out.replaceChildren(h('div', { class: 'card' }, e.message)); return; }
    if (!alive) return;
    const bar = h('div', { class: 'stickybar' });
    const drawBar = () => {
      let bytes = 0;
      for (const g of d.groups) for (const it of g.items) if (sel.has(it.id)) bytes += it.size;
      bar.replaceChildren(
        h('button', { class: 'btn sm', onclick: () => { for (const g of d.groups) for (const it of g.items) it.id === g.keep ? sel.delete(it.id) : sel.add(it.id); drawGroups(); } }, '每組只留一個（自動勾選）'),
        h('button', { class: 'btn sm ghost', onclick: () => { sel.clear(); drawGroups(); } }, '全部取消'),
        h('span', { class: 'grow' }),
        h('b', {}, sel.size ? `已勾選 ${num(sel.size)} 個，可釋放 ${fmtBytes(bytes)}` : '尚未勾選'),
        h('button', { class: 'btn danger', disabled: !sel.size, onclick: () => removeSelected(sel, load), html: `${icon('trash')}移到資源回收筒` }));
    };
    const list = h('div');
    const drawGroups = () => {
      list.replaceChildren(...d.groups.map((g, gi) => h('div', { class: 'dgroup' },
        h('header', {}, h('b', {}, `第 ${gi + 1} 組`), `${g.items.length} 個檔案`, h('span', { class: 'badge orange' }, `多佔 ${fmtBytes(g.waste)}`)),
        h('div', { class: 'ditems' }, g.items.map((it, k) => {
          const on = sel.has(it.id);
          const cb = h('input', { type: 'checkbox', class: 'check', checked: on, style: { accentColor: 'var(--red)' }, onchange: () => { cb.checked ? sel.add(it.id) : sel.delete(it.id); drawGroups(); } });
          return h('div', { class: `ditem ${on ? 'del' : it.id === g.keep ? 'keep' : ''}` },
            h('div', { class: 'th', style: { backgroundImage: `url(/thumb/${it.id})` }, onclick: () => openViewer(staticSource(g.items.map(toItem)), k, { onDeleted: load }) },
              h('span', { class: `badge tag ${on ? 'red' : it.id === g.keep ? 'green' : 'gray'}` }, on ? '將刪除' : it.id === g.keep ? '建議保留' : '保留')),
            h('div', { class: 'meta' }, h('b', { title: it.name }, it.name), h('div', { class: 'path', title: it.path }, it.path),
              h('div', {}, `${fmtBytes(it.size)}${it.w ? `　${it.w}×${it.h}` : ''}${it.kind === 1 ? `　${fmtDur(it.dur)}` : ''}`), h('div', { class: 'sub' }, fmtDateTime(it.taken_at))),
            h('label', {}, cb, '刪除這個'));
        })))));
      drawBar();
    };
    out.replaceChildren(
      h('div', { class: 'stats' },
        h('div', { class: 'stat' }, h('b', { style: { color: 'var(--orange)' } }, num(d.total_groups)), h('span', {}, '組重複')),
        h('div', { class: 'stat' }, h('b', {}, fmtBytes(d.waste)), h('span', {}, '可釋放的空間'))),
      (d.hashing || d.unprocessed) ? h('p', { class: 'sub' }, `還有 ${num(d.hashing + d.unprocessed)} 個檔案正在背景比對，結果會陸續增加。`) : null,
      d.groups.length ? list : h('div', { class: 'empty', html: `${icon('check')}<h3>沒有找到${mode === 'exact' ? '完全相同' : '畫面相似'}的項目</h3>` }),
      d.total_groups > d.groups.length ? h('p', { class: 'sub' }, `先顯示佔用空間最多的 ${d.groups.length} 組，處理完再重新整理就會看到其餘的。`) : null,
      d.groups.length ? bar : null);
    if (d.groups.length) drawGroups();
  }
  await load();
  return () => { alive = false; };
}

async function removeSelected(sel, reload) {
  if (!sel.size) return;
  if (!await confirmDialog('移到資源回收筒？', `將把勾選的 ${num(sel.size)} 個檔案移到 Windows 資源回收筒。\n之後若後悔，可以到回收筒還原。`, { ok: '移到回收筒', cls: 'danger' })) return;
  try {
    const r = await post('/api/delete', { ids: [...sel] });
    sel.clear();
    toast(`已移除 ${num(r.deleted.length)} 個檔案，釋放 ${fmtBytes(r.freed)}${r.failed.length ? `（${r.failed.length} 個失敗）` : ''}`, r.failed.length ? 'err' : 'ok');
    emit('library-changed'); emit('status-refresh');
    reload();
  } catch (e) { toast(e.message, 'err'); }
}

// ---------------------------------------------------------------- 大檔案
async function largeTab(body) {
  let alive = true, kind = '', items = [], total = 0, totalSize = 0;
  const sel = new Set();
  const out = h('div');
  const seg = h('div', { class: 'seg' });
  const drawSeg = () => seg.replaceChildren(...[['', '全部'], ['video', '影片'], ['image', '照片']].map(([v, t]) =>
    h('button', { class: kind === v ? 'on' : '', onclick: () => { kind = v; items = []; sel.clear(); drawSeg(); load(); } }, t)));
  drawSeg();
  body.replaceChildren(h('div', { class: 'row', style: { marginBottom: '12px' } }, seg, h('span', { class: 'sub grow' }, '依檔案大小由大到小排列，勾選不想留的檔案後移到資源回收筒。')), out);

  async function load(more = false) {
    try {
      const d = await get('/api/large', { kind, offset: more ? items.length : 0, limit: 100 });
      if (!alive) return;
      items = more ? items.concat(d.items) : d.items; total = d.total; totalSize = d.total_size;
      draw();
    } catch (e) { toast(e.message, 'err'); }
  }
  function draw() {
    const max = items.length ? items[0].size : 1;
    let bytes = 0;
    for (const it of items) if (sel.has(it.id)) bytes += it.size;
    const rows = items.map((it, k) => {
      const cb = h('input', { type: 'checkbox', class: 'check', checked: sel.has(it.id), style: { accentColor: 'var(--red)' }, onchange: () => { cb.checked ? sel.add(it.id) : sel.delete(it.id); draw(); } });
      return h('div', { class: 'lrow' }, cb,
        h('div', { class: 'th', style: { backgroundImage: `url(/thumb/${it.id})` }, onclick: () => openViewer(staticSource(items.map(toItem)), k, { onDeleted: () => load() }) }),
        h('div', { style: { minWidth: 0 } }, h('b', { title: it.path }, it.name), h('small', {}, it.path),
          h('small', {}, `${fmtDateTime(it.taken_at)}${it.w ? `　${it.w}×${it.h}` : ''}${it.kind === 1 ? `　${fmtDur(it.dur)}` : ''}`)),
        h('div', { class: 'sz' }, fmtBytes(it.size), h('i', { style: { width: `${Math.max(4, it.size / max * 84)}px` } })));
    });
    out.replaceChildren(
      h('div', { class: 'stats' },
        h('div', { class: 'stat' }, h('b', {}, num(total)), h('span', {}, '個檔案')),
        h('div', { class: 'stat' }, h('b', { style: { color: 'var(--green)' } }, fmtBytes(totalSize)), h('span', {}, '總共佔用'))),
      items.length ? h('div', { class: 'card', style: { padding: '6px 8px' } }, rows) : h('div', { class: 'empty', html: `${icon('big')}<h3>沒有檔案</h3>` }),
      items.length < total ? h('div', { style: { textAlign: 'center', margin: '14px 0' } }, h('button', { class: 'btn', onclick: () => load(true) }, `再載入 100 個（還有 ${num(total - items.length)} 個）`)) : null,
      h('div', { class: 'stickybar' }, h('b', { class: 'grow' }, sel.size ? `已勾選 ${num(sel.size)} 個，可釋放 ${fmtBytes(bytes)}` : '勾選想刪除的檔案'),
        sel.size ? h('button', { class: 'btn sm ghost', onclick: () => { sel.clear(); draw(); } }, '取消勾選') : null,
        h('button', { class: 'btn danger', disabled: !sel.size, onclick: () => removeSelected(sel, () => { items = []; load(); }), html: `${icon('trash')}移到資源回收筒` })));
  }
  await load();
  return () => { alive = false; };
}
