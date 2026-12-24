// 設定、遠端連線（QR code）
import { h, icon, get, post, num, fmtBytes, toast, emit, frozen, confirmDialog } from './ui.js';
import { backupCard, publishCard, portRow } from './system.js';
import { pickFolder, usersCard } from './libraries.js';

const link = (t, href) => h('a', { href, target: '_blank', rel: 'noopener' }, t);

// Tailscale 教學：還沒連上時直接攤開，連上後收起來
function remoteGuide(r) {
  const t = r.tailscale, ok = (v, ...body) => h('li', { class: v ? 'ok' : '' }, ...body);
  return h('details', { class: 'guide', open: !r.serve_ok }, h('summary', {}, '安裝與設定教學'),
    h('ol', {},
      ok(t.installed, h('b', {}, '這台電腦安裝 Tailscale'), h('p', {}, t.installed ? '已經安裝。' : ['到 ', link('tailscale.com/download/windows', 'https://tailscale.com/download/windows'), ' 下載安裝，個人使用免費。'])),
      ok(t.running, h('b', {}, '在這台電腦登入'), h('p', {}, t.running ? '已經登入並連線。' : '點 Windows 右下角的 Tailscale 圖示 →「Log in」，用 Google、Apple 或 Microsoft 帳號登入。')),
      ok(r.serve_ok, h('b', {}, '打開 HTTPS'), h('p', {}, r.serve_ok ? '已經打開。' : ['第一次使用要到 ', link('Tailscale 的 DNS 設定頁', 'https://login.tailscale.com/admin/dns'), '，把「MagicDNS」和「HTTPS Certificates」都打開，再回來按「重新檢查並啟用」。'])),
      ok(false, h('b', {}, '手機安裝 Tailscale'), h('p', {}, link('iPhone', 'https://apps.apple.com/app/tailscale/id1470499037'), '　', link('Android', 'https://play.google.com/store/apps/details?id=com.tailscale.ipn'), '　登入「同一個帳號」，並把連線打開。')),
      ok(false, h('b', {}, '用手機打開時地人'), h('p', {}, '掃描這裡的 QR code，再加到手機主畫面。'))),
    h('p', { class: 'sub' }, 'Tailscale 會把你自己的裝置連成一個私人網路，不會公開在網路上。沒登入你帳號的人連不進來，照片也一直放在這台電腦。'));
}

function remoteCard(r) {
  const flip = async (v) => {
    if (!v && !await confirmDialog('關閉遠端連線？', '關閉後手機就連不進來，如果你現在就是用手機看，畫面會斷線。要再打開只能在這台電腦上操作。', { ok: '關閉', cls: 'danger' })) { emit('route-refresh'); return; }
    try {
      const res = await post(`/api/remote/${v ? 'enable' : 'disable'}`);
      toast(res.ok ? (v ? '遠端連線已啟用' : '已關閉遠端連線') : (res.error || '尚未完成，請看下面的教學'), res.ok ? 'ok' : 'err');
    } catch (e) { toast(e.message, 'err'); }
    emit('route-refresh');
  };
  const card = h('div', { class: 'card' }, h('div', { class: 'setrow', style: { paddingTop: 0 } }, h('h2', { class: 'grow', style: { margin: 0 } }, '在外面用手機連線（Tailscale）'),
    h('label', { class: 'switch' }, h('input', { type: 'checkbox', 'aria-label': '遠端連線', checked: r.enabled, onchange: (e) => flip(e.target.checked) }), h('i'))));
  if (!r.enabled) {
    card.append(h('p', { class: 'sub', style: { marginTop: 0 } }, '目前只能在這台電腦上看。打開後，可以在外面用手機或別台電腦連回來。'), remoteGuide(r));
    return card;
  }
  if (r.remote && r.serve_ok) {
    card.append(
      h('p', { class: 'sub', style: { marginTop: 0 } }, '手機先開啟 Tailscale 並登入同一個帳號，再掃描 QR code 或輸入網址。這個網址只有你自己 Tailscale 網路裡的裝置連得到。'),
      h('div', { class: 'row', style: { alignItems: 'flex-start', gap: '18px' } },
        h('img', { class: 'qr', src: `/api/qr.png?url=${encodeURIComponent(r.remote)}`, alt: 'QR code' }),
        h('div', { class: 'grow', style: { minWidth: '240px' } },
          h('div', { class: 'url' }, r.remote),
          h('div', { class: 'row', style: { margin: '10px 0 14px' } },
            h('button', { class: 'btn sm', html: `${icon('copy')}複製網址`, onclick: async () => { try { await navigator.clipboard.writeText(r.remote); toast('已複製', 'ok'); } catch { toast('請手動選取複製', 'err'); } } }),
            h('a', { class: 'btn sm', href: r.remote, target: '_blank', rel: 'noopener', html: `${icon('link')}開啟` })),
          h('b', {}, '加到手機桌面變成 App'),
          h('ul', { class: 'sub', style: { margin: '6px 0 0', paddingLeft: '20px' } },
            h('li', {}, 'iPhone：用 Safari 開啟 → 下方「分享」→「加入主畫面」'),
            h('li', {}, 'Android：用 Chrome 開啟 → 右上「⋮」→「安裝應用程式」或「加到主畫面」')))));
  } else {
    card.append(
      h('p', {}, h('span', { class: 'badge orange' }, '尚未啟用'), ` ${r.error || (r.tailscale.installed ? 'Tailscale 尚未連線。' : '這台電腦沒有安裝 Tailscale。')}`),
      h('button', { class: 'btn blue', html: `${icon('refresh')}重新檢查並啟用`, onclick: async (e) => {
        e.currentTarget.disabled = true;
        const res = await post('/api/remote/enable');
        toast(res.ok ? '遠端連線已啟用' : (res.error || '啟用失敗'), res.ok ? 'ok' : 'err');
        emit('route-refresh');
      } }));
  }
  card.append(remoteGuide(r));
  return card;
}

export async function connectView(view) {
  const page = h('div', { class: 'page', style: { maxWidth: '820px' } });
  view.replaceChildren(page);
  const r = await get('/api/remote');
  page.replaceChildren(
    frozen(h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, h('span', { class: 'dot' }), '手機掃描連線')))),
    remoteCard(r),
    h('div', { class: 'card' }, h('h2', {}, '這台電腦'), h('div', { class: 'url' }, r.local)));
  return () => {};
}

export async function settingsView(view) {
  const page = h('div', { class: 'page', style: { maxWidth: '900px' } });
  view.replaceChildren(page);
  let alive = true;

  async function draw() {
    let st, r, b, pub;
    try { [st, r, b, pub] = await Promise.all([get('/api/status'), get('/api/remote'), get('/api/backup'), get('/api/publish')]); } catch (e) { toast(e.message, 'err'); return; }
    if (!alive) return;
    const input = h('input', { class: 'input', value: st.photo_dir, placeholder: '例如 D:\\Photos', spellcheck: 'false' });
    const save = async (path) => {
      try {
        await post('/api/settings', { photo_dir: path });
        toast(path ? '已設定，開始掃描' : '已清除', 'ok');
        emit('status-refresh'); setTimeout(draw, 400);
      } catch (e) { toast(e.message, 'err'); }
    };
    const toggle = (checked, onchange) => h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked, onchange: (e) => onchange(e.target.checked) }), h('i'));
    const c = st.counts;
    page.replaceChildren(
      !st.photo_dir ? h('div', { class: 'hello' }, h('img', { src: '/static/icons/icon.svg', alt: '' }),
        h('div', { class: 'grow' }, h('h2', {}, '歡迎使用 時地人 WWW'), h('p', {}, '先指定一個放照片影片的資料夾，程式就會自動依「時間、地點、人物」整理好讓你瀏覽。'))) : null,
      frozen(h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, h('span', { class: 'dot' }), '設定')))),

      h('div', { class: 'card' },
        h('h2', {}, st.libraries.length > 1 ? `照片資料夾（${st.libraries.find((x) => x.id === st.library)?.name}）` : '照片資料夾'),
        h('p', { class: 'sub', style: { marginTop: 0 } }, '這個資料夾（包含所有子資料夾）裡的照片與影片都會被納入。原始檔案不會被更動，除非你使用「整理資料夾」或刪除功能。'),
        h('div', { class: 'row' }, h('div', { class: 'grow', style: { minWidth: '220px' } }, input),
          h('button', { class: 'btn', html: `${icon('folder')}瀏覽…`, onclick: async () => { const p = await pickFolder(input.value); if (p) { input.value = p; save(p); } } }),
          h('button', { class: 'btn blue', onclick: () => save(input.value.trim()) }, '儲存')),
        st.photo_dir && !st.dir_ok ? h('p', {}, h('span', { class: 'badge red' }, '找不到資料夾'), ' 可能是外接硬碟未連接；重新連接後會自動恢復。') : null),

      usersCard(st, () => { emit('status-refresh'); draw(); }),

      h('div', { class: 'card' },
        h('h2', {}, '資料庫'),
        h('div', { class: 'stats' },
          h('div', { class: 'stat' }, h('b', { style: { color: 'var(--blue)' } }, num(c.total)), h('span', {}, `照片 ${num(c.images)}・影片 ${num(c.videos)}`)),
          h('div', { class: 'stat' }, h('b', { style: { color: 'var(--green)' } }, num(c.gps)), h('span', {}, '有 GPS 位置')),
          h('div', { class: 'stat' }, h('b', { style: { color: 'var(--orange)' } }, num(c.named)), h('span', {}, `已命名人物（共 ${num(c.persons)} 位、${num(c.faces)} 張臉）`)),
          h('div', { class: 'stat' }, h('b', {}, fmtBytes(c.bytes)), h('span', {}, '總容量'))),
        h('div', { class: 'row' },
          h('button', { class: 'btn', html: `${icon('refresh')}立即重新掃描`, onclick: (e) => rescan(e.currentTarget) }),
          h('span', { class: 'sub' }, st.scan.last_check ? `上次檢查：${new Date(st.scan.last_check * 1000).toLocaleString('zh-TW')}，新增 ${num(st.scan.last_added)} 個` : `${st.scan.message || ''}`)),
        h('div', { class: 'setrow', style: { marginTop: '10px' } }, h('div', { class: 'grow' }, h('b', {}, '自動偵測新檔案'), h('p', {}, '每隔這段時間檢查資料夾有沒有新增、刪除或搬移的檔案，所有使用者共用。')),
          h('select', { class: 'input', style: { width: 'auto' }, 'aria-label': '自動偵測間隔', onchange: async (e) => {
            try { await post('/api/settings', { rescan_minutes: Number(e.target.value) }); toast('已儲存', 'ok'); } catch (err) { toast(err.message, 'err'); draw(); }
          } }, [...new Set([1, 3, 5, 10, 15, 30, 60, 360, 1440, st.settings.rescan_minutes])].sort((a, b) => a - b).map((m) =>
            h('option', { value: m, selected: m === st.settings.rescan_minutes }, m < 60 ? `每 ${m} 分鐘` : `每 ${m / 60} 小時`)))),
        st.scan.error ? h('p', {}, h('span', { class: 'badge red' }, '注意'), ` ${st.scan.error}`) : null,
        !st.features.ffmpeg ? h('p', {}, h('span', { class: 'badge orange' }, '缺少 ffmpeg'), ' 影片無法產生縮圖與讀取拍攝時間。再執行一次安裝檔就能補裝。') : null),

      h('div', { class: 'card' },
        h('h2', {}, '功能'),
        h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, '人臉辨識'), h('p', {}, st.features.faces ? '在這台電腦上分析照片裡的人臉並自動分類，不會上傳到任何地方。' : (st.features.faces_error || '尚未下載人臉模型。'))),
          toggle(st.settings.faces_enabled, (v) => post('/api/settings', { faces_enabled: v }).then(() => toast(v ? '已開啟人臉辨識' : '已關閉人臉辨識')))),
        h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, '自動補上新國家 / 地區的地名'),
          h('p', {}, `照片出現在還沒有地名資料的國家時，自動從公開地名資料庫 GeoNames 下載該國地名（只會送出國家代碼，不會送出照片座標）。目前已有：${st.geo_packs.map((p) => p.country).join('、') || '無'}`)),
          toggle(st.settings.geo_auto_download, (v) => post('/api/settings', { geo_auto_download: v }).then(() => toast(v ? '已開啟' : '已關閉')))),
        h('div', { class: 'setrow' }, h('div', { class: 'grow' }, h('b', {}, '開機自動啟動'), h('p', {}, '登入 Windows 後自動在背景執行，系統匣會出現時地人圖示。')),
          toggle(r.autostart, async (v) => { const res = await post('/api/autostart', { enabled: v }); toast(res.enabled === v ? (v ? '已設定開機自動啟動' : '已取消開機自動啟動') : '設定失敗', res.enabled === v ? 'ok' : 'err'); draw(); }))),

      backupCard(b),
      remoteCard(r),
      portRow(r),
      publishCard(pub),

      h('div', { class: 'card' }, h('h2', {}, '關於'),
        h('div', { class: 'tri', style: { margin: '4px 0 12px', maxWidth: '180px' } }),
        h('dl', { class: 'kv' }, h('dt', {}, '名稱'), h('dd', {}, '時地人 WWW（When, Where, Who）'), h('dt', {}, '版本'), h('dd', {}, st.version),
          h('dt', {}, '本機網址'), h('dd', {}, r.local),
          h('dt', {}, '地圖'), h('dd', {}, '底圖 © OpenStreetMap，地名資料 © GeoNames (CC BY 4.0)'))));
  }
  async function rescan(btn) {
    btn.disabled = true;
    try {
      const before = (await get('/api/status')).scan.checks;
      await post('/api/scan');
      toast('正在檢查資料夾…');
      emit('status-refresh');
      for (let i = 0; i < 180 && alive; i++) {
        await new Promise((r) => setTimeout(r, 1000));
        const s = (await get('/api/status')).scan;
        if (s.checks <= before) continue;
        toast(s.last_added || s.last_removed ? `新增 ${num(s.last_added)} 個、移除 ${num(s.last_removed)} 個檔案` : '沒有新檔案', 'ok');
        emit('status-refresh');
        break;
      }
    } catch (e) { toast(e.message, 'err'); }
    if (alive) draw();
  }
  await draw();
  return () => { alive = false; };
}
