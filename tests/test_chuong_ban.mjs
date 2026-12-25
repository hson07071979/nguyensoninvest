// Chuông bán + chuông canh trên Cloudflare: GitHub sập, VPS chết, bộ quét im, ngày lễ. Không gọi mạng.
import assert from 'node:assert'; import fs from 'node:fs';
const src = fs.readFileSync(new URL('../chuong-ban/worker.js', import.meta.url), 'utf8');
const W = (await import('data:text/javascript;base64,' + Buffer.from(src).toString('base64'))).default;
const goc = Date.now.bind(Date); let gio;
Date.now = () => Date.parse(gio + '+07:00');
const KH = { asof: '2026-12-25', book: { positions: [{ ke_hoach: { sym: 'FPT', viec: 'NGUONG', nguong: 100, ly_do: 'khoá lãi' } }, { ke_hoach: null }] }, ke_hoach_so_tay: [] };
async function chay(gioVN, kv, o = {}) {
  gio = gioVN; const tin = [], cho = []; let ghi = 0;
  globalThis.fetch = async (u, x) => {
    const J = v => new Response(JSON.stringify(v)); u = String(u);
    if (u.includes('ntfy.sh')) { tin.push(JSON.parse(x.body)); return J({}); }
    if (u.includes('githubusercontent')) { if (o.github === false) return new Response('x', { status: 503 }); return J(u.includes('live.json') ? { asof: o.live || gioVN } : KH); }
    if (u.includes('vps')) { if (o.vps === false) throw new Error('chết'); return J([{ sym: 'FPT', lastPrice: o.gia || 99 }]); }
    if (u.includes('dchart')) { if (o.vnd === false) throw new Error('chết'); return J(o.le ? { t: [Date.parse('2026-12-25') / 1000], c: [99] } : { t: [Date.parse(gioVN.slice(0, 10)) / 1000], c: [98] }); }
    throw new Error('lạ ' + u);
  };
  const env = { NTFY_TOPIC: 'x', KV: { get: async k => kv.get(k) ?? null, put: async (k, v) => { ghi++; kv.set(k, v); } } };
  await W.scheduled({}, env, { waitUntil: p => cho.push(p) }); await Promise.all(cho); tin.ghi = ghi; return tin;
}
const ten = t => t.map(x => x.title);
let kv = new Map();
let t = await chay('2026-12-28T10:00:00', kv); assert.equal(t.length, 1); assert.match(t[0].title, /BÁN/);
t = await chay('2026-12-28T10:01:00', kv); assert.equal(t.length, 0); assert.equal(t.ghi, 0);                       // không kêu trùng, không ghi kho thừa
kv = new Map(); await chay('2026-12-28T10:02:00', kv, { gia: 110 });
t = await chay('2026-12-28T10:03:00', kv, { github: false }); assert.equal(t.length, 1); assert.match(t[0].message, /cất từ phiên 2026-12-25/);   // GitHub sập vẫn báo bán
t = await chay('2026-12-28T14:20:00', kv, { github: false }); assert.deepEqual(ten(t), ['⚠️ GitHub không trả lời']);
t = await chay('2026-12-28T14:20:00', kv, { github: false }); assert.equal(t.length, 0);
kv = new Map(); t = await chay('2026-12-28T10:05:00', kv, { vps: false }); assert.match(t[0].title, /BÁN/); assert.match(t[0].message, /98,00/);     // VPS chết -> VNDIRECT
kv = new Map(); t = await chay('2026-12-28T10:05:00', kv, { vps: false, vnd: false }); assert.deepEqual(ten(t), ['⚠️ Không lấy được giá để canh bán']);
kv = new Map(); t = await chay('2026-12-28T14:30:00', kv, { gia: 110, live: '2026-12-28T14:03:00' }); assert.deepEqual(ten(t), ['⚠️ Bộ quét đang im']);
t = await chay('2026-12-28T14:40:00', new Map(), { gia: 110, live: '2026-12-28T14:28:00' }); assert.equal(t.length, 0);
t = await chay('2026-12-28T09:45:00', new Map(), { gia: 110, live: '2026-12-28T09:02:00' }); assert.equal(t.length, 0);
t = await chay('2027-01-01T14:20:00', new Map(), { gia: 110, live: '2026-12-31T18:00:00', le: true }); assert.equal(t.length, 0);                    // ngày lễ im
t = await chay('2026-12-26T10:00:00', new Map()); assert.equal(t.length, 0);                                                                     // thứ Bảy im
Date.now = goc; console.log('CHUÔNG BÁN + CHUÔNG CANH: ĐẠT 12 tình huống');
