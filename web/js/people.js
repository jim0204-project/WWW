// 人物（Who）：人物清單、單一人物、零散的臉
import { h, icon, get, post, num, toast, modal, confirmDialog, promptDialog, on, frozen, learnToast } from './ui.js';
import { MediaGrid, filterBar, warmGrid, gridSkeleton } from './grid.js';
import { openViewer, staticSource, nameFaceDialog, knownNames, pickPerson } from './viewer.js';

const seen = new Map();   // 清單上看過的人物：點進去時先顯示頭像與名字
const SMALL = 3;   // 出現次數少於這個數字的未命名人物先收起來

function personCard(p, onClick) {
  return h('div', { class: `person ${p.name ? 'named' : ''}`, onclick: onClick },
    h('img', { class: 'avatar', src: `/face/${p.cover}`, loading: 'lazy', alt: '' }),
    p.name ? h('b', {}, p.name) : h('span', { class: 'unnamed' }, '＋ 命名'),
    h('small', {}, `${num(p.count)} 張`),
    p.name && p.unsure ? h('span', { class: 'askbadge', title: `有 ${num(p.unsure)} 張臉待確認` }, `？${num(p.unsure)}`) : null);
}

export async function peopleView(view) {
  const page = h('div', { class: 'page' });
  view.replaceChildren(page);
  let showAll = false, showHidden = false, showFake = false, alive = true;

  async function draw() {
    let data, st;
    try { [data, st] = await Promise.all([get('/api/persons'), get('/api/status')]); } catch (e) { toast(e.message, 'err'); return; }
    if (!alive) return;
    const ps = data.persons.filter((p) => p.cover);
    ps.forEach((p) => seen.set(p.id, p));
    const named = ps.filter((p) => p.name && !p.hidden);
    const unnamed = ps.filter((p) => !p.name && !p.hidden && !p.nonhuman);
    const fake = ps.filter((p) => p.nonhuman && !p.name && !p.hidden);
    const hidden = ps.filter((p) => p.hidden);
    const big = unnamed.filter((p) => p.count >= SMALL);
    const scanning = ['process', 'cluster', 'quality', 'judge'].includes(st.scan.phase);
    page.replaceChildren(
      frozen(h('div', { class: 'page-head' },
        h('div', {}, h('h1', {}, h('span', { class: 'dot' }), '人物'),
          h('p', {}, `已辨識 ${num(data.total_faces)} 張臉，分成 ${num(named.length + unnamed.length)} 位人物${scanning ? '（人臉辨識進行中，結果會持續增加）' : ''}`)),
        h('div', { class: 'row' },
          data.loose ? h('a', { class: 'btn', href: '#/who/loose', html: `${icon('face')}零散的臉 ${num(data.loose)}` }) : null))),
    );
    if (!st.features.faces) {
      page.append(h('div', { class: 'card' }, h('h2', {}, '人臉辨識尚未啟用'), h('p', { class: 'sub' }, st.features.faces_error || '找不到人臉模型，請執行 tools\\setup_assets.py 下載。')));
      return;
    }
    if (!ps.length) {
      page.append(h('div', { class: 'empty', html: `${icon('users')}<h3>${scanning ? '人臉辨識進行中…' : '還沒有辨識出人物'}</h3><div>程式會在背景自動分析每張照片裡的人臉，並把同一個人歸在一起</div>` }));
      return;
    }
    const open = (p) => { location.hash = `#/who/${p.id}`; };
    if (named.length) {
      page.append(h('div', { class: 'sec-title' }, `已命名　${named.length}`, h('i')),
        h('div', { class: 'people' }, named.map((p) => personCard(p, () => open(p)))));
    }
    if (unnamed.length) {
      page.append(h('div', { class: 'sec-title' }, `未命名　${unnamed.length}`, h('i'),
        h('span', { class: 'sub', style: { fontWeight: 500 } }, '點一個人就能命名')));
      // 人數多時先顯示常出現的人，只出現一兩次的收起來
      const collapse = !showAll && unnamed.length > 40;
      const shown = collapse ? (big.length ? big : unnamed.slice(0, 40)) : unnamed;
      const rest = unnamed.length - shown.length;
      page.append(h('div', { class: 'people' }, shown.map((p) => personCard(p, () => open(p)))));
      if (rest) page.append(h('div', { style: { textAlign: 'center', marginTop: '14px' } }, h('button', { class: 'btn', onclick: () => { showAll = true; draw(); } }, `顯示其餘 ${rest} 位（出現次數較少）`)));
    }
    if (fake.length) {
      page.append(h('div', { class: 'sec-title' }, h('button', { class: 'btn sm ghost', onclick: () => { showFake = !showFake; draw(); }, html: `${icon(showFake ? 'eyeoff' : 'eye')}卡通、神像、玩偶、動物 ${fake.length}` }), h('i'),
        h('span', { class: 'sub', style: { fontWeight: 500 } }, '程式判斷不是真人，點進去可以改回來')));
      if (showFake) page.append(h('div', { class: 'people' }, fake.map((p) => personCard(p, () => open(p)))));
    }
    if (hidden.length) {
      page.append(h('div', { class: 'sec-title' }, h('button', { class: 'btn sm ghost', onclick: () => { showHidden = !showHidden; draw(); }, html: `${icon(showHidden ? 'eyeoff' : 'eye')}已隱藏 ${hidden.length}` }), h('i')));
      if (showHidden) page.append(h('div', { class: 'people' }, hidden.map((p) => personCard(p, () => open(p)))));
    }
  }
  await draw();
  const off1 = on('people-changed', draw), off2 = on('library-changed', draw);
  return () => { alive = false; off1(); off2(); };
}

export async function personView(view, id) {
  warmGrid({ persons: [id] });
  const was = seen.get(id);
  const page = h('div', { class: 'page' },
    frozen(h('div', { class: 'p-hero' }, h('a', { class: 'btn icon ghost', href: '#/who', 'aria-label': '返回', html: icon('back') }),
      was ? h('img', { class: 'avatar', src: `/face/${was.cover}`, alt: '' }) : h('span', { class: 'avatar' }),
      h('div', { class: 'grow' }, h('h1', {}, was ? was.name || '未命名的人物' : '載入中…'), h('div', { class: 'sub' }, was ? `出現在 ${num(was.count)} 張照片影片` : ' ')))),
    gridSkeleton());
  view.replaceChildren(page);
  let grid = null, tab = 'media', alive = true, noticeOff = false;
  const filters = {};

  async function draw() {
    let p;
    try { p = await get(`/api/persons/${id}`); } catch (e) {
      page.replaceChildren(h('div', { class: 'empty', html: `${icon('users')}<h3>找不到這個人物</h3><div><a href="#/who">回到人物清單</a></div>` }));
      return;
    }
    if (!alive) return;
    grid?.destroy(); grid = null;
    const rename = async () => {
      const name = await promptDialog(p.name ? '修改名字' : '這是誰？', {
        value: p.name, placeholder: '輸入名字', suggestions: await knownNames(), ok: p.name ? '儲存' : '命名並找出所有同一人',
        hint: '如果輸入已經存在的名字，兩個人物會合併在一起。',
      });
      if (!name) return;
      try {
        const r = await post(`/api/persons/${id}`, { name });
        await knownNames(true);
        toast(`已命名為「${name}」`, 'ok');
        if (r.id !== id) location.hash = `#/who/${r.id}`; else draw();
      } catch (e) { toast(e.message, 'err'); }
    };
    const merge = async () => {
      const target = await pickPerson(`把「${p.name || '這個人'}」合併到…`, id);
      if (!target) return;
      if (!await confirmDialog('合併人物', `確定把這 ${p.count} 張照片裡的臉併入「${target.name || '未命名'}」嗎？`, { ok: '合併', cls: 'orange' })) return;
      learnToast(await post('/api/persons/merge', { sources: [id], target: target.id }), '已合併');
      location.hash = `#/who/${target.id}`;
    };
    const hide = async () => { await post(`/api/persons/${id}`, { hidden: !p.hidden }); toast(p.hidden ? '已取消隱藏' : '已隱藏，不會出現在人物清單', 'ok'); draw(); };

    const setFake = async () => { await post(`/api/persons/${id}`, { nonhuman: !p.nonhuman }); toast(p.nonhuman ? '已改為真人' : '已移到「卡通、神像、玩偶、動物」', 'ok'); draw(); };
    const split = () => splitDialog(p, (r) => { toast(`拆分完成：移出 ${num(r.moved)} 張臉，${num(r.unsure)} 張待確認`, 'ok'); tab = r.unsure ? 'unsure' : 'faces'; draw(); });
    const undo = async () => {
      if (!await confirmDialog('復原拆分', '會把上次拆分的臉放回原本的人物。你在拆分後親自指定過的臉不會變動。', { ok: '復原' })) return;
      try { const r = await post('/api/persons/split/undo', {}); toast(`已復原 ${num(r.faces)} 張臉`, 'ok'); location.hash = '#/who'; } catch (e) { toast(e.message, 'err'); }
    };

    const hero = h('div', { class: 'p-hero' },
      h('a', { class: 'btn icon ghost', href: '#/who', 'aria-label': '返回', html: icon('back') }),
      h('img', { class: 'avatar', src: p.cover ? `/face/${p.cover}` : '', alt: '' }),
      h('div', { class: 'grow' }, h('h1', {}, p.name || '未命名的人物'), h('div', { class: 'sub' }, `出現在 ${num(p.count)} 張照片影片`)),
      h('div', { class: 'row' },
        h('button', { class: 'btn orange', onclick: rename, html: `${icon('edit')}${p.name ? '改名' : '命名'}` }),
        h('button', { class: 'btn', onclick: merge, html: `${icon('merge')}合併` }),
        h('button', { class: 'btn', onclick: hide, html: `${icon(p.hidden ? 'eye' : 'eyeoff')}${p.hidden ? '取消隱藏' : '隱藏'}` }),
        p.faces >= 10 ? h('button', { class: 'btn', onclick: split, html: `${icon('users')}拆分` }) : null,
        p.can_undo_split ? h('button', { class: 'btn', onclick: undo }, '復原拆分') : null,
        !p.name ? h('button', { class: 'btn', onclick: setFake }, p.nonhuman ? '這是真人' : '不是真人') : null));

    let notice = null;
    if (p.evidence.mixed && !p.nonhuman && !noticeOff) {
      notice = h('div', { class: 'suggest row' }, h('div', { class: 'grow' }, h('h3', { style: { margin: 0 } }, '這裡可能混了兩個人'),
        h('div', { class: 'sub' }, [p.evidence.dup >= 10 ? `有 ${num(p.evidence.dup)} 張照片同時出現兩次「${p.name || '這個人'}」` : '', p.evidence.rejected ? `你排除過 ${num(p.evidence.rejected)} 張臉` : ''].filter(Boolean).join('，'), '。程式可以自動分成兩群讓你確認。')),
        h('button', { class: 'btn orange', onclick: split }, '拆分成兩個人'),
        h('button', { class: 'btn ghost', onclick: () => { noticeOff = true; notice.remove(); } }, '略過'));
    }

    let sug = null;
    if (p.suggestions && p.suggestions.length) {
      const list = h('div', { class: 'list' });
      for (const s of p.suggestions) {
        const cell = h('div', { class: 'sg' },
          h('img', { src: `/face/${s.cover}`, loading: 'lazy', alt: '', title: '點一下看照片', onclick: async () => {
            try {
              if (s.type === 'person') {
                const d = await get('/api/media', { persons: s.id, limit: 200 });
                if (d.items.length) openViewer(staticSource(d.items), 0, { mark: (f) => f.person_id === s.id });
              } else await openFace(s.id);
            } catch (e) { toast(e.message, 'err'); }
          } }),
          s.type === 'person' ? `${num(s.count)} 張` : '1 張臉',
          h('div', { class: 'yn' },
            h('button', { class: 'y', onclick: async () => {
              cell.classList.add('busy');
              try {
                learnToast(s.type === 'person' ? await post('/api/persons/merge', { sources: [s.id], target: id })
                  : await post('/api/faces/assign', { face_ids: [s.id], person_id: id }), '已加入');
                redraw();
              } catch (e) { cell.classList.remove('busy'); toast(e.message, 'err'); }
            } }, '是'),
            h('button', { class: 'n', onclick: async () => {
              cell.classList.add('busy');
              try {
                const r = await post('/api/persons/reject', s.type === 'person' ? { person: id, other: s.id } : { person: id, face: s.id });
                if (r.undo) learnToast(r, '已排除');
                redraw();
              } catch (e) { cell.classList.remove('busy'); toast(e.message, 'err'); }
            } }, '不是')),
          h('button', { class: 'who', onclick: async () => {
            const t = await pickPerson('這是哪一位？', id, { allowNew: true, face: s.type === 'person' ? s.cover : s.id });
            if (t?.deleted) { redraw(); return; }
            if (!t) return;
            cell.classList.add('busy');
            try {
              const to = t.name || '未命名';
              let r;
              if (s.type !== 'person') r = await post('/api/faces/assign', { face_ids: [s.id], not_persons: [id], ...(t.id ? { person_id: t.id } : { name: t.name }) });
              else if (t.id) r = await post('/api/persons/merge', { sources: [s.id], target: t.id });
              else { await post('/api/persons/reject', { person: id, other: s.id }); r = await post(`/api/persons/${s.id}`, { name: t.name }); }
              if (!t.id) await knownNames(true);
              learnToast(r, s.type === 'person' ? `這 ${num(s.count)} 張已歸到「${to}」` : `已指定為「${to}」`);
              redraw();
            } catch (e) { cell.classList.remove('busy'); toast(e.message, 'err'); }
          } }, '指定是誰'));
        list.append(cell);
      }
      sug = h('div', { class: 'suggest' }, h('h3', {}, `這些也是${p.name ? `「${p.name}」` : '同一個人'}嗎？`), list);
    }

    const tabs = h('div', { class: 'tabs' }, [['media', '照片影片', 'image'], ['faces', `臉孔 ${num(p.faces)}`, 'face'], ...(p.unsure ? [['unsure', `待確認 ${num(p.unsure)}`, 'users']] : [])].map(([k, t, ic]) =>
      h('button', { class: `tab ${tab === k ? 'on' : ''}`, style: { '--c': 'var(--orange)' }, onclick: () => { tab = k; draw(); }, html: `${icon(ic)}${t}` })));
    const body = h('div');
    const top = frozen(hero, tabs);
    page.replaceChildren(...[top, notice, sug, body].filter(Boolean));

    if (tab === 'unsure' && !p.unsure) tab = 'faces';
    if (tab === 'media') {
      const bar = filterBar({ filters, fixed: { persons: [id] }, onChange: (f) => grid.setFilters(f) });
      top.append(bar.el);
      grid = new MediaGrid({ host: body, scroller: view, fixed: { persons: [id] }, filters, onCount: bar.setCount, onOpen: (i) => openViewer(grid, i) });
      grid.reload();
    } else {
      const unsure = tab === 'unsure';
      const who = [{ id, name: p.name || '這個人' }, ...(unsure ? p.linked : [])];
      const load = (offset) => get(`/api/persons/${id}/${unsure ? 'unsure' : 'faces'}`, { limit: 300, offset });
      const d = await load(0);
      if (!alive) return;
      const yes = (w) => ['orange', `是${w.name}`, async (ids) => learnToast(await post('/api/faces/assign', { face_ids: ids, person_id: w.id }), `已確認 ${num(ids.length)} 張是「${w.name}」`)];
      const move = ['', unsure ? '是其他人' : '移到其他人', async (ids) => {
        const t = await pickPerson('這是哪一位？', id, { allowNew: true });
        if (!t) return false;
        learnToast(await post('/api/faces/assign', { face_ids: ids, ...(t.id ? { person_id: t.id } : { name: t.name }) }), `已移到「${t.name || '未命名'}」`);
        if (!t.id) await knownNames(true);
        return true;
      }];
      const no = ['danger', who.length > 1 ? '都不是' : `不是${p.name || '這個人'}`, async (ids) => learnToast(await post('/api/faces/unassign', { face_ids: ids, ...(unsure ? { not_persons: who.map((w) => w.id) } : {}) }), `已排除 ${num(ids.length)} 張`)];
      facePicker(body, d.faces, {
        hint: unsure ? '程式沒有把握的臉。選幾張回答就好，相似的臉會自動跟著確認或排除，並換上新的一批。'
          : '點選認錯的臉，再用下方按鈕移到正確的人或排除，相似的臉會自動跟著調整。',
        total: unsure ? p.unsure : p.faces, load: unsure ? null : load,
        actions: unsure ? [...who.map(yes), move, no] : [move, no], redraw,
        tag: unsure ? (f) => who.find((w) => w.id === f.guess)?.name : null,
      });
    }
  }
  // 重畫但留在原本的捲動位置
  async function redraw() { const y = view.scrollTop; await draw(); view.scrollTop = y; }
  await draw();
  const off = on('people-changed', (e) => { if (e.detail?.undo) redraw(); else if (tab === 'media') grid?.reload(true); });
  return () => { alive = false; off(); grid?.destroy(); };
}

// 打開這張臉所在的照片，放大並框出來
async function openFace(id, onDeleted) {
  const d = await get(`/api/faces/${id}`);
  openViewer(staticSource([d.item]), 0, { mark: (f) => f.id === id, zoom: true, onDeleted });
}
// 臉部清單角落的放大鏡（點臉本身是選取）
const zoomBtn = (id, onDeleted) => h('button', { class: 'fzoom', title: '放大檢查', 'aria-label': '放大檢查', html: icon('search'),
  onclick: (e) => { e.stopPropagation(); openFace(id, onDeleted).catch((x) => toast(x.message, 'err')); } });

// 可多選的臉部清單，可切換「人臉 / 整張照片」。actions：[樣式, 文字, async (ids) => 做完了嗎]
function facePicker(body, list, { hint, total, load, actions, redraw, tag }) {
  const sel = new Set(), cells = new Map(), faces = [];
  let whole = localStorage.getItem('www.faceview') === 'whole', last = -1, busy = false;
  const fg = h('div', { class: 'facegrid' });
  const bar = h('div', { class: 'stickybar', hidden: true });
  const more = h('div', { style: { textAlign: 'center', marginTop: '16px' } });
  const all = h('button', { class: 'btn sm', onclick: () => { if (busy) return; if (sel.size === faces.length) sel.clear(); else faces.forEach((f) => sel.add(f.id)); paint(); } });
  const seg = h('div', { class: 'seg' }, [[false, '人臉'], [true, '整張照片']].map(([v, t]) => h('button', {
    onclick: () => { whole = v; localStorage.setItem('www.faceview', v ? 'whole' : 'face'); fg.replaceChildren(...faces.map(make)); paint(); } }, t)));

  function make(f, i) {
    let pic;
    if (whole) {
      const ok = f.mw && f.mh;
      pic = h('div', { class: `ph ${ok ? '' : 'fit'}`, style: ok ? { aspectRatio: `${f.mw} / ${f.mh}`, [f.mw >= f.mh ? 'width' : 'height']: '100%' } : {} },
        h('img', { src: `/thumb/${f.media_id}`, loading: 'lazy', alt: '' }),
        ok ? h('i', { style: { left: `${f.x * 100}%`, top: `${f.y * 100}%`, width: `${f.w * 100}%`, height: `${f.h * 100}%` } }) : null);
    } else pic = h('img', { src: `/face/${f.id}`, loading: 'lazy', alt: '' });
    const c = h('div', { class: 'facecell', onclick: (e) => {
      if (busy) return;
      const on = !sel.has(f.id);
      const [a, b] = e.shiftKey && last >= 0 ? [Math.min(last, i), Math.max(last, i)] : [i, i];      // Shift：選取一整段
      for (let k = a; k <= b; k++) on ? sel.add(faces[k].id) : sel.delete(faces[k].id);
      last = i; paint();
    } }, pic, tag?.(f) ? h('span', { class: 'ftag' }, `${tag(f)}？`) : null, zoomBtn(f.id));
    cells.set(f.id, c);
    return c;
  }
  const run = async (label, fn) => {
    if (busy) return;
    busy = true;
    const ids = [...sel];
    bar.replaceChildren(h('div', { class: 'spinner' }), h('b', { class: 'grow' }, `${label}：學習中，正在重新檢查相似的臉…`));
    try { if (await fn(ids) !== false) { await redraw(); return; } } catch (e) { toast(e.message, 'err'); }
    busy = false; paint();
  };
  function paint() {
    for (const [i, c] of cells) c.classList.toggle('sel', sel.has(i));
    fg.classList.toggle('whole', whole);
    [...seg.children].forEach((b, i) => b.classList.toggle('on', whole === (i === 1)));
    all.textContent = sel.size && sel.size === faces.length ? '全部取消' : `全選這 ${num(faces.length)} 張`;
    bar.hidden = !sel.size;
    bar.replaceChildren(h('b', { class: 'grow' }, `已選 ${num(sel.size)} 張臉`), h('button', { class: 'btn sm', onclick: () => { sel.clear(); paint(); } }, '取消選取'),
      ...actions.map(([cls, label, fn]) => h('button', { class: `btn sm ${cls}`, onclick: () => run(label, fn) }, label)));
  }
  function add(items) {
    const n = faces.length;
    faces.push(...items);
    fg.append(...items.map((f, i) => make(f, n + i)));
    more.replaceChildren(load && items.length && faces.length < total ? h('button', { class: 'btn', onclick: async (e) => {
      e.target.disabled = true;
      try { add((await load(faces.length)).faces); } catch (x) { toast(x.message, 'err'); e.target.disabled = false; }
    } }, `載入更多（${num(faces.length)} / ${num(total)}）`) : '');
    paint();
  }
  add(list);
  body.append(h('p', { class: 'sub' }, hint), h('div', { class: 'row', style: { marginBottom: '12px' } }, seg, h('span', { class: 'grow' }), all), fg, more, bar);
}

// 把一個人物分成兩群，讓使用者確認誰是誰
async function splitDialog(p, onDone) {
  let r;
  try { r = await post(`/api/persons/${p.id}/split`, {}); } catch (e) { toast(e.message, 'err'); return; }
  let keep = null;
  const nm = p.name || '原本這個人';
  const names = (await knownNames()).filter((n) => n !== p.name);
  const input = h('input', { class: 'input', placeholder: '另一群是誰？輸入名字', list: 'split-names' });
  const box = (k) => h('div', { class: 'splitbox', onclick: () => { keep = k; paint(); } },
    h('div', { class: 'row' }, h('b', {}, `第 ${k === 'a' ? '一' : '二'} 群`), h('span', { class: 'sub grow' }, `${num(r[k].count)} 張臉`), h('span', { class: 'badge' })),
    h('div', { class: 'facegrid small' }, r[k].faces.map((f) => h('div', { class: 'facecell' }, h('img', { src: `/face/${f}`, loading: 'lazy', alt: '' })))));
  const boxes = { a: box('a'), b: box('b') };
  const paint = () => { for (const k of ['a', 'b']) { boxes[k].classList.toggle('on', keep === k); boxes[k].querySelector('.badge').textContent = !keep ? '點選' : keep === k ? nm : (input.value.trim() || '另一個人'); } };
  input.addEventListener('input', paint); paint();
  const weak = r.apart != null ? r.apart < 0.75 : r.similarity > 0.85;
  const m = modal({
    title: `哪一群是「${nm}」？`, wide: true,
    body: h('div', {},
      weak ? h('p', { class: 'warnline' }, '這兩群差異不明顯，有可能其實是同一個人。如果看起來一樣，請按取消。') : null,
      h('div', { class: 'splitrow' }, boxes.a, boxes.b),
      h('p', { class: 'sub' }, `另外有 ${num(r.unsure)} 張臉沒有把握，會放進「待確認」讓你決定。拆分後可以復原。`),
      input, h('datalist', { id: 'split-names' }, names.map((n) => h('option', { value: n })))),
    actions: [{ label: '取消' }, { label: '拆分', cls: 'orange', onclick: () => {
      const name = input.value.trim();
      if (!keep) { toast(`請先點選哪一群是「${nm}」`, 'err'); return false; }
      if (!name) { toast('請輸入另一群的名字', 'err'); input.focus(); return false; }
      post(`/api/persons/${p.id}/split/apply`, { token: r.token, keep, name }).then(async (x) => { await knownNames(true); onDone(x); }).catch((e) => toast(e.message, 'err'));
      return undefined;
    } }],
  });
  return m;
}

export async function looseView(view) {
  const page = h('div', { class: 'page' });
  view.replaceChildren(page);
  let alive = true, limit = 300, kind = 'loose', faces = [], cells = [];
  let sel = null, last = -1, busy = false;                  // sel：選取模式中選到的臉（null＝一般模式）
  const KINDS = { loose: ['清楚的臉', '還沒歸到任何人物、但看得清楚的臉。點一張臉命名，程式會自動找出所有同一個人。'],
    weak: ['太模糊', '太模糊、太側面或被遮住，認不出是誰，所以不會自動歸到任何人物。需要的話仍可點一下手動命名。'],
    fake: ['非真人', '看起來是卡通、神像、玩偶或動物的臉。'] };
  const button = h('button', { class: 'btn', onclick: () => { if (busy) return; sel = sel ? null : new Set(); last = -1; paint(); } });
  const bar = h('div', { class: 'stickybar', hidden: true });
  const hint = h('p', { class: 'sub', style: { margin: '0 0 12px' } });

  function tap(i, e) {
    if (busy) return;
    if (!sel) { nameFaceDialog(faces[i].id).then((r) => { if (r) draw(); }).catch((x) => toast(x.message, 'err')); return; }
    const on = !sel.has(faces[i].id);
    const [a, b] = e.shiftKey && last >= 0 ? [Math.min(last, i), Math.max(last, i)] : [i, i];      // Shift：選取一整段
    for (let k = a; k <= b; k++) on ? sel.add(faces[k].id) : sel.delete(faces[k].id);
    last = i; paint();
  }
  function paint() {
    cells.forEach((c, i) => c.classList.toggle('sel', !!sel?.has(faces[i].id)));
    page.classList.toggle('facesel', !!sel);
    button.innerHTML = sel ? `${icon('x')}結束選取` : `${icon('check')}選取`;
    hint.textContent = sel ? '把同一個人的臉都點起來，再按下方的「指定是誰」。點左上角的放大鏡可以看整張照片。' : KINDS[kind][1];
    bar.hidden = !sel;
    if (!sel || busy) return;
    bar.replaceChildren(h('b', { class: 'grow' }, sel.size ? `已選 ${num(sel.size)} 張臉` : '點臉來選取，再點一次取消'),
      ...(sel.size ? [h('button', { class: 'btn', onclick: () => { sel.clear(); last = -1; paint(); } }, '清除選取')] : []),
      h('button', { class: 'btn orange', disabled: !sel.size, onclick: assign, html: `${icon('users')}指定是誰` }));
  }
  // 選到的臉一次指定給同一個人；完成後留在選取模式，可以接著選下一個人
  async function assign() {
    const ids = [...sel];
    if (busy || !ids.length) return;
    busy = true;
    try {
      const t = await pickPerson(ids.length > 1 ? `這 ${num(ids.length)} 張臉是誰？` : '這是誰？', null, { allowNew: true,
        ...(ids.length > 1 ? { faces: ids } : { face: ids[0] }), hint: `點選現有的人物，或輸入新名字。${ids.length > 1 ? '這些臉會全部歸到同一個人。' : ''}` });
      if (t && !t.deleted) {
        bar.replaceChildren(h('div', { class: 'spinner' }), h('b', { class: 'grow' }, `正在指定 ${num(ids.length)} 張，並重新檢查相似的臉…`));
        const r = await post('/api/faces/assign', { face_ids: ids, ...(t.id ? { person_id: t.id } : { name: t.name }) });
        if (!t.id) await knownNames(true);
        learnToast(r, `已把 ${num(ids.length)} 張臉指定為「${t.name || '未命名'}」`);
        sel?.clear(); last = -1;
      }
      if (t) await draw();
    } catch (e) { toast(e.message, 'err'); }
    busy = false; paint();
  }
  async function draw() {
    const d = await get('/api/faces/loose', { limit, kind });
    if (!alive) return;
    const y = view.scrollTop;
    faces = d.faces; last = -1;
    if (sel) { const have = new Set(faces.map((f) => f.id)); for (const i of [...sel]) if (!have.has(i)) sel.delete(i); }
    cells = faces.map((f, i) => h('div', { class: 'facecell', onclick: (e) => tap(i, e) },
      h('img', { src: `/face/${f.id}`, loading: 'lazy', alt: '' }), zoomBtn(f.id, () => draw())));
    page.replaceChildren(...[
      frozen(h('div', { class: 'page-head' }, h('div', {},
        h('h1', {}, h('a', { class: 'btn icon ghost', href: '#/who', html: icon('back') }), '零散的臉')), faces.length || sel ? button : null),
      h('div', { class: 'tabs' }, Object.entries(KINDS).map(([k, [t]]) => h('button', { class: `tab ${k === kind ? 'on' : ''}`, onclick: () => { if (busy) return; kind = k; limit = 300; sel?.clear(); view.scrollTop = 0; draw(); } }, `${t} ${num(d.counts[k])}`)))),
      hint,
      faces.length ? h('div', { class: 'facegrid' }, cells) : h('div', { class: 'empty', html: `${icon('face')}<h3>沒有零散的臉</h3>` }),
      d.total > faces.length ? h('div', { style: { textAlign: 'center', marginTop: '16px' } }, h('button', { class: 'btn', onclick: () => { if (busy) return; limit += 300; draw(); } }, '載入更多')) : null,
      bar].filter(Boolean));
    paint();
    view.scrollTop = y;
  }
  await draw();
  const off = on('people-changed', (e) => { if (e.detail?.undo) draw(); });
  return () => { alive = false; off(); };
}
