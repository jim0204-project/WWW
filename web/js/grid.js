// 虛擬捲動相片格（依「年月 → 日」分組）＋ 時間 / 地點 / 人物篩選列
import { h, icon, get, fmtDay, fmtDur, fmtBytes, num, modal, isMobile, on, emit, placeName, toast, emptyBox, segmented, personCard, place, fmtMonth, fmtYear, fmtYearMonth } from './ui.js';

const PAGE = 240;
const GAP = 4;
const splitMonth = (ym) => ym.split('-').map(Number);       // '2026-12' → [2026, 12]
const HEAD_H = 36;
const MONTH_H = 54;
const DAY_PAD = 12;
// 顯示方式（記在這台裝置上）：[名稱, 縮圖邊長（窄 / 中 / 寬的畫面）]
const VIEWS = { l: ['大圖', [110, 130, 156]], m: ['中圖', [70, 92, 112]], s: ['小圖', [46, 62, 78]], list: ['列表', null] };
const LIST_H = 64;
let viewMode = localStorage.getItem('www.gridview');
if (!VIEWS[viewMode]) viewMode = 'l';

function pickView(done) {
  const dlg = modal({ title: '顯示方式', body: h('div', { class: 'viewpick' }, Object.entries(VIEWS).map(([k, [label]]) =>
    h('button', { class: `btn ${k === viewMode ? 'blue' : ''}`, html: `${icon(k === 'list' ? 'list' : 'grid')}${label}`, onclick: () => {
      viewMode = k; localStorage.setItem('www.gridview', k); emit('grid-view'); done(); dlg.close();
    } }))) });
}

export function filterParams(fixed = {}, f = {}) {
  const persons = [...(fixed.persons || []), ...(f.persons || [])];
  return {
    kind: f.kind || fixed.kind || '',
    from: f.from || '', to: f.to || '',
    persons, pmode: persons.length > 1 ? (f.pmode || 'all') : '',
    place: f.place || fixed.place || [],
    cc: f.cc || '', region: f.cc ? (f.region ?? '') : '',
    cat: fixed.cat || '', folder: f.folder || '',
    batch: fixed.batch || '', on: fixed.on || '', bbox: fixed.bbox || '', gps: fixed.gps || '', text: fixed.text || '', look: fixed.look || '', src: f.src || fixed.src || '',
  };
}

// 先把清單要來放著，等格子建立時直接使用（省下一來一回的時間）
let warmed = null;
export function warmGrid(fixed, filters = {}) {
  const params = filterParams(fixed, filters);
  warmed = { key: JSON.stringify(params), at: Date.now(), data: fetchFirst(params) };
  warmed.data.catch(() => {});
}
const fetchFirst = (params) => Promise.all([get('/api/days', params), get('/api/media', { ...params, offset: 0, limit: PAGE })]);

export const gridSkeleton = () => h('div', { class: 'gskel', 'aria-label': '載入中' }, Array.from({ length: 24 }, () => h('i')));

export class MediaGrid {
  constructor({ host, scroller, fixed = {}, filters = {}, headers = true, rail = true, monthTitle = fmtYearMonth, onOpen, onCount, empty }) {
    Object.assign(this, { scroller, fixed, filters, headers, monthTitle, onOpen, onCount, empty });
    this.days = []; this.total = 0; this.rows = []; this.months = [];
    this.pages = new Map(); this.live = new Map(); this.gen = 0;
    this.grid = h('div', { class: 'vgrid', style: { height: 'auto' } }, gridSkeleton());
    this.ready = false;
    this.rail = rail && headers ? h('div', { class: 'rail' }) : null;
    this.fab = rail && headers ? h('button', { class: 'jump-fab', onclick: () => this.jumpSheet() }) : null;
    this.el = h('div', { class: 'gridwrap' }, this.grid, this.rail);
    host.append(this.el);
    if (this.fab) host.append(this.fab);
    this._onScroll = () => { if (!this._raf) this._raf = requestAnimationFrame(() => { this._raf = 0; this.render(); }); };
    scroller.addEventListener('scroll', this._onScroll, { passive: true });
    this._ro = new ResizeObserver(() => { clearTimeout(this._rt); this._rt = setTimeout(() => this.relayout(), 80); });
    this._ro.observe(this.grid);
    this.grid.addEventListener('click', (e) => {
      const t = e.target.closest('.tile');
      if (t && this.selected) {
        e.preventDefault();
        const it = this.pages.get(Math.floor(t.dataset.i / PAGE))?.[t.dataset.i % PAGE];
        if (it) this.pick([it], !this.selected.has(it[0]));
        return;
      }
      const day = e.target.closest('.dayall');
      if (day && this.selected) { this.toggleDay(Number(day.dataset.start), Number(day.dataset.n)); return; }
      if (t && this.onOpen) { e.preventDefault(); this.onOpen(Number(t.dataset.i)); }
    });
    this._off = on('library-changed', () => this.reload(true));
    this._offView = on('grid-view', () => this.relayout(true, true));
  }

  destroy() {
    this.gen++;
    this.scroller.removeEventListener('scroll', this._onScroll);
    this._ro.disconnect(); this._off(); this._offView();
    this.el.remove(); this.fab && this.fab.remove();
  }

  // 選取模式：selected 為 Set 時，點縮圖改成勾選
  setSelecting(set, onSelect, sizes = null) {
    this.selected = set; this.onSelect = onSelect; this.sizes = sizes;
    this.grid.classList.toggle('selecting', !!set);
    this.paintSelection();
  }
  pick(items, on) {
    for (const it of items) { this.sizes?.set(it[0], it[7]); on ? this.selected.add(it[0]) : this.selected.delete(it[0]); }
    this.paintSelection(); this.onSelect?.();
  }
  paintSelection() {
    for (const t of this.grid.querySelectorAll('.tile')) t.classList.toggle('sel', !!this.selected?.has(Number(t.dataset.id)));
  }

  // 日期標題旁的「選取整天」：已經全選就改成取消
  async toggleDay(start, n) {
    const set = this.selected, gen = this.gen, items = [];
    for (let p = Math.floor(start / PAGE); p <= Math.floor((start + n - 1) / PAGE); p++) {
      const page = await this.page(p);
      items.push(...page.slice(Math.max(0, start - p * PAGE), start + n - p * PAGE));
    }
    if (this.selected !== set || gen !== this.gen) return;
    if (items.length !== n) { toast('照片還沒載入完成，請再按一次', 'err'); return; }
    this.pick(items, !items.every((it) => set.has(it[0])));
  }

  params() { return filterParams(this.fixed, this.filters); }

  async reload(keepScroll = false) {
    const gen = ++this.gen;
    const top = this.scroller.scrollTop;
    const params = this.params(), key = JSON.stringify(params);
    const early = warmed && warmed.key === key && Date.now() - warmed.at < 15000 ? warmed.data : null;
    warmed = null;
    const slow = this.ready ? setTimeout(() => this.grid.classList.add('waiting'), 250) : 0;
    let data, first;
    try { [data, first] = await (early || fetchFirst(params)); } catch (e) {
      if (gen !== this.gen) return;
      if (this.ready) toast(e.message, 'err');
      else this.grid.replaceChildren(h('div', { class: 'empty' }, h('div', { html: icon('warn') }), h('h3', {}, '照片載入失敗'), h('div', {}, e.message),
        h('button', { class: 'btn', style: { marginTop: '14px' }, onclick: () => { this.grid.replaceChildren(gridSkeleton()); this.reload(); } }, '再試一次')));
      return;
    } finally { clearTimeout(slow); if (gen === this.gen) this.grid.classList.remove('waiting'); }
    if (gen !== this.gen) return;
    if (!this.ready) { this.ready = true; this.grid.replaceChildren(); }
    this.days = data.days; this.total = data.total;
    this.pages.clear();
    this.pages.set(0, first.items);
    this.onCount && this.onCount(this.total);
    this.relayout(true);
    this.scroller.scrollTop = keepScroll ? top : Math.min(this.scroller.scrollTop, this.gridTop());
    this.render();
  }

  setFixed(fixed) { this.fixed = fixed; return this.reload(); }
  setFilters(f) { this.filters = f; return this.reload(); }

  gridTop() {
    const top = this.scroller.querySelector(':scope > .page > .frozen')?.offsetHeight || 0;     // 被凍結的標題列蓋住的高度
    return this.grid.getBoundingClientRect().top - this.scroller.getBoundingClientRect().top + this.scroller.scrollTop - top;
  }

  relayout(force = false, keep = false) {
    if (!this.ready) return;                              // 還沒拿到清單，不能當成「沒有照片」
    const width = this.grid.clientWidth;
    if (!width) return;
    if (!force && width === this._w) return;
    // 重新排版前記住目前最上面那一列是第幾張，排完捲回同一張
    let anchor = null;
    if ((!force || keep) && this.rows.length) {
      const y = this.scroller.scrollTop - this.gridTop();
      const r = this.rows[this.findRow(y)];
      if (r && r.t === 'r' && y > 0) anchor = r.start;
    }
    this._w = width;
    const list = viewMode === 'list', gap = viewMode === 's' ? 2 : GAP;
    const target = list ? 380 : VIEWS[viewMode][1][width < 520 ? 0 : width < 900 ? 1 : 2];
    const cols = Math.max(list ? 1 : 3, Math.floor((width + gap) / (target + gap)));
    const tile = (width - gap * (cols - 1)) / cols, tileH = list ? LIST_H : tile;
    this.cols = cols; this.tile = tile; this.tileH = tileH;
    this.grid.dataset.view = viewMode; this.grid.style.setProperty('--gap', `${gap}px`);
    const rows = []; const months = [];
    let y = 0, idx = 0, cur = null;
    const pushRows = (n) => {
      for (let i = 0; i < n; i += cols) { rows.push({ t: 'r', y, h: tileH + gap, start: idx + i, n: Math.min(cols, n - i) }); y += tileH + gap; }
      idx += n;
    };
    if (this.headers) {
      for (const [day, n] of this.days) {
        const ym = day.slice(0, 7);
        if (ym !== cur) {
          cur = ym; if (rows.length) y += 6;
          const m = { ym, y, count: 0 }; months.push(m);
          rows.push({ t: 'm', y, h: MONTH_H, m }); y += MONTH_H;
        }
        months[months.length - 1].count += n;
        rows.push({ t: 'h', y, h: HEAD_H, day, n, start: idx }); y += HEAD_H;
        pushRows(n); y += DAY_PAD;
      }
    } else pushRows(this.total);
    this.rows = rows; this.months = months; this.totalH = y;
    this.grid.style.height = `${Math.max(y, this.total ? 0 : 1)}px`;
    for (const el of this.live.values()) el.remove();
    this.live.clear();
    this.grid.querySelector('.empty')?.remove();
    if (!this.total) {
      this.grid.style.height = 'auto';
      this.grid.append(emptyBox('image', this.empty?.title || '沒有符合的照片或影片', this.empty?.text || '試著調整上方的篩選條件'));
    }
    this.buildRail();
    if (anchor != null) {
      const r = rows.find((x) => x.t === 'r' && x.start <= anchor && anchor < x.start + x.n);
      if (r) this.scroller.scrollTop = this.gridTop() + r.y;
    }
    this.render();
  }

  findRow(y) {
    const rows = this.rows;
    let lo = 0, hi = rows.length - 1, ans = rows.length;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (rows[mid].y + rows[mid].h >= y) { ans = mid; hi = mid - 1; } else lo = mid + 1;
    }
    return ans;
  }

  render() {
    if (!this.rows.length) { this.updateRail(0); return; }
    const top = this.scroller.scrollTop - this.gridTop();
    const vh = this.scroller.clientHeight;
    const from = top - 700, to = top + vh + 1000;
    const want = new Set(), need = new Set();
    for (let i = this.findRow(from); i < this.rows.length && this.rows[i].y <= to; i++) {
      want.add(i);
      const r = this.rows[i];
      if (r.t === 'r') {
        for (const p of [r.start, r.start + r.n - 1].map((x) => Math.floor(x / PAGE))) if (!Array.isArray(this.pages.get(p))) need.add(p);
      }
      if (!this.live.has(i)) this.mount(i);
    }
    for (const [i, el] of this.live) if (!want.has(i)) { el.remove(); this.live.delete(i); }
    this.updateRail(top);
    if (need.size) {
      clearTimeout(this._ft);
      this._ft = setTimeout(() => { for (const p of need) this.page(p); }, 70);   // 快速拖曳時不發一堆請求
    }
  }

  mount(i) {
    const r = this.rows[i];
    let el;
    if (r.t === 'm') {
      const [y, m] = splitMonth(r.m.ym);
      el = h('div', { class: 'vmonth', style: { top: `${r.y}px`, height: `${r.h}px` } },
        h('b', {}, this.monthTitle(y, m)), h('i'), h('span', {}, `${num(r.m.count)} 個`));
    } else if (r.t === 'h') {
      el = h('div', { class: 'vhead', style: { top: `${r.y + 8}px` } }, h('b', {}, fmtDay(r.day)), h('span', {}, r.n > 1 ? `${num(r.n)} 個` : ''),
        h('button', { class: 'dayall', dataset: { start: r.start, n: r.n } }, '選取整天'));
    } else {
      el = h('div', { class: 'vrow', style: { top: `${r.y}px`, height: `${this.tileH}px` } });
      for (let k = 0; k < r.n; k++) el.append(this.tileEl(r.start + k));
    }
    this.grid.append(el);
    this.live.set(i, el);
  }

  tileEl(i) {
    const page = this.pages.get(Math.floor(i / PAGE));
    const it = Array.isArray(page) ? page[i % PAGE] : null;
    const list = viewMode === 'list';
    const el = h('a', { class: list ? 'tile asrow' : 'tile', href: '#', dataset: { i }, style: { width: `${this.tile}px`, height: `${this.tileH}px` } });
    if (it) {
      el.dataset.id = it[0];
      if (this.selected?.has(it[0])) el.classList.add('sel');
      const img = h('img', { alt: '', decoding: 'async', draggable: 'false', src: `/thumb/${it[0]}` });
      img.addEventListener('load', () => img.classList.add('ok'), { once: true });
      el.append(img);
      if (list) el.append(h('span', { class: 'meta' }, h('b', {}, it[6] || ''), h('small', {}, [it[2].slice(0, 16).replaceAll('-', '/'), fmtBytes(it[7]), it[1] === 1 ? `影片 ${fmtDur(it[5])}` : it[3] ? `${it[3]}×${it[4]}` : ''].filter(Boolean).join('　'))));
      else if (it[1] === 1) el.append(h('span', { class: 'vid', html: `<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>${fmtDur(it[5])}` }));
    }
    return el;
  }

  page(p) {
    const cur = this.pages.get(p);
    if (cur) return Array.isArray(cur) ? Promise.resolve(cur) : cur;
    const gen = this.gen;
    const pr = get('/api/media', { ...this.params(), offset: p * PAGE, limit: PAGE }).then((d) => {
      if (gen !== this.gen) return [];
      this.pages.set(p, d.items);
      for (const [i, el] of this.live) {            // 補上已顯示列裡的縮圖
        const r = this.rows[i];
        if (r.t !== 'r' || r.start + r.n <= p * PAGE || r.start >= (p + 1) * PAGE) continue;
        el.replaceChildren(Array.from({ length: r.n }, (_, k) => this.tileEl(r.start + k)));
      }
      return d.items;
    }).catch(() => { this.pages.delete(p); return []; });
    this.pages.set(p, pr);
    return pr;
  }

  async item(i) {
    if (i < 0 || i >= this.total) return null;
    const items = await this.page(Math.floor(i / PAGE));
    return items[i % PAGE] || null;
  }

  // ---------- 年月導覽 ----------
  buildRail() {
    if (!this.rail) return;
    this.rail.replaceChildren();
    let year = null;
    for (const m of this.months) {
      const [y, mo] = splitMonth(m.ym);
      if (y !== year) { year = y; this.rail.append(h('div', { class: 'yr', onclick: () => this.jump(m) }, `${y}`)); }
      m.btn = h('button', { class: 'mo', title: `${num(m.count)} 個`, onclick: () => this.jump(m) }, fmtMonth(mo));
      this.rail.append(m.btn);
    }
    this.el.style.gridTemplateColumns = this.months.length > 1 && !isMobile() ? '' : 'minmax(0, 1fr)';
    this.rail.hidden = this.months.length <= 1;
    if (this.fab) this.fab.hidden = this.months.length <= 1;
  }

  updateRail(top) {
    if (!this.rail || !this.months.length) return;
    let cur = this.months[0];
    for (const m of this.months) { if (m.y <= top + 40) cur = m; else break; }
    if (cur !== this._cur) {
      this._cur?.btn?.classList.remove('on');
      cur.btn?.classList.add('on');
      this._cur = cur;
      if (!isMobile()) cur.btn?.scrollIntoView({ block: 'nearest' });
      const [y, mo] = splitMonth(cur.ym);
      if (this.fab) this.fab.innerHTML = `${icon('calendar')}${fmtYearMonth(y, mo)}`;
    }
  }

  jump(m) { this.scroller.scrollTop = this.gridTop() + m.y; }

  jumpSheet() {
    const body = h('div');
    let year = null, wrap = null;
    for (const m of this.months) {
      const [y, mo] = splitMonth(m.ym);
      if (y !== year) {
        year = y;
        body.append(h('div', { class: 'sec-title' }, fmtYear(y), h('i')));
        wrap = h('div', { class: 'row' }); body.append(wrap);
      }
      wrap.append(h('button', { class: `pill ${m === this._cur ? 'on c-blue' : ''}`, onclick: () => { dlg.close(); this.jump(m); } }, fmtMonth(mo), h('small', { class: 'sub', style: { color: 'inherit', opacity: .7 } }, num(m.count))));
    }
    const dlg = modal({ title: '跳到哪個月份', body });
  }
}

// ---------------------------------------------------------------- 篩選列
export function filterBar({ filters, onChange, hide = [], fixed = {} }) {
  const el = h('div', { class: 'filterbar' });
  const countEl = h('span', { class: 'count' });
  const set = (patch) => { Object.assign(filters, patch); draw(); onChange(filters); };

  function draw() {
    el.replaceChildren();
    const seg = segmented([['', '全部'], ['image', '照片'], ['video', '影片']], filters.kind || '', (kind) => set({ kind }));
    el.append(h('button', { class: 'pill viewbtn', title: '顯示方式', 'aria-label': '顯示方式：大圖、中圖、小圖或列表', html: icon(viewMode === 'list' ? 'list' : 'grid'), onclick: () => pickView(draw) }), seg);
    const pill = (key, color, ic, label, active, open, clear) => {
      if (hide.includes(key)) return;
      const p = h('button', { class: `pill c-${color} ${active ? 'on' : ''}`, onclick: open, html: icon(ic) }, h('span', {}, label));
      if (active) p.append(h('span', { class: 'x', html: icon('x'), onclick: (e) => { e.stopPropagation(); clear(); } }));
      el.append(p);
    };
    pill('date', 'blue', 'calendar', filters._date || '時間', !!(filters.from || filters.to), () => pickDate(filters, fixed, set),
      () => set({ from: '', to: '', _date: '' }));
    pill('place', 'green', 'pin', filters._place || '地點', !!(filters.cc || (filters.place || []).length), () => pickPlace(filters, fixed, set),
      () => set({ cc: '', region: '', place: [], _place: '' }));
    pill('persons', 'orange', 'users', filters._persons || '人物', !!(filters.persons || []).length, () => pickPersons(filters, set),
      () => set({ persons: [], _persons: '' }));
    pill('folder', 'blue', 'folder', filters.folder ? folderName(filters.folder) : '資料夾', !!filters.folder, () => pickFolderFilter(filters, fixed, set),
      () => set({ folder: '' }));
    el.append(countEl);
  }
  draw();
  return { el, setCount: (n) => { countEl.textContent = n == null ? '' : `共 ${num(n)} 個項目`; } };
}

// 資料夾、檔案、人的名字不翻譯（translate="no"）
const folderName = (p) => (p === '.' ? '最外層' : p.replaceAll('/', ' › '));

async function pickFolderFilter(filters, fixed, set) {
  const { folders } = await get('/api/folders', filterParams(fixed, { ...filters, folder: '' }));
  const pill = ([p, n], label) => h('button', { class: `pill ${filters.folder === p ? 'on c-blue' : ''}`, onclick: () => { dlg.close(); set({ folder: p }); } },
    label, h('small', { style: { opacity: .7 } }, num(n)));
  const top = folders.filter(([p]) => !p.includes('/'));
  const dlg = modal({
    title: '依資料夾篩選', wide: true,
    body: h('div', {}, top.map((t) => {
      const sub = folders.filter(([p]) => p.startsWith(`${t[0]}/`));
      return h('div', {}, h('div', { class: 'sec-title' }, folderName(t[0]), h('i')),
        h('div', { class: 'row' }, pill(t, sub.length ? '全部' : '查看'), sub.map((s) => pill(s, folderName(s[0].slice(t[0].length + 1))))));
    })),
    actions: [{ label: '清除', onclick: () => set({ folder: '' }) }],
  });
}

async function pickDate(filters, fixed, set) {
  const base = filterParams(fixed, { ...filters, from: '', to: '' });
  const data = await get('/api/days', base);
  const years = new Map();
  for (const [d, n] of data.days) years.set(d.slice(0, 4), (years.get(d.slice(0, 4)) || 0) + n);
  const clear = () => set({ from: '', to: '', _date: '' });
  const from = h('input', { class: 'input', type: 'date', value: filters.from || '' });
  const to = h('input', { class: 'input', type: 'date', value: filters.to || '' });
  const body = h('div', {},
    h('div', { class: 'sec-title' }, '選一個年份', h('i')),
    h('div', { class: 'row' }, [...years].map(([y, n]) => h('button', {
      class: `pill ${filters.from === `${y}-01-01` && filters.to === `${y}-12-31` ? 'on c-blue' : ''}`,
      onclick: () => { dlg.close(); set({ from: `${y}-01-01`, to: `${y}-12-31`, _date: fmtYear(y) }); },
    }, fmtYear(y), h('small', { style: { opacity: .7 } }, num(n))))),
    h('div', { class: 'sec-title' }, '或自訂日期範圍', h('i')),
    h('div', { class: 'row' }, h('div', { class: 'grow' }, from), '到', h('div', { class: 'grow' }, to)));
  const dlg = modal({
    title: '依時間篩選', body, actions: [
      { label: '清除', onclick: clear },
      { label: '套用', cls: 'blue', onclick: () => {
        if (!from.value && !to.value) { clear(); return; }
        const label = from.value && to.value ? `${from.value} ~ ${to.value}` : from.value ? `${from.value} 之後` : `${to.value} 之前`;
        set({ from: from.value, to: to.value, _date: label.replaceAll('-', '/') });
      } }],
  });
}

async function pickPersons(filters, set) {
  const data = await get('/api/persons');
  const list = data.persons.filter((p) => !p.hidden && !p.nonhuman && p.cover && (p.name || p.count >= 2));
  const sel = new Set(filters.persons || []);
  let mode = filters.pmode || 'all';
  const grid = h('div', { class: 'people' });
  const picked = h('div', { class: 'pickbar' });
  const search = h('input', { class: 'input', placeholder: '搜尋名字', type: 'search' });
  const drawGrid = () => {
    const q = search.value.trim().toLowerCase();
    grid.replaceChildren(list.filter((p) => !q || p.name.toLowerCase().includes(q)).map((p) =>
      personCard(p, () => { sel.has(p.id) ? sel.delete(p.id) : sel.add(p.id); drawGrid(); }, undefined, { class: sel.has(p.id) ? 'picked' : '', 'aria-pressed': String(sel.has(p.id)) })));
    const on = list.filter((p) => sel.has(p.id));
    picked.replaceChildren(on.length ? [h('span', {}, `已選 ${on.length} 位`), on.map((p) => h('button', { class: 'pickchip', title: '取消選取', onclick: () => { sel.delete(p.id); drawGrid(); } }, p.name || '未命名', ' ✕'))] : h('span', { class: 'sub' }, '點人物頭像來選取，可以選多位'));
    if (!grid.children.length) grid.append(h('div', { class: 'sub' }, '還沒有辨識出人物，請等人臉辨識完成。'));
  };
  search.addEventListener('input', drawGrid);
  const modeSeg = segmented([['all', '同時出現'], ['any', '任一位']], mode, (v) => { mode = v; });
  drawGrid();
  modal({
    title: '依人物篩選', wide: true,
    body: h('div', {}, h('div', { class: 'row', style: { marginBottom: '12px' } }, h('div', { class: 'grow' }, search), modeSeg), picked, grid),
    actions: [
      { label: '清除', onclick: () => set({ persons: [], _persons: '' }) },
      { label: '套用', cls: 'orange', onclick: () => {
        const ids = [...sel];
        const names = list.filter((p) => sel.has(p.id)).map((p) => p.name || '未命名');
        set({ persons: ids, pmode: mode, _persons: names.length > 2 ? `${names.slice(0, 2).join('、')} 等 ${names.length} 人` : names.join(mode === 'any' ? ' 或 ' : '、') });
      } }],
  });
}

function groupPlaces(places) {
  const countries = new Map();
  for (const p of places) {
    if (!countries.has(p.cc)) countries.set(p.cc, { cc: p.cc, name: p.country, count: 0, regions: new Map() });
    const c = countries.get(p.cc); c.count += p.count;
    const rk = p.region || '';
    if (!c.regions.has(rk)) c.regions.set(rk, { name: rk, count: 0, places: [] });
    const r = c.regions.get(rk); r.count += p.count; r.places.push(p);
  }
  return [...countries.values()].sort((a, b) => b.count - a.count);
}

export function placeListEl(places, { onCountry, onRegion, onPlace, active = {} }) {
  const el = h('div', { class: 'placelist' });
  for (const c of groupPlaces(places)) {
    el.append(h('div', { class: 'country', onclick: () => onCountry(c) }, h('span', { html: icon('globe') }), place(c.name), h('span', { class: 'badge green' }, num(c.count))));
    for (const r of [...c.regions.values()].sort((a, b) => b.count - a.count)) {
      if (r.name && r.name !== c.name) el.append(h('div', { class: 'region', onclick: () => onRegion(c, r) }, `${place(r.name)}　${num(r.count)}`));
      el.append(h('div', { class: 'cities' }, r.places.sort((a, b) => b.count - a.count).map((p) =>
        h('button', { class: `placechip ${(active.place || []).includes(p.id) ? 'on' : ''}`, onclick: () => onPlace(p, c, r) }, place(p.city || r.name || c.name), h('small', {}, num(p.count))))));
    }
  }
  if (!places.length) el.append(emptyBox('pin', '還沒有含 GPS 資訊的照片', '手機拍照時開啟定位，照片就會出現在這裡'));
  return el;
}

async function pickPlace(filters, fixed, set) {
  const data = await get('/api/places', filterParams(fixed, { ...filters, cc: '', region: '', place: [] }));
  const choose = (patch) => { dlg.close(); set({ cc: '', region: '', place: [], ...patch }); };
  const dlg = modal({
    title: '依地點篩選', wide: true,
    body: placeListEl(data.places, {
      active: filters,
      onCountry: (c) => choose({ cc: c.cc, _place: place(c.name) }),
      onRegion: (c, r) => choose({ cc: c.cc, region: r.name, _place: placeName({ country: c.name, region: r.name }) }),
      onPlace: (p) => choose({ place: [p.id], _place: placeName(p) }),
    }),
    actions: [{ label: '清除', onclick: () => set({ cc: '', region: '', place: [], _place: '' }) }],
  });
}
