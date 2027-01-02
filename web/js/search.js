// 搜尋：圖片裡的文字（帳號、金額、姓名…）和照片內容（狗、白色汽車…）
import { h, icon, get, num, en, frozen, toast } from './ui.js';
import { MediaGrid, filterBar, filterParams } from './grid.js';
import { openViewer } from './viewer.js';
import { selectMode } from './select.js';

/** 「時間」頁上方的搜尋框（手機用頂端列那一個） */
export const searchBox = () => h('a', { class: 'searchbox', href: '#/search', 'aria-label': '搜尋', html: icon('search') }, h('span', {}, '搜尋帳號、文字、狗、汽車…'));

const TRY = en ? ['transfer', 'invoice', 'dog', 'white car', 'birthday cake', 'sunset'] : ['轉帳', '發票', '狗', '白色汽車', '生日蛋糕', '夕陽'];

export async function searchView(view, params) {
  let q = (params.q || '').trim(), tab = params.in === 'look' || params.in === 'text' ? params.in : '', info = null, no = 0, timer = 0, typing = 0, alive = true;
  const filters = {};
  const top = document.getElementById('topsearch-q'), off = new AbortController();      // 手機頂端列的搜尋框
  const input = h('input', { class: 'input', type: 'search', value: q, placeholder: '帳號、文字、狗、白色汽車…', enterkeyhint: 'search', autocomplete: 'off', 'aria-label': '搜尋' });
  const selBtn = h('button', { class: 'btn' }), selBar = h('div', { class: 'stickybar' });
  const tabs = h('div', { class: 'tabs searchtabs' }), note = h('p', { class: 'sub searchnote' }), start = h('div');
  const bar = filterBar({ filters, onChange: () => { picking.stop(); run(false); } });
  const row = h('div', { class: 'row searchrow' }, tabs, selBtn);
  const page = h('div', { class: 'page' }, frozen(
    h('form', { class: 'searchbar', onsubmit: (e) => { e.preventDefault(); input.blur(); go(input.value); } },
      h('a', { class: 'btn icon', href: '#/when', 'aria-label': '返回', html: icon('back') }), input),
    row, bar.el), note, start);
  view.replaceChildren(page);
  const grid = new MediaGrid({
    host: page, scroller: view, filters, onCount: (n) => bar.setCount(n), onOpen: (i) => openViewer(grid, i),
    empty: { title: '找不到符合的照片', text: '換個說法，或試試另一種搜尋' },
  });
  page.append(selBar);
  const picking = selectMode({ grid, button: selBtn, bar: selBar });

  function go(text) {
    clearTimeout(typing);
    for (const i of [input, top]) if (i.value !== text) i.value = text;
    if (text.trim() === q) return;
    q = text.trim(); tab = '';
    picking.stop(); run(true);
  }
  for (const i of [input, top]) {
    const later = () => { clearTimeout(typing); typing = setTimeout(() => go(i.value), 600); };
    i.addEventListener('input', (e) => { clearTimeout(typing); if (!e.isComposing) later(); }, { signal: off.signal });
    i.addEventListener('compositionend', later, { signal: off.signal });
  }
  top.form.addEventListener('submit', () => go(top.value), { signal: off.signal });
  document.body.classList.add('searching');

  function draw() {
    const on = !!q && !!info;
    row.hidden = bar.el.hidden = grid.el.hidden = !on;
    if (grid.fab) grid.fab.style.display = on ? '' : 'none';
    start.hidden = !!q;
    tabs.replaceChildren(...(on ? [['text', '圖片裡的文字', 'list', 'blue'], ['look', '照片內容', 'image', 'green']].map(([k, t, ic, c]) =>
      h('button', { class: `tab ${tab === k ? 'on' : ''}`, style: { '--c': `var(--${c})` }, onclick: () => { if (tab !== k) { tab = k; picking.stop(); show(); } } },
        h('span', { html: icon(ic) }), h('span', {}, t), h('small', {}, num(info[k])))) : []));
    const r = info?.read, left = r && r.available && r.done < r.total ? `還在讀取圖片裡的文字（${num(r.done)} / ${num(r.total)}），結果會持續增加` : '';
    const text = !on ? left
      : tab === 'text' ? (r.available ? left : '這台電腦的 Windows 沒有安裝文字辨識。到 Windows「設定 → 時間與語言 → 語言」加入中文後重新啟動時地人。')
        : !info.look_available ? '還沒有搜尋照片內容的模型。再執行一次「時地人安裝檔」，在「模型與資料」那一步勾選分類與搜尋模型就會補上。'
          : !info.english ? '字典裡查不到這個詞，換個說法或改用英文試試'
            : [`用「${info.english}」找，最像的排在前面，越後面越不像`, info.lost.length ? `查不到的字：${info.lost.join('')}` : ''].filter(Boolean).join('　·　');
    note.textContent = text; note.hidden = !text;
  }
  async function show() {
    history.replaceState(null, '', `#/search?${new URLSearchParams({ q, in: tab })}`);
    draw();
    grid.headers = tab === 'text';
    await grid.setFixed({ [tab]: q });
  }
  async function load() {
    const my = ++no;
    clearTimeout(timer);
    let d;
    try { d = await get('/api/search', { ...filterParams({}, filters), q }); } catch (e) { if (alive) toast(e.message, 'err'); return false; }
    if (!alive || my !== no) return false;
    info = d;
    if (d.read.available && d.read.done < d.read.total) timer = setTimeout(async () => { if (await load()) draw(); }, 20000);
    return true;
  }
  async function run(fresh) {
    if (!q) { info = info && { ...info }; history.replaceState(null, '', '#/search'); draw(); return; }
    note.hidden = false; note.textContent = '搜尋中…';
    if (!await load()) return;
    if (fresh && !tab) tab = !info.look ? 'text' : !info.text || info.visual ? 'look' : 'text';
    view.scrollTop = 0;
    await show();
  }

  start.append(h('div', { class: 'searchtips' },
    h('p', {}, '輸入圖片裡的字，例如轉帳截圖的帳號、末五碼、金額或姓名；也可以輸入照片裡的東西。'),
    h('div', { class: 'row' }, TRY.map((t) => h('button', { class: 'pill', translate: 'no', onclick: () => go(t) }, t)))));
  draw();
  if (q) { top.value = q; await run(true); }
  else { if (top.value.trim()) go(top.value); else input.focus(); load().then((ok) => { if (ok) draw(); }); }
  return () => { alive = false; off.abort(); top.value = ''; top.blur(); document.body.classList.remove('searching'); clearTimeout(timer); clearTimeout(typing); grid.destroy(); };
}
