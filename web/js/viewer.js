// 全螢幕檢視器：照片 / 影片、左右切換、縮放、資訊面板（時 · 人 · 地）、人臉命名
import { h, icon, get, post, num, modal, fmtDateTime, fmtBytes, fmtDur, placeName, toast, confirmDialog, promptDialog,
  isMobile, emit, loadLeaflet, TILE_URL, TILE_ATTR, askDate, learnToast } from './ui.js';

export const staticSource = (items) => ({
  total: items.length, items,
  async item(i) { return this.items[i] || null; },
  async reload() { this.total = this.items.length; },
});

const SRC_NOTE = {
  exif: '照片內記錄的拍攝時間', video: '影片內記錄的拍攝時間',
  manual: '你手動修改的日期', match: '取自另一張相同照片的拍攝時間', icloud: '取自 iCloud 記錄的日期（和手機「照片」顯示的相同）',
  seq: '檔案內沒有拍攝時間，依前後照片推算（存進手機的大約時間）', near: '檔案內沒有拍攝時間，依同一批匯入的前後照片推算（大約日期）',
  made: '圖片內記錄的製作時間（AI 產生的圖片）', about: '檔案內沒有拍攝時間，只能依同一批下載的照片估計，可能差到幾週',
  era: '拍攝時手機的時鐘沒有設定，只能依同一支手機其他照片的時期估計，可能差到一年以上',
  filename: '檔案內沒有拍攝時間，依檔名判斷', mtime: '檔案內沒有拍攝時間，使用檔案修改時間',
};
let personNames = null;
export async function knownNames(force = false) {
  if (!personNames || force) {
    try { personNames = (await get('/api/persons')).persons.filter((p) => p.name).map((p) => p.name); } catch { personNames = []; }
  }
  return personNames;
}

/** 讓使用者替一張臉命名；成功回傳 API 結果 */
// 這張臉所在的整張照片（臉用框標出來），點一下用檢視器打開；看完回到原本的視窗
function facePhoto(faceId, dlg) {
  const pic = h('div', { class: 'askphoto', role: 'button', tabindex: 0, 'aria-label': '打開整張照片', title: '打開整張照片' }, h('div', { class: 'spinner' }));
  const wrap = h('div', { class: 'askwho' }, h('img', { class: 'askface', src: `/face/${faceId}`, alt: '', title: '打開整張照片', onclick: () => open() }),
    h('div', {}, pic, h('small', { class: 'sub' }, '點一下看整張照片')));
  let item = null;
  function open() {
    if (!item) return;
    const back = dlg().box.parentElement;
    back.hidden = true;
    openViewer(staticSource([item]), 0, { mark: (f) => f.id === faceId, check: true,
      onDeleted: () => dlg().close({ deleted: true }), onClose: () => { back.hidden = false; } });
  }
  pic.onclick = open;
  pic.onkeydown = (e) => { if (e.key === 'Enter') open(); };
  get(`/api/faces/${faceId}`).then((d) => {
    item = d.item;
    const [id, kind, , w, hh] = item, [x, y, fw, fh] = d.box;
    const img = h('img', { src: `/thumb/${id}`, alt: '', draggable: 'false' });
    if (w && hh) pic.style.aspectRatio = `${w} / ${hh}`;
    pic.style.setProperty('--r', w && hh ? w / hh : 1);
    pic.replaceChildren(img, h('i', { style: { left: `${x * 100}%`, top: `${y * 100}%`, width: `${fw * 100}%`, height: `${fh * 100}%` } }));
    const big = new Image();                                 // 縮圖先出現，再換成清楚的
    big.onload = () => { img.src = big.src; };
    big.src = kind === 1 ? `/poster/${id}` : `/img/${id}?w=1280`;
  }).catch((e) => pic.replaceChildren(h('span', { class: 'sub' }, e.message)));
  return wrap;
}

// 選一個人物。faces：一次問好幾張臉，上方列出來核對。photo：連同整張照片一起顯示。allowNew：也可以輸入新名字，回傳 { name }（沒有 id）；face：上方顯示正在問的那張臉
export async function pickPerson(title, excludeId, { allowNew = false, face = null, faces = null, photo = true, hint = '' } = {}) {
  const data = await get('/api/persons');
  const list = data.persons.filter((p) => p.id !== excludeId && p.cover);
  return new Promise((resolve) => {
    const search = h('input', { class: 'input', placeholder: allowNew ? '搜尋，或輸入新名字' : '搜尋名字', type: 'search', enterkeyhint: 'done', autocomplete: 'off', style: { marginBottom: '12px' } });
    const grid = h('div', { class: 'people' });
    const add = h('button', { class: 'btn orange newname', hidden: true, onclick: () => dlg.close({ name: search.value.trim() }) });
    const same = () => { const q = search.value.trim().toLowerCase(); return q ? data.persons.find((p) => (p.name || '').toLowerCase() === q) : null; };
    const draw = () => {
      const q = search.value.trim().toLowerCase();
      grid.replaceChildren(...list.filter((p) => !q || p.name.toLowerCase().includes(q))
        .map((p) => h('div', { class: `person ${p.name ? 'named' : ''}`, onclick: () => dlg.close(p) },
          h('img', { class: 'avatar', src: `/face/${p.cover}`, loading: 'lazy', alt: '' }),
          p.name ? h('b', {}, p.name) : h('span', { class: 'sub' }, '未命名'), h('small', {}, `${num(p.count)} 張`))));
      add.hidden = !allowNew || !q || !!same();
      add.textContent = `＋ 新增「${search.value.trim()}」`;
    };
    search.addEventListener('input', draw); draw();
    search.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' || !search.value.trim()) return;
      const p = same();
      if (p && p.id !== excludeId) dlg.close(p); else if (!p && allowNew) dlg.close({ name: search.value.trim() });
    });
    const head = faces ? h('div', { class: 'askfaces' }, faces.map((f) => h('img', { src: `/face/${f}`, alt: '' }))) : face && photo ? facePhoto(face, () => dlg) : face ? h('img', { class: 'askface', src: `/face/${face}`, alt: '' }) : null;
    const dlg = modal({ title, wide: true, body: h('div', {}, head, hint ? h('p', { class: 'sub', style: { margin: '0 0 10px', textAlign: 'center' } }, hint) : null, search, add, grid), onClose: (v) => { window.removeEventListener('hashchange', leave); resolve(v || null); } });
    const leave = () => dlg.close();                         // 從檢視器跳到別的頁面時，這個視窗也收起來
    window.addEventListener('hashchange', leave);
  });
}

// 這張臉是誰：點選現有的人物，或輸入新名字
export async function nameFaceDialog(faceId, current = '', { photo = true } = {}) {
  const t = await pickPerson(current ? `這是誰？（目前：${current}）` : '這是誰？', null, {
    allowNew: true, face: faceId, photo, hint: '點選現有的人物，或輸入新名字。之後會自動在所有照片影片中找出同一個人。' });
  if (!t || t.deleted) return t;                             // deleted：在檢視器裡把這張照片刪掉了
  let res;
  if (t.name) {
    res = await post('/api/faces/name', { face_id: faceId, name: t.name });
    personNames = null;
    learnToast({ undo: res.undo }, `已指定為「${t.name}」，目前共在 ${res.person ? res.person.count : 0} 張照片影片中找到`);
  } else {
    res = await post('/api/faces/assign', { face_ids: [faceId], person_id: t.id });
    learnToast(res, '已歸到這位未命名的人物');
  }
  emit('people-changed');
  return res;
}

// opts.mark(face)：一開始就框出符合的臉；opts.check：從「這是誰？」打開來確認；opts.zoom：並放大到那張臉
export function openViewer(source, index, opts = {}) {
  let cur = index, item = null, detail = null, token = 0, closed = false;
  let showFaces = false, hires = false, mini = null;
  let still = false;                           // 影片先停在找到臉的那個畫面
  const isPic = () => !!item && (item[1] === 0 || still);
  let infoOpen = isMobile() ? false : localStorage.getItem('www.info') !== '0';
  const z = { s: 1, x: 0, y: 0 };

  const title = h('div', { class: 'title' });
  const btn = (ic, label, fn) => h('button', { class: 'vbtn', title: label, 'aria-label': label, onclick: fn, html: icon(ic) });
  const facesBtn = btn('face', '顯示人臉', () => { showFaces = !showFaces; facesBtn.classList.toggle('on', showFaces); drawFaces(); });
  const infoBtn = btn('info', '詳細資訊', () => toggleInfo());
  const dlBtn = h('a', { class: 'vbtn', title: '下載原始檔', html: icon('download') });
  const top = h('div', { class: 'v-top' }, btn('back', '返回', () => close()), title, facesBtn, infoBtn, dlBtn, btn('trash', '刪除（移到資源回收筒）', () => del()));
  const media = h('div', { class: 'v-media' });
  const msg = h('div', { class: 'v-msg', hidden: true });
  const prevBtn = h('button', { class: 'v-nav prev', 'aria-label': '上一個', onclick: () => go(-1), html: icon('left') });
  const nextBtn = h('button', { class: 'v-nav next', 'aria-label': '下一個', onclick: () => go(1), html: icon('right') });
  const playBtn = h('button', { class: 'btn orange v-play', hidden: true, onclick: () => {
    still = false; playBtn.hidden = true; z.s = 1; z.x = 0; z.y = 0;
    media.replaceChildren(h('video', { controls: true, playsinline: true, preload: 'metadata', poster: `/poster/${item[0]}` }));
    fit(); drawFaces(); playVideo(token);
  } }, '播放影片');
  const stage = h('div', { class: 'v-stage' }, media, msg, playBtn, prevBtn, nextBtn);
  const info = h('aside', { class: 'v-info', hidden: !infoOpen });
  const root = h('div', { class: 'viewer' }, top, stage, info);
  document.getElementById('overlay-root').append(root);
  infoBtn.classList.toggle('on', infoOpen);

  // ---------- 開關 ----------
  history.pushState({ viewer: 1 }, '');
  const onPop = () => close(true);
  window.addEventListener('popstate', onPop);
  function close(fromPop = false) {
    if (closed) return;
    closed = true; token++;
    window.removeEventListener('popstate', onPop);
    document.removeEventListener('keydown', onKey);
    window.removeEventListener('resize', fit);
    media.querySelector('video')?.pause();
    root.remove();
    if (!fromPop) history.back();
    opts.onClose && opts.onClose(cur);
  }
  function toggleInfo(force) {
    infoOpen = force ?? !infoOpen;
    info.hidden = !infoOpen; infoBtn.classList.toggle('on', infoOpen);
    if (!isMobile()) localStorage.setItem('www.info', infoOpen ? '1' : '0');
    requestAnimationFrame(fit);
    if (infoOpen) drawInfo();
  }
  function onKey(e) {
    if (document.querySelector('.modal-back:not([hidden])') || e.target.matches('input, textarea')) return;
    if (e.key === 'Escape') close();
    else if (e.key === 'ArrowLeft') go(-1);
    else if (e.key === 'ArrowRight') go(1);
    else if (e.key === 'i' || e.key === 'I') toggleInfo();
    else if (e.key === 'f' || e.key === 'F') facesBtn.click();
    else if (e.key === 'Delete') del();
  }
  document.addEventListener('keydown', onKey);
  window.addEventListener('resize', fit);

  // ---------- 顯示 ----------
  function fit() {
    const el = media.firstElementChild;
    if (!el || !item) return;
    const w = (still && el.naturalWidth) || item[3] || el.naturalWidth || el.videoWidth || 4, hh = (still && el.naturalHeight) || item[4] || el.naturalHeight || el.videoHeight || 3;
    const sw = stage.clientWidth, sh = stage.clientHeight;
    const k = Math.min(sw / w, sh / hh);
    el.style.width = `${Math.max(1, Math.round(w * k))}px`;
    el.style.height = `${Math.max(1, Math.round(hh * k))}px`;
    applyZoom();
  }
  function applyZoom() {
    const el = media.firstElementChild;
    if (el) {
      const mx = Math.max(0, (el.offsetWidth * z.s - stage.clientWidth) / 2), my = Math.max(0, (el.offsetHeight * z.s - stage.clientHeight) / 2);
      z.x = Math.max(-mx, Math.min(mx, z.x)); z.y = Math.max(-my, Math.min(my, z.y));
    }
    media.style.transform = z.s === 1 ? '' : `translate(${z.x}px, ${z.y}px) scale(${z.s})`;
    media.style.setProperty('--z', z.s);
    if (z.s > 1.5 && !hires && item && item[1] === 0 && detail) {      // 放大時換成高解析度
      hires = true;
      const img = media.querySelector('img');
      const big = new Image();
      big.onload = () => { if (img.isConnected) img.src = big.src; };
      big.src = detail.web ? `/orig/${item[0]}` : `/img/${item[0]}?w=6000`;
    }
  }
  function setMsg(text, progress) {
    msg.hidden = !text;
    msg.replaceChildren();
    if (text) msg.append(text, progress != null ? h('div', { class: 'bar' }, h('i', { style: { width: `${Math.round(progress * 100)}%` } })) : '');
  }

  async function show(i) {
    const my = ++token;
    cur = i; hires = false; detail = null; z.s = 1; z.x = 0; z.y = 0; setMsg('');
    media.querySelector('video')?.pause();
    item = await source.item(i);
    if (my !== token) return;
    if (!item) { close(); return; }
    prevBtn.disabled = i <= 0; nextBtn.disabled = i >= source.total - 1;
    title.replaceChildren(h('b', {}, fmtDateTime(item[2])), h('small', {}, `${i + 1} / ${source.total}`));
    dlBtn.href = `/orig/${item[0]}?dl=1`;
    media.replaceChildren(); media.style.transform = '';
    const id = item[0];
    still = !!(opts.zoom || opts.check) && item[1] === 1;
    playBtn.hidden = !still;
    if (still) {
      const img = h('img', { alt: '', draggable: 'false', src: `/poster/${id}` });
      media.append(img);
      try { await img.decode(); } catch { /* 沒有封面時仍可播放 */ }
      if (my !== token) return;
      fit();
    } else if (item[1] === 1) {
      const v = h('video', { controls: true, playsinline: true, preload: 'metadata', poster: `/poster/${id}` });
      media.append(v); fit();
    } else {
      const img = h('img', { alt: '', draggable: 'false', src: `/thumb/${id}` });
      media.append(img); fit();
      const sw = Math.max(stage.clientWidth, stage.clientHeight) * (window.devicePixelRatio || 1);
      const full = new Image();
      full.onload = () => { if (my === token && !hires) { img.src = full.src; } };
      full.onerror = () => { if (my === token) setMsg('這張圖片無法顯示'); };
      full.src = `/img/${id}?w=${sw > 2200 ? 3200 : sw > 1300 ? 2048 : 1280}`;
    }
    try { detail = await get(`/api/media/${id}`); } catch (e) { if (my === token) setMsg(e.message); return; }
    if (my !== token) return;
    const pn = placeName(detail.place);
    title.lastChild.textContent = `${i + 1} / ${source.total}${pn ? `　·　${pn}` : ''}`;
    facesBtn.hidden = !(detail.faces && detail.faces.length);
    drawFaces();
    if (infoOpen) drawInfo();
    if (opts.zoom) zoomToFace();
    if (item[1] === 1 && !still) playVideo(my);
    for (const d of [1, -1]) {                          // 預先載入前後一張
      source.item(i + d).then((n) => { if (n && n[1] === 0 && my === token) new Image().src = `/thumb/${n[0]}`; });
    }
  }

  async function playVideo(my) {
    const v = media.querySelector('video');
    const id = item[0];
    const transcode = async () => {
      setMsg('這個影片格式需要先轉檔才能在瀏覽器播放…', 0);
      try {
        let st = await post(`/api/video/${id}/prepare`);
        while (st.state === 'running' && my === token) {
          setMsg('轉檔中，完成後自動播放…', st.progress || 0);
          await new Promise((r) => setTimeout(r, 800));
          st = await get(`/api/video/${id}/status`);
        }
        if (my !== token) return;
        if (st.state === 'ready') { setMsg(''); v.src = `/video/${id}?t=1`; v.play().catch(() => {}); }
        else setMsg(`無法播放：${st.error || '轉檔失敗'}`);
      } catch (e) { if (my === token) setMsg(e.message); }
    };
    if (detail.play === 'direct') {
      let tried = false;
      v.addEventListener('error', () => { if (!tried && my === token) { tried = true; transcode(); } });
      v.src = `/video/${id}`;
    } else transcode();
  }

  function go(d) {
    const n = cur + d;
    if (n < 0 || n >= source.total) return;
    show(n);
  }

  // ---------- 人臉 ----------
  function drawFaces() {
    media.querySelectorAll('.fbox').forEach((b) => b.remove());
    if (!detail || !detail.faces) return;
    const marked = (f) => isPic() && !!opts.mark?.(f);
    for (const f of detail.faces) {
      if (!showFaces && !marked(f)) continue;
      media.append(h('div', {
        class: `fbox ${f.name ? '' : 'unk'} ${marked(f) ? 'mark' : ''}`, title: f.name || '點一下命名',
        style: { left: `${f.x * 100}%`, top: `${f.y * 100}%`, width: `${f.w * 100}%`, height: `${f.h * 100}%` },
        onclick: (e) => { e.stopPropagation(); nameFace(f); },
      }, h('span', {}, f.name || '這是誰？')));
    }
  }
  function zoomToFace() {
    const f = isPic() && detail.faces.find(opts.mark), el = media.firstElementChild;
    if (!f || !el) return;
    const W = el.offsetWidth, H = el.offsetHeight;
    z.s = Math.max(1, Math.min(8, 0.45 * Math.min(stage.clientWidth / (f.w * W), stage.clientHeight / (f.h * H))));
    z.x = (0.5 - f.x - f.w / 2) * W * z.s; z.y = (0.5 - f.y - f.h / 2) * H * z.s;
    applyZoom();
  }
  async function nameFace(f) {
    if (opts.check) { close(); return; }                     // 從「這是誰？」打開來確認的 → 回去那裡選人
    try {
      const res = await nameFaceDialog(f.id, f.name || '', { photo: false });
      if (!res) return;
      detail = await get(`/api/media/${item[0]}`);
      drawFaces(); drawInfo();
    } catch (e) { toast(e.message, 'err'); }
  }

  // ---------- 資訊面板 ----------
  function drawInfo() {
    if (!detail) { info.replaceChildren(h('div', { class: 'spinner', style: { margin: '30px auto' } })); return; }
    const d = detail;
    const sec = (color, ic, label, ...kids) => h('section', {}, h('h4', {}, h('i', { style: { background: `var(--${color})` }, html: icon(ic) }), label), ...kids);
    const faces = d.faces || [];
    const people = faces.length
      ? h('div', { class: 'fchips' }, faces.map((f) => h('button', {
        class: `fchip ${f.name ? '' : 'unk'}`,
        onclick: () => { if (f.name) { close(); location.hash = `#/who/${f.person_id}`; } else nameFace(f); },
      }, h('img', { src: `/face/${f.id}`, alt: '' }), f.name || '這是誰？')))
      : h('div', { class: 'sub' }, (d.processed & 2) ? '沒有偵測到人臉' : '尚未完成人臉辨識');
    const where = [];
    if (d.lat != null) {
      where.push(h('div', { class: 'big' }, placeName(d.place) || '（此處沒有地名資料）'),
        h('div', { class: 'sub' }, `${d.lat.toFixed(5)}, ${d.lon.toFixed(5)}`),
        h('div', { class: 'minimap' }),
        h('button', { class: 'btn sm green', style: { marginTop: '10px' }, html: `${icon('map')}看這附近拍的照片`, onclick: () => { close(); location.hash = `#/where?lat=${d.lat}&lon=${d.lon}&z=15`; } }));
    } else where.push(h('div', { class: 'sub' }, '這個檔案沒有 GPS 位置資訊'));
    const row = (k, v) => (v ? [h('dt', {}, k), h('dd', {}, v)] : []);
    info.replaceChildren(
      isMobile() ? h('div', { class: 'row', style: { justifyContent: 'flex-end' } }, h('button', { class: 'btn ghost icon', html: icon('x'), onclick: () => toggleInfo(false) })) : null,
      sec('blue', 'clock', '時間 WHEN', h('div', { class: 'big' }, fmtDateTime(d.taken_at)), h('div', { class: 'sub' }, SRC_NOTE[d.taken_src] || ''),
        h('div', { class: 'row', style: { marginTop: '8px' } }, h('button', { class: 'btn sm', html: `${icon('edit')}修改日期`, onclick: async () => {
          const w = await askDate(1, d.taken_at);
          if (!w) return;
          try { await post('/api/dates/set', { ids: [d.id], when: w }); toast('已修改日期', 'ok'); detail = await get(`/api/media/${d.id}`); drawInfo(); emit('library-changed'); } catch (e) { toast(e.message, 'err'); }
        } }), d.taken_orig ? h('button', { class: 'btn sm ghost', onclick: async () => {
          await post('/api/dates/reset', { ids: [d.id] }); toast('已還原成原本的日期', 'ok'); detail = await get(`/api/media/${d.id}`); drawInfo(); emit('library-changed');
        } }, '還原') : null)),
      sec('green', 'pin', '地點 WHERE', ...where),
      sec('orange', 'users', '人物 WHO', people),
      sec('navy', d.kind === 1 ? 'video' : 'image', '檔案', h('dl', {},
        ...row('名稱', d.name), ...row('分類', d.category_name), ...row('位置', d.path), ...row('大小', fmtBytes(d.size)),
        ...row('尺寸', d.width ? `${d.width} × ${d.height}` : ''), ...row('長度', d.kind === 1 ? fmtDur(d.duration) : ''),
        ...row('相機', d.camera), ...row('編碼', d.vcodec), ...row('備註', d.error))),
    );
    if (d.lat != null) {
      loadLeaflet().then((L) => {
        const box = info.querySelector('.minimap');
        if (!box || !box.isConnected) return;
        mini = L.map(box, { zoomControl: false, attributionControl: false, dragging: false, scrollWheelZoom: false, doubleClickZoom: false, touchZoom: false, keyboard: false }).setView([d.lat, d.lon], 12);
        L.tileLayer(TILE_URL, { attribution: TILE_ATTR, maxZoom: 19 }).addTo(mini);
        L.circleMarker([d.lat, d.lon], { radius: 8, color: '#fff', weight: 3, fillColor: '#24B54B', fillOpacity: 1 }).addTo(mini);
      }).catch(() => {});
    }
  }

  // ---------- 刪除 ----------
  async function del() {
    if (!item) return;
    const ok = await confirmDialog('移到資源回收筒？', '這個檔案會從照片資料夾移到 Windows 資源回收筒，之後可以從回收筒還原。', { ok: '移到回收筒', cls: 'danger' });
    if (!ok) return;
    try {
      const res = await post('/api/delete', { ids: [item[0]] });
      if (res.failed.length) throw new Error(`刪除失敗：${res.failed[0].error}`);
      toast('已移到資源回收筒', 'ok');
      emit('status-refresh');
      if (source.items) source.items.splice(cur, 1);
      await source.reload(true);
      opts.onDeleted && opts.onDeleted(item[0]);
      if (!source.total) close(); else show(Math.min(cur, source.total - 1));
    } catch (e) { toast(e.message, 'err'); }
  }

  // ---------- 手勢：滑動切換、雙擊 / 滾輪 / 雙指縮放、拖曳平移 ----------
  const pts = new Map();
  let start = null, pinch = null, lastTap = 0;
  const zoomAt = (ns, cx, cy) => {
    ns = Math.max(1, Math.min(8, ns));
    const r = stage.getBoundingClientRect();
    const ox = cx - r.left - r.width / 2, oy = cy - r.top - r.height / 2;
    z.x = ox - (ox - z.x) * (ns / z.s); z.y = oy - (oy - z.y) * (ns / z.s); z.s = ns;
    if (ns === 1) { z.x = 0; z.y = 0; }
    applyZoom();
  };
  stage.addEventListener('wheel', (e) => {
    if (!isPic()) return;
    e.preventDefault();
    zoomAt(z.s * (e.deltaY < 0 ? 1.2 : 1 / 1.2), e.clientX, e.clientY);
  }, { passive: false });
  stage.addEventListener('pointerdown', (e) => {
    if (e.target.closest('.v-nav, .v-play, .fbox') || (e.target.tagName === 'VIDEO' && e.pointerType === 'mouse')) return;
    pts.set(e.pointerId, e);
    if (pts.size === 1) start = { x: e.clientX, y: e.clientY, zx: z.x, zy: z.y, t: Date.now(), moved: false };
    if (pts.size === 2) {
      const [a, b] = [...pts.values()];
      pinch = { d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY), s: z.s };
      start = null;
    }
  });
  stage.addEventListener('pointermove', (e) => {
    if (!pts.has(e.pointerId)) return;
    pts.set(e.pointerId, e);
    if (pinch && pts.size === 2 && isPic()) {
      const [a, b] = [...pts.values()];
      zoomAt(pinch.s * Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) / pinch.d, (a.clientX + b.clientX) / 2, (a.clientY + b.clientY) / 2);
    } else if (start) {
      const dx = e.clientX - start.x, dy = e.clientY - start.y;
      if (Math.abs(dx) + Math.abs(dy) > 6) start.moved = true;
      if (z.s > 1) { z.x = start.zx + dx; z.y = start.zy + dy; applyZoom(); }
      else if (e.pointerType !== 'mouse') media.style.transform = `translate(${dx}px, ${Math.max(0, dy) * .6}px)`;
    }
  });
  const up = (e) => {
    if (!pts.has(e.pointerId)) return;
    pts.delete(e.pointerId);
    if (pts.size < 2) pinch = null;
    if (!start || pts.size) return;
    const dx = e.clientX - start.x, dy = e.clientY - start.y, s = start;
    start = null;
    if (z.s > 1) return;
    media.style.transform = '';
    if (e.pointerType !== 'mouse' && s.moved) {
      if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.3) return go(dx < 0 ? 1 : -1);
      if (dy > 110 && Math.abs(dy) > Math.abs(dx) * 1.5) return close();
    }
    if (!s.moved && isPic()) {            // 雙擊 / 雙點縮放
      const now = Date.now();
      if (now - lastTap < 320) { zoomAt(z.s > 1 ? 1 : 2.5, e.clientX, e.clientY); lastTap = 0; } else lastTap = now;
    }
  };
  stage.addEventListener('pointerup', up);
  stage.addEventListener('pointercancel', up);
  stage.addEventListener('dblclick', (e) => { if (z.s > 1 && e.pointerType === 'mouse') zoomAt(1, e.clientX, e.clientY); });

  show(cur);
  return { close };
}
