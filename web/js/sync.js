// 工具 → 備份照片：每天定時把來源（A）備份到備份（B）；也可以手動比對兩邊，勾選要處理的差異
import { h, icon, get, post, num, fmtBytes, fmtStamp, toast, attempt, confirmDialog, emit, libId, progress, setRow, switchBox } from './ui.js';
import { browseBtn } from './libraries.js';

const TYPES = [
  { k: 'missing', t: '備份沒有的', c: 'var(--blue)', d: '只在來源 A 有 → 複製到備份 B' },
  { k: 'changed', t: '內容不同的', c: 'var(--orange)', d: '兩邊同一個位置、檔名相同但內容不同 → 用 A 更新 B（B 的舊檔會保留在 .www_old 資料夾）' },
  { k: 'extra', t: '只在備份有的', c: 'var(--green)', d: '只在備份 B 有 → 同步時會複製回來源 A' },
  { k: 'renamed', t: '位置或檔名不同', c: '#7C8CF8', d: '內容相同，只是放在不同資料夾或改過名 → 同步時把 B 的檔案搬移 / 改名成和 A 一樣' },
];
const PAGE = 100;
const when = (t) => fmtStamp(t, true);

export async function syncTab(body) {
  let alive = true, timer = 0, info = await get('/api/sync'), type = null, wasRunning = false, listNo = 0, timeTimer = 0;
  const sel = new Map();                       // 編號 → 大小
  const src = h('input', { class: 'input', value: info.auto.src || info.src || info.saved_src, placeholder: '例如 D:\\照片', spellcheck: 'false', 'aria-label': '來源資料夾 A' });
  const dst = h('input', { class: 'input', value: info.auto.dst || info.dst || info.saved_dst, placeholder: '例如 E:\\照片備份', spellcheck: 'false', 'aria-label': '備份資料夾 B' });
  const go = h('button', { class: 'btn blue', html: `${icon('search')}開始比對`, onclick: () => compare() });
  const out = h('div', { style: { marginTop: '14px' } }), autoBox = h('div');
  body.replaceChildren(
    h('div', { class: 'card' },
      h('h2', {}, '備份照片'),
      h('p', { class: 'sub', style: { marginTop: 0 } }, '把來源 A（含子資料夾）裡的照片影片，每天定時原封不動備份到 B。'),
      h('div', { class: 'syncpair' }, h('b', { class: 'ab a' }, 'A'), h('span', { class: 'lbl' }, '來源'), src, browseBtn(src, '選擇來源資料夾 A'),
        h('b', { class: 'ab b' }, 'B'), h('span', { class: 'lbl' }, '備份'), dst, browseBtn(dst, '選擇備份資料夾 B')),
      autoBox,
      setRow('手動比對', '列出兩邊有差異的檔案，自己勾選要處理哪些。', go)),
    out);

  const setAuto = async (body, msg) => {
    await attempt(async () => { info.auto = await post('/api/sync/auto', body); toast(msg, 'ok'); });
    drawAuto();
  };
  const runNow = (confirm = 0) => attempt(async () => { info.auto = await post(`/api/sync/auto/run?confirm=${confirm}`); wasRunning = true; poll(); });
  const lines = (t) => t.filter(Boolean).flatMap((x, i) => [i ? h('br') : null, h('span', { style: { wordBreak: 'break-all' } }, x)]).filter(Boolean);

  function drawAuto() {
    const a = info.auto, busy = a.running || info.phase !== 'idle';
    if (autoBox.contains(document.activeElement) && document.activeElement.type === 'time') return;      // 正在選時間，不要換掉
    const did = [a.copied ? `備份了 ${num(a.copied)} 個檔案` : '', a.deleted ? `刪除了 ${num(a.deleted)} 個` : ''].filter(Boolean).join('、');
    const time = h('input', { class: 'input', type: 'time', value: a.time, style: { width: '130px' }, 'aria-label': '每天備份的時間',
      onchange: () => { clearTimeout(timeTimer); timeTimer = setTimeout(() => {                 // 手機轉盤與鍵盤每動一下都會觸發，停下來才儲存
        if (time.value && time.value !== info.auto.time) setAuto({ enabled: true, src: a.src, dst: a.dst, time: time.value }, `改成每天 ${time.value} 備份`); }, 1000); } });
    autoBox.replaceChildren(...[
      setRow('定時備份', lines(['A 新增、更動、搬移、刪除的檔案，B 都會照做，兩邊保持一樣。刪除的會移到資源回收筒，放不下的改放到 B 的 .www_old 資料夾。',
        a.on && (a.src !== src.value || a.dst !== dst.value) ? `目前備份的是：${a.src} → ${a.dst}（要換成上面的資料夾，請關閉再打開）` : '']),
        switchBox(a.on, async (on) => {
          await setAuto({ enabled: on, src: src.value, dst: dst.value, time: a.time }, on ? '已打開定時備份，先備份一次' : '已關閉定時備份');
          if (on && info.auto.on) runNow();
        }, '定時備份')),
      a.on ? setRow('每天備份的時間', '電腦當時沒開，開機後會補做。', time) : null,
      a.on ? setRow('上次備份', a.at ? `${when(a.at)}　${did || (a.note || a.hold ? '沒有完成' : '沒有新的變動')}${a.note ? `（${a.note}）` : ''}` : '還沒有備份過',
        h('button', { class: 'btn', disabled: busy, onclick: () => runNow() }, '立即備份')) : null,
      a.hold ? h('div', { class: 'row' }, h('span', { class: 'badge orange' }, '等你確認'), h('span', { class: 'grow' }, `A 一次更動或少了 ${num(a.hold)} 個檔案，B 的那些還沒有跟著改。`),
        h('button', { class: 'btn danger', disabled: busy, onclick: async () => {
          if (await confirmDialog(`B 也照做這 ${num(a.hold)} 個檔案的變動？`, '刪除的會移到資源回收筒，更新前的舊檔會保留在 .www_old 資料夾。\n如果不是你改的，請先檢查 A 資料夾。', { ok: '照做', cls: 'danger' })) runNow(1);
        } }, '照做')) : null].filter(Boolean));
  }

  const compare = () => attempt(async () => {
    await post('/api/sync/compare', { src: src.value, dst: dst.value });
    sel.clear(); type = null;
    poll();
  });

  async function poll() {
    clearTimeout(timer);
    if (!alive) return;
    try { info = await get('/api/sync'); } catch { timer = setTimeout(poll, 2000); return; }
    if (!alive) return;
    drawAuto();
    const running = info.phase !== 'idle' || info.auto.running;
    go.disabled = running;
    if (running) { drawProgress(); timer = setTimeout(poll, 700); }
    else {
      if (wasRunning && info.summary) { sel.clear(); emit('library-changed'); emit('status-refresh'); }
      drawResult();
    }
    wasRunning = running;
  }

  function drawProgress() {
    const copy = info.phase === 'copy';
    const pct = copy && info.bytes_total ? info.bytes / info.bytes_total : info.total ? info.done / info.total : 0;
    out.replaceChildren(h('div', { class: 'card' }, h('h2', {}, copy ? '備份中…' : '比對中…'),
      h('p', {}, copy ? `${num(info.done)} / ${num(info.total)} 個檔案　${fmtBytes(info.bytes)} / ${fmtBytes(info.bytes_total)}`
        : `${info.message}　${num(info.done)}${info.total ? ` / ${num(info.total)}` : ' 個檔案'}`),
      progress(Math.min(100, pct * 100)),
      h('p', { class: 'sub' }, '可以離開這個頁面，作業會在電腦上繼續進行。'),
      h('button', { class: 'btn', onclick: () => post('/api/sync/cancel').then(() => toast('取消中…')) }, '取消')));
  }

  function drawResult() {
    const cards = [];
    if (info.error === '已取消') cards.push(h('div', { class: 'card' }, h('span', { class: 'badge red' }, '已取消'), info.summary ? ' 已完成的檔案會保留，其餘可以再備份一次。' : ' 比對沒有完成，請重新開始。'));
    else if (info.error) cards.push(h('div', { class: 'card' }, h('span', { class: 'badge red' }, '注意'), ` ${info.error}`));
    if (info.summary) {
      const s = info.summary;
      cards.push(h('div', { class: 'card' }, h('h2', {}, '備份結果'), h('p', {}, `完成 ${num(s.ok)} 個檔案${s.failed ? `，${num(s.failed)} 個失敗（原因列在下方清單）` : ''}。`),
        s.archived ? h('p', { class: 'sub' }, `被更新的 ${num(s.archived)} 個舊檔保留在：${s.archive_dir}`) : null));
    }
    if (!info.compared_at) { out.replaceChildren(cards); return; }
    const c = info.counts, total = TYPES.reduce((a, t) => a + c[t.k].n, 0), main = c.missing.n + c.changed.n;
    if (!type || !c[type].n) type = TYPES.find((t) => c[t.k].n)?.k || 'missing';
    const list = h('div'), bar = h('div', { class: 'stickybar' });
    cards.push(h('div', { class: 'card' },
      h('h2', {}, total ? `有 ${num(total)} 個差異` : '兩邊一致，沒有差異'),
      h('p', { class: 'sub', style: { marginTop: 0 } }, `${num(info.same)} 個檔案兩邊相同　·　比對時間 ${when(info.compared_at)}`),
      info.warning_count ? h('details', { class: 'sub' }, h('summary', {}, `${num(info.warning_count)} 個檔案或資料夾無法讀取或已略過`), info.warnings.map((w) => h('div', { style: { wordBreak: 'break-all' } }, w))) : null,
      total ? h('div', { class: 'difftabs' }, TYPES.map((t) => h('button', { class: t.k === type ? 'on' : '', style: { '--c': t.c }, disabled: !c[t.k].n, onclick: () => { type = t.k; drawResult(); } },
        h('b', {}, num(c[t.k].n)), h('span', {}, t.t), h('small', {}, fmtBytes(c[t.k].bytes))))) : null,
      main ? h('div', { class: 'row' }, h('button', { class: 'btn blue', html: `${icon('sync')}全部同步到備份（${num(main)} 個）`, onclick: () => runAll(c) }),
        h('span', { class: 'sub' }, '包含「備份沒有的」與「內容不同的」；其他兩類請自行勾選。')) : null));
    if (total) cards.push(h('div', { class: 'card' }, h('p', { class: 'sub', style: { marginTop: 0 } }, TYPES.find((t) => t.k === type).d), list, bar));
    out.replaceChildren(cards);
    if (total) loadList(list, bar);
  }

  async function loadList(list, bar) {
    const no = ++listNo, t = type, job = info.job;
    const all = h('input', { type: 'checkbox', class: 'check', 'aria-label': '全選這一類' });
    let ids = [];
    try { ids = (await get('/api/sync/items', { type: t, ids: 1 })).ids; } catch (e) { toast(e.message, 'err'); return; }
    const rows = h('div'), more = h('button', { class: 'btn', style: { marginTop: '10px' }, hidden: true, onclick: () => load() }, '顯示更多');
    const boxes = new Map();
    let shown = 0;
    const refresh = () => {
      const n = ids.filter(([i]) => sel.has(i)).length;
      all.checked = n > 0 && n === ids.length; all.indeterminate = n > 0 && n < ids.length;
      for (const [i, b] of boxes) b.checked = sel.has(i);
      let bytes = 0; for (const v of sel.values()) bytes += v;
      bar.hidden = !sel.size;
      bar.replaceChildren(h('b', { class: 'grow' }, `已勾選 ${num(sel.size)} 個（${fmtBytes(bytes)}）`),
        h('button', { class: 'btn', onclick: () => { sel.clear(); refresh(); } }, '取消勾選'),
        h('button', { class: 'btn blue', html: `${icon('sync')}同步勾選的檔案`, onclick: runSelected }));
    };
    all.onchange = () => { for (const [i, s] of ids) all.checked ? sel.set(i, s) : sel.delete(i); refresh(); };
    const row = (it) => {
      const b = h('input', { type: 'checkbox', class: 'check', 'aria-label': it.path, onchange: () => { b.checked ? sel.set(it.n, it.size) : sel.delete(it.n); refresh(); } });
      boxes.set(it.n, b);
      const th = it.kind === 0
        ? h('img', { class: 'th', loading: 'lazy', alt: '', src: `/api/sync/thumb/${it.n}?job=${job}${libId ? `&lib=${libId}` : ''}`, onerror: (e) => { e.target.style.visibility = 'hidden'; } })
        : h('span', { class: 'th vid', html: icon('video') });
      return h('label', { class: 'syncrow' }, b, th, h('span', { class: 'grow' },
        h('b', { translate: 'no' }, it.path),
        t === 'changed' ? h('small', {}, `A：${fmtBytes(it.size)}・${when(it.mtime)}　B：${fmtBytes(it.dst_size)}・${when(it.dst_mtime)}`)
          : t === 'renamed' ? h('small', {}, `B 目前：${it.dst_path}`)
            : h('small', {}, `${fmtBytes(it.size)}・${when(it.mtime)}`),
        it.dst_newer ? h('span', { class: 'badge orange' }, 'B 的比較新，請確認') : null,
        it.err ? h('span', { class: 'badge red err' }, `未完成：${it.err}`) : null));
    };
    async function load() {
      more.disabled = true;
      await attempt(async () => {
        const d = await get('/api/sync/items', { type: t, offset: shown, limit: PAGE });
        if (!alive || no !== listNo) return;
        rows.append(d.items.map(row));
        shown += d.items.length;
        more.hidden = shown >= d.total;
        more.textContent = `顯示更多（還有 ${num(d.total - shown)} 個）`;
        refresh();
      });
      more.disabled = false;
    }
    if (!alive || no !== listNo) return;
    list.replaceChildren(h('label', { class: 'syncrow head' }, all, h('b', {}, `全選這一類（${num(ids.length)} 個）`)), rows, more);
    await load();
  }

  async function start(payload) {
    if (await attempt(() => post('/api/sync/run', { job: info.job, ...payload }))) wasRunning = true;
    poll();
  }
  async function runAll(c) {
    const text = [`來源 A：${info.src}`, `備份 B：${info.dst}`, '',
      c.missing.n ? `・複製 ${num(c.missing.n)} 個備份沒有的檔案（${fmtBytes(c.missing.bytes)}）` : '',
      c.changed.n ? `・更新 ${num(c.changed.n)} 個內容不同的檔案，B 的舊檔會先保留在 .www_old` : '',
      c.changed.newer ? `・注意：其中 ${num(c.changed.newer)} 個是 B 的比較新` : '', '', '不會刪除任何檔案。'].filter((x, i) => x || i === 2).join('\n');
    if (await confirmDialog('全部同步到備份？', text, { ok: '開始同步', cls: 'blue' })) start({ types: ['missing', 'changed'] });
  }
  async function runSelected() {
    const ids = [...sel.keys()], n = {};
    for (const t of TYPES) n[t.k] = 0;
    await Promise.all(TYPES.map(async (t) => { if (info.counts[t.k].n) n[t.k] = (await get('/api/sync/items', { type: t.k, ids: 1 })).ids.filter(([i]) => sel.has(i)).length; }));
    const text = [n.missing ? `・複製 ${num(n.missing)} 個到備份 B` : '', n.changed ? `・用 A 更新 B 的 ${num(n.changed)} 個檔案（B 的舊檔保留在 .www_old）` : '',
      n.extra ? `・從 B 複製 ${num(n.extra)} 個回來源 A` : '', n.renamed ? `・在 B 搬移 / 改名 ${num(n.renamed)} 個，和 A 一致` : ''].filter(Boolean).join('\n');
    if (await confirmDialog(`同步勾選的 ${num(ids.length)} 個檔案？`, `${text}\n\n不會刪除任何檔案。`, { ok: '開始同步', cls: 'blue' })) start({ ids });
  }

  poll();
  return () => { alive = false; clearTimeout(timer); };
}
