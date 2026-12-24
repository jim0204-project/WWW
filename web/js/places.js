// 地點（Where）：全球地圖 + 目前地圖範圍內拍攝的照片影片
import { h, icon, get, num, toast, modal, isMobile, loadLeaflet, TILE_URL, TILE_ATTR, on, libId, frozen } from './ui.js';
import { MediaGrid, filterBar, filterParams, placeListEl } from './grid.js';
import { openViewer, staticSource } from './viewer.js';
import { selectMode } from './select.js';

export async function placesView(view, params) {
  const filters = {};
  let grid = null, picking = null, map = null, layer = null, alive = true, timer = 0, reqNo = 0, placesData = null;
  const mapEl = h('div', { id: 'map' });
  const areaTitle = h('b', {}, '此區域');
  const areaCount = h('span', { class: 'badge green' }, '…');
  const scrollBox = h('div', { class: 'areascroll' });
  const sub = h('p', {}, ' ');
  const bar = filterBar({ filters, hide: ['place'], onChange: () => { picking?.stop(); refresh(true); loadSummary(); } });
  const selBtn = h('button', { class: 'btn sm', style: { marginLeft: 'auto' } }), selBar = h('div', { class: 'stickybar', hidden: true });
  const listBtn = h('button', { class: 'btn', html: `${icon('list')}地點清單`, onclick: () => openList() });
  const worldBtn = h('button', { class: 'btn icon', title: '顯示全部', html: icon('globe'), onclick: () => fitAll() });
  const page = h('div', { class: 'page' },
    frozen(h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, h('span', { class: 'dot' }), '地點'), sub), h('div', { class: 'row' }, listBtn)), bar.el),
    h('div', { class: 'where' },
      h('div', { class: 'mapbox' }, mapEl, h('div', { class: 'map-tools' }, worldBtn)),
      h('div', { class: 'areapanel' }, h('header', {}, h('span', { html: icon('pin'), style: { color: 'var(--green)', display: 'flex' } }), areaTitle, areaCount, selBtn), scrollBox)), selBar);
  view.replaceChildren(page);

  const fixed = () => filterParams({}, filters);

  async function loadSummary() {
    try {
      placesData = await get('/api/places', fixed());
      if (!alive) return;
      const countries = new Set(placesData.places.map((p) => p.cc)).size;
      sub.textContent = `${num(placesData.with_gps)} 個項目有 GPS 位置（共 ${num(placesData.total)} 個），分布在 ${countries} 個國家 / 地區、${placesData.places.length} 個地點。拖曳或縮放地圖，${isMobile() ? '下方' : '右側'}會列出該區域拍攝的照片影片。`;
    } catch (e) { toast(e.message, 'err'); }
  }

  let L;
  try { L = await loadLeaflet(); } catch (e) { toast(e.message, 'err'); return () => {}; }
  if (!alive) return () => {};
  map = L.map(mapEl, { worldCopyJump: true, minZoom: 1, zoomSnap: 0.5, zoomControl: !isMobile() });
  L.tileLayer(TILE_URL, { attribution: TILE_ATTR, maxZoom: 19 }).addTo(map);
  layer = L.layerGroup().addTo(map);

  grid = new MediaGrid({
    host: scrollBox, scroller: isMobile() ? view : scrollBox, fixed: { gps: '1' }, filters, rail: false,
    onCount: (n) => { areaCount.textContent = num(n); },
    onOpen: (i) => openViewer(grid, i),
    empty: { title: '這個區域沒有照片', text: '移動或縮小地圖看看其他地方' },
  });

  picking = selectMode({ grid, button: selBtn, bar: selBar, exit: true, onDeleted: () => { refresh(); loadSummary(); } });

  function bboxOf() {
    const b = map.getBounds();
    let w = b.getWest(), e = b.getEast();
    if (e - w >= 360) { w = -180; e = 180; } else { w = L.Util.wrapNum(w, [-180, 180], true); e = L.Util.wrapNum(e, [-180, 180], true); }
    return [w, Math.max(-90, b.getSouth()), e, Math.min(90, b.getNorth())].map((v) => v.toFixed(6)).join(',');
  }

  async function openCluster(c) {
    const [lat, lon, n, , w, s, e, nn] = c;
    const tight = (e - w) < 0.0004 && (nn - s) < 0.0004;
    if (n > 1 && !tight && map.getZoom() < 17.5) {
      map.fitBounds([[s, w], [nn, e]], { padding: [70, 70], maxZoom: 18 });
      return;
    }
    const pad = 0.00002;
    const d = await get('/api/media', { ...fixed(), bbox: [w - pad, s - pad, e + pad, nn + pad].join(','), limit: 500 });
    if (d.items.length) openViewer(staticSource(d.items), 0, { onDeleted: () => refresh(true) });
    else map.setView([lat, lon], Math.min(18, map.getZoom() + 2));
  }

  async function refresh(force = false) {
    if (!alive || !map) return;
    const no = ++reqNo;
    const bbox = bboxOf();
    try {
      const data = await get('/api/map', { ...fixed(), bbox, zoom: map.getZoom() });
      if (no !== reqNo || !alive) return;
      layer.clearLayers();
      for (const c of data.clusters) {
        const ic = L.divIcon({ className: '', iconSize: [58, 58], iconAnchor: [29, 67],
          html: `<div class="mk" style="background-image:url(/thumb/${c[3]})">${c[2] > 1 ? `<b>${c[2] > 9999 ? '9999+' : c[2]}</b>` : ''}</div>` });
        L.marker([c[0], c[1]], { icon: ic, riseOnHover: true }).on('click', () => openCluster(c)).addTo(layer);
      }
    } catch (e) { toast(e.message, 'err'); }
    if (force || bbox !== grid.fixed.bbox) grid.setFixed({ gps: '1', bbox });
    try { sessionStorage.setItem(`www.map.${libId}`, JSON.stringify({ c: map.getCenter(), z: map.getZoom() })); } catch { /* ignore */ }
  }

  async function fitAll() {
    const data = await get('/api/map', { ...fixed(), zoom: 1 });
    if (!data.clusters.length) { map.setView([23.7, 121], 7); return; }
    let w = 180, s = 90, e = -180, n = -90;
    for (const c of data.clusters) { w = Math.min(w, c[4]); s = Math.min(s, c[5]); e = Math.max(e, c[6]); n = Math.max(n, c[7]); }
    if (e - w < 0.01 && n - s < 0.01) map.setView([(s + n) / 2, (w + e) / 2], 13);
    else map.fitBounds([[s, w], [n, e]], { padding: [50, 50], maxZoom: 14 });
  }

  function openList() {
    if (!placesData) return;
    const fit = (list) => {
      let w = 180, s = 90, e = -180, n = -90;
      for (const p of list) { w = Math.min(w, p.bounds[0]); s = Math.min(s, p.bounds[1]); e = Math.max(e, p.bounds[2]); n = Math.max(n, p.bounds[3]); }
      dlg.close();
      if (e - w < 0.01 && n - s < 0.01) map.setView([(s + n) / 2, (w + e) / 2], 14);
      else map.fitBounds([[s, w], [n, e]], { padding: [50, 50], maxZoom: 15 });
      if (isMobile()) view.scrollTop = 0;
    };
    const dlg = modal({
      title: '拍攝過的地點', wide: true,
      body: placeListEl(placesData.places, {
        onCountry: (c) => fit([...c.regions.values()].flatMap((r) => r.places)),
        onRegion: (c, r) => fit(r.places),
        onPlace: (p) => fit([p]),
      }),
    });
  }

  map.on('moveend', () => { clearTimeout(timer); timer = setTimeout(refresh, 220); });
  loadSummary();
  let saved = null;
  try { saved = JSON.parse(sessionStorage.getItem(`www.map.${libId}`) || 'null'); } catch { /* ignore */ }
  if (params.lat && params.lon) map.setView([Number(params.lat), Number(params.lon)], Number(params.z) || 15);
  else if (saved && saved.c) map.setView([saved.c.lat, saved.c.lng], saved.z);
  else { map.setView([23.7, 121], 7, { animate: false }); await fitAll(); }
  setTimeout(() => { map && map.invalidateSize(); refresh(true); }, 60);

  const off = on('library-changed', () => { loadSummary(); refresh(); });
  return () => { alive = false; off(); clearTimeout(timer); grid?.destroy(); map?.remove(); map = null; };
}
