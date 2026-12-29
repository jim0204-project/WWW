// 照片格的選取模式：勾選照片 → 刪除（時間、地點、分類共用）
import { h, icon, get, post, num, fmtBytes, toast, attempt, modal, emit } from './ui.js';

const ALL_MAX = 2000;                                      // 超過這麼多張就不提供「全選」，避免一次選到整個照片庫

export const copiesNote = (more) => `其中有照片影片在電腦裡存了不只一份，另外 ${num(more.count)} 個同一張的檔案（${fmtBytes(more.size)}）也會一起移到回收筒。`;

export function selectMode({ grid, button, bar, extra, exit = false, onDeleted }) {
  let sel = null, busy = false;
  const sizes = new Map();
  const bytesOf = (ids) => ids.reduce((s, i) => s + (sizes.get(i) || 0), 0);
  const label = () => { button.innerHTML = sel ? `${icon('x')}結束選取` : `${icon('check')}選取`; };

  function start() { sel = new Set(); sizes.clear(); grid.setSelecting(sel, draw, sizes); label(); draw(); }
  function stop() { if (!sel) return; sel = null; grid.setSelecting(null); label(); draw(); }

  const all = () => attempt(async () => {
    const { ids } = await get('/api/media/ids', grid.params());
    if (!sel) return;
    const full = ids.length > 0 && ids.every(([i]) => sel.has(i));
    for (const [i, b] of ids) { sizes.set(i, b); full ? sel.delete(i) : sel.add(i); }
    grid.paintSelection(); draw();
  });

  function draw() {
    bar.hidden = !sel;
    if (!sel || busy) return;
    const ids = [...sel];
    bar.replaceChildren(
      h('b', { class: 'grow' }, ids.length ? `已選 ${num(ids.length)} 個（${fmtBytes(bytesOf(ids))}）` : '點照片來選取，再點一次取消'),
      ids.length ? h('button', { class: 'btn', onclick: () => { sel.clear(); grid.paintSelection(); draw(); } }, '清除選取') : null,
      grid.total && grid.total <= ALL_MAX ? h('button', { class: 'btn', onclick: all }, `全選 ${num(grid.total)} 個`) : null,
      extra?.(ids),
      h('button', { class: 'btn danger', disabled: !ids.length, onclick: remove, html: `${icon('trash')}刪除` }),
      exit ? h('button', { class: 'btn', onclick: stop }, '結束') : null);   // 選取按鈕會捲走的頁面才需要
  }

  // 刪除前列出縮圖，確認選到的是哪些
  const confirm = async (ids) => {
    const more = await post('/api/copies', { ids });
    return new Promise((resolve) => modal({
      title: `刪除 ${num(ids.length)} 個照片影片？`,
      body: h('div', {},
        h('div', { class: 'delthumbs' }, ids.slice(0, 12).map((i) => h('img', { src: `/thumb/${i}`, alt: '' })), ids.length > 12 ? h('span', {}, `還有 ${num(ids.length - 12)} 個`) : null),
        h('p', { style: { margin: '10px 0 4px' } }, `會把這 ${num(ids.length)} 個檔案（${fmtBytes(bytesOf(ids))}）從電腦的照片資料夾移到 Windows 資源回收筒，可以從回收筒還原。`),
        more.count ? h('p', { style: { margin: '4px 0' } }, copiesNote(more)) : null),
      actions: [{ label: '取消', value: false }, { label: '移到資源回收筒', cls: 'danger', value: true }],
      onClose: (v) => resolve(v === true),
    }));
  };

  async function remove() {
    const ids = [...sel];
    if (busy || !ids.length) return;
    try { if (!await confirm(ids)) return; } catch (e) { toast(e.message, 'err'); return; }
    busy = true;
    const text = h('b', {}, '刪除中…');
    bar.replaceChildren(h('div', { class: 'spinner' }), text);
    let ok = 0, bad = 0, err = '';
    try {
      for (let i = 0; i < ids.length; i += 50) {
        const r = await post('/api/delete', { ids: ids.slice(i, i + 50), copies: true });
        ok += r.deleted.length; bad += r.failed.length;
        text.textContent = `刪除中… ${num(Math.min(i + 50, ids.length))} / ${num(ids.length)}`;
      }
    } catch (e) { err = e.message; }
    busy = false;
    toast(`已移到資源回收筒 ${num(ok)} 個${bad ? `，${num(bad)} 個失敗` : ''}${err ? `，中途停止：${err}` : ''}`, bad || err ? 'err' : 'ok');
    stop(); await grid.reload(true); emit('status-refresh'); onDeleted?.();
  }

  button.onclick = () => { if (!busy) (sel ? stop() : start()); };
  bar.hidden = true;
  label();
  return { stop };
}
