# -*- coding: utf-8 -*-
"""SIGNAL SPEC — the ONE definition of a production entry signal outside the backtest.

Why this file exists (audit 23/09/2026)
---------------------------------------
Before this file the live scanner (`live_scan.py`, public repo) decided "MUA" from
four intraday conditions plus a `state == 'cho'` flag computed the night before.
A historical replay (evidence/audit_r5_parity.json) showed:
  * 2023-2026: 99 live "MUA" that the engine never bought, 80 of them failing
    Condition 9 (order imbalance) — and portfolio.py auto-booked MUA;
  * only 92/118 engine entries would have been flagged MUA, because the night-
    before score / TOP-N / volume ratio differ from what engine2 computes with the
    signal-session data (volume ratio includes today in its 20-day mean, RS and
    52-week high include today's close, TOP-N uses today's 20-day GTGD, ...).

SPEC v3 (26/09/2026) — exact parity, not "close enough"
-------------------------------------------------------
v2 still left 2 LIVE-ONLY entries in 2018-2026 (2024-02-19 BSR, 2026-01-14 VNM):
RS / Momentum were ranked against the cross-section of the PREVIOUS session
(exported r12/r3 lists of t-1), while engine2 re-ranks the whole market AT t
(fa_ind.pct_rank). VNM: engine RS 67.92 (L = 0, score 44.6) vs live 70.09
(L = 15, score 59.6) -> a MUA the backtest never allowed. The same shortcut made
TOP-N use the t-1 cut. v3:
  * cross_section(): RS / Momentum percentiles and the TOP-N cut are computed on
    the SAME session-t cross-section as the engine (every symbol of the engine's
    universe, exported in U['xs'] with its history, plus its session-t row);
  * pct_ranks() is THE percentile definition: fa_ind.pct_rank (engine) calls it,
    the live layer calls it (min-rank for ties: count of strictly smaller values
    / (n - 1), >= 40 values);
  * mean20() is THE 20-session mean (fa_ind.sma_seq): float64 running sum oldest
    -> newest, NaN skipped, >= 16 values, stored as float32;
  * every quantity is computed with the engine's float32 arithmetic (f32) and
    compared the way numpy 2 compares a float32 matrix with a Python threshold
    (the threshold is cast to float32);
  * missing symbols of the session cross-section never become a guess: RS / Mom
    / TOP-N are bounded over every possible value of the missing symbols and a
    condition that is not decided under every completion is UNDETERMINED
    (never MUA; classify -> SAP_DU / CROSS_SECTION_INCOMPLETE).
tests/test_parity.py replays history session by session and FAILS on any
engine-only or live-only entry (and on any condition-level disagreement).
publish.py copies this file verbatim next to live_scan.py in the public repo.

Pure python, standard library only.
"""
import bisect
import math
import struct

SPEC_VERSION = 3

LABEL = {
    'uni': 'Trong TOP {top_n} thanh khoản',
    'pct': 'Biên độ tăng giá',
    'vol': 'Khối lượng ≥ {vol_floor}× TB20',
    'gtgd': 'GTGD phiên ≥ {gtgd_bn} tỷ',
    'volat': 'Biến động TB20 ≥ {volat_pct}%',
    'mcap': 'Vốn hoá phiên trước ≥ {mcap_bn} tỷ',
    'hist': 'Đủ {min_history} phiên lịch sử',
    'base': 'Nền giá ≤ {base_pct}%',
    'cond8': 'Đóng cửa nửa trên nến',
    'ordimb': 'Cỡ lệnh mua ≥ {ordimb_min}× cỡ lệnh bán',
    'risk': 'Qua cổng rủi ro',
    'dk5': 'LNST không ở vùng yếu {dk5_lo}–{dk5_hi}%',
    'score': 'Điểm CANSLIM ≥ {score_floor}',
}

# engine canslim_score() point order (the float32 sum depends on it)
PTS_ORDER = ('C1', 'C2', 'C3', 'A1', 'A2', 'N', 'S', 'L', 'I', 'Mom')
RANK_MIN_N = 40          # fa_ind.pct_rank: fewer valid values -> NaN
# NGAY NGHI GIAO DICH (01/01/2027): moi cho dem phien toi / T+n chi bo T7, CN nen sau ngay le bao nham (04/01/2027: 'thieu phien 01/01', nhac ban T+3 som
# mot phien). Lich 2027 theo phuong an nghi le da cong bo; so co the hoan doi -> viec NHAC BAN luon dem lai bang phien CO GIAO DICH THAT (live_scan.ngay_ban).
NGHI = frozenset(['2027-01-01', '2027-02-04', '2027-02-05', '2027-02-08', '2027-02-09', '2027-02-10', '2027-04-16', '2027-04-30', '2027-05-03',
                  '2027-09-02', '2027-11-24', '2028-01-03'])


def phien_ke(d):
    """Ngay giao dich ke tiep sau d ('YYYY-MM-DD'), bo T7, CN va ngay nghi da biet."""
    import datetime as _dt
    x = _dt.date.fromisoformat(str(d)[:10])
    while True:
        x += _dt.timedelta(days=1)
        if x.weekday() < 5 and x.isoformat() not in NGHI:
            return x.isoformat()


MEAN_N, MEAN_NEED = 20, 16   # fa_ind.sma: 20 sessions, NaN if < 80% present


def required_conditions(cfg):
    req = ['uni', 'pct', 'vol', 'gtgd', 'volat', 'mcap', 'hist', 'base', 'risk', 'score']
    if cfg.get('dk5_hi', 0.25) > cfg.get('dk5_lo', 0.0):      # DK5 tat tu 25/09/2026
        req.insert(9, 'dk5')
    if cfg.get('use_cond8'):
        req.append('cond8')
    if cfg.get('use_ordimb'):
        req.append('ordimb')
    return req


def labels(cfg):
    fmt = dict(top_n=cfg.get('top_n'), vol_floor=cfg.get('vol_floor'),
               gtgd_bn=round(cfg.get('gtgd_min', 0) / 1e9), volat_pct=round(cfg.get('volat_min', 0) * 100, 1),
               mcap_bn=round(cfg.get('min_mktcap', 0) / 1e9), min_history=cfg.get('min_history'),
               base_pct=round(cfg.get('base_range', 0) * 100), ordimb_min=('%.2f' % cfg.get('ordimb_min', 0)),
               score_floor=cfg.get('score_floor'),
               dk5_lo=round(cfg.get('dk5_lo', 0.0) * 100), dk5_hi=round(cfg.get('dk5_hi', 0.25) * 100))
    return {k: v.format(**fmt) for k, v in LABEL.items()}


# ============================================================================
# float32 arithmetic of the engine. engine2 works on numpy float32 matrices
# (fa_prep.build); every +,-,*,/ is rounded to float32. Doing the operation in
# float64 and rounding once to float32 gives the SAME result for +,-,*,/
# (53 >= 2*24 + 2, double rounding is innocuous).
# ============================================================================
NAN = float('nan')


def f32(x):
    """Round a number to IEEE float32 (numpy float32 storage). None / junk -> NaN."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return NAN
    if x != x or x in (math.inf, -math.inf):
        return x
    try:
        return struct.unpack('<f', struct.pack('<f', x))[0]
    except OverflowError:
        return math.copysign(math.inf, x)


def isnan(x):
    return x is None or x != x


def _num(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return NAN
    return x


def add32(a, b):
    return NAN if (isnan(a) or isnan(b)) else f32(a + b)


def sub32(a, b):
    return NAN if (isnan(a) or isnan(b)) else f32(a - b)


def mul32(a, b):
    return NAN if (isnan(a) or isnan(b)) else f32(a * b)


def div32(a, b):
    """numpy float32 a / b (b == 0 -> +-inf, 0/0 -> NaN)."""
    if isnan(a) or isnan(b):
        return NAN
    if b == 0:
        return NAN if a == 0 else math.copysign(math.inf, a) * math.copysign(1.0, b)
    try:
        return f32(a / b)
    except OverflowError:
        return math.copysign(math.inf, a) * math.copysign(1.0, b)


def pos_or_nan(x):
    """np.where(x > 0, x, nan)."""
    return x if (not isnan(x) and x > 0) else NAN


def ret32(a, b):
    """engine r12 / r3: AC[t] / AC[t-k] - 1 on float32."""
    return sub32(div32(a, b), 1.0)


def round32(x, nd=1):
    """numpy round() of a float32 value: multiply, rint (half to even), divide — all float32."""
    if isnan(x):
        return NAN
    k = 10.0 ** nd
    y = f32(x * k)
    if y in (math.inf, -math.inf):
        return y
    return f32(float(round(y)) / k)


def ge32(x, thr):
    """numpy 2: float32 array/scalar >= Python float -> the threshold is cast to float32."""
    return (not isnan(x)) and x >= f32(thr)


def gt32(x, thr):
    return (not isnan(x)) and x > f32(thr)


def le32(x, thr):
    return (not isnan(x)) and x <= f32(thr)


# ============================================================================
# THE shared definitions (engine fa_ind imports them)
# ============================================================================
def mean20(s19, c19, x, n=MEAN_N, need=MEAN_NEED):
    """20-session mean of the engine (fa_ind.sma_seq) for the session whose value
    is `x`, given the running sum `s19` / count `c19` of the n-1 previous sessions
    (float64 running sum oldest -> newest, NaN skipped). NaN if < `need` values."""
    if s19 is None or c19 is None:
        return NAN
    s, c = float(s19), int(c19)
    if not isnan(x):
        s = s + x
        c += 1
    if c < need or c <= 0:
        return NAN
    return f32(s / c)


def window_sum(vals):
    """(running sum, count) exactly as fa_ind.sma_seq accumulates a window."""
    s, c = 0.0, 0
    for v in vals:
        if not isnan(v):
            s = s + float(v)
            c += 1
    return s, c


def pct_ranks(vals):
    """THE percentile rank of a cross-section (engine fa_ind.pct_rank row).
    vals: list of float / None / NaN. Rank = number of OTHER valid values strictly
    smaller (ties share the lowest rank) / (n - 1); NaN everywhere if n < 40."""
    idx = [k for k, v in enumerate(vals) if not isnan(v)]
    n = len(idx)
    out = [NAN] * len(vals)
    if n < RANK_MIN_N:
        return out
    srt = sorted(vals[k] for k in idx)
    for k in idx:
        out[k] = bisect.bisect_left(srt, vals[k]) / (n - 1)
    return out


def rank_bounds(v, srt, unknown):
    """Engine percentile of `v` in the session cross-section `srt` (sorted, valid
    values of the session; `v` itself included or not) when `unknown` symbols of
    the cross-section are missing. Returns (lo, hi) float32; (p, p) when complete.
    NaN (fewer than 40 values) scores exactly like 0 in canslim_score, so it is
    returned as 0.0. srt=None: cross-section unknown -> (0, 1)."""
    if isnan(v):
        return 0.0, 0.0
    if srt is None:
        return 0.0, 1.0
    c = bisect.bisect_left(srt, v)
    n = len(srt) + (0 if (c < len(srt) and srt[c] == v) else 1)   # n includes v itself
    u = int(unknown or 0)
    if u == 0:
        if n < RANK_MIN_N:
            return 0.0, 0.0
        p = f32(c / (n - 1))
        return p, p
    if n + u < RANK_MIN_N:
        return 0.0, 0.0
    lo = 0.0 if n < RANK_MIN_N else f32(c / (n - 1 + u))
    hi = f32((c + u) / (n - 1 + u))
    return lo, hi


def v_hang(specs, tv_nay, top_n):
    """HANG THANH KHOAN CUA PHIEN DANG CHAY cho cua V (R68, 03/01/2027) = vn300.build_topn cua phien do.
    specs: {ma: spec} (180 ma dau toi qua: tv_s19, tv_c19 = tong / so phien co gia tri cua 19 phien truoc);
    tv_nay: {ma: GTGD phien nay, da quy ve ca phien}. Ma khong co gia phien nay -> tinh tren so cu (nhu sma cua bo may).
    Ma duoi hang 180 toi qua khong tinh: do 2019-2026, 234/234 tin hieu cua V deu nam trong 180 ma nay, 0 ca lech.
    -> ({ma: True neu trong top_n}, muc cat)."""
    x = {}
    for s, sp in (specs or {}).items():
        tong, n = _num((sp or {}).get('tv_s19')), int((sp or {}).get('tv_c19') or 0)
        t = _num((tv_nay or {}).get(s))
        tong = 0.0 if isnan(tong) else float(tong)
        if not isnan(t):
            tong, n = tong + float(t), n + 1
        if n >= MEAN_NEED and tong > 0:
            x[s] = tong / n
    if not x:
        return {}, None
    xep = sorted(x.values(), reverse=True)
    cat = xep[min(int(top_n), len(xep)) - 1]
    return {s: v >= cat for s, v in x.items()}, cat


def topn_bounds(x, tv_desc, unknown, top_n):
    """engine vn300.build_topn for one symbol whose 20-day GTGD is `x`.
    tv_desc: session tvma20 (> 0) of the known cross-section, descending.
    Returns True / False when decided under every completion, else None."""
    if isnan(x) or not x > 0:
        return False
    if tv_desc is None:
        return None
    u = int(unknown or 0)
    k = len(tv_desc)
    if k == 0:
        return None if u else False
    m0 = min(int(top_n), k)
    cut_lo = tv_desc[m0 - 1]                       # the missing symbols are absent / small
    m1 = min(int(top_n), k + u)
    cut_hi = math.inf if m1 <= u else tv_desc[m1 - u - 1]   # ... or all above everyone
    if x >= cut_hi:
        return True
    if x < cut_lo:
        return False
    return None


def row_close_adj(row):
    return f32(_num(row.get('AdjClose'))) if row else NAN


def cross_section(U, rows):
    """Session-t cross-section the engine ranks on.
    U['xs']: {sym: [c250, c60, tv_s19, tv_c19]} exported the night before for EVERY
             symbol that can have a valid r12 / r3 / tvma20 at t;
    rows   : {sym: FireAnt row of the session, or None = the symbol has no row for
             the session}. Symbols of U['xs'] absent from `rows` are UNKNOWN (fetch
             failed) -> the ranks and the cut become bounds (see evaluate)."""
    xs = (U or {}).get('xs')
    if not xs:
        return None
    r12, r3, tv = [], [], []
    unknown = []
    for s, e in xs.items():
        if s not in rows:
            unknown.append(s)
            continue
        r = rows[s] or {}
        ac = row_close_adj(r)
        a = ret32(ac, _num(e[0]))
        b = ret32(ac, _num(e[1]))
        m = mean20(e[2], e[3], f32(_num(r.get('TotalValue'))))
        if not isnan(a):
            r12.append(a)
        if not isnan(b):
            r3.append(b)
        if not isnan(m) and m > 0:
            tv.append(m)
    r12.sort(); r3.sort(); tv.sort(reverse=True)
    return dict(r12=r12, r3=r3, tv=tv, unknown=len(unknown), unknown_syms=sorted(unknown)[:50],
                n_xs=len(xs), top_n=U.get('top_n'))


def ordimb_of(row):
    bq, bc = _num(row.get('BuyQuantity')), _num(row.get('BuyCount'))
    sq, sc = _num(row.get('SellQuantity')), _num(row.get('SellCount'))
    if not (bq > 0 and bc > 0 and sq > 0 and sc > 0):
        return None
    return (bq / bc) / (sq / sc)


def ordimb32(row):
    """engine fa_ind: (BQ / BC) / (SQ / SC) on float32, zero counts -> NaN."""
    bq, bc = f32(_num(row.get('BuyQuantity'))), f32(_num(row.get('BuyCount')))
    sq, sc = f32(_num(row.get('SellQuantity'))), f32(_num(row.get('SellCount')))
    bavg = div32(bq, pos_or_nan(bc))
    savg = div32(sq, pos_or_nan(sc))
    return div32(bavg, pos_or_nan(savg))


def _nanmax(*xs):
    v = [x for x in xs if not isnan(x)]
    return max(v) if v else NAN


def _score(pts_static, N, S, L, I, mom):
    """engine canslim_score() total: integer points, then + Mom as float32."""
    ints = sum(int(pts_static.get(k, 0)) for k in ('C1', 'C2', 'C3', 'A1', 'A2')) + N + S + L + I
    if isnan(mom):
        return float(ints), 0.0
    mp = round32(mul32(5.0, mom), 1)
    return add32(float(ints), mp), mp


def buoc_gia(px, exch):
    """Buoc gia (dong). HOSE: <10.000 -> 10; 10.000-49.950 -> 50; >=50.000 -> 100.
    HNX / UPCoM: 100 (co phieu)."""
    if str(exch).upper() not in ('HOSE', 'HSX'):
        return 100.0
    return 10.0 if px < 10000 else (50.0 if px < 50000 else 100.0)


def gia_can(ref, thr, exch):
    """Gia dong cua NHO NHAT (dung buoc gia) qua dieu kien bien do:
    ret32(gia, ref) >= f32(thr) — dung phep so sanh cua evaluate().
    ref = GIA THAM CHIEU cua phien (dong). Ngay khong huong quyen (co tuc, chia
    tach) tham chieu khac gia dong cua phien truoc — phai dung tham chieu
    (loi DGW 05/10/2026: nguong 48,15 cao hon ca gia tran 47,70)."""
    ref = float(ref)
    if not ref > 0:
        return None
    x = ref * (1.0 + float(thr))
    b = buoc_gia(x, exch)
    p = math.ceil(round(x / b, 6)) * b
    for _ in range(3):                      # bu sai so float32 cua phep so sanh
        if ret32(f32(p), f32(ref)) >= f32(thr):
            break
        p += buoc_gia(p, exch)
    while p - buoc_gia(p - 1, exch) > 0 and ret32(f32(p - buoc_gia(p - 1, exch)), f32(ref)) >= f32(thr):
        p -= buoc_gia(p - 1, exch)
    return p


def kl_can(sp, vol_floor):
    """Khoi luong phien NHO NHAT qua dieu kien 2: vol / TB20(19 phien truoc + hom nay)
    >= vol_floor — dung mean20() + ge32() cua evaluate(). None khi thieu du lieu."""
    s19, c19 = sp.get('vol_s19'), sp.get('vol_c19')
    if s19 is None or not c19:
        return None
    n, f = c19 + 1, float(vol_floor)
    if n <= f:
        return None
    v = int(f * float(s19) / (n - f))
    for _ in range(50):
        vma = mean20(s19, c19, f32(float(v)))
        if ge32(div32(f32(float(v)), pos_or_nan(vma)), f):
            break
        v += 1
    while v > 0:
        vma = mean20(s19, c19, f32(float(v - 1)))
        if not ge32(div32(f32(float(v - 1)), pos_or_nan(vma)), f):
            break
        v -= 1
    return v


def evaluate(sp, row, U, cfg, X=None):
    """sp  : per-symbol spec exported for this session (spec_export.export)
    row : FireAnt HistoricalQuotes row of the session (raw prices, VND)
    U   : universe-level spec (U['xs'] cross-section history, top_n)
    cfg : PROD thresholds (thresholds.json['cfg'])
    X   : cross_section(U, rows_of_the_session); None -> RS / Mom / TOP-N unknown
    Returns dict with values, ok (True / False / None = undetermined), passed,
    missing, undetermined, required, all_ok."""
    req = required_conditions(cfg)
    close = f32(_num(row.get('PriceClose')))
    basic = f32(_num(row.get('PriceBasic')))
    if isnan(close) or isnan(basic) or close <= 0 or basic <= 0:
        return dict(valid=False, all_ok=False, passed=[], missing=['data'], undetermined=[],
                    required=req, values={}, ok={})
    # Adjusted OHLC drive everything compared with adjusted history (range, 52w
    # high, RS, momentum), raw prices the % change — exactly the engine's matrices.
    ac, ah, al = f32(_num(row.get('AdjClose'))), f32(_num(row.get('AdjHigh'))), f32(_num(row.get('AdjLow')))
    vol, tv = f32(_num(row.get('Volume'))), f32(_num(row.get('TotalValue')))
    mc = f32(_num(row.get('MarketCap')))
    # R45 (PROD 04/11/2026, anh Son chot): dieu kien von hoa dung von hoa PHIEN T-1 (so da chot, sp['mc_last']
    # tu spec_export = engine2.mc_hieu_luc) — khong con phu thuoc FireAnt dien MarketCap cua phien tre
    # (TCH 04/11: 20:03 chua co so -> bi cham truot). Dac ta cu chua co mc_last -> dung so cua phien nhu truoc.
    if 'mc_last' in sp:
        mc = f32(_num(sp.get('mc_last')))
    v, ok = {}, {}
    pct = ret32(close, basic)
    v['pct'] = pct
    ok['pct'] = (not isnan(pct)) and pct >= f32(sp['thr'])
    vma = mean20(sp.get('vol_s19'), sp.get('vol_c19'), vol)
    volr = div32(vol, pos_or_nan(vma))
    v['volr'] = None if isnan(volr) else volr
    ok['vol'] = ge32(volr, cfg['vol_floor'])
    ok['gtgd'] = ge32(tv, cfg['gtgd_min'])
    rng = div32(sub32(ah, al), pos_or_nan(ac))
    volat = mean20(sp.get('rng_s19'), sp.get('rng_c19'), rng)
    v['volat'] = None if isnan(volat) else volat
    ok['volat'] = ge32(volat, cfg['volat_min'])
    v['mcap'] = None if isnan(mc) else mc
    ok['mcap'] = gt32(mc, cfg['min_mktcap'])
    nb = int(sp.get('nbars_prev') or 0) + (0 if isnan(ac) else 1)
    v['nbars'] = nb
    ok['hist'] = nb >= cfg['min_history']
    ok['base'] = le32(_num(sp.get('base')), cfg['base_range'])
    tvma = mean20(sp.get('tv_s19'), sp.get('tv_c19'), tv)
    v['tvma20'] = None if isnan(tvma) else tvma
    if not cfg.get('use_top_liquid', True):
        ok['uni'] = True
    else:
        ok['uni'] = topn_bounds(tvma, None if X is None else X['tv'], None if X is None else X['unknown'],
                                cfg.get('top_n') or (X or {}).get('top_n') or (U or {}).get('top_n'))
    mid = f32(add32(ah, al) / 2) if not isnan(add32(ah, al)) else NAN
    ok['cond8'] = not (ac < mid)                   # engine skips only when AC < mid (NaN passes)
    oi = ordimb32(row)
    v['ordimb'] = None if isnan(oi) else oi
    v['ordimb_available'] = ordimb_of(row) is not None
    ok['ordimb'] = ge32(oi, cfg['ordimb_min'])
    ok['risk'] = not sp.get('blocked')
    npg = sp.get('npat_yoy')
    ok['dk5'] = not (npg is not None and cfg.get('dk5_lo', 0.0) <= npg < cfg.get('dk5_hi', 0.25))
    # ---- CANSLIM score with today's values (engine.canslim_score) ----
    p = dict(sp.get('pts_static') or {})
    hi52 = _nanmax(_num(sp.get('hi52_249')), ah)
    nh = ret32(ac, hi52) if (not isnan(hi52) and hi52 > 0) else NAN
    N = 10 if (not isnan(nh) and nh >= -0.15) else 0
    S = 5 if (not isnan(volr) and volr >= 1.2) else 0
    I = 10 if (not isnan(tvma) and tvma >= 15e9) else 0
    r12 = ret32(ac, _num(sp.get('c250')))
    r3 = ret32(ac, _num(sp.get('c60')))
    X_r12 = None if X is None else X['r12']
    X_r3 = None if X is None else X['r3']
    u = 0 if X is None else X['unknown']
    rs_lo, rs_hi = (mul32(q, 100.0) for q in rank_bounds(r12, X_r12, u))
    mo_lo, mo_hi = rank_bounds(r3, X_r3, u)
    L_lo = 15 if rs_lo >= 70 else 0
    L_hi = 15 if rs_hi >= 70 else 0
    sc_lo, mp_lo = _score(p, N, S, L_lo, I, mo_lo)
    sc_hi, mp_hi = _score(p, N, S, L_hi, I, mo_hi)
    p.update(N=N, S=S, L=L_lo, I=I, Mom=mp_lo)
    exact = (sc_lo == sc_hi and L_lo == L_hi)
    v.update(score=sc_lo, score_hi=sc_hi, pts=p, rs=rs_lo, rs_hi=rs_hi, mom=mo_lo, mom_hi=mo_hi,
             r12=None if isnan(r12) else r12, r3=None if isnan(r3) else r3,
             near_high=None if isnan(nh) else nh, hi52=None if isnan(hi52) else hi52,
             xsec=('none' if X is None else ('complete' if not X['unknown'] else 'partial')),
             xsec_unknown=(None if X is None else X['unknown']), exact_rank=exact)
    floor = cfg['score_floor']
    if sp.get('funda') is False:
        ok['score'] = False            # engine: no financial statements -> never scored
    else:
        ok['score'] = True if sc_lo >= floor else (False if sc_hi < floor else None)
    passed = [k for k in req if ok.get(k) is True]
    missing = [k for k in req if ok.get(k) is not True]
    und = [k for k in req if ok.get(k) is None]
    return dict(valid=True, all_ok=not missing, passed=passed, missing=missing, undetermined=und,
                required=req, values=v, ok=ok)


def classify(res, cfg, frac=1.0, volr_proj=None):
    """Signal level from evaluate(). MUA only when EVERY required production
    condition is satisfied with real data. Missing order-flow data, or a session
    cross-section too incomplete to decide RS / Mom / TOP-N, is never MUA."""
    if not res.get('valid'):
        return None, 'NO_DATA'
    miss = set(res['missing'])
    if not miss:
        return 'MUA', None
    und = set(res.get('undetermined') or [])
    flow_wait = not res['values'].get('ordimb_available')
    if und and miss <= (und | ({'ordimb'} if flow_wait else set())):
        return 'SAP_DU', 'CROSS_SECTION_INCOMPLETE'
    if miss == {'ordimb'} and flow_wait:
        return 'SAP_DU', 'WAITING_FOR_FLOW_CONFIRMATION'
    static = {'risk', 'dk5', 'base', 'hist', 'mcap'}
    if miss & static:
        return None, 'NOT_ELIGIBLE'
    intraday = {'pct', 'vol', 'gtgd', 'volat', 'uni', 'cond8', 'score'}
    if len(miss & intraday) <= 1 and (miss - intraday) <= {'ordimb'}:
        return 'SAP_DU', 'NEAR'
    return 'THEO_DOI', 'PARTIAL'


# ============================================================================
# CHOT LENH DO 14:25 (R48, PROD 05/11/2026 — anh Son chot)
# ----------------------------------------------------------------------------
# Van de (phien 04/11/2026): chuong 14:28 bao TCH, anh Son mua; HAH chi du khoi luong
# LUC DONG CUA (nho 1,78 trieu cp THOA THUAN) -> bo may xep bang so dong cua chon HAH.
# Bao luc dong cua thi khong vao lenh duoc va khong co tin hieu.
# Luat moi: tinh bang NEN 1 PHUT Vietcap, trang thai cua cac nen BAT DAU TRUOC 14:25
# (= so tai 14:25:00, nen 14:24 da dong). Ma du ĐK1-8 voi KL KHOP THAT toi luc do ->
# xep theo thu tu PROD (diem + Vol/TB20) -> #1 giu luot lenh do, mua LO gia luc 14:25.
# Khong ma nao du -> mua do ATC theo so dong cua nhu cu (lop live bao 14:25-14:45 theo
# KL du phong). Toi: DK9 + DK1-8 bang so dong cua: dat -> giu; truot -> ban 100% ATC T+3.
# Backtest R47 (01/2025-11/2026): 14:25 +127,1% vs PROD dong cua +128,7%, 6 thang +3,4% vs +2,9%.
# MOT dinh nghia, hai noi goi: engine2 (moi phien lich su co nen phut) va live_scan (14:25).
# ============================================================================
CHOT_TZ_GIO = 7


def trang_thai_phut(t, h, l, c, v, ngay, chot_hm=1425):
    """Nen 1 phut (mang Vietcap: t epoch giay, h/l/c gia, v KL khop) -> trang thai LUY KE cua
    phien `ngay` (YYYY-MM-DD) tinh tu cac nen bat dau TRUOC chot_hm (HHMM gio VN).
    Tra ve [hm_cuoi, gia, cao, thap, kl, gtgd] hoac None. gtgd = tong(KL phut x gia dong phut)."""
    import datetime as _dt
    tz = _dt.timezone(_dt.timedelta(hours=CHOT_TZ_GIO))
    hm_c = None; px = hi = lo = None; kl = 0.0; gt = 0.0
    for k in range(len(t)):
        ts = _dt.datetime.fromtimestamp(int(t[k]), tz)
        if ts.date().isoformat() != ngay:
            continue
        hm = ts.hour * 100 + ts.minute
        if hm >= int(chot_hm):
            continue
        ck, hk, lk, vk = float(c[k]), float(h[k]), float(l[k]), float(v[k] or 0.0)
        hm_c = hm if (hm_c is None or hm > hm_c) else hm_c
        if hm == hm_c:
            px = ck
        hi = hk if hi is None else max(hi, hk)
        lo = lk if lo is None else min(lo, lk)
        kl += vk; gt += vk * ck
    if hm_c is None or not (px and px > 0):
        return None
    return [int(hm_c), float(px), float(hi), float(lo), float(kl), float(gt)]


def chot_du(sp, st, ref, cfg, ar=1.0):
    """Lenh do co du ĐK1-8 tai thoi diem chot khong — CUNG mot ham cho engine2 va live_scan.
    sp  : dac ta cua ma cho phien nay (spec_export.sp_ma: so den het phien truoc)
    st  : trang_thai_phut(...) = [hm, gia, cao, thap, kl, gtgd] (gia THO, dong)
    ref : gia tham chieu phien (dong); ar: AdjRatio phien (gia tho / gia dieu chinh, live = 1)
    Khac evaluate(): KL/GTGD/gia la so LUY KE toi luc chot; RS / Momentum / TOP-N lay phien
    TRUOC (rs_prev, mom_prev, in_topn_prev) — khong nhin truoc, khong can cat ngang trong phien.
    Tra ve dict(ok=bool, missing=[...], score, volr, gia, phut)."""
    miss = []
    if not st or not sp:
        return dict(ok=False, missing=['data'], score=None, volr=None, gia=None, phut=None)
    hm, px, hi, lo, kl, gt = st
    px32, ref32 = f32(px), f32(_num(ref))
    if cfg.get('use_top_liquid', True) and not sp.get('in_topn_prev'):
        miss.append('uni')
    pct = ret32(px32, ref32) if (not isnan(ref32) and ref32 > 0) else NAN
    if not ((not isnan(pct)) and pct >= f32(sp['thr'])):
        miss.append('pct')
    kl32 = f32(kl)
    vma = mean20(sp.get('vol_s19'), sp.get('vol_c19'), kl32)
    volr = div32(kl32, pos_or_nan(vma))
    if not ge32(volr, cfg['vol_floor']):
        miss.append('vol')
    gt32_ = f32(gt)
    if not ge32(gt32_, cfg['gtgd_min']):
        miss.append('gtgd')
    rng = div32(sub32(f32(hi), f32(lo)), pos_or_nan(px32))
    volat = mean20(sp.get('rng_s19'), sp.get('rng_c19'), rng)
    if not ge32(volat, cfg['volat_min']):
        miss.append('volat')
    if not gt32(f32(_num(sp.get('mc_last'))), cfg['min_mktcap']):
        miss.append('mcap')
    if not (int(sp.get('nbars_prev') or 0) + 1 >= cfg['min_history']):
        miss.append('hist')
    if not le32(_num(sp.get('base')), cfg['base_range']):
        miss.append('base')
    if cfg.get('use_cond8') and px < (hi + lo) / 2:
        miss.append('cond8')
    if sp.get('blocked'):
        miss.append('risk')
    npg = sp.get('npat_yoy')
    if npg is not None and cfg.get('dk5_lo', 0.0) <= npg < cfg.get('dk5_hi', 0.25):
        miss.append('dk5')
    sc = None
    if sp.get('funda') is False:
        miss.append('score')
    else:
        a = f32(_num(ar)) if (_num(ar) == _num(ar) and _num(ar) > 0) else f32(1.0)
        ca, ha = div32(px32, a), div32(f32(hi), a)
        hi52 = _nanmax(_num(sp.get('hi52_249')), ha)
        nh = ret32(ca, hi52) if (not isnan(hi52) and hi52 > 0) else NAN
        N = 10 if (not isnan(nh) and nh >= -0.15) else 0
        S = 5 if (not isnan(volr) and volr >= 1.2) else 0
        tvma = mean20(sp.get('tv_s19'), sp.get('tv_c19'), gt32_)
        I_ = 10 if (not isnan(tvma) and tvma >= 15e9) else 0
        rs = _num(sp.get('rs_prev'))
        L = 15 if (not isnan(rs) and rs >= 70) else 0
        sc, _mp = _score(dict(sp.get('pts_static') or {}), N, S, L, I_, _num(sp.get('mom_prev')))
        if sc < cfg['score_floor']:
            miss.append('score')
    return dict(ok=not miss, missing=miss, score=sc, volr=(None if isnan(volr) else volr),
                gia=float(px), phut=int(hm), pct=(None if isnan(pct) else pct))


# ============================================================================
# BAO NGAY KHI DU (R63, anh Son chot 31/12/2026: "du dieu kien luc nao bao luc do")
# ----------------------------------------------------------------------------
# Trong phien, tu cfg ngay_hm (09:15) toi truoc gio chot 14:10: phut dau tien mot ma du DK1-8 voi san KL thap hon
# (cfg ngay_kl, PROD 0,8x TB20; GTGD ha cung ty le) VA KL du phong ca phien >= cfg ngay_dp x TB20 (PROD 4x)
# VA gia CHUA o tran -> chuong bao mua ngay, ma do giu luot ca phien. Khong ai du -> chot 14:10 va du phong nhu cu.
# Toi: dong cua khong du DK1-8 (KL that < 2x, gia tut...) hoac truot DK9 -> ban 100% ATC T+3.
# MOT dinh nghia: live_scan goi ham nay; bo may KHONG tinh lai ma vao dung ban ghi chuong (du_phong.json, kieu='ngay').
# ============================================================================
KL_TRONG_NGAY = ((9.25, 0.02), (9.50, 0.10), (10.00, 0.22), (10.50, 0.31), (11.00, 0.40), (11.50, 0.51), (13.00, 0.53),
                 (13.50, 0.65), (14.00, 0.80), (14.25, 0.87), (14.50, 0.92), (14.70, 0.95), (14.75, 1.00))


def phan_kl(hm):
    """Phan KL ca phien thuong da khop toi HHMM (= live_scan.VOL_CURVE, co test giu hai bang bang nhau)."""
    t = int(hm) // 100 + (int(hm) % 100) / 60.0
    if t <= KL_TRONG_NGAY[0][0]:
        return KL_TRONG_NGAY[0][1]
    for (t0, f0), (t1, f1) in zip(KL_TRONG_NGAY, KL_TRONG_NGAY[1:]):
        if t <= t1:
            return f0 + (f1 - f0) * (t - t0) / (t1 - t0)
    return 1.0


def gia_tran(ref, exch):
    """Gia tran (dong) theo gia tham chieu: HOSE 7%, HNX 10%, UPCoM 15%, lam tron XUONG buoc gia."""
    e = str(exch).upper()
    x = float(ref) * (1.07 if e in ('HOSE', 'HSX') else 1.15 if e == 'UPCOM' else 1.10)
    b = buoc_gia(x, exch)
    return math.floor(round(x / b, 6)) * b


def bao_ngay_bat(cfg, ses):
    """Luat bao ngay co hieu luc cho phien ses (YYYY-MM-DD) khong."""
    return bool(cfg.get('ngay_kl') and cfg.get('ngay_dp') and cfg.get('ngay_tu') and str(ses) >= str(cfg['ngay_tu']))


def bao_ngay_du(sp, st, ref, cfg, exch, ar=1.0):
    """Trang thai luy ke st (trang_thai_phut) da du de BAO NGAY chua. Tra ve dict cua chot_du + du_phong (x TB20), cham_tran."""
    m = float(cfg['ngay_kl'])
    res = chot_du(sp, st, ref, dict(cfg, vol_floor=m, gtgd_min=float(cfg['gtgd_min']) * m / float(cfg['vol_floor'])), ar)
    res['du_phong'], res['cham_tran'] = None, None
    if not st or not sp:
        return res
    hm, px, kl = int(st[0]), float(st[1]), float(st[4])
    n = int(sp.get('vol_c19') or 0)
    vm = float(sp.get('vol_s19') or 0) / n if n else 0.0
    res['du_phong'] = round(kl / phan_kl(hm) / vm, 2) if vm > 0 else None
    res['cham_tran'] = px >= gia_tran(ref, exch) - 1
    if hm < int(cfg.get('ngay_hm') or 915) or hm >= int(cfg.get('chot_phut') or 1410):
        res['missing'].append('gio')
    if vm <= 0 or kl / phan_kl(hm) < float(cfg['ngay_dp']) * vm:
        res['missing'].append('du_phong')
    if res['cham_tran']:
        res['missing'].append('tran')
    res['ok'] = not res['missing']
    return res
