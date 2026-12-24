// 設定頁：資料庫備份與還原、埠號、程式碼備份（GitHub）與安裝檔
import { h, icon, get, post, num, fmtBytes, toast, modal, confirmDialog } from './ui.js';
import { pickFolder } from './libraries.js';

const when = (t) => new Date(t * 1000).toLocaleString('zh-TW', { year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// 程式重新啟動時的畫面；好了就重新載入（換埠號時改開新網址）
async function restarting(text, port = null) {
  const msg = h('p', {}, text);
  modal({ title: '重新啟動中', body: h('div', { class: 'restart' }, h('div', { class: 'spinner' }), msg) });
  const to = new URL(location.href);
  if (port) to.port = port;
  await wait(4000);
  for (let i = 0; i < 90; i++) {
    try {
      if (port) await fetch(`${to.origin}/favicon.ico`, { mode: 'no-cors', cache: 'no-store' });
      else if (!(await fetch('/api/status', { cache: 'no-store' })).ok) throw new Error();
      if (port) location.href = to.href; else location.reload();
      return;
    } catch { await wait(1500); }
  }
  msg.textContent = '等很久了還沒好。請到電腦前，用桌面捷徑重新打開時地人。';
}

export function backupCard(b0) {
  const card = h('div', { class: 'card' });
  let busy = false;
  const save = async (body) => { try { draw(await post('/api/backup/settings', body)); return true; } catch (e) { toast(e.message, 'err'); return false; } };
  async function run(btn) {
    if (busy) return;
    busy = true; btn.disabled = true; btn.textContent = '備份中…';
    try { await post('/api/backup/run'); toast('備份完成', 'ok'); } catch (e) { toast(e.message, 'err'); }
    busy = false;
    try { draw(await get('/api/backup')); } catch { btn.disabled = false; }
  }
  async function restore(x) {
    const ok = await confirmDialog(`還原 ${when(x.at)} 的備份？`, '人名、日期修正、分類和設定都會變回備份當時的內容，之後的修改會不見。照片原檔不會變動。\n目前的資料庫會先留在程式資料夾裡（data\\還原前-…），接著程式會重新啟動。', { ok: '還原', cls: 'danger' });
    if (!ok) return;
    toast('正在檢查備份檔…');
    try { await post('/api/backup/restore', { name: x.name }); restarting('正在換上備份的資料，大約一分鐘內會自動回來。'); } catch (e) { toast(e.message, 'err'); }
  }
  function draw(b) {
    const last = b.backups.find((x) => !x.bad);
    const rows = b.backups.map((x) => h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, when(x.at)),
      h('p', {}, x.bad ? '檔案損壞，無法還原' : `${fmtBytes(x.size)}・${x.libraries.map((l) => `${l.name}：${num(l.media)} 個項目、${num(l.named)} 位人物`).join('；')}`)),
      x.bad ? null : h('button', { class: 'btn sm', onclick: () => restore(x) }, '還原')));
    card.replaceChildren(
      h('h2', {}, '資料庫備份'),
      h('p', { class: 'sub', style: { marginTop: 0 } }, '備份人名、日期修正、分類、地點和設定。照片原檔不在裡面，請另外備份。'),
      h('div', { class: 'setrow' }, h('div', { class: 'grow', style: { minWidth: 0 } }, h('b', {}, '備份資料夾'), h('p', { style: { wordBreak: 'break-all' } }, b.dir || '還沒選擇。建議選另一顆硬碟或隨身碟。')),
        h('button', { class: `btn ${b.dir ? '' : 'blue'}`, html: `${icon('folder')}${b.dir ? '更換' : '選擇'}`, onclick: async () => { const p = await pickFolder(b.dir, '選擇備份資料夾'); if (p && await save({ dir: p })) toast('已設定備份資料夾', 'ok'); } })),
      b.dir && !b.dir_ok ? h('p', {}, h('span', { class: 'badge red' }, '找不到資料夾'), ' 可能是外接硬碟沒有接上。') : null,
      b.dir && b.dir_ok && b.same_drive ? h('p', {}, h('span', { class: 'badge orange' }, '同一顆磁碟'), ' 這個資料夾和程式在同一個磁碟機，硬碟壞掉時會一起不見，建議換到另一顆。') : null,
      b.error ? h('p', {}, h('span', { class: 'badge red' }, '注意'), ` ${b.error}`) : null,
      ...(b.dir ? [
        h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, '自動備份'), h('p', {}, `保留最近 ${b.keep} 份，舊的自動刪掉。`)),
          h('select', { class: 'input', style: { width: 'auto' }, 'aria-label': '自動備份間隔', onchange: (e) => save({ days: Number(e.target.value) }) },
            [[1, '每天'], [7, '每週'], [0, '不自動']].map(([v, t]) => h('option', { value: v, selected: v === b.days }, t)))),
        h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, '一起備份分類模型'), h('p', {}, '約 345 MB，只複製一次。換新電腦時要靠它才能自動分類。')),
          h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked: b.models, onchange: (e) => save({ models: e.target.checked }) }), h('i'))),
        h('div', { class: 'row', style: { marginTop: '8px' } }, h('button', { class: 'btn blue', disabled: !b.dir_ok || b.running, onclick: (e) => run(e.currentTarget) }, b.running ? '備份中…' : '立即備份'),
          h('span', { class: 'sub' }, last ? `上次備份：${when(last.at)}` : '還沒有備份過')),
        rows.length ? h('details', { class: 'guide bklist', open: false }, h('summary', {}, `備份清單與還原（${rows.length} 份）`), rows) : null] : []));
  }
  draw(b0);
  return card;
}

export function portRow(r) {
  const input = h('input', { class: 'input', type: 'number', min: 1024, max: 65535, value: r.port, inputmode: 'numeric', style: { width: '110px' }, 'aria-label': '埠號' });
  const go = async () => {
    const port = Number(input.value);
    if (port === r.port) { toast('埠號沒有變'); return; }
    if (!await confirmDialog(`把埠號改成 ${port}？`, `網址會變成 http://127.0.0.1:${port}，程式會重新啟動。\n手機主畫面上的時地人會打不開，要用新網址重新加入一次。`, { ok: '更改並重新啟動', cls: 'orange' })) return;
    try { await post('/api/port', { port }); restarting('正在換到新的埠號，好了會自動打開新網址。', port); } catch (e) { toast(e.message, 'err'); }
  };
  return h('div', { class: 'card' }, h('h2', {}, '埠號'),
    h('p', { class: 'sub', style: { marginTop: 0 } }, '網址最後面的數字。只有和別的程式衝突時才需要更改。'),
    h('div', { class: 'row' }, input, h('button', { class: 'btn', onclick: go }, '更改')));
}

export function publishCard(p0) {
  if (!p0.available) return null;
  const card = h('div', { class: 'card' });
  const save = async (body) => {
    try { draw(await post('/api/publish/settings', body)); return true; } catch (e) {
      if (e.status === 409 && !body.allow_public) {
        return await confirmDialog('這個倉庫是公開的', '任何人都能看到程式碼、下載安裝檔，但改不到你的倉庫。\n照片、人名、資料庫和設定不會上傳。', { ok: '使用公開倉庫', cls: 'orange' }) ? save({ ...body, allow_public: true }) : false;
      }
      toast(e.message, 'err'); return false;
    }
  };
  async function run() {
    try {
      await post('/api/publish/run');
      for (let i = 0; i < 300 && card.isConnected; i++) {
        await wait(1200);
        const p = await get('/api/publish');
        draw(p);
        if (!p.running) { toast(p.error || '完成', p.error ? 'err' : 'ok'); return; }
      }
    } catch (e) { toast(e.message, 'err'); }
  }
  function draw(p) {
    const url = h('input', { class: 'input', value: p.url || '', placeholder: 'https://github.com/帳號/倉庫名稱', spellcheck: 'false', autocapitalize: 'off' });
    card.replaceChildren(
      h('h2', {}, '程式碼備份與安裝檔'),
      h('p', { class: 'sub', style: { marginTop: 0 } }, '程式有變動時，會自動重做安裝檔並上傳到你的 GitHub 倉庫。只上傳程式碼，照片、人名、資料庫和設定都留在這台電腦。'),
      h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, '安裝檔'), h('p', {}, p.installer ? `${p.installer.version} 版・${fmtBytes(p.installer_size)}・${when(p.installer.built)} 製作。給別人執行就能安裝，會自動從 GitHub 抓最新版。` : '還沒有製作。')),
        p.installer ? h('a', { class: 'btn', href: '/api/installer', html: `${icon('download')}下載` }) : null),
      h('div', { style: { borderTop: '1px solid var(--line)', padding: '12px 0' } }, h('b', {}, 'GitHub 倉庫'), p.public ? h('span', { class: 'badge', style: { marginLeft: '8px' } }, '公開') : null,
        h('div', { class: 'row', style: { marginTop: '6px' } }, h('div', { class: 'grow', style: { minWidth: '220px' } }, url),
          p.url && p.public ? h('button', { class: 'btn', onclick: async () => { try { await navigator.clipboard.writeText(p.url.replace(/\.git$/, '')); toast('已複製，傳給對方就能下載安裝檔', 'ok'); } catch { toast(p.url.replace(/\.git$/, '')); } } }, '複製連結') : null,
          h('button', { class: 'btn', onclick: async () => { if (await save({ url: url.value })) toast(url.value.trim() ? '已設定，按「立即上傳」開始' : '已取消', 'ok'); } }, '儲存'))),
      p.url ? h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, '自動上傳'), h('p', {}, '每小時檢查一次，有變動才上傳。')),
        h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked: p.auto, onchange: (e) => save({ auto: e.target.checked }) }), h('i'))) : null,
      p.error ? h('p', {}, h('span', { class: 'badge red' }, '沒有上傳'), ` ${p.error}`) : null,
      p.url ? h('div', { class: 'row', style: { marginTop: '8px' } }, h('button', { class: 'btn blue', disabled: p.running, onclick: run }, p.running ? `${p.message || '處理中'}…` : '立即上傳'),
        h('span', { class: 'sub' }, p.last_push ? `上次上傳：${when(p.last_push)}` : '還沒有上傳過')) : null);
  }
  draw(p0);
  return card;
}
