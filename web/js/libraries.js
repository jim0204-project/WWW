// 使用者（照片庫）：切換、新增、改名、移除；以及共用的資料夾選擇器
import { h, icon, get, post, toast, modal, confirmDialog, promptDialog, switchLibrary } from './ui.js';

export async function pickFolder(current, title = '選擇照片資料夾') {
  return new Promise((resolve) => {
    let cur = current || '';
    const pathEl = h('div', { class: 'url', style: { marginBottom: '10px' } });
    const list = h('div', { class: 'fslist' });
    async function go(path) {
      try {
        const d = await get('/api/fs', { path });
        cur = d.path;
        pathEl.textContent = d.path || '選擇磁碟機';
        list.replaceChildren();
        if (d.path) list.append(h('button', { onclick: () => go(d.parent || ''), html: `${icon('back')}<span>上一層</span>` }));
        for (const q of d.quick || []) list.append(h('button', { onclick: () => go(q.path), html: `${icon('folder')}<span><b>${q.name}</b>　<small class="sub">${q.path}</small></span>` }));
        for (const x of d.dirs) list.append(h('button', { onclick: () => go(x.path) }, h('span', { html: icon('folder'), style: { display: 'flex' } }), x.name));
        if (d.path && !d.dirs.length) list.append(h('div', { class: 'sub', style: { padding: '12px' } }, '（這裡沒有子資料夾）'));
      } catch (e) { toast(e.message, 'err'); }
    }
    modal({
      title, body: h('div', {}, pathEl, list),
      actions: [{ label: '取消', value: null }, { label: '使用這個資料夾', cls: 'blue', onclick: () => (cur ? cur : (toast('請先進入一個資料夾', 'err'), false)) }],
      onClose: (v) => resolve(v || null),
    });
    go(cur).catch(() => go(''));
  });
}

const initial = (name) => [...name][0] || '?';
const COLORS = ['var(--blue)', 'var(--orange)', 'var(--green)', '#7C8CF8'];
const badge = (libs, x) => h('span', { class: 'lib-ava', style: { background: COLORS[libs.indexOf(x) % COLORS.length] } }, initial(x.name));

export function drawLibButtons(st) {
  const cur = st.libraries.find((x) => x.id === st.library);
  if (!cur) return;
  for (const id of ['lib-btn', 'lib-btn-m']) {
    const b = document.getElementById(id);
    b.hidden = false;
    b.title = '切換使用者';
    b.setAttribute('aria-label', `目前使用者：${cur.name}，按一下切換`);
    b.replaceChildren(badge(st.libraries, cur), h('span', { class: 'nm' }, cur.name), h('span', { class: 'ar', html: icon('down') }));
    b.onclick = () => openSwitcher(st);
  }
}

function openSwitcher(st) {
  const m = modal({
    title: '切換使用者',
    body: h('div', { class: 'liblist' },
      st.libraries.map((x) => h('button', {
        class: x.id === st.library ? 'on' : '',
        onclick: () => { if (x.id === st.library) m.close(); else switchLibrary(x.id); },
      }, badge(st.libraries, x), h('span', { class: 'grow' }, h('b', {}, x.name), h('small', {}, x.photo_dir || '尚未設定資料夾')),
        x.id === st.library ? h('span', { html: icon('check') }) : null)),
      h('button', { onclick: () => { m.close(); addUser(); } }, h('span', { class: 'lib-ava add', html: icon('plus') }), h('span', { class: 'grow' }, h('b', {}, '新增使用者'), h('small', {}, '指定另一個照片資料夾')))),
  });
}

export function addUser() {
  const name = h('input', { class: 'input', placeholder: '例如：太太', maxlength: 30, autocomplete: 'off' });
  const dir = h('input', { class: 'input', placeholder: '例如 D:\\太太手機備份', spellcheck: 'false' });
  modal({
    title: '新增使用者',
    body: h('div', {},
      h('p', { class: 'sub', style: { marginTop: 0 } }, '每位使用者有自己的照片資料夾、時間軸、地圖與人物，互不混在一起。'),
      h('label', { class: 'fld' }, '名稱', name),
      h('label', { class: 'fld' }, '照片資料夾', dir),
      h('button', { class: 'btn', style: { marginTop: '8px' }, html: `${icon('folder')}瀏覽…`, onclick: async () => { const p = await pickFolder(dir.value); if (p) dir.value = p; } })),
    actions: [{ label: '取消', value: null }, {
      label: '新增並切換', cls: 'blue', onclick: async () => {
        const r = await post('/api/libraries', { name: name.value, photo_dir: dir.value });
        switchLibrary(r.id);
      },
    }],
  });
  setTimeout(() => name.focus(), 30);
}

export function usersCard(st, refresh) {
  const rename = async (x) => {
    const n = await promptDialog('更改名稱', { value: x.name });
    if (!n || n === x.name) return;
    try { await post(`/api/libraries/${x.id}/rename`, { name: n }); toast('已更名', 'ok'); refresh(); } catch (e) { toast(e.message, 'err'); }
  };
  const remove = async (x) => {
    if (!await confirmDialog(`移除「${x.name}」？`, `會刪除「${x.name}」的索引、縮圖與已命名的人物，無法復原。\n資料夾裡的照片影片原檔完全不會動。`, { ok: '移除', cls: 'danger' })) return;
    try {
      await post(`/api/libraries/${x.id}/remove`);
      if (x.id === st.library) switchLibrary(0); else { toast('已移除', 'ok'); refresh(); }
    } catch (e) { toast(e.message, 'err'); }
  };
  return h('div', { class: 'card' },
    h('h2', {}, '使用者'),
    h('p', { class: 'sub', style: { marginTop: 0 } }, '可以替家人各設一個照片資料夾，點左上角（手機為右上角）的名字隨時切換。每台裝置會記住自己上次選的使用者。'),
    st.libraries.map((x) => h('div', { class: 'setrow' }, badge(st.libraries, x),
      h('div', { class: 'grow' }, h('b', {}, x.name), x.id === st.library ? h('span', { class: 'badge green', style: { marginLeft: '8px' } }, '目前') : null, h('p', { style: { wordBreak: 'break-all' } }, x.photo_dir || '尚未設定資料夾')),
      h('div', { class: 'row' },
        x.id !== st.library ? h('button', { class: 'btn sm', onclick: () => switchLibrary(x.id) }, '切換') : null,
        h('button', { class: 'btn sm', onclick: () => rename(x) }, '改名'),
        st.libraries.length > 1 ? h('button', { class: 'btn sm', onclick: () => remove(x) }, '移除') : null))),
    h('div', { class: 'row', style: { marginTop: '10px' } }, h('button', { class: 'btn blue', onclick: addUser, html: `${icon('plus')}新增使用者` })));
}
