// 分類：自動建立的種類（截圖、發票、文件…），供瀏覽、批次刪除與修正
import { h, icon, get, post, num, fmtBytes, toast, modal, on, frozen } from './ui.js';
import { MediaGrid, filterBar } from './grid.js';
import { openViewer } from './viewer.js';
import { selectMode } from './select.js';

export async function categoriesView(view) {
  const page = h('div', { class: 'page' });
  view.replaceChildren(page);
  let alive = true, timer = 0;
  async function draw() {
    clearTimeout(timer);
    let d;
    try { d = await get('/api/categories'); } catch (e) { toast(e.message, 'err'); return; }
    if (!alive) return;
    const left = Math.max(0, d.images - d.done), top = view.scrollTop;
    page.replaceChildren(
      frozen(h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, h('span', { class: 'dot' }), '分類'),
        h('p', {}, !d.available ? '找不到分類模型（data\\models\\clip_vitb16_visual.onnx）。'
          : left ? `已分析 ${num(d.done)} / ${num(d.images)} 張照片，結果會持續增加` : `依照片內容自動分成 ${num(d.categories.length)} 類，全部在這台電腦上辨識`)))),
      d.categories.length ? h('div', { class: 'cats' }, d.categories.map((c) => h('a', { class: 'cat', href: `#/category/${c.key}` },
        h('span', { class: `mosaic n${Math.min(4, c.covers.length)}` }, c.covers.map((id) => h('img', { src: `/thumb/${id}`, loading: 'lazy', alt: '' }))),
        h('b', {}, c.name), h('small', {}, `${num(c.count)} 張・${fmtBytes(c.bytes)}`))))
        : h('div', { class: 'empty', html: `${icon('tag')}<h3>${left ? '還在分析照片' : '還沒有分類'}</h3><div>縮圖與人臉辨識完成後，會自動開始分類</div>` }),
      d.small ? h('p', { class: 'sub' }, `另有 ${num(d.small)} 張屬於數量較少（不到 ${d.least} 張）的種類，暫不建立分類。`) : null);
    view.scrollTop = top;
    if (left) timer = setTimeout(draw, 20000);
  }
  await draw();
  const off = on('library-changed', draw);
  return () => { alive = false; clearTimeout(timer); off(); };
}

export async function categoryView(view, key) {
  const d = await get('/api/categories'), name = d.names[key];
  if (!name) { location.hash = '#/category'; return null; }
  const page = h('div', { class: 'page' });
  view.replaceChildren(page);
  const filters = { kind: '' };
  const selBtn = h('button', { class: 'btn' });
  const bar = h('div', { class: 'stickybar', hidden: true });
  const back = h('a', { class: 'btn icon', href: '#/category', 'aria-label': '回到分類', html: icon('back') });
  const top = frozen(h('div', { class: 'page-head' }, h('div', { class: 'row' }, back, h('h1', {}, h('span', { class: 'dot' }), name)), selBtn));
  page.append(top);
  const fb = filterBar({ filters, onChange: (f) => { picking.stop(); grid.setFilters(f); } });
  fb.el.querySelector('.seg')?.remove();
  top.append(fb.el);
  const grid = new MediaGrid({
    host: page, scroller: view, fixed: { cat: key }, filters,
    onCount: (n) => fb.setCount(n), onOpen: (i) => openViewer(grid, i),
    empty: { title: `「${name}」裡沒有照片`, text: '' },
  });
  page.append(bar);

  const picking = selectMode({ grid, button: selBtn, bar,
    extra: (ids) => [h('button', { class: 'btn', disabled: !ids.length, onclick: () => move(ids), html: `${icon('tag')}改分類` })] });
  function move(ids) {
    const go = async (k) => {
      m.close();
      try {
        await post('/api/categories/set', { ids, category: k });
        toast(k ? `已改到「${d.names[k]}」` : '已移出分類', 'ok');
        picking.stop(); grid.reload(true);
      } catch (e) { toast(e.message, 'err'); }
    };
    const m = modal({
      title: `${num(ids.length)} 張照片改到哪一類？`,
      body: h('div', { class: 'row' }, h('button', { class: 'pill', onclick: () => go(null) }, '不屬於任何分類'),
        Object.entries(d.names).filter(([k]) => k !== key).map(([k, t]) => h('button', { class: 'pill', onclick: () => go(k) }, t))),
    });
  }
  await grid.reload();
  return () => grid.destroy();
}
