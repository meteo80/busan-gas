// 인터넷이 약해도 앱이 열리도록 같은 폴더 파일을 저장해 둔다. 새 파일을 먼저 받고, 3초 안에 못 받으면 저장본으로 연다.
// __VER__ 는 배포할 때 자동으로 바뀐다 (index.html의 APP_VER와 같은 값).
const CACHE = 'busan-gas-__VER__';
const SHELL = ['./', './manifest.webmanifest', './icons/icon-192.png', './icons/icon-512.png', './icons/apple-touch-icon.png', './icons/favicon-32.png', './data/B027.json'];
const WAIT = 3000;
self.addEventListener('install', e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
// 같은 주소(meteo80.github.io)의 다른 앱 저장본은 건드리지 않는다
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('busan-gas-') && k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url), base = new URL('./', self.registration.scope).pathname;
  if (r.method !== 'GET' || u.origin !== location.origin || !u.pathname.startsWith(base) || u.pathname === base + 'sw.js') return;
  const key = u.origin + u.pathname;
  const net = fetch(r, { cache: 'no-cache' }).then(res => {
    if (!res.ok) return res;
    const c = res.clone();
    return caches.open(CACHE).then(x => x.put(key, c)).then(() => res, () => res);
  });
  e.waitUntil(net.then(() => { }, () => { }));
  e.respondWith((async () => {
    const res = await Promise.race([net.catch(() => null), new Promise(ok => setTimeout(ok, WAIT, null))]);
    if (res && res.status < 500) return res;
    return (await (await caches.open(CACHE)).match(key)) || net;
  })());
});
