// nsi-chuong-ban — chuông BÁN trong phiên, mỗi PHÚT (03/10/2026, anh Sơn).
// Mỗi tối bộ máy tính sẵn "kế hoạch bán" cho phiên tới (thresholds.json, repo public
// nguyensoninvest): mã nào phải BÁN HẾT ATC, mã nào bán nếu giá đóng cửa ≤ ngưỡng.
// Worker này mỗi phút 09:00–14:45 giờ VN hỏi giá VPS, giá chạm ngưỡng thì đẩy tin
// sang app ntfy (topic bí mật NTFY_TOPIC). Mỗi mã chỉ kêu 1 lần / phiên / loại tin.
// Cần: biến bí mật NTFY_TOPIC; nên gắn KV namespace tên KV để nhớ đã kêu (không có
// KV thì dùng bộ đệm Cache — có thể kêu trùng hiếm khi).
// Cron: "* 2-7 * * MON-FRI" (Cloudflare: 1 = Chủ nhật, KHÔNG dùng 1-5) (UTC = 09:00–14:59 giờ VN, thứ 2–6).
//
// BẢN 25/12/2026 — CHẾ ĐỘ SINH TỒN. Dán đè toàn bộ file, KHÔNG cần thêm biến hay cron mới.
//  1. GitHub sập: dùng kế hoạch bán đã cất lần tải được gần nhất, chuông bán vẫn kêu.
//  2. VPS không trả giá: hỏi VNDIRECT. Cả hai không có giá thì báo để anh tự xem bảng giá.
//  3. Chuông canh: bộ quét GitHub im quá lâu trong phiên thì báo (im lặng không có nghĩa là không có tín hiệu).
const LIVE = 'https://raw.githubusercontent.com/hson07071979/nguyensoninvest/main/live.json';
const DCHART = 'https://dchart-api.vndirect.com.vn/dchart/history?resolution=D';
// [phút trong ngày, tuổi tối đa của live.json (phút)]: sáng quét 20 phút/lần, chiều 15, từ 14:00 là 5
const MOC_CANH = [[585, 45], [630, 45], [680, 45], [820, 45], [850, 30], [860, 20], [870, 20], [880, 20]];
const NGUON = 'https://raw.githubusercontent.com/hson07071979/nguyensoninvest/main/thresholds.json';
const VPS = 'https://bgapidatafeed.vps.com.vn/getliststockdata/';

const gioVN = () => new Date(Date.now() + 7 * 3600e3);          // dùng các hàm getUTC*
const so = v => v == null ? '—' : (+v).toFixed(2).replace('.', ',');

async function daKeu(env, key) {
  if (env.KV) return !!(await env.KV.get(key));
  const r = await caches.default.match('https://nsi-chuong-ban.local/' + encodeURIComponent(key));
  return !!r;
}
async function ghiKeu(env, key) {
  if (env.KV) return env.KV.put(key, '1', { expirationTtl: 86400 * 2 });
  return caches.default.put('https://nsi-chuong-ban.local/' + encodeURIComponent(key),
    new Response('1', { headers: { 'cache-control': 'max-age=172800' } }));
}
async function docKho(env, key) {
  if (env.KV) return env.KV.get(key);
  const r = await caches.default.match('https://nsi-chuong-ban.local/kho/' + key);
  return r ? r.text() : null;
}
async function ghiKho(env, key, v) {
  if (env.KV) return env.KV.put(key, v, { expirationTtl: 86400 * 15 });
  return caches.default.put('https://nsi-chuong-ban.local/kho/' + key, new Response(v, { headers: { 'cache-control': 'max-age=1296000' } }));
}
async function tai(url, them = {}) {
  const r = await fetch(url, { headers: { 'user-agent': 'Mozilla/5.0' }, signal: AbortSignal.timeout(12000), ...them });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}
// Kế hoạch bán: GitHub trước, hỏng thì bản đã cất. Chỉ ghi kho khi kế hoạch đổi.
async function keHoach(env) {
  const cu = await docKho(env, 'ke_hoach').catch(() => null);
  try {
    const T = await tai(NGUON + '?t=' + Math.floor(Date.now() / 120000));
    if (!T || !T.asof) throw new Error('kế hoạch thiếu ngày');
    const gon = { asof: T.asof, book: { positions: ((T.book || {}).positions || []).filter(p => p.ke_hoach).map(p => ({ ke_hoach: p.ke_hoach })) }, ke_hoach_so_tay: T.ke_hoach_so_tay || [] };
    const v = JSON.stringify(gon);
    if (v !== cu) await ghiKho(env, 'ke_hoach', v).catch(() => null);
    return { T: gon, kho: false };
  } catch (e) {
    return { T: cu ? JSON.parse(cu) : null, kho: true, loi: e.message };
  }
}
async function dchart(sym, hom) {        // giá phiên hôm nay; null nếu hôm nay không có phiên
  const to = Math.floor(Date.now() / 1000);
  const j = await tai(`${DCHART}&symbol=${sym}&from=${to - 6 * 86400}&to=${to}`);
  const k = (j.t || []).length - 1;
  return k >= 0 && new Date(j.t[k] * 1000).toISOString().slice(0, 10) === hom ? +j.c[k] || null : null;
}
async function layGia(syms, hom) {
  const gia = {};
  try {
    for (const x of (await tai(VPS + syms.join(','))) || []) { const p = +x.lastPrice; if (p > 0) gia[String(x.sym).toUpperCase()] = p; }
  } catch (e) { /* hỏi VNDIRECT bên dưới */ }
  await Promise.all(syms.filter(s => !gia[s]).slice(0, 20).map(async s => { try { const p = await dchart(s, hom); if (p) gia[s] = p; } catch (e) { /* thiếu mã này */ } }));
  return gia;
}
// Chuông canh bộ quét GitHub. asof trong live.json là giờ VN.
async function canh(env, t, hom, ph) {
  const moc = MOC_CANH.find(x => x[0] === ph);
  if (!moc) return null;
  let asof = '', loi = '';
  try { asof = String((await tai(LIVE + '?t=' + Date.now())).asof || ''); } catch (e) { loi = e.message; }
  const tuoi = asof ? (t.getTime() - Date.parse(asof.slice(0, 19) + 'Z')) / 60000 : Infinity;
  if (tuoi <= moc[1]) return { bo_quet: 'đang chạy', tuoi: Math.round(tuoi) };
  try { if (await dchart('VNINDEX', hom) == null) return { bo_quet: 'hôm nay không có phiên' }; } catch (e) { /* không biết thì coi như có phiên */ }
  const kk = `${hom}:CANH:${ph}`;
  if (await daKeu(env, kk)) return null;
  const ok = await ntfy(env, loi ? '⚠️ GitHub không trả lời' : '⚠️ Bộ quét đang im', `Lần quét gần nhất: ${asof ? asof.slice(0, 16).replace('T', ' ') : 'không đọc được'}.\n`
    + 'Chuông MUA có thể không tới. Chuông BÁN vẫn canh bằng kế hoạch gần nhất. Tự xem bảng giá, đừng mở lệnh mới theo web.', 5, ['warning']);
  if (ok) await ghiKeu(env, kk);
  return { bo_quet: 'IM', ok };
}
async function ntfy(env, title, message, prio = 5, tags = ['rotating_light']) {
  // ntfy.sh miễn phí giới hạn THEO IP; IP Cloudflare dùng chung nên hay dính 429.
  // Có NTFY_TOKEN (token tài khoản ntfy.sh) thì quota tính theo tài khoản, không theo IP.
  const h = { 'content-type': 'application/json' };
  if (env.NTFY_TOKEN) h.authorization = 'Bearer ' + env.NTFY_TOKEN;
  let ok = false, err = null;
  try {
    const r = await fetch((env.NTFY_URL || 'https://ntfy.sh').replace(/\/$/, ''), {
      method: 'POST', headers: h,
      body: JSON.stringify({ topic: env.NTFY_TOPIC, title, message, priority: prio, tags }),
    });
    ok = r.ok;
    if (!ok) err = 'ntfy ' + r.status + ' ' + (await r.text().catch(() => '')).slice(0, 200);
  } catch (e) { err = 'ntfy ' + e.message; }
  // Dự phòng: ntfy lỗi thì gửi Telegram (cần TG_TOKEN + TG_CHAT).
  if (!ok && env.TG_TOKEN && env.TG_CHAT) {
    try {
      const r = await fetch(`https://api.telegram.org/bot${env.TG_TOKEN}/sendMessage`, {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ chat_id: env.TG_CHAT, text: `${title}\n${message}` }),
      });
      ok = r.ok;
      err = (err || '') + (r.ok ? ' | da gui Telegram' : ' | telegram ' + r.status);
    } catch (e) { err = (err || '') + ' | telegram ' + e.message; }
  }
  globalThis.__ntfyErr = err;
  return ok;
}

async function chay(env, ep = false) {
  const t = gioVN(), thu = t.getUTCDay(), ph = t.getUTCHours() * 60 + t.getUTCMinutes();
  const hom = t.toISOString().slice(0, 10);
  const nhat = [];
  if (!env.NTFY_TOPIC) return { loi: 'thiếu NTFY_TOPIC' };
  if (!ep && (thu === 0 || thu === 6 || ph < 9 * 60 || ph > 14 * 60 + 45)) return { bo_qua: 'ngoài giờ phiên' };
  const { T, kho, loi } = await keHoach(env);
  if (!T) return { loi: 'GitHub không trả lời và chưa có kế hoạch cất sẵn: ' + loi };
  if (!T || !(T.asof < hom)) return { bo_qua: 'kế hoạch chưa phải cho phiên hôm nay', asof: T && T.asof };
  const ds = [];
  ((T.book || {}).positions || []).forEach(p => p.ke_hoach && ds.push([p.ke_hoach, 'Hệ thống']));
  (T.ke_hoach_so_tay || []).forEach(k => ds.push([k, 'Sổ tay']));
  if (!ds.length) return { bo_qua: 'không cầm mã nào' };
  const syms = [...new Set(ds.map(x => x[0].sym))];
  const gia = await layGia(syms, hom);
  if (!Object.keys(gia).length && ph >= 9 * 60 + 20 && !ep) {
    const kk = `${hom}:KHONG_GIA`;
    let mo = true;
    try { mo = await dchart('VNINDEX', hom) != null; } catch (e) { /* không biết thì báo */ }
    if (mo && !(await daKeu(env, kk)) && await ntfy(env, '⚠️ Không lấy được giá để canh bán', `VPS và VNDIRECT đều không trả giá cho: ${syms.join(', ')}. Tự xem bảng giá các mã này.`, 5, ['warning'])) await ghiKeu(env, kk);
  }
  const dong = [];
  for (const [k, ng] of ds) {
    const p = gia[k.sym];
    let viec = null, key = null;
    if (k.viec === 'BAN') { viec = `BÁN HẾT ATC hôm nay — ${k.ly_do || ''}`; key = 'B'; }
    else if (k.viec === 'NGUONG' && k.nguong != null && p != null && p <= k.nguong) {
      viec = `giá ${so(p)} ≤ ngưỡng ${so(k.nguong)} → đóng cửa ≤ ${so(k.nguong)} thì BÁN HẾT ATC (${k.ly_do || ''})`; key = 'N';
    }
    if (!viec) continue;
    const kk = `${hom}:${ng}:${k.sym}:${key}`;
    if (!ep && await daKeu(env, kk)) continue;
    dong.push({ kk, txt: `${k.sym} (${ng}) ${viec}` });
  }
  if (!dong.length) return { ok: true, gui: 0, gia };
  const tieu = `🔻 BÁN — ${dong.length} mã · ${String(t.getUTCHours()).padStart(2, '0')}:${String(t.getUTCMinutes()).padStart(2, '0')}`;
  const ok = await ntfy(env, tieu, dong.map(x => x.txt).join('\n') + '\nLuật tính bằng giá đóng cửa — đặt ATC trước 14:45.' + (kho ? `\nGitHub không trả lời: dùng kế hoạch cất từ phiên ${T.asof}.` : ''));
  if (ok && !ep) for (const x of dong) await ghiKeu(env, x.kk);
  return { ok, gui: dong.length, gia };
}

export default {
  async scheduled(ev, env, ctx) { 
    const t = gioVN(), thu = t.getUTCDay(), ph = t.getUTCHours() * 60 + t.getUTCMinutes();
    ctx.waitUntil(chay(env).catch(e => console.log('chuông bán lỗi', e.message)));
    if (env.NTFY_TOPIC && thu >= 1 && thu <= 5) ctx.waitUntil(canh(env, t, t.toISOString().slice(0, 10), ph).then(x => x && console.log(JSON.stringify(x))).catch(e => console.log('chuông canh lỗi', e.message)));
  },
  async fetch(req, env) {
    // GET /  -> trạng thái (không gửi gì).  GET /thu?key=<NTFY_TOPIC>  -> gửi thử 1 tin.
    const u = new URL(req.url);
    if (u.pathname === '/thu' && env.NTFY_TOPIC && u.searchParams.get('key') === env.NTFY_TOPIC) {
      const ok = await ntfy(env, '✅ Chuông bán đã nối', 'Tin thử từ Worker nsi-chuong-ban.', 3, ['white_check_mark']);
      return Response.json({ ok, loi: globalThis.__ntfyErr || null, co_token: !!env.NTFY_TOKEN, co_telegram: !!(env.TG_TOKEN && env.TG_CHAT) });
    }
    const { T, kho } = await keHoach(env);
    return Response.json({ worker: 'nsi-chuong-ban', ban: '25/12/2026 sinh tồn', dang_dung_ban_cat: kho, ntfy: !!env.NTFY_TOPIC, kv: !!env.KV,
                           ke_hoach_cho_phien_sau: T && T.asof,
                           ma: T ? ((T.book || {}).positions || []).filter(p => p.ke_hoach).map(p => p.ke_hoach.sym) : [] });
  },
};
