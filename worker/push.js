// 價值台股推播後端（Cloudflare Worker，免費方案）：收手機的推播訂閱，盤後更新時把通知推到 iPhone／Android／電腦。
// 由 .github/workflows/push.yml 自動部署；KV（SUBS）存訂閱與 VAPID 金鑰（第一次用到時自動產生），PUSH_KEY 是發送用密鑰（部署時設定）。
// 加密與 VAPID 的做法和 coin-app 的 worker/push.js 相同。
//   GET  /vapid                          → { key }：給網站訂閱用的公鑰
//   POST /sub   { sub, codes, types }    → 登記或更新一台裝置（codes＝要追蹤的股票代號，types＝{ buy, over, move, limit, limitdn } 要收的通知）
//   POST /unsub { endpoint }             → 取消
//   POST /send  Authorization: Bearer <PUSH_KEY>  { items: [{ code, kind, title, body, url, tag }] }
//               → 推給有追蹤該股票、有開該類通知的裝置；回 { sent, gone, failed, subs }
//   GET  /stats Authorization: Bearer <PUSH_KEY>  → { subs }
//   POST /login { access_token }         → Google 登入：向 Google 確認 OAuth 權杖，回 { token, name, email, picture }（token 是本後端簽的登入憑證，180 天有效）
//   GET  /me    Authorization: Bearer <token>   → { data, at }：這個帳號存的群組、持股、存股試算、顯示設定
//   PUT  /me    Authorization: Bearer <token>  { data } → 存起來（KV，key＝user:<Google 帳號編號>，最多 200 KB）
//   DELETE /me  Authorization: Bearer <token>   → 刪掉這個帳號存在後端的資料
const SITE = 'https://ziyaoyan1229-debug.github.io/value/';
const enc = new TextEncoder();
const b64u = buf => { let s = ''; for (const b of new Uint8Array(buf)) s += String.fromCharCode(b); return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); };
const ub64 = s => { s = s.replace(/-/g, '+').replace(/_/g, '/'); s += '='.repeat((4 - s.length % 4) % 4); return Uint8Array.from(atob(s), c => c.charCodeAt(0)); };
const cat = (...a) => { const n = a.reduce((x, y) => x + y.length, 0), o = new Uint8Array(n); let i = 0; for (const x of a) { o.set(x, i); i += x.length; } return o; };
const json = (d, st = 200) => new Response(JSON.stringify(d), { status: st, headers: { 'content-type': 'application/json; charset=utf-8', 'access-control-allow-origin': '*' } });
const S = crypto.subtle;

async function hkdf(salt, ikm, info, len) {
  const k = await S.importKey('raw', ikm, 'HKDF', false, ['deriveBits']);
  return new Uint8Array(await S.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt, info }, k, len * 8));
}
// RFC 8291（aes128gcm）加密推播內容
export async function encrypt(sub, text) {
  const uaPub = ub64(sub.keys.p256dh), auth = ub64(sub.keys.auth);
  const as = await S.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits']);
  const asPub = new Uint8Array(await S.exportKey('raw', as.publicKey));
  const uaKey = await S.importKey('raw', uaPub, { name: 'ECDH', namedCurve: 'P-256' }, false, []);
  const secret = new Uint8Array(await S.deriveBits({ name: 'ECDH', public: uaKey }, as.privateKey, 256));
  const ikm = await hkdf(auth, secret, cat(enc.encode('WebPush: info\0'), uaPub, asPub), 32);
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const cek = await hkdf(salt, ikm, enc.encode('Content-Encoding: aes128gcm\0'), 16);
  const nonce = await hkdf(salt, ikm, enc.encode('Content-Encoding: nonce\0'), 12);
  const key = await S.importKey('raw', cek, 'AES-GCM', false, ['encrypt']);
  const ct = new Uint8Array(await S.encrypt({ name: 'AES-GCM', iv: nonce }, key, cat(enc.encode(text), new Uint8Array([2]))));
  return cat(salt, new Uint8Array([0, 0, 16, 0]), new Uint8Array([asPub.length]), asPub, ct);
}
// VAPID：第一次用到時產生 P-256 金鑰，存在 KV（換金鑰會讓所有裝置要重新訂閱，所以只產生一次）
export async function vapid(env) {
  const v = await env.SUBS.get('vapid', 'json');
  if (v) return v;
  const k = await S.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  const n = { pub: b64u(await S.exportKey('raw', k.publicKey)), jwk: await S.exportKey('jwk', k.privateKey) };
  await env.SUBS.put('vapid', JSON.stringify(n));
  return n;
}
export async function vapidHeader(v, endpoint) {
  const h = b64u(enc.encode(JSON.stringify({ typ: 'JWT', alg: 'ES256' })));
  const c = b64u(enc.encode(JSON.stringify({ aud: new URL(endpoint).origin, exp: Math.floor(Date.now() / 1000) + 12 * 3600, sub: SITE })));
  const key = await S.importKey('jwk', v.jwk, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign']);
  const sig = await S.sign({ name: 'ECDSA', hash: 'SHA-256' }, key, enc.encode(h + '.' + c));
  return `vapid t=${h}.${c}.${b64u(sig)}, k=${v.pub}`;
}
export async function pushOne(v, sub, msg) {
  const body = await encrypt(sub, JSON.stringify(msg));
  return fetch(sub.endpoint, { method: 'POST', body, headers: { Authorization: await vapidHeader(v, sub.endpoint), 'Content-Encoding': 'aes128gcm', 'Content-Type': 'application/octet-stream', TTL: '86400', Urgency: 'high' } });
}
const idOf = async ep => 'sub:' + b64u(await S.digest('SHA-256', enc.encode(ep))).slice(0, 32);
const authed = (req, env) => env.PUSH_KEY && req.headers.get('authorization') === 'Bearer ' + env.PUSH_KEY;
async function allSubs(env) {
  const out = []; let cursor;
  do { const r = await env.SUBS.list({ prefix: 'sub:', cursor }); for (const k of r.keys) { const v = await env.SUBS.get(k.name, 'json'); if (v) out.push([k.name, v]); } cursor = r.list_complete ? null : r.cursor; } while (cursor);
  return out;
}
const KINDS = ['buy', 'over', 'move', 'limit', 'limitdn'];
// Google 登入：網站用 Google 的登入視窗拿到 OAuth 權杖（只有 openid、email、profile 權限），這裡向 Google 確認
// 權杖是發給本網站的（tokeninfo 的 aud／azp＝本站用戶端 ID）、還沒過期，再拿帳號編號、名字、email、大頭貼。
// 驗過就發一張自己簽的登入憑證（HMAC 金鑰第一次用到時產生，存在 KV），之後存取資料都用這張憑證，不再找 Google。
// 只用 Google 帳號編號（sub）當 key；名字、email、大頭貼只回給網站顯示，不寫進 KV。
const GOOGLE_CLIENT_ID = '18045086857-igsdekjbltpc1osh84gt2ipim37hu3pa.apps.googleusercontent.com';
async function verifyGoogle(token) {
  if (!/^[\w.\-~+/=]{20,4096}$/.test(String(token || ''))) throw new Error('bad token');
  const ti = await (await fetch('https://oauth2.googleapis.com/tokeninfo?access_token=' + encodeURIComponent(token))).json();
  if (!ti || (ti.aud !== GOOGLE_CLIENT_ID && ti.azp !== GOOGLE_CLIENT_ID) || !ti.sub || !(+ti.exp * 1000 > Date.now())) throw new Error('bad token');
  const u = await (await fetch('https://openidconnect.googleapis.com/v1/userinfo', { headers: { authorization: 'Bearer ' + token } })).json();
  if (!u || u.sub !== ti.sub) throw new Error('bad user');
  return u;
}
async function authKey(env) {
  let raw = await env.SUBS.get('authkey');
  if (!raw) { raw = b64u(crypto.getRandomValues(new Uint8Array(32))); await env.SUBS.put('authkey', raw); }
  return S.importKey('raw', ub64(raw), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign', 'verify']);
}
async function issue(env, sub) { const p = b64u(enc.encode(JSON.stringify({ u: sub, e: Date.now() + 180 * 86400e3 }))); return p + '.' + b64u(await S.sign('HMAC', await authKey(env), enc.encode(p))); }
async function whoami(req, env) {
  const t = (req.headers.get('authorization') || '').replace(/^Bearer /, ''), [p, sig] = t.split('.'); if (!sig) return null;
  try { if (!await S.verify('HMAC', await authKey(env), ub64(sig), enc.encode(p))) return null; const b = JSON.parse(new TextDecoder().decode(ub64(p))); return b.e > Date.now() ? b.u : null; } catch (e) { return null; }
}
// 證交所和 Yahoo 都不讓網頁直接抓，所以這裡轉一手；只放在記憶體裡短暫共用，不寫 KV
// 2026/12：拿掉盤中即時價（/rt）、5 分 K（/k5）、上櫃日 K（/kd）。這些是轉送證交所基本市況報導和 Yahoo Finance 的網頁資料，
// 沒有對方的授權，網站和 App 都不再使用。舊網址一律回 410。

export default {
  async fetch(req, env) {
    const u = new URL(req.url), p = u.pathname.replace(/\/+$/, '');
    if (req.method === 'OPTIONS') return new Response(null, { headers: { 'access-control-allow-origin': '*', 'access-control-allow-methods': 'GET,POST,PUT,DELETE,OPTIONS', 'access-control-allow-headers': 'content-type,authorization', 'access-control-max-age': '86400' } });
    try {
      if (p === '/vapid') return json({ key: (await vapid(env)).pub });
      if (p === '/sub' && req.method === 'POST') {
        const d = await req.json(), s = d && d.sub;
        if (!s || typeof s.endpoint !== 'string' || !/^https:\/\//.test(s.endpoint) || !s.keys || !s.keys.p256dh || !s.keys.auth) return json({ error: 'bad subscription' }, 400);
        const codes = (Array.isArray(d.codes) ? d.codes : []).filter(c => /^\d{4,6}[A-Z]?$/.test(c)).slice(0, 200);
        const types = {}; for (const k of KINDS) types[k] = !!(d.types && d.types[k]);
        const rec = { sub: { endpoint: s.endpoint, keys: { p256dh: s.keys.p256dh, auth: s.keys.auth } }, codes, types, at: Date.now() };
        await env.SUBS.put(await idOf(s.endpoint), JSON.stringify(rec));
        return json({ ok: true, codes: codes.length });
      }
      if (p === '/rt' || p === '/k5' || p === '/kd') return json({ error: 'gone: 即時價與 K 線轉送已停用' }, 410);
      if (p === '/login' && req.method === 'POST') {
        if (!GOOGLE_CLIENT_ID) return json({ error: 'login not configured' }, 503);
        let g; try { g = await verifyGoogle((await req.json()).access_token); } catch (e) { return json({ error: 'invalid google token' }, 401); }
        return json({ token: await issue(env, g.sub), name: g.name || null, email: g.email || null, picture: g.picture || null });
      }
      if (p === '/me') {
        const uid = await whoami(req, env); if (!uid) return json({ error: 'unauthorized' }, 401);
        const k = 'user:' + uid;
        if (req.method === 'GET') return json((await env.SUBS.get(k, 'json')) || { data: null, at: null });
        if (req.method === 'PUT') {
          const t = await req.text(); if (t.length > 200000) return json({ error: 'too large' }, 413);
          const d = JSON.parse(t); if (!d || typeof d.data !== 'object') return json({ error: 'bad data' }, 400);
          const at = new Date().toISOString(); await env.SUBS.put(k, JSON.stringify({ data: d.data, at })); return json({ ok: true, at });
        }
        if (req.method === 'DELETE') { await env.SUBS.delete(k); return json({ ok: true }); }
      }
      if (p === '/unsub' && req.method === 'POST') { const d = await req.json(); if (d && d.endpoint) await env.SUBS.delete(await idOf(d.endpoint)); return json({ ok: true }); }
      if (p === '/send' && req.method === 'POST') {
        if (!authed(req, env)) return json({ error: 'unauthorized' }, 401);
        // 免費方案每次呼叫的 CPU 時間有限，一次只處理一批裝置；notify.yml 用 start 往下一批，直到 next 為 null
        const d = await req.json(), items = (d.items || []).slice(0, 50);
        const start = Math.max(0, +d.start || 0), size = Math.min(50, Math.max(1, +d.size || 25));
        const v = await vapid(env), all = await allSubs(env), subs = all.slice(start, start + size);
        let sent = 0, gone = 0, failed = 0;
        for (const [k, r] of subs) {
          const mine = items.filter(m => (!m.code || (r.codes || []).includes(m.code)) && (!m.kind || (r.types || {})[m.kind])).slice(0, 10);
          for (const m of mine) {
            try {
              const res = await pushOne(v, r.sub, { title: String(m.title || '價值台股').slice(0, 120), body: String(m.body || '').slice(0, 1000), url: m.url || './', tag: m.tag || undefined });
              if (res.status === 404 || res.status === 410) { await env.SUBS.delete(k); gone++; break; }
              if (res.ok) sent++; else failed++;
            } catch (e) { failed++; }
          }
        }
        return json({ sent, gone, failed, subs: all.length, next: start + size < all.length ? start + size - gone : null });
      }
      if (p === '/stats') { if (!authed(req, env)) return json({ error: 'unauthorized' }, 401); return json({ subs: (await allSubs(env)).length }); }
      return json({ name: 'Value push', ok: true });
    } catch (e) { return json({ error: String(e && e.message || e) }, 500); }
  }
};
