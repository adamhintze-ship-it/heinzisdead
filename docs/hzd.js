/* HEINZisDead // core crypto. AES-256-GCM envelopes, HKDF-SHA256 keys, Shamir key cards.
   Everything runs in the browser. Nothing is ever sent anywhere. */
(function (root) {
  const C = (typeof crypto !== 'undefined' && crypto.subtle) ? crypto : require('crypto').webcrypto;
  const enc = new TextEncoder(), dec = new TextDecoder();
  const _btoa = typeof btoa !== 'undefined' ? btoa : s => Buffer.from(s, 'binary').toString('base64');
  const _atob = typeof atob !== 'undefined' ? atob : s => Buffer.from(s, 'base64').toString('binary');

  function b64u(bytes) {
    const b = new Uint8Array(bytes); let s = '';
    for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
    return _btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }
  function b64uDec(s) {
    s = String(s).trim().replace(/-/g, '+').replace(/_/g, '/'); while (s.length % 4) s += '=';
    const bin = _atob(s), out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }
  const SALT = enc.encode('HEINZisDead//v1');
  const MAGIC = enc.encode('HZD1');

  async function deriveRaw(master, info) {
    const raw = b64uDec(master);
    if (raw.length !== 32) throw new Error('That master key is the wrong length.');
    const ikm = await C.subtle.importKey('raw', raw, 'HKDF', false, ['deriveBits']);
    const bits = await C.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: SALT, info: enc.encode(info) }, ikm, 256);
    return new Uint8Array(bits);
  }
  const envelopeKey = async (master, id) => b64u(await deriveRaw(master, 'env:' + id));
  async function fingerprint(master) {
    const h = Array.from((await deriveRaw(master, 'fingerprint')).slice(0, 6)).map(x => x.toString(16).padStart(2, '0')).join('').toUpperCase();
    return h.match(/.{4}/g).join('-');
  }
  function newMaster() { const b = new Uint8Array(32); C.getRandomValues(b); return b64u(b); }

  async function seal(key, payload) {
    const k = await C.subtle.importKey('raw', b64uDec(key), 'AES-GCM', false, ['encrypt']);
    const iv = new Uint8Array(12); C.getRandomValues(iv);
    const ct = new Uint8Array(await C.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: MAGIC }, k, enc.encode(JSON.stringify(payload))));
    const out = new Uint8Array(16 + ct.length); out.set(MAGIC, 0); out.set(iv, 4); out.set(ct, 16);
    return out;
  }
  async function unseal(key, bytes) {
    bytes = new Uint8Array(bytes);
    for (let i = 0; i < 4; i++) if (bytes[i] !== MAGIC[i]) throw new Error('Not a HEINZisDead envelope.');
    const k = await C.subtle.importKey('raw', b64uDec(key), 'AES-GCM', false, ['decrypt']);
    let pt;
    try { pt = await C.subtle.decrypt({ name: 'AES-GCM', iv: bytes.slice(4, 16), additionalData: MAGIC }, k, bytes.slice(16)); }
    catch (e) { throw new Error('Wrong key. This envelope stays shut.'); }
    return JSON.parse(dec.decode(pt));
  }

  /* ── Shamir's Secret Sharing over GF(256) ── */
  const EXP = new Uint8Array(512), LOG = new Uint8Array(256);
  (function () { let x = 1; for (let i = 0; i < 255; i++) { EXP[i] = x; LOG[x] = i; let t = (x << 1) ^ ((x & 0x80) ? 0x11b : 0); x = (x ^ t) & 0xff; } for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255]; })();
  const mul = (a, b) => (a && b) ? EXP[LOG[a] + LOG[b]] : 0;
  const div = (a, b) => { if (!b) throw new Error('div0'); return a ? EXP[LOG[a] + 255 - LOG[b]] : 0; };
  const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
  const hex = b => Array.from(b).map(x => x.toString(16).padStart(2, '0')).join('').toUpperCase();
  const unhex = h => new Uint8Array(h.match(/../g).map(x => parseInt(x, 16)));
  async function check4(bytes) { return new Uint8Array(await C.subtle.digest('SHA-256', bytes)).slice(0, 4); }

  async function split(secret, n, k) {
    if (k < 2 || k > n || n > 26) throw new Error('Need 2 ≤ threshold ≤ shares ≤ 26.');
    const s = enc.encode(secret); const ck = await check4(s);
    const data = new Uint8Array(4 + s.length); data.set(ck, 0); data.set(s, 4);
    const shares = Array.from({ length: n }, () => new Uint8Array(data.length));
    const coef = new Uint8Array(k);
    for (let i = 0; i < data.length; i++) {
      C.getRandomValues(coef); coef[0] = data[i];
      for (let x = 1; x <= n; x++) { let y = 0; for (let j = k - 1; j >= 0; j--) y = mul(y, x) ^ coef[j]; shares[x - 1][i] = y; }
    }
    return shares.map((sh, i) => `HZD-${k}${LETTERS[i]}-${hex(sh).match(/.{1,4}/g).join('-')}`);
  }
  function parseShare(str) {
    const m = String(str).trim().toUpperCase().replace(/\s+/g, '').match(/^HZD-(\d+)([A-Z])-([0-9A-F-]+)$/);
    if (!m) throw new Error('That doesn\'t look like a key share: ' + String(str).slice(0, 14) + '…');
    return { k: +m[1], x: LETTERS.indexOf(m[2]) + 1, letter: m[2], y: unhex(m[3].replace(/-/g, '')) };
  }
  async function combine(strs) {
    const sh = strs.filter(s => String(s).trim()).map(parseShare);
    if (!sh.length) throw new Error('Enter the shares.');
    const k = sh[0].k;
    const uniq = []; sh.forEach(s => { if (!uniq.find(u => u.x === s.x)) uniq.push(s); });
    if (uniq.length < k) throw new Error(`This key needs ${k} different shares. You have ${uniq.length}.`);
    const use = uniq.slice(0, k), len = use[0].y.length, out = new Uint8Array(len);
    for (let i = 0; i < len; i++) {
      let acc = 0;
      for (let a = 0; a < k; a++) {
        let l = 1;
        for (let b = 0; b < k; b++) if (a !== b) l = mul(l, div(use[b].x, use[b].x ^ use[a].x));
        acc ^= mul(use[a].y[i], l);
      }
      out[i] = acc;
    }
    const ck = await check4(out.slice(4));
    for (let i = 0; i < 4; i++) if (ck[i] !== out[i]) throw new Error('Those shares don\'t belong together.');
    return dec.decode(out.slice(4));
  }

  const api = { b64u, b64uDec, envelopeKey, fingerprint, newMaster, seal, unseal, split, combine, parseShare };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.HZD = api;
})(this);
