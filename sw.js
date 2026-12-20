const V="huez-v5",SHELL=["./","data.json","pistes.json","index.html","manifest.webmanifest","icon-192.png","icon-512.png"];
self.addEventListener("install",e=>{e.waitUntil(caches.open(V).then(c=>c.addAll(SHELL)).then(()=>self.skipWaiting()))});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==V).map(x=>caches.delete(x)))).then(()=>self.clients.claim()))});
self.addEventListener("fetch",e=>{
  const u=new URL(e.request.url);
  if(e.request.method!=="GET"||u.origin!==location.origin)return;
  if(u.pathname.endsWith("data.json")){ /* réseau d'abord, mémoire en secours hors ligne */
    e.respondWith(fetch(e.request).then(r=>{const c=r.clone();caches.open(V).then(x=>x.put("data.json",c));return r}).catch(()=>caches.match("data.json")));return}
  e.respondWith(caches.match(e.request).then(m=>{const n=fetch(e.request).then(r=>{caches.open(V).then(x=>x.put(e.request,r.clone()));return r}).catch(()=>m);return m||n}));
});
