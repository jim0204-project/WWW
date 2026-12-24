// 時地人 WWW service worker：只為了讓手機可以「安裝成 App」。
// 照片與資料一律即時向電腦讀取，不做離線快取。
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
