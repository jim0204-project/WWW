// 歷史上的今天：「時間」頁最上方的各年份卡片，以及依年份列出往年同一天的頁面
import { h, icon, get, num, frozen, fmtMonthDay } from './ui.js';
import { MediaGrid, filterBar } from './grid.js';
import { openViewer } from './viewer.js';
import { selectMode } from './select.js';

const ymd = (d) => d.toLocaleDateString('sv-SE');                          // 這台裝置的日期 → 2026-12-29
const today = () => ymd(new Date());
const parse = (s) => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
const label = (s) => { const d = parse(s); return fmtMonthDay(d.getMonth() + 1, d.getDate()); };
const HIDE = 'www.memories.hide';                                          // 這台裝置今天先收起來

export function memoryStrip(status) {
  const el = h('section', { class: 'memo', 'aria-label': '歷史上的今天' });
  let day = '';
  async function draw() {
    day = today();
    let years = [];
    if (status?.settings.memories && localStorage.getItem(HIDE) !== day) {
      try { ({ years } = await get('/api/memories', { on: day })); } catch { /* 這一區沒有也不影響瀏覽 */ }
    }
    if (!years.length) { el.replaceChildren(); return; }
    const now = Number(day.slice(0, 4));
    el.replaceChildren(
      h('div', { class: 'top' }, h('a', { href: '#/when/today' }, '歷史上的今天', h('small', {}, `${label(day)}　看全部 ›`)),
        h('button', { class: 'btn sm ghost', title: '明天會再出現；要一直關掉請到「設定」', onclick: () => { localStorage.setItem(HIDE, day); el.replaceChildren(); } }, '今天先收起來')),
      h('div', { class: 'cards' }, years.map((y) => h('a', { href: `#/when/today?y=${y.year}` },
        h('img', { src: `/thumb/${y.cover}`, loading: 'lazy', alt: '' }), h('span', {}, h('b', {}, `${now - y.year} 年前`), h('small', {}, `${y.year}・${num(y.count)} 個`))))));
  }
  const wake = () => { if (!document.hidden && day !== today()) draw(); };    // 手機上一直開著，隔天再打開要換成新的一天
  document.addEventListener('visibilitychange', wake);
  return { el, draw, stop: () => document.removeEventListener('visibilitychange', wake) };
}

export async function memoriesView(view, params) {
  let day = /^\d{4}-\d\d-\d\d$/.test(params.d || '') ? params.d : today();
  const filters = {};
  const title = h('span'), sub = h('p', {}, ' ');
  const selBtn = h('button', { class: 'btn' }), selBar = h('div', { class: 'stickybar' });
  const input = h('input', { class: 'input', type: 'date', 'aria-label': '選一天', onchange: () => { if (input.value) go(input.value); } });
  const step = (n) => { const d = parse(day); d.setDate(d.getDate() + n); go(ymd(d)); };
  const now = h('button', { class: 'btn', onclick: () => go(today()) }, '回到今天');
  const bar = filterBar({ filters, hide: ['date'], onChange: (f) => { picking.stop(); grid.setFilters(f); } });
  const page = h('div', { class: 'page' }, frozen(
    h('div', { class: 'page-head' }, h('div', { class: 'row' }, h('a', { class: 'btn icon', href: '#/when', 'aria-label': '回到時間', html: icon('back') }),
      h('div', {}, h('h1', {}, h('span', { class: 'dot' }), title), sub)), selBtn),
    h('div', { class: 'daynav' }, h('button', { class: 'btn icon', title: '前一天', 'aria-label': '前一天', html: icon('left'), onclick: () => step(-1) }), input, h('button', { class: 'btn icon', title: '後一天', 'aria-label': '後一天', html: icon('right'), onclick: () => step(1) }), now),
    bar.el));
  view.replaceChildren(page);
  const grid = new MediaGrid({
    host: page, scroller: view, fixed: { on: day }, filters, rail: false,
    monthTitle: (y) => `${Number(day.slice(0, 4)) - y} 年前`,
    onCount: (n) => { bar.setCount(n); sub.textContent = n ? `往年的 ${label(day)}，共 ${new Set(grid.days.map(([d]) => d.slice(0, 4))).size} 個年份` : `往年的 ${label(day)}`; },
    onOpen: (i) => openViewer(grid, i),
    empty: { title: '往年的這一天沒有照片影片', text: '可以看看前一天或後一天' },
  });
  page.append(selBar);
  const picking = selectMode({ grid, button: selBtn, bar: selBar });
  function head() {
    title.textContent = day === today() ? '歷史上的今天' : '歷史上的這一天';
    input.value = day; now.hidden = day === today();
  }
  async function go(d) {
    day = d; head(); picking.stop();
    history.replaceState(null, '', `#/when/today?d=${day}`);
    grid.fixed = { on: day };
    await grid.reload();
    view.scrollTop = 0;
  }
  head();
  await grid.reload();
  const from = params.y && grid.months.find((m) => m.ym.startsWith(`${params.y}-`));
  if (from) grid.jump(from);
  return () => grid.destroy();
}
