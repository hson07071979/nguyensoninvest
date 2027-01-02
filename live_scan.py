# -*- coding: utf-8 -*-
"""BO QUET TRONG PHIEN — chay o repo public, moi 20 phut.

Doc `thresholds.json` (do repo private xuat ra moi toi), cao dong du lieu NGAY cua
tung ma tu FireAnt, so voi nguong, roi ghi `live.json` cho trang web doc.

File nay KHONG chua luat giao dich nao. No chi lam mot viec: so gia va khoi luong
hom nay voi hai con so da duoc tinh san. Toan bo he thong nam o repo private.

CANH BAO — dung dung `Markets/IntradayQuotes` de do khoi luong. Feed tick cua
FireAnt bi cat cut, cat nang nhat dung o nhom ma thanh khoan cao. Do thuc te phien
19/08/2026: TDM chi hien 0,4% khoi luong that, POW 13,1%, HDB 11,9%. Luon doc dong
du lieu NGAY (`Companies/HistoricalQuotes`) — no cong don dung trong phien.
"""
import datetime as dt
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

import math
import signal_spec as SP
import nguon_live as ND   # 24/12/2026: FireAnt chết / thiếu mã -> Vietcap, VPS; DNSE chết -> VNDIRECT, VPS
from signal_spec import ordimb_of

# Duoi muc nay la DU LIEU THIEU, khong phai 'khong co tin hieu'.
MIN_COVERAGE = 0.90

H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36',
     'Referer': 'https://fireant.vn/', 'Accept': 'application/json'}
BASE = 'https://www.fireant.vn/api/Data'

# Duong cong khoi luong luy ke dien hinh cua mot phien HOSE/HNX (gio Viet Nam).
# 9h15 ATO · 9h15-11h30 khop lien tuc · nghi trua · 13h00-14h30 · 14h30-14h45 ATC.
# Ma trong watchlist tang tu muc nay tro len thi keo CHUONG VANG — chi de mat,
# KHONG phai lenh. Nguyen tac vao lenh khong doi mot chu.
DE_MAT_PCT = 2.5

# Hieu chinh 28/09/2026 bang 25 lan quet that x 88 ma (trung vi KL luy ke / KL ca ngay):
# 09:40 0,13 · 10:01 0,22 · 11:24 0,48 · 11:45 0,51 · 13:29 0,65 · 13:50 0,76 · 14:11 0,84 ·
# 14:23 0,89 · 14:29 0,92 · 14:35-14:41 0,95 (lenh ATC chua khop) · 15:08 1,00.
VOL_CURVE = [(9.25, 0.02), (9.50, 0.10), (10.00, 0.22), (10.50, 0.31), (11.00, 0.40),
             (11.50, 0.51), (13.00, 0.53), (13.50, 0.65), (14.00, 0.80), (14.25, 0.87),
             (14.50, 0.92), (14.70, 0.95), (14.75, 1.00)]

# ---- MUA DO THEO KHOI LUONG DU PHONG (anh Son duyet 28/09/2026) ----
# Dieu kien KL >= 2,0x cua bo may cham bang KL CA NGAY, nhung lenh phai dat truoc/trong ATC.
# Mo phong toan ky voi ty le KL trong phien do that 28/09: chi xet KL hien tai -> bat 65-73%
# tin hieu, backtest trung vi +320-348% (so +957%). Luat duoi: bat 93-95%, +815-932%, bao nham
# ~6-8 lan/nam (T+3 TB ~0%, toi xac nhan truot thi ban T+3 nhu lenh do).
MUA_DO_TU, MUA_DO_DEN = 14.0, 14.75          # 14:00-14:45 gio VN (anh Son: bao tu 14h)
KL_NOW_K, KL_PROJ_K = 0.75, 0.90             # x vol_floor: KL hien tai >= 1,5x va du phong >= 1,8x



def thieu_phien_cu(t, CF, pct, volr, tv, oi, da_xong):
    """CHU HIEN TREN TRANG khi bang dieu kien toi khong danh cho phien dang xem (01/01/2027: trang hien 'Con thieu: spec').
    Phien da dong va toi da cham xong -> ghi dung dieu kien con thieu cua phien do. Chi la chu hien thi: KHONG vao
    missing_conditions, khong tham gia quyet dinh mua / mua do."""
    if not da_xong:
        return ['bảng điều kiện của phiên này chưa có, hệ không báo mua']
    L = SP.labels(CF); m = []
    if t.get('thr') is not None and pct * 100 < float(t['thr']) - 1e-4:
        m.append(L['pct'])
    if volr < float(CF.get('vol_floor') or 0):
        m.append(L['vol'])
    if tv < float(CF.get('gtgd_min') or 0):
        m.append(L['gtgd'])
    if CF.get('use_ordimb') and (oi is None or oi < float(CF.get('ordimb_min') or 0)):
        m.append(L['ordimb'])
    return m + [str(x) for x in t.get('miss') or []]


def nguong_gia(basic, t, sp):
    """Nguong gia dong cua cua CHINH phien dang quet, tinh tu GIA THAM CHIEU (PriceBasic)
    — dung phep so cua signal_spec.evaluate. thresholds.json['need_px'] tinh tu gia dong
    cua phien truoc, nen ngay khong huong quyen bi sai (DGW 05/10/2026: 48,15 > gia tran
    47,70; dung la 47,10)."""
    thr = (sp or {}).get('thr')
    if thr is None and t.get('thr') is not None:
        thr = float(t['thr']) / 100.0
    try:
        g = SP.gia_can(basic, thr, t.get('exch', 'HOSE')) if hasattr(SP, 'gia_can') else None
    except Exception:
        g = None
    if g is None:
        if thr is None:
            return t.get('need_px')
        b = 100.0 if str(t.get('exch', 'HOSE')).upper() not in ('HOSE', 'HSX') else None
        x = basic * (1.0 + thr)
        if b is None:
            b = 10.0 if x < 10000 else (50.0 if x < 50000 else 100.0)
        g = math.ceil(round(x / b, 6)) * b
    return round(g / 1000.0, 2)


def gio_vn():
    """Gio Viet Nam, KHONG phu thuoc mui gio may chay. May chu GitHub chay theo UTC."""
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).replace(tzinfo=None)
    except Exception:
        return dt.datetime.utcnow() + dt.timedelta(hours=7)


def clock_frac(now=None):
    """Phien da di duoc bao nhieu phan khoi luong, tinh theo dong ho."""
    now = now or gio_vn()
    if now.weekday() >= 5:
        return 1.0
    t = now.hour + now.minute / 60.0
    if t <= VOL_CURVE[0][0]:
        return 0.02
    if t >= VOL_CURVE[-1][0]:
        return 1.0
    for k in range(1, len(VOL_CURVE)):
        t0, f0 = VOL_CURVE[k - 1]
        t1, f1 = VOL_CURVE[k]
        if t <= t1:
            return f0 + (f1 - f0) * (t - t0) / max(t1 - t0, 1e-9)
    return 1.0


def latest_row(sym, frm, to):
    """Dong du lieu cua PHIEN GAN NHAT trong khoang [frm, to].

    Khong hoi cung mot ngay `today`: truoc 9h15, sau nua dem, hay ngay nghi le thi
    hom nay khong co phien nao ca. Hoi mot khoang vai ngay roi lay dong moi nhat thi
    luc nao cung co so de hien, va co `session` de biet do la phien nao.
    """
    if ND.fireant_chet():
        return ND.dong(sym, frm, to)
    for a in range(3):
        try:
            r = requests.get(BASE + '/Companies/HistoricalQuotes',
                             params={'symbol': sym, 'startDate': frm, 'endDate': to},
                             headers=H, timeout=40)
            d = r.json()
            if isinstance(d, list):
                if not d:
                    return None
                d = sorted(d, key=lambda x: str(x.get('Date', '')))
                row = dict(d[-1])
                # phien giao dich LIEN TRUOC (tu chinh du lieu, khong doan bang lich —
                # ngay le khong lam hong viec khop dac ta)
                row['_prev'] = str(d[-2].get('Date', ''))[:10] if len(d) >= 2 else None
                if len(d) >= 2:      # quy_doi_quyen(): gia dong cua va he so dieu chinh cua phien lien truoc
                    try:
                        row['_gia_prev'] = float(d[-2].get('PriceClose') or 0)
                        row['_tl_prev'] = float(d[-2].get('AdjClose') or 0) / row['_gia_prev'] if row['_gia_prev'] else None
                    except (TypeError, ValueError):
                        pass
                return row
        except Exception:
            time.sleep(1.2 * (a + 1))
    return ND.dong(sym, frm, to)




KHONG_RO = object()   # tai hong sau 3 lan: KHONG biet ma co dong phien nay hay khong


def phien_row(sym, ses):
    """Dong du lieu cua DUNG phien `ses` (FireAnt HistoricalQuotes, cung nguon voi
    bo may). Tra ve dict; None = ma KHONG co dong cho phien nay (bo may cung se de
    NaN); KHONG_RO = tai hong -> cat ngang thieu, khong bao gio doan."""
    if ND.fireant_chet():
        return ND.dong(sym, ses, ses) or (None if ND.khong_co_phien(sym, ses) else KHONG_RO)
    for a in range(3):
        try:
            r = requests.get(BASE + '/Companies/HistoricalQuotes',
                             params={'symbol': sym, 'startDate': ses, 'endDate': ses},
                             headers=H, timeout=30)
            d = r.json()
            if isinstance(d, list):
                for x in d:
                    if str(x.get('Date', ''))[:10] == ses:
                        return x
                return None
        except Exception:
            pass
        time.sleep(1.2 * (a + 1))
    return ND.dong(sym, ses, ses) or KHONG_RO


def cat_ngang(U, ses, fresh, rows, syms, CF):
    """CROSS-SECTION CUA PHIEN (SPEC v3, 26/09/2026). Bo may xep hang RS / Momentum
    va cat TOP-N tren TOAN BO thi truong CUA PHIEN t (fa_ind.pct_rank, vn300.build_topn).
    Ban v2 so voi danh sach cua phien t-1 -> 14/01/2026 VNM: live RS 70,09 (L +15,
    diem 59,6 -> MUA) trong khi bo may RS 67,92 (diem 44,6 -> KHONG mua).
    Chi tai khi co ma chạm Dieu kien 1 (khong co thi khong ma nao MUA duoc).
    Ma tai hong -> KHONG_RO: signal_spec chan bien, khong quyet duoc thi khong MUA."""
    xs = (U or {}).get('xs') or {}
    if not xs:
        return None, dict(status='NO_XS')
    trig = False
    for s_, r_ in fresh.items():
        sp_ = (syms.get(s_) or {}).get('spec') or {}
        if sp_.get('thr') is None:
            continue
        pct_ = SP.ret32(SP.f32(SP._num(r_.get('PriceClose'))), SP.f32(SP._num(r_.get('PriceBasic'))))
        if not SP.isnan(pct_) and pct_ >= SP.f32(sp_['thr']):
            trig = True
            break
    if not trig:
        return None, dict(status='SKIPPED_NO_TRIGGER', n_xs=len(xs))
    xr, can = {}, []
    for s_ in xs:
        if s_ in fresh:
            xr[s_] = fresh[s_]
        elif s_ in rows:                      # dong moi nhat cu hon phien -> khong co dong phien nay
            xr[s_] = None
        else:
            can.append(s_)
    with ThreadPoolExecutor(max_workers=8) as ex:
        for s_, r_ in zip(can, ex.map(lambda z: phien_row(z, ses), can)):
            if r_ is not KHONG_RO:
                xr[s_] = r_
    X = SP.cross_section(U, xr)
    st = dict(status=('COMPLETE' if not X['unknown'] else 'PARTIAL'), n_xs=len(xs), fetched=len(can),
              unknown=X['unknown'], unknown_syms=X['unknown_syms'],
              n_rank_r12=len(X['r12']), n_rank_r3=len(X['r3']), n_tv=len(X['tv']))
    return X, st

# ============================================================================
# CHUONG BAO GUI VE DIEN THOAI (Telegram)
#
# Lop real-time trong trinh duyet chi keu khi TAB DANG MO. Dong trinh duyet la
# khong biet gi ca. Day la manh con thieu: bot phai goi duoc anh Son ke ca luc
# anh dang lam viec khac.
#
# Vi sao Telegram chu khong phai email/SMS: mien phi vinh vien, khong gioi han
# so tin, khong can may chu, khong can the ngan hang, va tin den trong 1-2 giay.
#
# Chi gui khi CO MA MOI len muc MUA. So sanh voi live.json cua lan quet TRUOC —
# khong can file trang thai rieng, va cung khong the gui trung vi live.json da
# duoc commit vao git sau moi lan chay.
#
# Khong khai bao TELEGRAM_TOKEN/TELEGRAM_CHAT thi ham nay lang le bo qua. Bo quet
# van chay binh thuong nhu cu.
# ============================================================================
def doc_live_cu():
    """Nhung ma DA KEU CHUONG trong phien (`alerted`), giu qua moi lan quet — ke ca
    lan quet hong du lieu. Truoc day chi so voi MUA cua lan quet TRUOC, nen mot lan
    FireAnt sap hay OrdImb nhap nhay quanh 1,40 lam keu lai cung mot ma (audit 24/09)."""
    try:
        d = json.load(open('live.json', encoding='utf-8'))
        if 'alerted' in d:          # chi nhung ma DA GUI THANH CONG — gui hong thi lan sau gui lai
            al = d.get('alerted') or {}
            return set(al.get('syms') or []), (al.get('session') or d.get('session'))
        return {h['sym'] for h in d.get('hits', []) if h.get('level') == 'MUA'}, d.get('session')
    except Exception:
        return set(), None


def giu_luot_cu(cu):
    """(n, [ma]) — buoc DOI LUOT gan nhat trong phien: khoa 'G<n>:ma' trong alerted (04/11/2026).
    Chua co buoc nao -> (0, [])."""
    best, out = 0, []
    for k in cu or ():
        if not k.startswith('G') or ':' not in k:
            continue
        n_, s_ = k[1:].split(':', 1)
        if not n_.isdigit():
            continue
        n_ = int(n_)
        if n_ > best:
            best, out = n_, [s_]
        elif n_ == best:
            out.append(s_)
    return best, sorted(out)


VIETCAP_PHUT = 'https://trading.vietcap.com.vn/api/chart/OHLCChart/gap-chart'


def nen_phut_vietcap(sym, countback=420):
    """Nen 1 phut hom nay cua MOT ma (Vietcap khong tra nhieu ma mot lan goi). None khi loi."""
    H_ = {'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0',
          'Referer': 'https://trading.vietcap.com.vn/', 'Origin': 'https://trading.vietcap.com.vn'}
    for a in range(3):
        try:
            r = requests.post(VIETCAP_PHUT, json=dict(timeFrame='ONE_MINUTE', symbols=[sym], to=int(time.time()),
                                                     countBack=int(countback)), headers=H_, timeout=30)
            if r.status_code == 200:
                x = r.json()
                return x[0] if x else {}
        except Exception:
            pass
        time.sleep(1.0 * (a + 1))
    return None


def gio_chot(CF):
    """HHMM cua luat chot lenh do (cfg chot_phut, PROD 1425) hoac None = tat (nhu cu)."""
    try:
        v = int((CF or {}).get('chot_phut') or 0)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def doc_chot_cu(ses):
    """Ket qua chot da tinh o lan quet truoc CUA CUNG PHIEN (giu co dinh ca phien)."""
    try:
        c = json.load(open('live.json', encoding='utf-8')).get('chot') or {}
        return c if c.get('session') == ses and c.get('xong') else None
    except Exception:
        return None


def chot_phien(CF, syms, fresh, ses, today, now, spec_ok):
    """CHOT LENH DO 14:25 (R48, anh Son duyet 05/11/2026) — signal_spec.chot_du, CUNG ham voi engine2.
    Chi tinh khi da qua gio chot cua phien hom nay. Ung vien = ma co gia CAO NHAT phien da cham nguong bien do
    (co the da du luc 14:25), khong dang cam. Lay nen 1 phut Vietcap, trang thai cac nen bat dau truoc gio chot.
    Ket qua giu co dinh ca phien (live.json['chot'], xong=True) — chi tinh lai khi lan truoc thieu nen phut."""
    hm = gio_chot(CF)
    if not hm or not spec_ok or ses != today:
        return None
    if now.hour * 100 + now.minute < hm:
        return None
    cu = doc_chot_cu(ses)
    if cu:
        return cu
    can = []
    for s_, r in fresh.items():
        t = syms.get(s_) or {}
        sp = t.get('spec')
        if not sp or t.get('dang_cam'):
            continue
        try:
            cao = float(r.get('PriceHigh') or 0) / float(r.get('PriceBasic') or 0) - 1
        except Exception:
            continue
        if cao >= float(sp.get('thr') or 1):
            can.append(s_)
    import allocator as _AL
    ok, loi = [], []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for s_, x in zip(can, ex.map(nen_phut_vietcap, can)):
            if x is None:
                loi.append(s_); continue
            if not x or not x.get('t'):
                continue
            st = SP.trang_thai_phut(x['t'], x['h'], x['l'], x['c'], x['v'], ses, hm)
            r = fresh[s_]
            try:
                ar = float(r.get('PriceClose')) / float(r.get('AdjClose'))
            except Exception:
                ar = 1.0
            res = SP.chot_du(syms[s_]['spec'], st, r.get('PriceBasic'), CF, ar=ar)
            if res['ok']:
                ok.append(dict(sym=s_, score=float(res['score']), volr=float(res['volr']), gia=res['gia'],
                               phut=res['phut'], pct=round(float(res['pct']) * 100, 2)))
    xep = _AL.xep_uu_tien(ok, CF)
    rec = dict(session=ses, gio=hm, luc=now.isoformat(timespec='seconds'), ung_vien=len(can),
               xep=[dict(sym=x['sym'], uu_tien=x['uu_tien'], score=round(x['score'], 1), volr=round(x['volr'], 2),
                         gia=x['gia'], phut=x['phut'], pct=x['pct']) for x in xep],
               loi=loi, xong=not loi)
    print(f"CHOT {hm}: {len(can)} ung vien · du {len(ok)} · " + (', '.join(x['sym'] for x in xep) or 'khong ai')
          + (f" · LOI nen phut {loi} (quet sau tinh lai)" if loi else ''))
    return rec


NGAY_CUA_SO = 10     # phut: bat ca cac phut vua qua giua hai lan quet (mo phong mua tre toi 8 phut sau phut du: ket qua gan nhu nhau)


def ngay_da_bao(ses):
    """Ban ghi lenh BAO NGAY da keu cua phien (du_phong.json, kieu='ngay') hoac None. Co ban ghi = ma do giu luot CA PHIEN."""
    r = doc_du_phong().get(ses)
    return r if r and r.get('kieu') == 'ngay' else None


def bao_ngay_phien(CF, syms, fresh, ses, today, now, spec_ok):
    """BAO NGAY KHI DU (R63, anh Son chot 31/12/2026): [{sym, phut, gia, ...}] ma vua du dieu kien (signal_spec.bao_ngay_du) trong
    NGAY_CUA_SO phut gan nhat, xep theo phut du roi thu tu uu tien. Chi chay tu ngay_hm toi truoc gio chot. gia = gia LUC BAO."""
    hm = now.hour * 100 + now.minute
    if not (spec_ok and ses == today and SP.bao_ngay_bat(CF, ses)):
        return []
    if not int(CF.get('ngay_hm') or 915) <= hm < (gio_chot(CF) or 1410) or ngay_da_bao(ses):
        return []
    can = []
    for s_, r in fresh.items():
        t = syms.get(s_) or {}
        sp = t.get('spec')
        if not sp or t.get('dang_cam') or sp.get('blocked'):
            continue
        try:
            ref = float(r.get('PriceBasic') or 0)
            if ref > 0 and max(float(r.get('PriceHigh') or 0), float(r.get('PriceClose') or 0)) / ref - 1 >= float(sp.get('thr') or 1):
                can.append(s_)
        except (TypeError, ValueError):
            continue
    if not can:
        return []
    ph = now.hour * 60 + now.minute
    ra, loi = [], []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for s_, x in zip(can, ex.map(nen_phut_vietcap, can)):
            if x is None:
                loi.append(s_); continue
            if not x or not x.get('t'):
                continue
            r, sp, ex_ = fresh[s_], syms[s_]['spec'], syms[s_].get('exch', 'HOSE')
            ref = float(r.get('PriceBasic'))
            try:
                ar = float(r.get('PriceClose')) / float(r.get('AdjClose'))
            except Exception:
                ar = 1.0
            st0 = SP.trang_thai_phut(x['t'], x['h'], x['l'], x['c'], x['v'], ses, 2400)
            # gia luc bao phai VAN qua nguong gia (vua cham tran sau khi du thi van bao: mo phong tinh ca truong hop do)
            if not st0 or not SP.ge32(SP.ret32(SP.f32(st0[1]), SP.f32(ref)), sp['thr']):
                continue
            for k in range(ph - NGAY_CUA_SO, ph + 1):
                st = SP.trang_thai_phut(x['t'], x['h'], x['l'], x['c'], x['v'], ses, k // 60 * 100 + k % 60)
                res = SP.bao_ngay_du(sp, st, ref, CF, ex_, ar=ar) if st else {}
                if res.get('ok'):
                    ra.append(dict(sym=s_, phut=res['phut'], gia=float(st0[1]), gia_du=res['gia'], score=float(res['score']),
                                   volr=float(res['volr']), du_phong=res['du_phong'], tran=st0[1] >= SP.gia_tran(ref, ex_) - 1))
                    break
    if loi:
        print('BAO NGAY: loi nen phut', loi)
    import allocator as _AL
    hang = {x['sym']: x['uu_tien'] for x in _AL.xep_uu_tien([dict(x) for x in ra], CF)}
    ra.sort(key=lambda x: (x['phut'], hang[x['sym']]))
    print(f"BAO NGAY {hm}: {len(can)} ma cham nguong gia · du {[x['sym'] for x in ra]}")
    return ra


def so_ma_chinh(op):
    """So ma dang cam KHONG tinh vi the cua V (door='V') — dung cho he so 'lenh thu 3 x0,5', dung nhu engine2
    (R50, 11/11/2026: cua V co co rieng, khong lam nho lenh cua cua chinh)."""
    return sum(1 for p in (op or []) if p.get('door') != 'V')


def so_phien(T, them_chinh=False):
    """SO HE THONG NHIN TU PHIEN DANG QUET (audit 22/11/2026, doi chieu 310 phien voi bo may).
    `book` la so toi qua. Bo may chay lop THOAT truoc lop MO LENH trong cung phien, nen:
      (1) lenh do da truot DK9 toi phien ban (held+1 >= sell_from, = engine2 `i-ei >= sell_from`) bi BAN ATC
          chinh phien nay -> tien, cho trong nganh, cho trong tran tong von, so ma deu duoc tra lai truoc khi mua.
          Truoc ban sua nay chuong van tinh ma do -> bao nham 'tran nganh / tran tong von' (HAH 20/01/2026) hoac
          bao MUA nham ma (DRC thay AAA 15/06/2021).
      (2) them_chinh=True (chi cua V): ma cua chinh VUA duoc luot hom nay (T['_them_chinh'], do
          danh_dau_max_unconf ghi) — bo may mua cua chinh TRUOC cua V nen tien/nganh/so ma da bi chiem.
    Chi dieu chinh khi T['_ses'] la phien dang quet va khac T['asof'] (toi da chay bo may thi book da la cua
    hom nay). Tra (positions, nav, cash)."""
    B = (T or {}).get('book') or {}
    op = list(B.get('positions') or [])
    nav = float(B.get('nav') or 0)
    cash = float(B.get('cash', nav - sum(float(p.get('value') or 0) for p in op)))
    ses = (T or {}).get('_ses')
    if not ses or str(T.get('asof') or '') == str(ses):
        return op, nav, cash
    cf = T.get('cfg') or {}
    sf = int(cf.get('sell_from') or 3)
    tru = float(cf.get('fee_sell') or 0.0025) + float(cf.get('slip') or 0.0)
    # 01/01/2027: dinh gia lai so theo GIA HOM NAY (T['_gia'] = {ma: (gia, tham chieu)}) — bo may tinh NAV va moi tran bang gia
    # chinh phien do; truoc day chuong dung NAV toi qua nen lech o sat tran (GAS 06/01/2026).
    gia = (T or {}).get('_gia') or {}
    if gia:
        moi_ = []
        for p in op:
            g_, r_ = gia.get(p['sym']) or (0, 0)
            moi_.append(dict(p, value=float(p.get('value') or 0) * g_ / r_) if (g_ and r_) else p)
        op = moi_
        nav = cash + sum(float(p.get('value') or 0) for p in op)
    def _se_ban(p):
        if int(p.get('held') or 0) + 1 < sf:
            return False
        if p.get('probe_fail'):
            return True
        # (3) cham luat ban theo gia hien tai -> bo may ban ATC phien nay, tien va cho trong duoc tra lai truoc khi mua (HAH 14/02/2022)
        k = p.get('ke_hoach') or {}
        g_ = (gia.get(p['sym']) or (0, 0))[0]
        return bool(g_) and (k.get('viec') == 'BAN' or (k.get('nguong') is not None and g_ / 1000 <= float(k['nguong']) + 1e-9))
    ban = [p for p in op if _se_ban(p)]
    if ban:
        op = [p for p in op if p not in ban]
        cash += sum(float(p.get('value') or 0) for p in ban) * (1 - tru)
    if them_chinh:
        for x in (T.get('_them_chinh') or []):
            v = float(x.get('value') or 0)
            op.append(dict(sym=x['sym'], sector=x.get('sector'), value=v, door=None, held=0))
            cash -= v
    return op, nav, cash


def co_lenh(h, T, den):
    """Size shown in the alert = the SHARED allocator (allocator.py) applied to the
    live paper book, not a hand-typed 42% x light. Returns (theoretical %, actual %,
    reasons)."""
    try:
        import allocator as AL
        CF = T.get('cfg') or {}
        sp = (T['syms'].get(h['sym']) or {}).get('spec') or {}
        # NAV HIEN TAI cua so he thong (bo may) do ban dung toi qua xuat ra —
        # KHONG phai von goc 1 ty. Thieu thi moi lui ve so ghi tien.
        B = T.get('book') or {}
        if B.get('nav'):
            op, nav, cash = so_phien(T)
            inv = sum(float(p.get('value') or 0) for p in op)
            sec = sum(float(p.get('value') or 0) for p in op if (p.get('sector') or 'Khác') == (sp.get('sector') or 'Khác'))
        else:
            P = json.load(open('portfolio.json', encoding='utf-8')) if os.path.exists('portfolio.json') else {}
            op = [p for p in (P.get('open') or []) if (p.get('sh') or 0) > 0]
            val = lambda p: p['sh'] * ((p.get('last') or 0) * 1000 or p['entry_px'])
            inv = sum(val(p) for p in op)
            nav = (P.get('cash') + inv) if P.get('cash') is not None else 1e9
            cash = P.get('cash', nav)
            sec = sum(val(p) for p in op if (p.get('sector') or 'Khác') == (sp.get('sector') or 'Khác'))
        A = AL.entry_target(nav, cash, inv, sec, so_ma_chinh(op), den, risk_mul=sp.get('rmul', 1.0),
                            base_rng=sp.get('base'), cfg=CF)
        return (round(A['theoretical'] / nav * 100, 1), round(A['actual'] / nav * 100, 1),
                [AL.REASON_VI.get(x, x) for x in (A['reasons'] + ([A['binding']] if not A['ok'] else []))],
                A['actual'], nav)
    except Exception as e:
        print('co_lenh loi:', e)
        return None, None, [], None, None


def _so2(x):
    try:
        return f'{float(x):.1f}'.replace('.', ',')
    except (TypeError, ValueError):
        return '?'


LY_DO_KV = {'sector_cap': 'trần ngành', 'max_total': 'trần tổng vốn', 'cash': 'hết tiền mặt',
            'max_pos_n': 'đủ số mã tối đa', 'min_size': 'chỗ còn lại dưới cỡ tối thiểu',
            'max_unconf': 'hết lượt mua dò', 'het_luot_v': 'hết lượt cửa V trong phiên', 'v_max_n': 'đủ số mã cửa V',
            'cho': 'không còn chỗ', 'dang_cam': 'đầu phiên còn cầm mã này, không mua thêm'}


def khong_vao_vi(h, T, den, them=(), toi=False):
    """BAO NHUNG KHONG VAO (anh Son 22/11/2026): ma DU DIEM MUA nhung bo may co mo lenh khong?
    Cung thu tu kiem nhu engine2 (cua chinh): du so ma -> khong xet; allocator.entry_target tren so he thong
    (+ cac ma da gianh luot truoc no trong phien, `them`); khong qua thi thu DOI NGUA (bo may ban ma lai thap de
    mua). Tra None = bo may VAO duoc; nguoc lai la khoa ly do (sector_cap / max_total / cash / max_pos_n / min_size).
    Khong co so he thong -> None (giu hanh vi cu)."""
    try:
        import allocator as AL
        CF = T.get('cfg') or {}
        B = T.get('book') or {}
        if not B.get('nav'):
            return None
        op, nav, cash0 = so_phien(T)
        if len(op) + len(them) >= int(CF.get('max_pos_n') or 12):
            return 'max_pos_n'
        sp = (T['syms'].get(h['sym']) or {}).get('spec') or {}
        ng = sp.get('sector') or 'Khác'
        inv = sum(float(p.get('value') or 0) for p in op) + sum(float(x.get('value') or 0) for x in them)
        cash = cash0 - sum(float(x.get('value') or 0) for x in them)
        sec = (sum(float(p.get('value') or 0) for p in op if (p.get('sector') or 'Khác') == ng)
               + sum(float(x.get('value') or 0) for x in them if (x.get('sector') or 'Khác') == ng))
        A = AL.entry_target(nav, cash, inv, sec, so_ma_chinh(op) + len(them), den, risk_mul=sp.get('rmul', 1.0),
                            base_rng=sp.get('base'), cfg=CF)
        if A['ok']:
            h['_kv_tien'], h['_kv_nganh'] = A['actual'], ng
            return None
        # toi=True: bo may DA chay cho phien nay (signals_today) — neu co doi ngua thi ma da nam trong da_mua
        if not them and not toi and doi_ngua_live(h, T, den):
            h['_kv_tien'], h['_kv_nganh'] = 0.0, ng
            return None
        return A['binding'] or 'max_total'
    except Exception as e:
        print('khong_vao_vi loi:', e)
        return None


def doi_ngua_live(h, T, den, quotes=None):
    """DOI NGUA (PROD tu phien 10/11/2026, anh Son chot 08/11, R49b) — CUNG dinh nghia voi engine2
    (allocator.can_doi_ngua / chon_doi_ngua). Lenh mua moi bi kep vi day von -> chon ma lai thap
    nhat trong so he thong (lai < 5%, da ve tai khoan T+3, khong phai lenh do chua xac nhan / Hard)
    de BAN HET cung luc chot 14:25, roi tinh lai co lenh mua. Tra ve dict hoac None."""
    try:
        import allocator as AL
        CF = T.get('cfg') or {}
        if not CF.get('rot_mode'):
            return None
        B = T.get('book') or {}
        if not B.get('nav'):
            return None
        sp = (T['syms'].get(h['sym']) or {}).get('spec') or {}
        op, nav, cash = so_phien(T)
        inv = sum(float(p.get('value') or 0) for p in op)
        ng = sp.get('sector') or 'Khác'
        secv = lambda L: sum(float(p.get('value') or 0) for p in L if (p.get('sector') or 'Khác') == ng)
        A = AL.entry_target(nav, cash, inv, secv(op), so_ma_chinh(op), den, risk_mul=sp.get('rmul', 1.0),
                            base_rng=sp.get('base'), cfg=CF)
        if not AL.can_doi_ngua(A, inv, nav, CF):
            return None
        fee = float(CF.get('fee_sell') or 0.0025)
        q = quotes if quotes is not None else quotes_snapshot([p['sym'] for p in op])
        cands = []
        # book toi qua -> hom nay da giu them 1 phien; toi (book cua chinh phien nay) thi khong cong
        _them_phien = 0 if (T.get('_ses') and str(T.get('asof') or '') == str(T.get('_ses'))) else 1
        for p in op:
            px = float((q.get(p['sym']) or {}).get('PriceClose') or 0)
            cr = p.get('cost_raw')
            g = (px * (1 - fee) / float(cr) - 1) if (px > 0 and cr) else p.get('gain')
            # so he thong la cua phien truoc -> hom nay da giu them 1 phien
            # vi the cua V khong bi doi ngua (engine2 danh dau nhu lenh Hard)
            cands.append(dict(p, gain=g, held=int(p.get('held') or 0) + _them_phien, px_now=px or None,
                              hard=(p.get('hard') or ('V' if p.get('door') == 'V' else None))))
        ch = AL.chon_doi_ngua(cands, CF, bo=(h['sym'],))
        if not ch:
            return None
        con = [p for p in op if p['sym'] != ch['sym']]
        v = float(ch.get('value') or 0)
        if ch.get('px_now') and ch.get('shares'):
            v = float(ch['px_now']) * int(ch['shares'])
        # co lenh moi giu he so 'lenh thu 3' tinh TRUOC khi ban (n_open = so ma truoc ban, dung engine2)
        A2 = AL.entry_target(nav, cash + v * (1 - fee), inv - float(ch.get('value') or 0), secv(con), so_ma_chinh(op), den,
                             risk_mul=sp.get('rmul', 1.0), base_rng=sp.get('base'), cfg=CF)
        if not A2['ok']:        # ban xong ma moi van bi chan (tran nganh...) -> khong bao ban (= engine2)
            return None
        return dict(sym=ch['sym'], gain=ch['gain'], px=ch.get('px_now'), shares=ch.get('shares'),
                    thuc=round(A2['actual'] / nav * 100, 1), tien=A2['actual'], truoc=round(A['actual'] / nav * 100, 1))
    except Exception as e:
        print('doi_ngua_live loi:', e)
        return None


# =============================================================================
# KENH BAO (03/10/2026): Telegram (neu co TELEGRAM_TOKEN/CHAT) VA app ntfy (neu co NTFY_TOPIC).
# ntfy = app mien phi (Android/iOS), khong can tai khoan: dang ky dung ten "topic" bi mat la nhan.
# =============================================================================
def _tg():
    return os.environ.get('TELEGRAM_TOKEN', '').strip(), os.environ.get('TELEGRAM_CHAT', '').strip()


def _ntfy_topic():
    return os.environ.get('NTFY_TOPIC', '').strip()


def kenh_co():
    tok, chat = _tg()
    return bool((tok and chat) or _ntfy_topic())


def gui_tin(text, md=True, prio=4, tags=None):
    """Gui mot tin ra MOI kenh dang cai. Tra True neu it nhat mot kenh nhan."""
    ok = False
    tok, chat = _tg()
    if tok and chat:
        try:
            body = {'chat_id': chat, 'text': text, 'disable_web_page_preview': True}
            if md:
                body['parse_mode'] = 'Markdown'
            r = requests.post(f'https://api.telegram.org/bot{tok}/sendMessage', json=body, timeout=20)
            print('telegram:', 'da gui' if r.ok else f'HONG {r.status_code} {r.text[:120]}')
            ok = ok or r.ok
        except Exception as e:
            print('telegram loi:', type(e).__name__, e)
    topic = _ntfy_topic()
    if topic:
        try:
            plain = text.replace('*', '') if md else text
            dong = plain.strip().split('\n')
            r = requests.post(os.environ.get('NTFY_URL', 'https://ntfy.sh').rstrip('/'),
                              json={'topic': topic, 'title': dong[0][:200],
                                    'message': ('\n'.join(dong[1:]).strip() or dong[0])[:3900],
                                    'priority': int(prio), 'tags': list(tags or [])}, timeout=20,
                              # 29/10/2026: runner GitHub dùng IP chung → ntfy.sh có thể trả 429; có token thì hạn mức tính theo tài khoản
                              headers={'Authorization': 'Bearer ' + os.environ['NTFY_TOKEN'].strip()}
                              if os.environ.get('NTFY_TOKEN', '').strip() else None)
            print('ntfy:', 'da gui' if r.ok else f'HONG {r.status_code} {r.text[:120]}')
            ok = ok or r.ok
        except Exception as e:
            print('ntfy loi:', type(e).__name__, e)
    return ok


def gui_telegram(hits, ses, cu_mua, cu_ses, den, frac, T=None, den_tt=None, xac_nhan=(), nhac=()):
    # Chuong ve dien thoai chi keu TRONG PHIEN, tu 09h00 den 15h00 gio VN.
    # 09h00-15h00: chuong trong phien. 15h00-21h30: XAC NHAN SAU PHIEN — Dieu kien 9 chi co
    # so sau khi dong cua, nen MUA that su (du ca 9 dieu kien) thuong chi xuat hien luc nay.
    now_bao = gio_vn()
    t_bao = now_bao.hour + now_bao.minute / 60
    t_bao_s = now_bao.strftime("%H:%M")
    if now_bao.weekday() >= 5 or not (9.0 <= t_bao <= 21.5):
        print('ngoai gio bao chuong (09h00-21h30 T2-T6) - bo qua')
        return
    sau_phien = t_bao > 15.0

    if not kenh_co():
        return

    cu = cu_mua if cu_ses == ses else set()
    da_gui = []

    def _post(text, prio=4, tags=None):
        return gui_tin(text, md=True, prio=prio, tags=tags)

    sf = int(((T or {}).get('cfg') or {}).get('sell_from', 3) or 3)
    dtt = (den_tt or {}).get('light')
    # (1) MUA DO 14h00-14h45: du DK1-8 (KL/GTGD co the theo DU PHONG), DK9 chua co so
    # 04/11/2026 (anh Son): thu tu uu tien (R38) duoc XEP LAI moi nhip 90s; ma dang GIU LUOT mua do
    # = ung vien khong bi 'khong_mua'. Truoc day chuong chi bao ma CHUA tung bao -> phien 04/11 bao
    # VND 14:03, ORS "1/2" 14:08, TCH "1/2" 14:28 ma khong noi ma truoc da mat luot. Nay: ghi lai ai
    # dang giu luot ('G<n>:ma' trong alerted); luot doi -> bao NGAY "DOI UU TIEN" (luon theo thu tu moi):
    # mua dò ma moi, ma cu chua khop thi huy, da khop thi ban 100% ATC T+sell_from.
    # R48: co luat chot (cfg chot_phut) -> chuong mua do chi tu GIO CHOT (14:25); truoc do chi la dang dan
    _hm = gio_chot((T or {}).get('cfg'))
    _tu = (_hm // 100 + (_hm % 100) / 60) if _hm else MUA_DO_TU
    # R63 BAO NGAY: truoc gio chot chi xet ma vua du luat bao ngay / da bao ngay; ma khac van cho 14:10
    _som = t_bao < _tu and any(h.get('ngay') for h in hits)
    if _som or _tu <= t_bao <= MUA_DO_DEN:
        _cf = (T or {}).get('cfg') or {}
        do_all = sorted([h for h in hits if h.get('mua_do') and (h.get('ngay') or not _som)], key=lambda h: (h.get('uu_tien') or 99, h['sym']))
        # 22/11/2026: moi ma 'khong_mua' (het luot do / tran nganh / tran tong von / het tien / du 12 ma) KHONG giu luot
        giu = [h for h in do_all if not h.get('khong_mua')]
        g_cu = giu_luot_cu(cu)
        n_cu, truoc = g_cu
        giu_s = [h['sym'] for h in giu]

        def _dong_mua(h, _ut):
            theo, thuc, ly, tien, nav = co_lenh(h, T or {}, den)
            size = (f"cỡ *{thuc:.1f}% NAV*" if thuc is not None else "")
            if tien and nav:
                size += f" ≈ *{tien/1e6:,.0f} triệu*"
            if dtt and dtt != den:
                t2, th2, _, ti2, _ = co_lenh(h, T or {}, dtt)
                if th2 is not None and (thuc is None or abs(th2 - thuc) > 0.05):
                    size += (f"\n   ⚠ đèn tạm tính hôm nay *{dtt}* (hôm qua {den}) → cỡ theo đèn mới *{th2:.1f}% NAV*"
                             + (f" ≈ {ti2/1e6:,.0f} triệu" if ti2 else '') + " — bộ máy dùng đèn lúc đóng cửa")
            kl = (f"vol {h['volr']}× → dự phóng *{h.get('volr_proj_curve')}×* (KL mới có {frac*100:.0f}% phiên)"
                  if h.get('mua_do_du_phong') else f"vol {h['volr']}×")
            if h.get('chot') and _hm:
                kl = f"*chốt {_hm // 100:02d}:{_hm % 100:02d}* giá {h.get('chot_gia')} · {kl}"
            if h.get('ngay'):
                kl = (f"đủ lúc *{h['ngay'] // 100:02d}:{h['ngay'] % 100:02d}* · KL đã khớp {_so2(h['ngay_volr'])}× TB20, dự phóng cả phiên "
                      f"*{_so2(h['ngay_dp'])}×*" + (" · *đang ở giá trần, có thể không khớp*" if h.get('ngay_tran') else ''))
            dn = doi_ngua_live(h, T or {}, den)
            if dn:
                size = (f"cỡ *{dn['thuc']:.1f}% NAV*" + (f" ≈ *{dn['tien']/1e6:,.0f} triệu*" if dn.get('tien') else '')
                        + f" (trước khi đổi chỉ còn {dn['truoc']:.1f}%)\n"
                        f"   \U0001F501 *ĐỔI NGỰA: BÁN TOÀN BỘ {dn['sym']} NGAY* (LO giá khớp hiện tại"
                        + (f" {dn['px']/1000:.2f}" if dn.get('px') else '')
                        + (f", lãi {dn['gain']*100:+.1f}%" if dn.get('gain') is not None else '')
                        + ") rồi mua — mã lãi thấp nhất, dưới 5%, đã về tài khoản")
            return f"{_ut}*{h['sym']}*  {h['price']}  ({h['pct']:+.2f}%) · {kl} · điểm {h['score']:.0f}\n   {size}"

        def _ut_of(h):
            return (f"*ƯU TIÊN {h['uu_tien']}/{h['n_ung_vien']}* · " if h.get('uu_tien') and (h.get('n_ung_vien') or 0) > 1 else '')

        # 27/11/2026 (ca GAS): ghi ro CACH DAT LENH va, voi lenh DU PHONG, rui ro dong cua hut KL
        _cuoi = ["", "Cách đặt: LO ngay ở giá bán tốt nhất, trước 14:30 (phiên liên tục). Phần chưa khớp → huỷ, "
                     "đặt lại lệnh ATC lúc 14:30. Mã đang sát/ở trần: đặt càng sớm càng tốt — ATC trần dư mua rất khó khớp.",
                 f"Tối ~18–19h xác nhận ĐK1–8 bằng số đóng cửa + Điều kiện 9: đạt → giữ; không đạt → bán 100% ATC T+{sf}."]
        if any(h.get('ngay') for h in giu):
            _cuoi = ["", "Cách đặt: LO ngay ở giá bán tốt nhất. Chưa khớp mà giá tụt dưới mức cần thì huỷ.",
                     f"⚠️ Báo sớm nên chưa chắc: đóng cửa mà KL dưới {_so2(_cf.get('vol_floor', 2.0))}× hoặc giá không giữ được mức cần, "
                     f"hoặc tối trượt Điều kiện 9 → bán 100% ATC T+{sf}. Mã này giữ lượt mua dò cả phiên."]
        _dp_ = [h for h in giu if h.get('mua_do_du_phong') and not h.get('chot') and not h.get('ngay')]
        if _dp_:
            _cuoi.insert(1, "⚠️ Lệnh DỰ PHÒNG: KL thật mới " + ', '.join(f"{h['sym']} {h['volr']}×" for h in _dp_)
                         + f" — chưa chắc đủ {_cf.get('vol_floor', 2.0)}× lúc đóng cửa. Bộ máy VẪN GHI LỆNH ở giá lúc báo; "
                         f"đóng cửa hụt KL thì bán 100% ATC T+{sf}.")
        if giu and set(giu_s) != set(truoc):
            if not truoc:
                # lan dau trong phien co ma giu luot: tin MUA DO nhu cu (kem dong KHONG MUA cho ma het luot)
                # 'D:' = da bao MUA (dat lenh); 'DK:' = chi bao KHONG MUA (khong dat lenh) — tach tu 04/11/2026
                # 22/11/2026 (anh Son chon 'tach 2 tin'): ma khong vao vi von / nganh / so ma -> tin rieng
                # 'DU DIEM MUA — BO MAY KHONG VAO' ben duoi; ma het luot do van ghi kem nhu cu
                do = [h for h in do_all if h.get('khong_mua') in (None, 'max_unconf') and (h['sym'] in giu_s
                      or ('D:' + h['sym'] not in cu and 'DK:' + h['sym'] not in cu))]
                _hd = (f"\U0001F7E0 *MUA DÒ NGAY*" if any(h.get('ngay') for h in giu)
                       else f"\U0001F7E0 *CHỐT MUA DÒ {_hm // 100:02d}:{_hm % 100:02d}*" if any(h.get('chot') for h in giu)
                       else f"\U0001F7E0 *MUA DÒ* (không mã nào đủ lúc {_hm // 100:02d}:{_hm % 100:02d} → mua ATC theo KL dự phóng)"
                       if _hm else f"\U0001F7E0 *MUA DÒ*")
                dong = [f"{_hd} — {len(giu)} mã, phiên {ses} · {t_bao_s}", '']
                for h in do:
                    if h.get('khong_mua') == 'max_unconf':
                        vi = ', '.join(h.get('khong_mua_vi') or [])
                        dong.append(f"{_ut_of(h)}*{h['sym']}*  {h['price']}  ({h['pct']:+.2f}%) · điểm {h['score']:.0f}\n"
                                    f"   ⛔ *KHÔNG MUA* — hết lượt mua dò{(' (' + vi + ')') if vi else ''}"
                                    f" · tối đa {_cf.get('max_unconf')}")
                        continue
                    dong.append(_dong_mua(h, _ut_of(h)))
                dong += _cuoi
            else:
                # DOI UU TIEN: luon theo thu tu moi (anh Son 04/11/2026), bao ngay moi lan doi
                bo = [s_ for s_ in truoc if s_ not in giu_s]
                theo_ma = {h['sym']: h for h in do_all}
                dong = [f"\U0001F501 *ĐỔI ƯU TIÊN MUA DÒ* — phiên {ses} · {t_bao_s}", '']
                for h in giu:
                    if h['sym'] in truoc:
                        continue
                    dong.append('→ ' + _dong_mua(h, _ut_of(h)))
                for s_ in bo:
                    h_ = theo_ma.get(s_)
                    vi_tri = (f"xuống *{h_['uu_tien']}/{h_['n_ung_vien']}*" if h_ and h_.get('uu_tien')
                              else "không còn đủ điều kiện mua dò lúc này")
                    dong.append(f"*{s_}* {vi_tri} → *KHÔNG MUA NỮA*: chưa khớp thì *huỷ lệnh*; "
                                f"đã khớp thì *bán 100% ATC T+{sf}* (hệ thống chỉ giữ {_cf.get('max_unconf')} lệnh dò)")
                # ma MOI het luot (chua tung bao) -> ghi KHONG MUA ngay trong tin doi (audit 22/11/2026)
                km_doi = [h for h in do_all if h.get('khong_mua') == 'max_unconf' and h['sym'] not in bo
                          and 'D:' + h['sym'] not in cu and 'DK:' + h['sym'] not in cu]
                for h in km_doi:
                    vi = ', '.join(h.get('khong_mua_vi') or [])
                    dong.append(f"{_ut_of(h)}*{h['sym']}* · điểm {h['score']:.0f} → ⛔ *KHÔNG MUA* — hết lượt mua dò"
                                f"{(' (' + vi + ' đang giữ lượt)') if vi else ''}")
                if len(do_all) > 1:
                    dong += ['', 'Thứ tự lúc này: ' + ' · '.join(f"{h.get('uu_tien') or '?'}. {h['sym']}" for h in do_all)]
                dong += _cuoi
            if _post('\n'.join(dong)):
                da_gui += [f"G{n_cu + 1}:{s_}" for s_ in giu_s]
                da_gui += ['D:' + s_ for s_ in giu_s if 'D:' + s_ not in cu]
                if not truoc:
                    da_gui += ['DK:' + h['sym'] for h in do if h['sym'] not in giu_s]
                else:
                    da_gui += ['DK:' + h['sym'] for h in km_doi]
        elif not giu:
            # khong ma nao giu luot (vd dang co lenh do treo tu phien truoc): bao KHONG MUA mot lan cho ma moi
            km_ = [h for h in do_all if h.get('khong_mua') == 'max_unconf'
                   and 'D:' + h['sym'] not in cu and 'DK:' + h['sym'] not in cu]
            if km_:
                dong = [f"\U0001F7E0 *ĐỦ ĐIỀU KIỆN MUA DÒ NHƯNG HẾT LƯỢT* — phiên {ses} · {t_bao_s}", '']
                for h in km_:
                    vi = ', '.join(h.get('khong_mua_vi') or [])
                    dong.append(f"{_ut_of(h)}*{h['sym']}*  {h['price']}  ({h['pct']:+.2f}%) · điểm {h['score']:.0f}\n"
                                f"   ⛔ *KHÔNG MUA* — đang có lệnh dò chưa xác nhận ĐK9{(' (' + vi + ')') if vi else ''}"
                                f" · tối đa {_cf.get('max_unconf')}")
                if _post('\n'.join(dong), prio=3):
                    da_gui += ['DK:' + h['sym'] for h in km_]
        # HET LUOT XUAT HIEN O NHIP SAU (audit 22/11/2026): ma giu luot KHONG doi nhung co ma MOI du dieu kien
        # mua do ma het luot -> truoc day im lang (chi toi moi bao). Nay bao ngay, moi ma mot lan.
        km2 = [h for h in do_all if h.get('khong_mua') == 'max_unconf'
               and not ({'D:' + h['sym'], 'DK:' + h['sym']} & (set(cu) | set(da_gui)))]
        if km2:
            dong = [f"\U0001F7E0 *ĐỦ ĐIỀU KIỆN MUA DÒ NHƯNG HẾT LƯỢT* — phiên {ses} · {t_bao_s}", '']
            for h in km2:
                vi = ', '.join(h.get('khong_mua_vi') or [])
                dong.append(f"{_ut_of(h)}*{h['sym']}*  {h['price']}  ({h['pct']:+.2f}%) · điểm {h['score']:.0f}\n"
                            f"   ⛔ *KHÔNG MUA* — hết lượt mua dò{(' (' + vi + ' đang giữ lượt)') if vi else ''}"
                            f" · tối đa {_cf.get('max_unconf')}")
            if _post('\n'.join(dong), prio=3):
                da_gui += ['DK:' + h['sym'] for h in km2]
        # BAO NHUNG KHONG VAO (anh Son 22/11/2026): tin RIENG cho ma du diem mua ma bo may khong vao.
        # Bao lai khi ly do doi (khoa 'KV:<ma>:<ly do>'). Khong co nhac ban, khong vao so — toi chi bao ket qua DK9.
        # (het luot do 'max_unconf' da co cach bao rieng o tren: MUA DO / DOI UU TIEN / HET LUOT)
        kv_ = [h for h in do_all if h.get('khong_mua') not in (None, 'max_unconf')
               and f"KV:{h['sym']}:{h['khong_mua']}" not in cu]
        if kv_:
            dong = [f"\u26AA *ĐỦ ĐIỂM MUA — BỘ MÁY KHÔNG VÀO* — phiên {ses} · {t_bao_s}", '']
            for h in kv_:
                theo, _t, _l, _ti, nav_ = co_lenh(h, T or {}, den)
                ly_ = LY_DO_KV.get(h['khong_mua'], h['khong_mua'])
                co_ = (f"cỡ PROD tham khảo *{theo:.1f}% NAV*" + (f" ≈ {theo / 100 * nav_ / 1e6:,.0f} triệu trên NAV hệ thống" if nav_ else '')
                       if theo else "cỡ PROD: không tính được")
                dong.append(f"{_ut_of(h)}*{h['sym']}*  {h['price']}  ({h['pct']:+.2f}%) · điểm {h['score']:.0f}\n"
                            f"   ⛔ bộ máy *không vào* — {ly_}\n   {co_} nếu tài khoản bạn còn chỗ")
            dong += ['', "Bộ máy *không mua* các mã này: sổ hệ thống không ghi, không có nhắc bán. "
                         "Tối sẽ báo kết quả Điều kiện 9 để bạn tham khảo."]
            if _post('\n'.join(dong), prio=3):
                da_gui += [f"KV:{h['sym']}:{h['khong_mua']}" for h in kv_]
                da_gui += ['DK:' + h['sym'] for h in kv_ if 'DK:' + h['sym'] not in cu]
    # (1b) NHAC BAN lenh mua do truot DK1-8 (ma khong co trong so ghi tien -> khong co chuong thoat)
    today_ = (gio_vn().date().isoformat())
    if 14.0 <= t_bao <= 14.75:
        can = [x for x in (nhac or []) if x.get('ban') == today_ and f"NB:{x['sym']}:{x['ban']}" not in cu]
        if can:
            dong = [f"\U0001F53B *BÁN ATC HÔM NAY* — lệnh mua dò không được xác nhận", '']
            dong += [f"*{x['sym']}* (mua {x['mua'][8:10]}/{x['mua'][5:7]}) → bán *100%* ATC · {x['ly_do']}" for x in can]
            if _post('\n'.join(dong)):
                da_gui += [f"NB:{x['sym']}:{x['ban']}" for x in can]
    # (1c) Toi: ket qua xac nhan DK1-8 cho lenh mua do
    if sau_phien:
        tr = [x for x in (xac_nhan or []) if x['ket_qua'] == 'TRUOT_DK18' and 'X8:' + x['sym'] not in cu]
        if tr:
            L_ = (T or {}).get('cfg') or {}
            dong = [f"\u26AA *MUA DÒ KHÔNG ĐỦ ĐK1–8 LÚC ĐÓNG CỬA* — phiên {ses}", '']
            lb_ = SP.labels(L_) if L_ else {}
            dong += [f"*{x['sym']}* thiếu {', '.join(lb_.get(k, k) for k in x['thieu'])} → *bán TOÀN BỘ (100%) ATC ngày {x['ban'][8:10]}/{x['ban'][5:7]}* (T+{sf}, dự kiến) nếu đã mua. Sẽ nhắc lại lúc 14h hôm đó." for x in tr]
            _dpj = doc_du_phong().get(ses) or {}
            dong += ['', '• Đừng mua thêm, đừng bình quân giá xuống — kể cả khi tối nay Điều kiện 9 đạt.',
                     '• Hàng chưa về thì chưa bán được; tới ngày trên đặt bán ATC (chuông nhắc 14h).']
            dong += [(f"• {x['sym']} là lệnh DỰ PHÒNG chuông đã báo lúc {str(_dpj.get('luc', ''))[:5]} → bộ máy ĐÃ GHI LỆNH ở giá "
                      f"{('%.2f' % ((_dpj.get('gia') or 0) / 1000)).replace('.', ',')} (sổ hệ thống + sổ thực tế) và sẽ tự báo bán T+{sf}.")
                     if _dpj.get('sym') == x['sym'] else
                     f"• {x['sym']}: muốn hệ thống theo dõi như lệnh thật thì Hard Buy vào sổ, đúng phiên và giá đã khớp."
                     for x in tr]
            if _post('\n'.join(dong)):
                da_gui += ['X8:' + x['sym'] for x in tr]
        # DINH CHINH (22/10/2026): da bao 'khong du DK1-8' o lan quet truoc, lan quet nay cham lai DAT
        # (vd so von hoa toi muon) -> bao huy nhac ban, khong de nguoi xem ban nham ma he thong dang cam.
        ok_ = [x for x in (xac_nhan or []) if x['ket_qua'] == 'DAT_DK18'
               and 'X8:' + x['sym'] in cu and 'X8OK:' + x['sym'] not in cu]
        if ok_:
            het_ = {h['sym'] for h in hits if h.get('khong_mua') == 'max_unconf'}
            dong = [f"✅ *ĐÍNH CHÍNH* — phiên {ses}", '']
            dong += [(f"*{x['sym']}* chấm lại bằng số đóng cửa: *ĐỦ ĐK1–8* nhưng *hết lượt* mua dò (mã khác đứng trước) "
                      f"→ vẫn bán 100% ATC T+{sf} nếu đã mua." if x['sym'] in het_ else
                      f"*{x['sym']}* chấm lại bằng số đóng cửa: *ĐỦ ĐK1–8*. Bỏ nhắc bán lần trước.") for x in ok_]
            if _post('\n'.join(dong)):
                da_gui += ['X8OK:' + x['sym'] for x in ok_]
    # (2) Sau phien: DK9 truot -> ban lenh do ATC T+2
    if sau_phien:
        tr = [h for h in hits if h.get('truot9') and 'X:' + h['sym'] not in cu]
        # 22/11/2026: ma bo may KHONG VAO (ly do khac het luot do) -> chi bao ket qua DK9, khong nhac ban
        tr_kv = [h for h in tr if h.get('khong_mua') and h['khong_mua'] != 'max_unconf']
        tr = [h for h in tr if h not in tr_kv]
        if tr_kv:
            dong = [f"\u26AA *ĐIỀU KIỆN 9 — MÃ BỘ MÁY KHÔNG VÀO* (chỉ để biết) — phiên {ses}", '']
            dong += [f"*{h['sym']}* dòng tiền {h['ordimb']}× (< {h['ordimb_min']}) → *không đạt* · bộ máy không vào: "
                     f"{LY_DO_KV.get(h['khong_mua'], h['khong_mua'])}" for h in tr_kv]
            if _post('\n'.join(dong), prio=2):
                da_gui += ['X:' + h['sym'] for h in tr_kv]
        if tr:
            dong = [f"\u26AA *KHÔNG ĐẠT ĐIỀU KIỆN 9* — phiên {ses}", '']
            dong += [f"*{h['sym']}* dòng tiền {h['ordimb']}× (< {h['ordimb_min']}) → *bán TOÀN BỘ (100%) lệnh dò lúc ATC T+{int(((T or {}).get('cfg') or {}).get('sell_from', 2) or 2)}* nếu đã mua dò"
                     + (f"\n   ⚠ Bộ máy *CHỌN MÃ NÀY* làm lệnh dò hôm nay (ưu tiên {h['uu_tien']}/{h['n_ung_vien']}, đủ ĐK1–8 lúc đóng cửa) — "
                        f"nó chiếm lượt, mã sau nó không được mua" if (h.get('uu_tien') == 1 and not h.get('khong_mua')
                                                                     and (h.get('n_ung_vien') or 0) > 1) else '')
                     for h in tr]
            if _post('\n'.join(dong)):
                da_gui += ['X:' + h['sym'] for h in tr]

    # MUA only — and only hits whose EVERY required production condition passed.
    mua = [h for h in hits if h['level'] == 'MUA' and h.get('prod_ok')]
    # Ma bi luat 'toi da 1 lenh mua thu treo' chan: bao MOT dong rieng, khong goi la xac nhan/giu.
    km = [h for h in mua if h.get('khong_mua') and 'KM:' + h['sym'] not in cu]
    mua = [h for h in mua if not h.get('khong_mua')]
    # 22/11/2026: ma bo may KHONG VAO vi von / nganh / so ma -> chi bao 'DK9 dat', khong nhac ban
    km_kv = [h for h in km if h['khong_mua'] != 'max_unconf']
    km = [h for h in km if h not in km_kv]
    if km_kv and sau_phien:
        dong = [f"\u26AA *ĐIỀU KIỆN 9 — MÃ BỘ MÁY KHÔNG VÀO* (chỉ để biết) — phiên {ses}", '']
        dong += [f"*{h['sym']}*  {h['price']}  ({h['pct']:+.2f}%) · dòng tiền {h['ordimb']}× (≥ {h['ordimb_min']}) → *đạt* · "
                 f"bộ máy không vào: {LY_DO_KV.get(h['khong_mua'], h['khong_mua'])}" for h in km_kv]
        if _post('\n'.join(dong), prio=2):
            da_gui += ['KM:' + h['sym'] for h in km_kv]
    if km and sau_phien:
        dong = [f"⛔ *ĐỦ ĐIỀU KIỆN NHƯNG HỆ THỐNG KHÔNG MUA* — phiên {ses}", '']
        dong += [f"*{h['sym']}*  {h['price']}  ({h['pct']:+.2f}%) · điểm {h['score']:.0f} — đang có lệnh dò chưa xác nhận"
                 + (f" ({', '.join(h.get('khong_mua_vi') or [])})" if h.get('khong_mua_vi') else '')
                 + f", tối đa {((T or {}).get('cfg') or {}).get('max_unconf')}" for h in km]
        dong += ['', f"Đã mua dò mã này lúc chiều → *bán 100% ATC T+{sf}* (hết lượt — hệ thống chỉ giữ "
                     f"{((T or {}).get('cfg') or {}).get('max_unconf')} lệnh dò, mã đứng trước được giữ). Sẽ nhắc lại lúc 14h hôm đó. "
                     "Chưa mua thì bỏ qua."]
        if _post('\n'.join(dong), prio=3):
            da_gui += ['KM:' + h['sym'] for h in km]
    moi = sorted([h for h in mua if h['sym'] not in cu], key=lambda h: (h.get('uu_tien') or 99, h['sym']))
    if not moi:
        return da_gui

    dong = [(f"\U0001F7E2 *XÁC NHẬN ĐK9 — GIỮ lệnh dò* · {len(moi)} mã — phiên {ses}" if (sau_phien and (T or {}).get('cfg', {}).get('stage1') is not None) else
             f"\U0001F534 *{len(moi)} mã đủ TOÀN BỘ điều kiện PROD* — phiên {ses}")
            + (" · *XÁC NHẬN SAU PHIÊN* (Điều kiện 9 vừa có số)" if (sau_phien and not ((T or {}).get('cfg', {}).get('stage1') is not None)) else ""), '']
    for h in moi:
        theo, thuc, ly, tien, nav = co_lenh(h, T or {}, den)
        size = (f"cỡ PROD *{theo:.1f}% NAV*" if theo is not None else "cỡ: không tính được")
        if thuc is not None and theo is not None and abs(thuc - theo) > 0.05:
            size += f" → còn vào được *{thuc:.1f}%* ({', '.join(ly) or 'giới hạn'})"
        if tien and nav:
            size += f" = *{tien/1e6:,.0f} triệu* trên NAV hiện tại {nav/1e9:.2f} tỷ"
        dong.append(
            (f"*ƯU TIÊN {h['uu_tien']}/{h['n_ung_vien']}* · " if h.get('uu_tien') and (h.get('n_ung_vien') or 0) > 1 else '') +
            f"*{h['sym']}*  {h['price']}  ({h['pct']:+.2f}%)\n"
            f"   vol {h['volr']}× TB20 · GTGD {h['gtgd']} tỷ · điểm {h['score']:.0f} · "
            f"dòng tiền {h['ordimb']}× (≥ {h['ordimb_min']})\n"
            f"   {size}")
    dong += ['', f"Đèn thị trường *{den}* · phiên đã đi {frac*100:.0f}%"]
    if sau_phien and ((T or {}).get('cfg', {}).get('stage1') is not None):
        dong += ["Đã mua theo chuông trong phiên thì GIỮ, đi theo luật thoát bình thường. Chưa mua thì đừng đuổi giá phiên sau."]
    elif sau_phien:
        dong += ["Bộ máy ghi nhận lệnh ở giá đóng cửa hôm nay. Vào thực tế: đầu phiên sau, "
                 "giá có thể đã khác — xem giá trước khi đặt."]

    ok = _post('\n'.join(dong), prio=5, tags=['green_circle'])
    return da_gui + ([h['sym'] for h in moi] if ok else [])


SAT_NGUONG = 0.02   # 25/11/2026: gia trong phien cach nguong ban <= 2% -> bao truoc ATC


def he_so_quyen(r, san, gia_cu=None):
    """NGAY GIAO DICH KHONG HUONG QUYEN (01/01/2027): so nhan dua gia cua TOI QUA ve thang gia HOM NAY (1.0 = khong co quyen).
    HOSE: gia tham chieu = dong cua phien truoc, thap hon la do chia quyen (doi 368/368 lan tu 2025). HNX / UPCOM tham chieu la
    gia binh quan nen khong dung duoc: so he so dieu chinh cua hai phien lien nhau."""
    try:
        q = 1.0
        if str(san or 'HOSE').upper().startswith('HO'):
            cu = float(r.get('_gia_prev') or gia_cu or 0)
            q = float(r.get('PriceBasic') or 0) / cu if cu > 0 else 1.0
        if not 0.2 < q < 0.9985:      # ca HOSE: co lan nguon quen sua gia tham chieu (TV2 12/08/2020, DCM 28/10/2020)
            a, b = r.get('_tl_prev'), float(r.get('AdjClose') or 0) / float(r.get('PriceClose') or 1)
            q = float(a) / b if a and b else 1.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 1.0
    return q if 0.2 < q < 0.9985 else 1.0


def _ds_v(T):
    """Bang theo doi cua V: ma trong TOP toi qua (`ds`) + ma con ngoai TOP co the nhay vao trong phien (`ds_ngoai`, R68)."""
    cv = (T or {}).get('cua_v') or {}
    return list(cv.get('ds') or []) + list(cv.get('ds_ngoai') or [])


def quy_doi_quyen(T, PF, rows, ses):
    """Ke hoach ban, gia von, nguong, dinh 10 phien, muc cua V deu tinh TOI QUA bang thang gia CU. Ngay chia quyen gia tut dung bang phan
    quyen (VPI 10/11/2026 -9,1%, MBB 13/08/2025 -24,9%) -> chuong tuong thung cat lo va bao BAN NHAM. Ham nay (1) dua cac cot gia dieu
    chinh cua dong hom nay ve thang gia toi qua (Adj = gia / q: moi phep so voi chuoi gia cu deu dung), (2) dua cac muc gia THO cua ke
    hoach sang thang gia hom nay. Tra (T, PF, {ma: q}); T / PF la ban sao, file goc khong doi."""
    import copy
    if not ses or ses <= str((T or {}).get('asof') or ''):
        return T, PF, {}
    syms = (T or {}).get('syms') or {}
    # san cua ma ngoai vu tru: suy tu bang theo doi cua V, khong co thi coi la HOSE
    sv = {x.get('sym'): x.get('exch') for x in _ds_v(T)}
    Q = {}
    for s, r in (rows or {}).items():
        if not r or str(r.get('Date', ''))[:10] != ses:
            continue
        x = syms.get(s) or {}
        q = he_so_quyen(r, x.get('exch') or sv.get(s), ((x.get('spec') or {}).get('ref')))
        if q == 1.0:
            continue
        Q[s] = round(q, 6)
        for a, b in (('AdjClose', 'PriceClose'), ('AdjOpen', 'PriceOpen'), ('AdjHigh', 'PriceHigh'), ('AdjLow', 'PriceLow')):
            try:
                if r.get(b):
                    r[a] = float(r[b]) / q
            except (TypeError, ValueError):
                pass
    if not Q:
        return T, PF, Q
    T = dict(T); PF = copy.deepcopy(PF or {})
    nhan = lambda d, ks, q: d.update({k: round(float(d[k]) * q, 4) for k in ks if d.get(k) is not None})
    for kho in ('book', 'ke_hoach_so_tay', 'cua_v', 'nhoi'):
        T[kho] = copy.deepcopy(T.get(kho))
    kh = [p.get('ke_hoach') for p in ((T.get('book') or {}).get('positions') or [])] + list(T.get('ke_hoach_so_tay') or [])
    for k in kh:
        if k and k.get('sym') in Q:
            nhan(k, ('nguong', 'gia_von'), Q[k['sym']])
            if isinstance(k.get('moc'), dict):
                nhan(k['moc'], list(k['moc']), Q[k['sym']])
    for x in _ds_v(T):
        if x.get('sym') in Q:
            nhan(x, ('can', 'day', 'dong_cua'), Q[x['sym']])
    for s, x in ((T.get('nhoi') or {}).get('gia') or {}).items():
        if s in Q:
            nhan(x, ('h9',), Q[s])
    for p in (PF.get('open') or []):
        if p.get('sym') in Q and (p.get('last_done') or '') < ses:
            nhan(p, ('last',), Q[p['sym']])
            p['sh_quyen'] = int(float(p.get('sh') or 0) / Q[p['sym']])      # luat nhoi xet tran 50% NAV theo GIA TRI vi the (= bo may), khong theo so co cu
    print('NGAY KHONG HUONG QUYEN:', Q)
    return T, PF, Q


def danh_gia_thoat(P, rows, CF, ses, now, light_today=None):
    """LUAT THOAT TRONG PHIEN cho so ghi tien (26/09/2026, TOP110 + S1).

    Dung DUNG exit_rules.decide nhu portfolio.py. Gia hien tai = gia DONG CUA TAM TINH
    (HistoricalQuotes cua phien dang chay). Quy tac van la quy tac dong cua: day KHONG
    phai lenh dung trong phien — so chot theo gia dong cua that luc portfolio.py chay.
    Tra ve list dict cho moi vi the dang mo."""
    import exit_rules as ER
    out = []
    for p in (P.get('open') or []):
        if (p.get('sh') or 0) <= 0:
            continue
        r = rows.get(p['sym'])
        if not r or str(r.get('Date', ''))[:10] != ses:
            continue
        try:
            raw = float(r.get('PriceClose') or 0); adj = float(r.get('AdjClose') or raw)
        except Exception:
            continue
        cost = float(p.get('cost_px') or 0); k = float(p.get('k_adj') or 1.0)
        if raw <= 0 or cost <= 0:
            continue
        f_now = adj / raw if raw else 1.0
        gain = (raw * f_now) / (cost * k) - 1 if p.get('k_adj') else raw / cost - 1
        moi = (p.get('last_done') or '') < ses
        held = int(p.get('held') or 0) + (1 if moi else 0)
        peak = max(float(p.get('peak') or 0.0), gain)
        tail = list(p.get('tail_adj') or [])
        px_adj = gain + 1  # don vi tuong doi: chi can so sanh voi MA cung don vi
        b10 = int(p.get('b10') or 0); b20 = int(p.get('b20') or 0)
        if tail and moi:
            base_ = cost * k
            seq = [x / base_ for x in tail] + [px_adj]
            ma = lambda n: (sum(seq[-n:]) / n) if len(seq) >= n else None
            m10, m30 = ma(int(CF.get('trail_fast', 10))), ma(int(CF.get('trail_ma', 30)))
            b10 = b10 + 1 if (m10 is not None and px_adj < m10) else 0
            b20 = b20 + 1 if (m30 is not None and px_adj < m30) else 0
        # den TAM TINH cua hom nay (regime_live): luat "Den Cam — ha 1/3" nay moi bao duoc trong phien
        st = ER.status(CF, gain, peak, held, probe_fail=bool(p.get('probe_fail')), b10=b10, b20=b20,
                       light_today=light_today, light_entry=p.get('light'), part=bool(p.get('part')),
                       **({'door': p['door']} if p.get('door') else {}))
        # TY TRONG BAN (27/09/2026): bao nhieu co phieu, bao nhieu % vi the, bao nhieu % NAV so
        _ph = float(st.get('exit_phan') or 1.0)
        _sh = int(p['sh'] * _ph // 100 * 100) if _ph < 1 else int(p['sh'])
        _nav = float(P.get('nav') or 0)
        # NGUONG BAN (25/11/2026, loi TCH): gia DONG CUA cao nhat ma luat thoat bat — cung ham
        # exit_rules.ke_hoach_ban nhu so he thong. Khong co nguong thi chuong khong biet ma dang SAT
        # NGUONG (TCH 14:00-14:45 gia 13,05, nguong 13,00 — ATC 12,85 thung san ma khong ai bao).
        _ng = _cach = _viec = _lyng = None
        try:
            if moi:
                _kh = ER.ke_hoach_ban(CF, cost * k, float(p.get('peak') or 0.0), held, tail,
                                      int(p.get('b10') or 0), int(p.get('b20') or 0),
                                      probe_fail=bool(p.get('probe_fail')), part=bool(p.get('part')),
                                      fx=(raw / adj if adj else 1.0), door=p.get('door'))
                _viec = _kh.get('viec'); _lyng = _kh.get('ly_do')
                if _kh.get('nguong_raw'):
                    _ng = round(float(_kh['nguong_raw']) / 1000, 2)
                    _cach = round((_ng / (raw / 1000) - 1) * 100, 2)
        except Exception as e:
            print('nguong ban loi', p.get('sym'), type(e).__name__, e)
        out.append(dict(sym=p['sym'], entry=p.get('entry'), price=round(raw / 1000, 2), held=held,
                        cost_px=round((cost * k / f_now if p.get('k_adj') else cost) / 1000, 3), nguong=_ng, cach_pct=_cach, viec=_viec, ly_do_nguong=_lyng,
                        sh=int(p['sh']), sell_sh=_sh, sell_pct_pos=round(100 * _sh / p['sh'], 1) if p['sh'] else None,
                        sell_pct_nav=round(100 * _sh * raw / _nav, 2) if _nav > 0 else None,
                        cond9=p.get('cond9'), ordimb=p.get('ordimb'),
                        asof=now.isoformat(timespec='seconds'), provisional=now.hour + now.minute / 60 < 14.75, **st))
    return out


def gui_telegram_thoat(ex, P, ses, cu, now, T):
    """(1) 14:00-14:50: vi the co luat thoat BAN DUOC theo gia tam tinh -> nhac dat ATC.
    (2) Sau 15:30 khi so ghi tien da chot phien: gui DUNG cac dong BAN cua so (cung ly do)."""
    t = now.hour + now.minute / 60
    if not kenh_co() or now.weekday() >= 5:
        return []
    da = []

    def _post(text):
        return gui_tin(text, md=False, prio=5, tags=['small_red_triangle_down'])
    # SAT NGUONG (25/11/2026): gia tam tinh con tren nguong nhung cach <= SAT_NGUONG -> ATC co the day
    # xuong duoi (TCH: 13,05 vs nguong 13,00, dong cua 12,85). Bao TRUOC khi het gio dat ATC.
    if 13.75 <= t <= 14.75:
        sat = [x for x in ex if not x.get('exit_reason') and x.get('sellable') and x.get('nguong')
               and x.get('price') and x['price'] <= x['nguong'] * (1 + SAT_NGUONG)
               and 'SN:' + x['sym'] not in cu]
        if sat:
            dong = [f"⚠️ SÁT NGƯỠNG BÁN — sổ thực tế, phiên {ses} · {now:%H:%M}", '']
            for x in sat:
                dong.append(f"{x['sym']}: giá {_so(x['price'])} · đóng cửa ≤ {_so(x['nguong'])} là BÁN HẾT ATC "
                            f"(chỉ cách {('%.1f' % abs(x.get('cach_pct') or 0)).replace('.', ',')}%)\n   → {('{:,}'.format(x['sell_sh'])).replace(',', '.')} cp · {x.get('action') or ''}")
            dong += ['', f'Giá ATC hay lệch 1–2% so với 14h30 (TCH 25/11: 13,05 → ATC 12,85). Cách ngưỡng ≤ {SAT_NGUONG*100:.0f}% là rủi ro thủng — '
                     'xem bảng giá trước 14:45 và quyết định đặt bán ATC.']
            if _post('\n'.join(dong)):
                da += ['SN:' + x['sym'] for x in sat]
    # SAU ATC (14:46-15:30): gia dong cua that da co — ma nao THUNG nguong ma chua bao lenh ban thi bao ngay
    if 14.76 <= t < 15.5:
        thung = [x for x in ex if x.get('exit_reason') and not x.get('provisional') and 'C:' + x['sym'] not in cu]
        if thung:
            dong = [f"🔴 ĐÓNG CỬA ĐÃ THỦNG LUẬT BÁN — sổ thực tế, phiên {ses}", '']
            dong += [f"{x['sym']}: đóng cửa {_so(x['price'])} — {x['exit_reason']} → bộ máy BÁN {x['sell_pct_pos']:.0f}% "
                     f"({('{:,}'.format(x['sell_sh'])).replace(',', '.')} cp) ở ATC hôm nay" for x in thung]
            dong += ['', 'Nếu tài khoản thật CHƯA bán ở ATC: bán ngay đầu phiên tới.']
            if _post('\n'.join(dong)):
                da += ['C:' + x['sym'] for x in thung]
    if 14.0 <= t <= 14.84:
        ban = [x for x in ex if x.get('exit_reason') and 'T:' + x['sym'] not in cu]
        cho = [x for x in ex if x.get('pending_exit') and 'W:' + x['sym'] not in cu]
        if ban or cho:
            dong = [f"🔻 LUẬT THOÁT — sổ ghi tiến, phiên {ses} (giá {now:%H:%M}, tạm tính giá đóng cửa)", '']
            def _w(x):
                if x.get('sell_sh') is None: return ''
                return (f"\n   → bán {x['sell_pct_pos']:.0f}% vị thế = {x['sell_sh']:,} cp"
                        + (f" ≈ {x['sell_pct_nav']:.1f}% NAV sổ" if x.get('sell_pct_nav') is not None else ''))
            dong += [f"{x['sym']}: {x['action']}{_w(x)}" for x in ban]
            dong += [f"{x['sym']}: {x['action']}{_w(x)}" for x in cho]
            dong += ['', 'Luật tính bằng giá ĐÓNG CỬA, bán ATC — không phải lệnh dừng trong phiên. Sổ chốt theo giá đóng cửa thật.']
            if _post('\n'.join(dong)):
                da += ['T:' + x['sym'] for x in ban] + ['W:' + x['sym'] for x in cho]
    if t >= 15.5 and P.get('session_done') == ses and 'S:' + ses not in cu:
        items = [i for L in (P.get('log') or []) if L.get('date') == ses for i in L.get('items', []) if i.startswith('BÁN')]
        if items:
            if _post('\n'.join([f"📒 SỔ GHI TIẾN đã bán ATC phiên {ses}", ''] + items)):
                da.append('S:' + ses)
        else:
            da.append('S:' + ses)
    return da


def _ke_hoach(T):
    """Ke hoach ban phien toi do bo may tinh moi toi (thresholds.json): so he thong + So tay."""
    ds = [(p['ke_hoach'], 'Hệ thống') for p in (((T or {}).get('book') or {}).get('positions') or []) if p.get('ke_hoach')]
    ds += [(k, 'Sổ tay') for k in ((T or {}).get('ke_hoach_so_tay') or [])]
    return ds


def _so(v):
    return ('%.2f' % float(v)).replace('.', ',') if v is not None else '—'


def _dong_ke_hoach(k, nguon, px=None):
    ly = k.get('ly_do') or ''
    v = k.get('viec')
    if v == 'BAN':
        return f"{k['sym']} ({nguon}): BÁN HẾT ATC — {ly}"
    if v == 'CHUA_BAN_DUOC':
        return f"{k['sym']} ({nguon}): GIỮ — chưa bán được (từ phiên thứ {k.get('sell_from', 3)})"
    if v == 'NGUONG' and k.get('nguong') is not None:
        dau = f"giá {_so(px)} · " if px is not None else ''
        return f"{k['sym']} ({nguon}): {dau}GIỮ — đóng cửa ≤ {_so(k['nguong'])} thì BÁN HẾT ATC ({ly})"
    return f"{k['sym']} ({nguon}): GIỮ"


def gui_nhac_atc(T, rows, ses, cu, now):
    """14:00-14:45: ma nao cua so he thong / So tay phai BAN ATC hom nay theo ke hoach toi qua
    (viec BAN, hoac gia hien tai da <= nguong). Mot tin / ma / phien."""
    t = now.hour + now.minute / 60
    if not kenh_co() or now.weekday() >= 5 or not (14.0 <= t <= 14.75):
        return []
    if (T.get('asof') or '') >= ses:      # ke hoach la cho phien SAU T.asof
        return []
    dong, da = [], []
    for k, ng in _ke_hoach(T):
        key = f"A:{ng[:2]}:{k['sym']}"
        if key in cu:
            continue
        r = rows.get(k['sym'])
        px = None
        if r and str(r.get('Date', ''))[:10] == ses:
            try: px = float(r.get('PriceClose') or 0) / 1000 or None
            except Exception: px = None
        if k.get('viec') == 'BAN' or (k.get('viec') == 'NGUONG' and px is not None and px <= float(k['nguong'])):
            dong.append(f"{k['sym']} ({ng}) giá {_so(px)} → BÁN HẾT ATC" + (f" · ngưỡng {_so(k.get('nguong'))}" if k.get('nguong') else '')
                        + f" — {k.get('ly_do') or ''}")
            da.append(key)
        elif (k.get('viec') == 'NGUONG' and px is not None and k.get('nguong') is not None
              and px <= float(k['nguong']) * (1 + SAT_NGUONG) and f"AS:{ng[:2]}:{k['sym']}" not in cu):
            # 25/11/2026: sat nguong — ATC co the day xuong duoi, bao truoc khi het gio dat lenh
            dong.append(f"⚠️ {k['sym']} ({ng}) giá {_so(px)} SÁT NGƯỠNG: đóng cửa ≤ {_so(k['nguong'])} là BÁN HẾT ATC "
                        f"(cách {('%.1f' % ((float(k['nguong']) / px - 1) * 100)).replace('.', ',')}%) — {k.get('ly_do') or ''}")
            da.append(f"AS:{ng[:2]}:{k['sym']}")
    _tieu = '🔻 ĐẶT LỆNH BÁN ATC' if any(not x.startswith('AS:') for x in da) else '⚠️ SÁT NGƯỠNG BÁN'
    if dong and gui_tin('\n'.join([f"{_tieu} — phiên {ses[8:10]}/{ses[5:7]} · {now:%H:%M}", ''] + dong
                                   + ['', 'Luật tính bằng giá đóng cửa: đặt ATC trước 14:45.']), md=False, prio=5,
                       tags=['rotating_light']):
        return da
    return []


def gui_tom_tat(T, PF, ses, cu, now):
    """Toi (sau khi bo may dung xong phien `ses`): tom tat cuoi ngay + xac nhan GIU/BAN cho phien toi."""
    t = now.hour + now.minute / 60
    if not kenh_co() or now.weekday() >= 5 or t < 15.5 or t > 21.5:
        return []
    key = 'TT:' + ses
    if key in cu or (T.get('asof') or '') != ses:
        return []
    nx = dt.date.fromisoformat(phien_cong(ses, 1))
    L = [f"📊 Tóm tắt phiên {ses[8:10]}/{ses[5:7]} — kế hoạch phiên {nx:%d/%m}", '']
    # lenh MUA / BAN hom nay cua so giao dich thuc te (ngan gon)
    mb = []
    for d in (PF.get('log') or []):
        if d.get('date') != ses: continue
        for it in d.get('items') or []:
            it = str(it)
            if it.startswith('MUA ') and ' × ' in it:
                p_ = it.split()
                mb.append(f"MUA {p_[1]} {p_[2].replace('.', ',')}")
            elif it.startswith('BÁN '):
                p_ = it.split(); import re as _re
                m = _re.search(r'lãi/lỗ sau phí ([-+]?[\d.]+)%', it)
                mb.append(f"BÁN {p_[1]} {p_[2].replace('.', ',')}" + (f" · {'lãi +' if float(m.group(1)) >= 0 else 'lỗ '}{float(m.group(1)):.1f}%".replace('.', ',') if m else ''))
    L.append('Hôm nay: ' + (' · '.join(mb) if mb else 'không mua bán'))
    if PF.get('nav'):
        L.append(f"Tài khoản sổ thực tế: {float(PF['nav'])/1e9:.3f} tỷ".replace('.', ','))
    # lenh mua thu hom nay: xac nhan / khong
    st = [x for x in (T.get('signals_today') or []) if x.get('probe')]
    for x in (T.get('signals_today') or []):
        if x.get('door') == 'V':
            L.append(f"{x['sym']}: MUA cửa V (thủng nền rồi bật lại) — mua thẳng, giữ theo luật thoát thường")
    for x in st:
        L.append(f"{x['sym']}: " + ("lệnh mua lớn hơn lệnh bán ✅ → GIỮ" if x.get('cond9_ok')
                                    else f"lệnh mua KHÔNG lớn hơn lệnh bán → bán ATC phiên thứ {(T.get('cfg') or {}).get('sell_from', 3)}"))
    L += ['', 'Việc phiên tới:']
    kh = _ke_hoach(T)
    L += [_dong_ke_hoach(k, ng) for k, ng in kh] if kh else ['Không cầm mã nào.']
    if gui_tin('\n'.join(L), md=False, prio=3, tags=['bar_chart']):
        return [key]
    return []


# =============================================================================
# CUA V (R50, PROD tu 11/11/2026) — cua vao thu hai: ma pha nen roi giat nguoc chu V len >= 20% trong 2 tuan.
# Bo may (engine2.v_theo_doi) moi toi xuat thresholds.json['cua_v']['ds']: ma + gia DONG CUA can dat (`can`, dong)
# cho PHIEN KE TIEP. O day chi so gia trong phien voi `can` — KHONG co luat nao khac. Mua THANG (khong phai lenh
# do, khong cho DK9), co cfg.v_size x NAV qua allocator, toi da v_per_day ma/phien (KL/TB20 cao nhat), toi da
# v_max_n vi the V. Chuong tu gio chot (14:25) toi 14:45 — cung khung voi lenh mua do. Toi: gia dong cua khong
# con >= `can`, hoac het luot -> nhac ban ATC T+sell_from (bo may khong ghi lenh do).
# =============================================================================
def hang_v_phien(T, CF, ses, rows, frac=1.0):
    """Ma nao DANG trong v_top_n ma thanh khoan nhat cua phien nay (R68; signal_spec.v_hang). GTGD trong phien quy ve ca phien bang `frac`.
    Duoi 90% so ma co gia thi khong du de xep hang -> None (chi tin bang toi qua nhu cu)."""
    specs = {s: (x or {}).get('spec') for s, x in ((T or {}).get('syms') or {}).items() if (x or {}).get('spec')}
    tv = {}
    for s in specs:
        r = (rows or {}).get(s)
        if r and str(r.get('Date', ''))[:10] == ses:
            try:
                v = float(r.get('TotalValue') or 0)
            except (TypeError, ValueError):
                continue
            if v > 0:
                tv[s] = v / max(float(frac or 1.0), 0.2)
    if len(specs) < 150 or len(tv) < 0.9 * len(specs):
        return None
    try:
        return SP.v_hang(specs, tv, int((CF or {}).get('v_top_n') or (CF or {}).get('top_n') or 120))[0]
    except Exception as e:
        print('hang_v_phien loi:', type(e).__name__, e)
        return None


def cua_v_xet(T, CF, ses, rows, bo=(), frac=1.0):
    """-> list ung vien DA dat gia `can` o phien `ses` (theo gia hien tai / dong cua), xep KL/TB20 giam dan.
    rows: {ma: dong HistoricalQuotes}; ma thieu thi tai rieng (phien_row). Ma dang cam / bi loai bi bo qua."""
    cv = (T or {}).get('cua_v') or {}
    if not (cv.get('bat') and (CF or {}).get('v_door')):
        return []
    cam = {p['sym'] for p in ((T.get('book') or {}).get('positions') or [])}
    # R68: bo may xet hang thanh khoan cua CHINH phien nay -> ma vua nhay vao TOP thi keu, ma vua rot khoi TOP thi khong
    H = hang_v_phien(T, CF, ses, rows, frac) if cv.get('ds_ngoai') is not None else None
    ngoai = {x.get('sym') for x in (cv.get('ds_ngoai') or [])}
    ds = [x for x in _ds_v(T) if x.get('sym') and x['sym'] not in cam and x['sym'] not in set(bo)
          and ((H or {}).get(x['sym'], False) if x['sym'] in ngoai else (H or {}).get(x['sym'], True))]
    out = []
    for x in ds:
        r = rows.get(x['sym'])
        if not r or str(r.get('Date', ''))[:10] != ses:
            r = phien_row(x['sym'], ses)
            if r is KHONG_RO or not r:
                continue
        try:
            px = float(r.get('PriceClose') or 0); kl = float(r.get('Volume') or 0)
        except (TypeError, ValueError):
            continue
        if px <= 0 or px < float(x['can']):
            continue
        vm = float(x.get('vma20') or 0)
        out.append(dict(x, gia=px, volr=round(kl / vm, 2) if vm > 0 else 0.0, moi_vao_top=x['sym'] in ngoai))
    out.sort(key=lambda z: (-z['volr'], z['sym']))
    return out


def cua_v_co(x, T, CF):
    """Co lenh cua V theo allocator (cfg.v_size x NAV, khong nhan den, khong 'lenh thu 3'). -> (pct NAV, tien, ly do)."""
    try:
        import allocator as AL
        B = T.get('book') or {}
        if not B.get('nav'):
            return None, None, []
        op, nav, cash = so_phien(T, them_chinh=True)
        inv = sum(float(p.get('value') or 0) for p in op)
        sec = sum(float(p.get('value') or 0) for p in op if (p.get('sector') or 'Khác') == (x.get('sector') or 'Khác'))
        A = AL.entry_target(nav, cash, inv, sec, 0, None, risk_mul=x.get('rmul', 1.0), base_rng=None,
                            cfg=dict(CF, base_size=float(CF.get('v_size') or 0.15), nth_mul=None, max_pos_n=10 ** 9),
                            light_mul=1.0)
        if not A['ok']:
            return 0.0, 0.0, [AL.REASON_VI.get(A['binding'], A['binding'])]
        return round(A['actual'] / nav * 100, 1), A['actual'], [AL.REASON_VI.get(k, k) for k in A['reasons']]
    except Exception as e:
        print('cua_v_co loi:', e)
        return None, None, []


def cua_v_phien(T, CF, ses, now, rows, cu, bo=(), hop_le=True):
    """Chuong + ban ghi cua V cho live.json. Tra ve (khoa da keu, ban ghi, dong nhac ban moi)."""
    cv = (T or {}).get('cua_v') or {}
    rec = dict(session=ses, bat=bool(cv.get('bat') and (CF or {}).get('v_door')), theo_doi=len(cv.get('ds') or []), dat=[])
    if not rec['bat'] or not hop_le or now.weekday() >= 5:
        return [], rec, []
    t = now.hour + now.minute / 60
    hm = gio_chot(CF)
    tu = (hm // 100 + (hm % 100) / 60) if hm else MUA_DO_TU
    if t < tu:
        return [], rec, []
    dat = cua_v_xet(T, CF, ses, rows, bo, frac=clock_frac(now) if t < 15 else 1.0)
    op = so_phien(T, them_chinh=True)[0] if (T.get('book') or {}).get('nav') else ((T.get('book') or {}).get('positions') or [])
    con = max(0, int(CF.get('v_max_n') or 3) - sum(1 for p in op if p.get('door') == 'V'))
    du_ma = len(op) >= int(CF.get('max_pos_n') or 12)
    luot = min(con, int(CF.get('v_per_day') or 1))
    # 22/11/2026: cung thu tu engine2 — du 12 ma / du ma V / het luot phien -> dung; allocator khong qua (tran
    # nganh, tran tong von, het tien) -> BO QUA ma do, ma ke tiep duoc luot. Ma bi bo qua van bao (tin rieng).
    k = 0
    for x in dat:
        x['duoc_mua'], x['khong_vao'], x['khong_vao_vi'] = False, None, ''
        if du_ma:
            x['khong_vao'] = 'max_pos_n'
        elif con <= 0:
            x['khong_vao'] = 'v_max_n'
        elif k >= luot:
            x['khong_vao'] = 'het_luot_v'
        else:
            pct_, _, ly_ = cua_v_co(x, T, CF)
            if pct_ == 0.0:
                x['khong_vao'], x['khong_vao_vi'] = 'cho', ', '.join(ly_) or 'không còn chỗ'
            else:
                x['duoc_mua'] = True
                k += 1
    rec['dat'] = [dict(sym=x['sym'], gia=round(x['gia'] / 1000, 2), can=round(float(x['can']) / 1000, 2),
                       volr=x['volr'], duoc_mua=x['duoc_mua'], khong_vao=x['khong_vao'],
                       khong_vao_vi=(x['khong_vao_vi'] or LY_DO_KV.get(x['khong_vao'] or '', '')) or None) for x in dat]
    da, nhac = [], []
    sf = int(CF.get('sell_from', 3) or 3)
    cap = int(CF.get('v_hold_cap') or 40)
    if tu <= t <= MUA_DO_DEN and kenh_co():
        moi = [x for x in dat if x['duoc_mua'] and 'V:' + x['sym'] not in cu]
        if moi:
            dong = [f"\U0001F7E3 *CỬA V — MUA* · phiên {ses} · {now:%H:%M}", '']
            for x in moi:
                pct, tien, ly = cua_v_co(x, T, CF)
                size = (f"cỡ *{pct:.1f}% NAV*" + (f" ≈ *{tien/1e6:,.0f} triệu*" if tien else '')) if pct else \
                       ("*không còn chỗ* (" + ', '.join(ly) + ")" if pct == 0.0 else "cỡ: không tính được")
                dong.append(f"*{x['sym']}*  {x['gia']/1000:.2f} — vừa thủng nền rồi bật lại ≥ {float(CF.get('v_up') or 0.2)*100:.0f}% "
                            f"từ đáy {float(x['day'])/1000:.2f} (cần đóng cửa ≥ {float(x['can'])/1000:.2f}) · vol {x['volr']}×\n   {size}"
                            + ("\n   vừa vào nhóm mã thanh khoản nhất trong phiên nay" if x.get('moi_vao_top') else ''))
            dong += ['', "Mua thẳng (LO), *không phải lệnh dò*, không chờ Điều kiện 9.",
                     f"Bán theo luật thoát thường; giữ tối đa {cap} phiên.",
                     f"Tối chấm lại bằng giá đóng cửa: không còn đủ thì bán 100% ATC T+{sf}."]
            hl = [x['sym'] for x in dat if x['khong_vao'] == 'het_luot_v']
            if hl:
                dong.append("Đủ giá nhưng hết lượt (mỗi phiên 1 mã, KL/TB20 cao nhất): " + ', '.join(hl))
            if gui_tin('\n'.join(dong), md=True, prio=5, tags=['purple_circle']):
                da += ['V:' + x['sym'] for x in moi]
        # BAO NHUNG KHONG VAO (22/11/2026): tin rieng, bao lai khi ly do doi
        # (het luot trong phien da ghi kem trong tin MUA cua V o tren)
        kvv = [x for x in dat if not x['duoc_mua'] and x['khong_vao'] != 'het_luot_v'
               and f"VK:{x['sym']}:{x['khong_vao']}" not in cu]
        if kvv:
            dong = [f"\u26AA *CỬA V — ĐỦ ĐIỂM, BỘ MÁY KHÔNG VÀO* · phiên {ses} · {now:%H:%M}", '']
            for x in kvv:
                ly_ = x['khong_vao_vi'] or LY_DO_KV.get(x['khong_vao'], x['khong_vao'])
                dong.append(f"*{x['sym']}*  {x['gia']/1000:.2f} — bật ≥ {float(CF.get('v_up') or 0.2)*100:.0f}% từ đáy "
                            f"{float(x['day'])/1000:.2f} · vol {x['volr']}×\n   ⛔ bộ máy *không vào* — {ly_}\n"
                            f"   cỡ PROD tham khảo *{float(CF.get('v_size') or 0.15)*100:.0f}% NAV* nếu tài khoản bạn còn chỗ")
            dong += ['', "Bộ máy không mua: sổ hệ thống không ghi, không có nhắc bán."]
            if gui_tin('\n'.join(dong), md=True, prio=3):
                da += [f"VK:{x['sym']}:{x['khong_vao']}" for x in kvv]
    # Toi (so dong cua): ma DA bao mua ma gio khong con dat gia / het luot -> bo may khong co lenh -> nhac ban
    if t >= 15.25:
        ok = {x['sym'] for x in dat if x['duoc_mua']}
        for key in sorted(k for k in cu if k.startswith('V:')):
            s_ = key[2:]
            if s_ in ok or 'VX:' + s_ in cu:
                continue
            ly = ('hết lượt cửa V (mã khác KL/TB20 cao hơn)' if any(x['sym'] == s_ for x in dat)
                  else 'giá đóng cửa không còn đủ mức cửa V')
            ngay_ban = phien_cong(ses, sf)
            nhac.append(dict(sym=s_, mua=ses, ban=ngay_ban, ly_do=ly))
            if kenh_co() and gui_tin(f"\u26AA *CỬA V KHÔNG ĐƯỢC XÁC NHẬN* — phiên {ses}\n\n*{s_}*: {ly} → "
                                     f"*bán 100% ATC ngày {ngay_ban[8:10]}/{ngay_ban[5:7]}* (T+{sf}, dự kiến) nếu đã mua. "
                                     "Sẽ nhắc lại lúc 14h hôm đó.", md=True, prio=4):
                da.append('VX:' + s_)
    return da, rec, nhac


# =============================================================================
# CHUONG LENH NHOI (13/11/2026, anh Son: "lenh nhoi cung bao di"). Mot dinh nghia: nhoi_live.py
# (repo private xuat sang, = engine2 lop 9). Xet cac vi the SO GIAO DICH THUC TE (portfolio.json)
# bang gia trong phien; keu tu gio chot (14:25) toi 14:45 de kip dat ATC. Toi portfolio.py van
# ghi lenh nhoi bang gia DONG CUA va den cua chinh phien do (trong phien den/gia la xap xi).
# =============================================================================
def gia_hom_nay(rows, ses):
    """{ma: (gia hien tai, tham chieu)} cua dung phien `ses` (dong, gia tho)."""
    out = {}
    for s, r in (rows or {}).items():
        try:
            g, b = float(r.get('PriceClose') or 0), float(r.get('PriceBasic') or 0)
        except (TypeError, ValueError):
            continue
        if g > 0 and b > 0 and str(r.get('Date', ''))[:10] == ses:
            out[s] = (g, b)
    return out


def phan_mua_nay(T, CF, cua_v=None):
    """Phan NAV (0..1) da danh cho lenh mua cua chinh phien nay: ma cua chinh giu luot (T['_them_chinh']) + ma cua V duoc mua."""
    nav = so_phien(T)[1] if (T.get('book') or {}).get('nav') else 0
    tong = sum(float(x.get('value') or 0) for x in (T.get('_them_chinh') or [])) / nav if nav else 0.0
    ds = {x['sym']: x for x in ((T.get('cua_v') or {}).get('ds') or [])}
    for x in ((cua_v or {}).get('dat') or []):
        if x.get('duoc_mua'):
            tong += float(cua_v_co(ds.get(x['sym']) or x, T, CF)[0] or 0) / 100
    return tong


def phan_ban_nay(exits, CF):
    """Phan NAV so thuc te (0..1, da tru phi va thue) ma lenh BAN ATC cua chinh phien nay tra lai. Bo may ban truoc roi moi nhoi, nen tien nay
    dung duoc cho lenh nhoi (GEX 24/07/2025, MBB 14/08/2025: truoc day chuong bao 'khong du tien mat')."""
    tru = float((CF or {}).get('fee_sell') or 0.0025) + float((CF or {}).get('slip') or 0.0)
    return sum(float(x.get('sell_pct_nav') or 0) for x in (exits or []) if x.get('exit_reason') and x.get('sellable') is not False) / 100 * (1 - tru)


def nav_hom_nay(PF, rows, ses):
    """(NAV, tien mat) cua so thuc te theo GIA HOM NAY: bo may xet tran 50% NAV mot ma bang NAV chinh phien do. Thieu gia ma nao thi giu gia cu."""
    nav = float(PF.get('nav') or 0) or None
    cash = float(PF['cash']) if PF.get('cash') is not None else None
    if cash is None or not nav:
        return nav, cash
    mv = 0.0
    for p in (PF.get('open') or []):
        v = float(p.get('sh') or 0) * float(p.get('last_val') or (p.get('last') or 0) * 1000)
        r = rows.get(p['sym']) or {}
        try:
            g, b = float(r.get('PriceClose') or 0), float(r.get('PriceBasic') or 0)
            if g > 0 and b > 0 and str(r.get('Date', ''))[:10] == ses and (p.get('last_done') or '') < ses:
                v *= g / b
        except (TypeError, ValueError):
            pass
        mv += v
    return cash + mv, cash


def nhoi_phien(T, CF, PF, ses, now, rows, cu, den):
    """-> (khoa da keu, ban ghi cho live.json)."""
    rec = dict(session=ses, bat=False, xet=[], dat=[])
    try:
        import nhoi_live as NL
    except Exception as e:
        rec['loi'] = f'chua co nhoi_live.py: {e}'
        return [], rec
    N = (T or {}).get('nhoi') or {}
    rec['bat'] = bool(N.get('bat'))
    if not rec['bat'] or now.weekday() >= 5:
        return [], rec
    t = now.hour + now.minute / 60
    hm = gio_chot(CF)
    tu = (hm // 100 + (hm % 100) / 60) if hm else MUA_DO_TU
    if not (tu <= t <= MUA_DO_DEN):
        return [], rec
    nav, cash = nav_hom_nay(PF, rows, ses)
    # lenh mua cua chinh phien nay (cua chinh, cua V) duoc dung tien TRUOC lenh nhoi (= engine2) — BVH 15/01/2026 chuong bao nhoi khi tien da
    # danh cho PHR. T['_mua_nay']: phan NAV da danh cho cac lenh do.
    if cash is not None and nav:
        cash -= nav * float((T or {}).get('_mua_nay') or 0)
        cash += float(PF.get('nav') or 0) * float((T or {}).get('_ban_nay') or 0)
    da, moi = [], []
    for p in (PF.get('open') or []):
        vt = NL.tu_so(p, T.get('asof'))
        if not vt:
            continue
        r = rows.get(vt['sym'])
        if not r or str(r.get('Date', ''))[:10] != ses:
            continue
        try:
            g = float(r.get('PriceClose') or 0); cao = float(r.get('PriceHigh') or 0)
        except (TypeError, ValueError):
            continue
        h9 = ((N.get('gia') or {}).get(vt['sym']) or {}).get('h9')
        x = NL.xet(vt, g, cao, h9, den, nav=nav, cash=cash, cfg=CF)
        rec['xet'].append(dict(sym=vt['sym'], phien=vt['held_next'], gia=g, ok=x['ok'], ly_do=x['ly_do'][:3]))
        if x['ok']:
            rec['dat'].append(vt['sym'])
            if 'N:' + vt['sym'] not in cu:
                moi.append((vt, g, x))
    if moi and kenh_co():
        dong = [f"\u2795 *MUA THÊM (NHỒI)* · phiên {ses} · {now:%H:%M}", '']
        for vt, g, x in moi:
            dong.append(f"*{vt['sym']}*  {g/1000:.2f} — phiên thứ {vt['held_next']} sau ngày mua, lãi ≥ 10%, sát đỉnh 10 phiên, "
                        f"đèn {dict(XANH='Xanh', VANG='Vàng', CAM='Cam', DO='Đỏ').get(den, den)}\n   thêm *{x['them_sh']:,} cp* ≈ *{x['them_pct_nav']:.1f}% NAV*"
                        + (f" ≈ *{x['them_tien']/1e6:,.0f} triệu*" if x.get('them_tien') else '') + " · mua ATC")
        dong += ['', 'Chỉ nhồi 1 lần. Tối bộ máy xác nhận lại bằng giá đóng cửa.']
        if gui_tin('\n'.join(dong), md=True, prio=5, tags=['heavy_plus_sign']):
            da += ['N:' + vt['sym'] for vt, _, _ in moi]
    return da, rec


def loai_so_tay():
    """Ma anh Son loai tay o So tay. Doc THANG manual.json nam ngay canh file nay,
    de loai mot ma la no im chuong ngay luot quet sau — khong phai cho toi 19h30.

    Co y KHONG import manual.py: file do nam o repo private, khong duoc day sang
    day. Vai dong doc JSON re hon nhieu so voi viec dong bo them mot file nua."""
    try:
        with open('manual.json', encoding='utf-8') as f:
            o = json.load(f)
    except Exception:
        return set()
    out = set()
    for w in (o.get('loai') or []):
        s = str((w.get('sym') if isinstance(w, dict) else w) or '').strip().upper()
        if s.isalnum() and 3 <= len(s) <= 10:
            out.add(s)
    return out


def quotes_snapshot(syms, chunk=40):
    """FireAnt Markets/Quotes, nhieu ma mot lan goi. Tra ve {sym: row}."""
    if ND.fireant_chet():
        return {s: r for s in syms for r in [ND.dong(s)] if r}
    out = {}
    for k in range(0, len(syms), chunk):
        part = syms[k:k + chunk]
        for a in range(3):
            try:
                r = requests.get(BASE + '/Markets/Quotes', params={'symbols': ','.join(part)},
                                 headers=H, timeout=40)
                d = r.json()
                if isinstance(d, list):
                    for x in d:
                        if x.get('Symbol'):
                            out[str(x['Symbol']).upper()] = x
                    break
            except Exception:
                time.sleep(1.2 * (a + 1))
    return out


DU_PHONG_F = 'du_phong.json'


def doc_du_phong():
    try:
        return json.load(open(DU_PHONG_F, encoding='utf-8'))
    except Exception:
        return {}


def ghi_du_phong(hits, ses, da_bao, now):
    """{phien: {sym, luc, gia (dong, gia tho), volr, du_phong}} — ma DU PHONG dang giu luot ma chuong DA BAO
    ('D:' da gui). Chi ghi khi chua co ma nao cua phien hoac ma giu luot doi sang ma du phong khac. Ma chot
    14:25 khong ghi o day (bo may da co chot_rows)."""
    # 30/12/2026: ghi MOI lenh chuong da bao ngoai ma chot, ke ca ma du han dieu kien giua 14:10 va 14:45 (khong can du phong).
    # Bo may khong ghi ma chuong khong bao (nsi-bot loc_khong_bao) nen thieu ban ghi = mat lenh khach da mua. Sau 14:45 khong ghi
    # moi: gia luc do khong con la gia luc bao. Khong doi uu_tien = 1: ma so 1 bi tran nganh / tran von chan thi chuong bao ma so 2
    # va bo may cung mua ma so 2 (ORS 04/11/2026); ma het luot da mang khong_mua='max_unconf' nen khong lot vao day.
    trong_gio = now.hour * 60 + now.minute <= 14 * 60 + 46
    giu = [h for h in hits if (h.get('mua_do_du_phong') or (h.get('mua_do') and trong_gio)) and not h.get('chot')
           and not h.get('khong_mua') and ('D:' + h['sym']) in da_bao]
    if not giu:
        return None
    h = sorted(giu, key=lambda x: (x.get('uu_tien') or 99))[0]
    D_ = doc_du_phong()
    cu = D_.get(ses)
    if cu and cu.get('kieu') == 'ngay':
        return cu           # R63: lenh BAO NGAY giu luot ca phien, khong bao gio bi ghi de
    if h.get('ngay'):
        D_[ses] = dict(sym=h['sym'], luc=now.strftime('%H:%M:%S'), gia=round(float(h['ngay_gia'])), volr=round(h['ngay_volr'], 2),
                       du_phong=h['ngay_dp'], phut=h['ngay'], tran=bool(h.get('ngay_tran')), kieu='ngay', truoc=(cu or {}).get('sym'))
        tmp = DU_PHONG_F + '.tmp'
        json.dump(D_, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=0, sort_keys=True)
        os.replace(tmp, DU_PHONG_F)
        return D_[ses]
    if cu and cu.get('sym') == h['sym']:
        return cu
    D_[ses] = dict(sym=h['sym'], luc=now.strftime('%H:%M:%S'), gia=round(float(h['price']) * 1000),
                   volr=h.get('volr'), du_phong=h.get('volr_proj_curve'), truoc=(cu or {}).get('sym'))
    tmp = DU_PHONG_F + '.tmp'
    json.dump(D_, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, DU_PHONG_F)
    return D_[ses]


def du_phong_ok(res, CF, volr, tv, frac):
    """MUA DO THEO KL DU PHONG: moi dieu kien PROD da dat, CHI con thieu ĐK9 (chua co so) va
    KL / GTGD (chua het phien). KL hien tai >= KL_NOW_K x san VA KL du phong >= KL_PROJ_K x san;
    GTGD du phong >= san. Tra ve (ok, volr_proj)."""
    miss = set(res.get('missing') or [])
    rest = miss - {'ordimb'}
    if not rest or not rest <= {'vol', 'gtgd'} or (res.get('values') or {}).get('ordimb_available'):
        return False, None
    ff = max(float(frac or 0), 0.05)
    vf = float(CF.get('vol_floor', 2.0))
    proj = volr / ff
    ok_v = ('vol' not in rest) or (volr >= KL_NOW_K * vf and proj >= KL_PROJ_K * vf)
    ok_g = ('gtgd' not in rest) or (tv / ff >= float(CF.get('gtgd_min', 15e9)))
    return bool(ok_v and ok_g), round(proj, 2)


def phien_cong(ses, n):
    """Ngay cua phien T+n (bo thu 7, CN, ngay le trong signal_spec.NGHI) — van ghi 'du kien'."""
    for _ in range(int(n)):
        ses = SP.phien_ke(ses)
    return ses


def ngay_ban(mua, sf, T, ses, today):
    """Ngay ban T+sf cua lenh mua ngay `mua`, dem bang phien CO GIAO DICH THAT (light_by_date cua bo may + phien dang quet); phan chua toi thi
    uoc bang phien_cong. Hang chua ve ma nhac ban, hay nhac tre mot phien, deu la loi."""
    lb = (T or {}).get('light_by_date') or {}
    if not lb or min(lb) > mua:          # khong co / khong con lich su phien
        return phien_cong(mua, sf)
    co = sorted(d for d in set(lb) | {ses} if d > mua and d <= today)
    return co[sf - 1] if len(co) >= sf else phien_cong(co[-1] if co else mua, sf - len(co))


def vni_dnse():
    """VN-Index 1D tu DNSE (CUNG nguon bo may dung buoi toi); trong phien nen hom nay dang chay."""
    to = int(time.time())
    r = requests.get('https://api.dnse.com.vn/chart-api/v2/ohlcs/index',
                     params={'symbol': 'VNINDEX', 'resolution': '1D', 'from': to - 10 * 86400, 'to': to}, timeout=30)
    j = r.json()
    return [(dt.datetime.utcfromtimestamp(t).date().isoformat(), float(c), float(v))
            for t, c, v in zip(j.get('t') or [], j.get('c') or [], j.get('v') or [])]


def vni_dnse_trong_phien(ses):
    """VN-Index TRONG PHIEN tu nen 5 phut cua DNSE: (gia hien tai, KL cong don hom nay) hoac None.
    Nen ngay (1D) cua DNSE co the chi hien sau gio dong cua — 29-30/09 den tam tinh rong ca phien."""
    to = int(time.time())
    r = requests.get('https://api.dnse.com.vn/chart-api/v2/ohlcs/index',
                     params={'symbol': 'VNINDEX', 'resolution': '5', 'from': to - 2 * 86400, 'to': to}, timeout=30)
    j = r.json()
    hn = [(c, v) for t, c, v in zip(j.get('t') or [], j.get('c') or [], j.get('v') or [])
          if (dt.datetime.utcfromtimestamp(t) + dt.timedelta(hours=7)).date().isoformat() == ses]
    if not hn:
        return None
    return float(hn[-1][0]), float(sum(v for _, v in hn))


def den_tam_tinh(T, ses, frac, rows=None, phien_mo=False):
    """Den thi truong CUA PHIEN HOM NAY, tinh bang dung luat regime2 (regime_live.step) voi so
    tam tinh. Tra ve (info, None) hoac (None, ly_do) — ly do ghi vao live.json de biet vi sao
    khong co den (truoc 30/09 tra None im lang: den tam tinh RONG suot gio giao dich 29-30/09).
    Nguon G1: dong HistoricalQuotes cua chinh phien (rows, da co ngay = ses) + FireAnt
    Markets/Quotes cho ma con thieu (trong phien chap nhan ca dong chua gan ngay hom nay: gia la
    gia hien tai, gia tham chieu la gia hom qua). VN-Index: nen ngay DNSE, thieu thi nen 5 phut."""
    RLS = T.get('regime_live') or {}
    st = RLS.get('state') or {}
    if not st:
        return None, 'thresholds.json chua co trang thai regime_live'
    if st.get('session') != T.get('asof'):
        return None, f"trang thai regime_live {st.get('session')} != asof {T.get('asof')}"
    import regime_live as RL
    g1 = list(RLS.get('g1_syms') or [])
    q = {s_: r_ for s_, r_ in (rows or {}).items() if s_ in set(g1) and str(r_.get('Date', ''))[:10] == ses}
    thieu = [s_ for s_ in g1 if s_ not in q]
    if thieu:
        for s_, r_ in quotes_snapshot(thieu).items():
            d_ = str(r_.get('Date', ''))[:10]
            if d_ == ses or (phien_mo and d_ < ses):
                q[s_] = r_
    eq, n = RL.g1_return(q, g1)
    cov = n / max(1, len(g1))
    if eq is None or cov < 0.5:
        return None, f'G1 thieu gia hom nay: {n}/{len(g1)} ma'
    try:
        bars = {d_: (c_, v_) for d_, c_, v_ in vni_dnse()}
    except Exception as e:
        print('DNSE loi:', type(e).__name__); bars = {}
    nguon_vni = 'DNSE 1D'
    if ses in bars:
        c_, v_ = bars[ses]
    else:
        try:
            tp = vni_dnse_trong_phien(ses)
        except Exception as e:
            print('DNSE 5 phut loi:', type(e).__name__); tp = None
        nguon_vni = 'DNSE 5 phut'
        if not tp and not bars:      # DNSE chet han (khong phai 'chua co nen') -> nguon khac, KL quy ve thang DNSE
            tp, nguon_vni = ND.vni(ses, st.get('session'), st.get('vv_prev')), 'VNDIRECT/VPS (DNSE hong)'
        if not tp:
            return None, 'DNSE chua co nen VN-Index hom nay (ca 1D lan 5 phut), nguon du phong cung khong co'
        c_, v_ = tp
    v_proj = v_ / max(float(frac or 0), 0.05)
    light, _, info = RL.step(RL.state_from_export(st), eq, c_, v_proj)
    info.update(light=light, n_g1=n, g1_cover=round(cov, 3), vni_vol=v_, vni_vol_proj=round(v_proj),
                light_prev=T.get('light'), nguon_vni=nguon_vni)
    return info, None


def doc_nhac_ban():
    """Nhac ban cua lan quet truoc. Bo dong da duoc lan quet SAU xac nhan DAT_DK18 (22/10/2026):
    phien 21/10 lan quet 15h15+ thieu so von hoa -> ghi nhac ban ORS/DIG/VSC 'thieu Von hoa',
    lan quet 21h05 da cham DAT nhung dong nhac van nam lai -> 14h ngay 26/10 se bao BAN ORS
    (ma he thong dang cam). Chi giu dong nao chua bi xac nhan nguoc lai."""
    try:
        L = json.load(open('live.json', encoding='utf-8'))
    except Exception:
        return []
    return loc_nhac_ban(L.get('nhac_ban'), L.get('xac_nhan_mua_do'), L.get('session'))


def loc_nhac_ban(nhac, xac_nhan, ses):
    dat = {x.get('sym') for x in (xac_nhan or []) if x.get('ket_qua') == 'DAT_DK18'}
    return [x for x in (nhac or []) if not (x.get('mua') == ses and x.get('sym') in dat)]


def xet_dk18(res_, CF):
    """Cham lai DK1-8 cua lenh mua do bang so dong cua -> (ket_qua, thieu).
    'CHUA_RO' khi dieu kien thieu chi vi NGUON chua co so (von hoa = None: FireAnt chua dien
    MarketCap cho dong phien luc 15h15) — khong phai truot, de lan quet sau cham lai."""
    m18 = [k for k in (res_.get('missing') or []) if k != 'ordimb']
    vals = res_.get('values') or {}
    chua_co_so = [k for k in m18 if k == 'mcap' and vals.get('mcap') is None]
    if chua_co_so:
        return 'CHUA_RO', chua_co_so
    return ('TRUOT_DK18', m18) if m18 else ('DAT_DK18', [])


def nhac_het_luot(hits, nhac, cu_mua, ses, sf):
    """04/11/2026: ma DA BAO MUA DO ('D:' trong alerted) ma luc dong cua du het dieu kien nhung HET LUOT
    (khong_mua='max_unconf') -> bo may khong mua -> them nhac ban 100% ATC T+sf (thay dong nhac cu cua ma)."""
    nhac = list(nhac or [])
    for h in hits:
        if (h.get('khong_mua') == 'max_unconf' and h.get('level') == 'MUA' and h.get('prod_ok')
                and 'D:' + h['sym'] in cu_mua):
            nhac = [x for x in nhac if not (x.get('sym') == h['sym'] and x.get('mua') == ses)]
            nhac.append(dict(sym=h['sym'], mua=ses, ban=phien_cong(ses, sf),
                             ly_do='hết lượt mua dò — mã khác đứng trước theo thứ tự ưu tiên lúc đóng cửa'))
    return nhac


def danh_dau_max_unconf(hits, T, ses, sf=3, truoc=(), den=None, khoa=None):
    """THU TU UU TIEN + TOI DA N LENH MUA THU TREO — ghi thang vao ban ghi live.json.

    (1) uu_tien (22/10/2026, R38): moi ung vien cua phien duoc danh so 1, 2, 3... theo
        allocator.xep_uu_tien(cfg) — PROD 'score_volr': hang(diem) + hang(Vol/TB20) trong tap ung
        vien, hoa -> ma; CUNG cong thuc engine2.rank_rows (test_rank_r38).
    (2) max_unconf (R31): truoc 22/10 luat nay chi nam trong tin Telegram; ban ghi van de MUA nen
        phien 21/10 trang hien ca DIG lan VSC o 'Du diem mua' trong khi bo may chi mua ORS.
        Het cho -> khong_mua='max_unconf', khong_mua_vi=[ma dang chiem cho]. Khong doi level/prod_ok.

    Ung vien = ma chua cam dang mua do hoac MUA du PROD; sau khi bo may da chay cho chinh phien nay
    (T.asof == ses) them ca ma bo may VUA MUA hom nay (luc nay da thanh 'dang cam') de so thu tu
    dung nhu luc chon. Tra ve so ma bi danh dau khong mua."""
    import allocator as _AL
    T = T or {}
    cf = T.get('cfg') or {}
    pos = ((T.get('book') or {}).get('positions')) or []
    chot = str(T.get('asof') or '') == ses
    da_mua = [s['sym'] for s in (T.get('signals_today') or []) if s.get('date') == ses] if chot else []
    # LOI 04/11/2026 (HAH/TCH): truoc day ung vien KHONG gom ma 'truot9' (du DK1-8 luc dong cua, truot DK9).
    # Bo may thi xep lenh do TRUOC khi co DK9 (screen ignore_ordimb) -> HAH van duoc tinh va dung #1
    # (hoa diem+Vol voi TCH, pha hoa theo ma). Live bo HAH ra -> 16:33 bao 'GIU TCH' trong khi bo may mua HAH.
    # Nay gom ca truot9 = dung tap ung vien cua engine2.screen. truot9 chi co sau dong cua (trong phien
    # chua co so lenh dat mua/ban — obs/flow: ordimb 0/165), nen khong doi gi luc 14h00-14h45.
    _tr = set(truoc or ())
    ung = [h for h in hits if (h['sym'] in da_mua) or (not h.get('dang_cam')
           and (h.get('mua_do') or h.get('truot9') or h['sym'] in _tr
                or (h.get('level') == 'MUA' and h.get('prod_ok'))))]
    if not ung:
        return 0
    # R48 CHOT 14:25: ma chot (theo thu tu chot) dung TRUOC; phan con lai xep RIENG (= engine2: _rc + _rest)
    truoc = [s_ for s_ in (truoc or ()) if any(h['sym'] == s_ for h in ung)]
    xep = _AL.xep_uu_tien([dict(sym=h['sym'], score=h.get('score'), volr=h.get('volr')) for h in ung
                           if h['sym'] not in truoc], cf)
    thu_tu = {s_: n for n, s_ in enumerate(truoc, 1)}
    thu_tu.update({x['sym']: x['uu_tien'] + len(truoc) for x in xep})
    for h in ung:
        h['uu_tien'], h['n_ung_vien'] = thu_tu[h['sym']], len(ung)
    ung.sort(key=lambda h: h['uu_tien'])
    # BAO NHUNG KHONG VAO (anh Son 22/11/2026): ma du diem nhung bo may khong mo lenh vi tran nganh /
    # tran tong von / het tien / du 12 ma -> danh dau khong_mua=<ly do> va KHONG chiem luot (engine2 'continue'
    # sang ma ke tiep). Chuong van bao ma nay (tin rieng), bo may giu nguyen luat.
    den = den or T.get('light')
    lim = int(cf['max_unconf']) if cf.get('max_unconf') is not None else 10 ** 9
    if chot:
        # lenh do = khong phai cua V, khong phai Hard Buy (engine2 stage 1/3)
        treo = [p['sym'] for p in pos if p.get('probe_fail')
                or (int(p.get('held') or 0) == 0 and p.get('door') != 'V' and not p.get('hard'))]
        # CA PAN 15/12/2026: ma con cam dau phien, ban ATC chinh phien nay -> toi khong con trong so nhung van la 'dang cam, khong mua them'
        dau = set((T.get('book') or {}).get('cam_dau_phien') or []) if cf.get('cam_dau_phien') else set()
        n = 0
        for h in ung:
            if h['sym'] in da_mua:
                continue
            if h['sym'] in dau:
                h['khong_mua'], h['khong_mua_vi'] = 'dang_cam', []
                n += 1
                continue
            if len(treo) >= lim:
                h['khong_mua'], h['khong_mua_vi'] = 'max_unconf', list(treo)
                n += 1
                continue
            # bo may da chay cho phien nay: ma khong nam trong da_mua la bo may KHONG vao (du allocator
            # tinh tren so toi co ra 'qua' — vd lo <100 co); khong bao gio de trong ly do (audit 22/11/2026)
            kv = khong_vao_vi(h, T, den, toi=True) or 'cho'
            h['khong_mua'], h['khong_mua_vi'] = kv, []
            n += 1
        return n
    try:
        treo = [p['sym'] for p in pos if _AL.probe_hanging(p, sf, days_ahead=1)]
    except Exception as e:
        print('dem lenh do treo loi:', e)
        return 0
    n = 0
    them = []
    if khoa:
        # R63: ma da BAO NGAY giu luot ca phien (khach da mua) — khong xet lai cho, khong doi uu tien sang ma khac,
        # ke ca khi nhip nay thieu gia cua chinh ma do
        treo.append(khoa)
        h = next((h for h in ung if h['sym'] == khoa), None)
        if h and khong_vao_vi(h, T, den, them) is None:
            them.append(dict(sym=khoa, value=h.get('_kv_tien') or 0.0, sector=h.get('_kv_nganh')))
    for h in ung:
        if khoa and h['sym'] == khoa:
            continue
        if len(treo) >= lim:
            h['khong_mua'], h['khong_mua_vi'] = 'max_unconf', list(treo)
            n += 1
            continue
        kv = khong_vao_vi(h, T, den, them)
        if kv:
            h['khong_mua'], h['khong_mua_vi'] = kv, []
            n += 1
            continue
        treo.append(h['sym'])
        them.append(dict(sym=h['sym'], value=h.get('_kv_tien') or 0.0, sector=h.get('_kv_nganh')))
    # cua V xet SAU cua chinh (engine2): ma cua chinh vua duoc luot chiem tien / nganh / so ma truoc
    T['_them_chinh'] = them
    return n


def _hash_ok(T):
    return bool(T.get('prod_config_hash')) and isinstance(T.get('cfg'), dict)


def flow_obs(ses, now, rows, syms):
    """Append one line of Condition-9 observability evidence per scan: how many
    symbols already carry BuyCount/SellCount/BuyQuantity/SellQuantity at this
    minute. Answers "is OrdImb observable before the close?" with real data."""
    def has(r, k):
        try:
            return float(r.get(k) or 0) > 0
        except Exception:
            return False
    n_oi = sum(1 for r in rows.values() if ordimb_of(r) is not None)
    rec = dict(at=now.isoformat(timespec='seconds'), session=ses, expected=len(syms),
               received=len(rows),
               buy_count=sum(1 for r in rows.values() if has(r, 'BuyCount')),
               sell_count=sum(1 for r in rows.values() if has(r, 'SellCount')),
               buy_qty=sum(1 for r in rows.values() if has(r, 'BuyQuantity')),
               sell_qty=sum(1 for r in rows.values() if has(r, 'SellQuantity')),
               ordimb=n_oi)
    try:
        os.makedirs('obs', exist_ok=True)
        with open(f"obs/flow_{now.strftime('%Y-%m')}.jsonl", 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec) + '\n')
    except Exception as e:
        print('obs loi:', e)
    return rec



def da_bao_mua(sym, cu):
    """Chuong da noi gi do ve viec MUA ma nay trong phien (mua / khong mua / du diem khong vao)."""
    return 'D:' + sym in cu or 'DK:' + sym in cu or any(k.startswith('KV:' + sym + ':') for k in cu)


def ha_ma_tre(hits, cu, T, ses, qua_gio, chot=()):
    """30/12/2026 (ca VBB): ma CHI DU DIEU KIEN SAU GIO CHUONG. VBB ca phien 0,07x KL, toi 15:01 nguon moi hien 4,1x -> trang
    ghi 'Du diem mua · mua du lenh luc ATC' khi san da dong, con dien thoai im. Khong ai mua duoc -> KHONG phai tin hieu mua.
    Ma chua tung duoc chuong bao, khong phai ma chot, bo may khong mua -> xuong 'De mat', ghi ro ly do; khong giu luot.
    Tra ve danh sach ma bi ha."""
    if not qua_gio:
        return []
    mua = {x.get('sym') for x in (T.get('signals_today') or []) if x.get('date') == ses}
    dp = (doc_du_phong().get(ses) or {}).get('sym')
    ra = []
    for h in hits:
        s_ = h['sym']
        if h.get('dang_cam') or h.get('chot') or s_ in mua or s_ in set(chot or ()) or s_ == dp or da_bao_mua(s_, cu):
            continue
        if not (h.get('mua_do') or h.get('truot9') or h['level'] == 'MUA'):
            continue
        h.update(level='DE_MAT', reason='DU_SAU_DONG_CUA', mua_do=False, truot9=False, mua_do_du_phong=False, tre=True, prod_ok=False,
                 miss=['Không có chuông trong phiên: chỉ đủ điều kiện khi thị trường đã đóng cửa — không mua'])
        ra.append(s_)
    return ra


def chi_watchlist(lvl, why, state, missing, dang_cam=False):
    """30/12/2026 (anh Son: chuong bao de MUA, chi bao ma trong watchlist). Ca FTS 29/12: 17,5 diem (can 45), khong trong
    watchlist, van len 'Sap du' tu 14:00 vi luat NEAR cho thieu MOT dieu kien bat ky, ke ca diem.
      * 'Sap du' kieu NEAR va 'Dang dong day' chi con ma watchlist dat chuan ('cho'); nhom chua dat co ban ('fa') toi da
        'Dang dong day' / 'De mat'; ma khac bien khoi bang.
      * KHONG dung toi: MUA, lenh do (cho so lenh, du phong, chot, da bao do), ma dang cam, va ma chi con thieu ĐK9
        (truot9 — phai con trong hits de chuong nhac ban lenh do)."""
    if lvl not in ('SAP_DU', 'THEO_DOI') or why not in ('NEAR', 'PARTIAL') or dang_cam or state == 'cho':
        return lvl, why
    if not (set(missing) - {'ordimb'}):
        return lvl, why
    return ('THEO_DOI', 'PARTIAL') if state == 'fa' else (None, 'NGOAI_WATCHLIST')


DA_THU_F = '/tmp/nsi_bao_ngay_da_thu.json'


def nhanh():
    """Quet NHANH giua hai lan quet day du (~5 giay): chi hoi bang gia + nen phut cua ma da cham nguong gia. Tra 10 khi co ma VUA du
    luat bao ngay -> workflow chay quet day du ngay (noi DUY NHAT gui chuong va ghi so). Khong ghi file nao cua repo."""
    try:
        now = gio_vn(); ses = now.date().isoformat()
        T = json.load(open('thresholds.json', encoding='utf-8'))
        CF = {k: v for k, v in (T.get('cfg') or {}).items() if v is not None}
        if now.weekday() >= 5 or not SP.bao_ngay_bat(CF, ses) or not str(T.get('asof') or '9') < ses or ngay_da_bao(ses):
            return 0
        if not int(CF.get('ngay_hm') or 915) <= now.hour * 100 + now.minute < (gio_chot(CF) or 1410):
            return 0
        BO = loai_so_tay()
        syms = {k: v for k, v in T['syms'].items() if k not in BO and (v.get('spec') or {}).get('in_topn_prev') and not v['spec'].get('blocked')}
        q = {s_: r for s_, r in quotes_snapshot(list(syms)).items() if s_ in syms and str(r.get('Date', ''))[:10] == ses}
        moi = {x['sym'] for x in bao_ngay_phien(CF, syms, q, ses, ses, now, True)}
        try:
            cu = json.load(open(DA_THU_F))
        except Exception:
            cu = {}
        cu = set(cu.get(ses) or [])
        if not moi - cu:
            print(f'quet nhanh {now:%H:%M:%S}: {len(q)} ma co gia, khong co ma moi')
            return 0
        json.dump({ses: sorted(cu | moi)}, open(DA_THU_F, 'w'))      # moi ma chi goi quet day du MOT lan
        print(f'quet nhanh {now:%H:%M:%S}: VUA DU {sorted(moi - cu)} -> quet day du')
        return 10
    except Exception as e:
        print('!! quet nhanh loi:', type(e).__name__, e)
        return 0


def main():
    if not os.path.exists('thresholds.json'):
        sys.exit('HONG: khong co thresholds.json — repo private chua day sang')
    T = json.load(open('thresholds.json', encoding='utf-8'))
    # null trong cfg = dung mac dinh (giong portfolio.cfg va erG cua trang) — loi 24-28/09: mo_window=None
    CF = {k: v for k, v in (T.get('cfg') or {}).items() if v is not None}
    # Dieu kien 9 la dieu kien PROD: cfg thieu khoa use_ordimb thi van BAT BUOC (fail safe).
    if CF:
        CF.setdefault('use_ordimb', True)
    U = T.get('spec_u') or {}
    spec_ok = _hash_ok(T) and bool(U) and T.get('spec_version') == SP.SPEC_VERSION
    BO = loai_so_tay()
    syms = {k: v for k, v in T['syms'].items() if k not in BO}
    if BO:
        print(f'bo qua {len(BO)} ma anh Son loai tay: {" ".join(sorted(BO))}')
    cu_mua, cu_ses = doc_live_cu()

    now = gio_vn()
    today = now.date().isoformat()
    frm = (now.date() - dt.timedelta(days=21)).isoformat()   # du dai de qua ky nghi Tet
    frac = clock_frac(now)
    phien_mo = now.weekday() < 5 and 9.0 <= (now.hour + now.minute / 60) <= 15.1

    rows = {}; loi = []
    # vi the dang mo cua so ghi tien: can gia hom nay de xet luat thoat (S1...) du ngoai TOP
    try:
        PF = json.load(open('portfolio.json', encoding='utf-8')) if os.path.exists('portfolio.json') else {}
    except Exception:
        PF = {}
    them = [p['sym'] for p in (PF.get('open') or []) if p.get('sym') and p['sym'] not in syms]
    them += [k['sym'] for k, _ in _ke_hoach(T) if k.get('sym') and k['sym'] not in syms and k['sym'] not in them]
    rows_pf = {}   # rieng: khong tron vao do phu / tin hieu cua vu tru
    with ThreadPoolExecutor(max_workers=8) as ex:
        for s, r in zip(them, ex.map(lambda s: latest_row(s, frm, today), them)):
            if r:
                rows_pf[s] = r
    with ThreadPoolExecutor(max_workers=8) as ex:
        for s, r in zip(syms, ex.map(lambda s: latest_row(s, frm, today), syms)):
            if r:
                rows[s] = r
            else:
                loi.append(s)

    base = dict(asof=now.isoformat(timespec='seconds'), base_session=T['asof'],
                prod_config_hash=T.get('prod_config_hash'), spec_version=T.get('spec_version'),
                ordimb_min=CF.get('ordimb_min', T.get('ordimb_min')), universe=len(syms))
    if not rows:
        out = dict(base, session=None, open=False, frac=round(frac, 3), scanned=0, hits=[],
                   status='DATA_DEGRADED',
                   source_health=dict(status='DOWN', expected=len(syms), scanned=0, coverage=0.0,
                                      missing=sorted(loi)[:200], source='FireAnt HistoricalQuotes'),
                   note='Chưa lấy được giá từ FireAnt, Vietcap lẫn VPS — KHÔNG phải "không có tín hiệu".',
                   alerted=dict(session=cu_ses, syms=sorted(cu_mua)))
        json.dump(out, open('live.json', 'w', encoding='utf-8'), ensure_ascii=False)
        print('khong co du lieu phien hom nay — DATA_DEGRADED')
        return

    from collections import Counter
    ses = Counter(str(r.get('Date', ''))[:10] for r in rows.values()).most_common(1)[0][0] or today
    T['_ses'] = ses      # so_phien(): book toi qua nhin tu phien dang quet (lenh do ban ATC hom nay)
    # ngay khong huong quyen: moi muc gia cua toi qua dua ve cung thang voi gia hom nay (TRUOC moi phep so ben duoi)
    T, PF, quyen = quy_doi_quyen(T, PF, {**rows_pf, **rows}, ses)
    # ---- NGUON DONG TIEN THU HAI (audit 24/09/2026) ----
    # FireAnt Markets/Quotes: snapshot song, CUNG dinh nghia 4 truong (so lenh +
    # KL dat mua/ban), khop HistoricalQuotes 147/147 ma khi doi chung sau phien.
    # Dung de LAP CHO TRONG khi HistoricalQuotes chua co BuyCount (HNX cong bo tre).
    # Khong bao gio ghi de mot gia tri da co; ghi ro nguon vao `ordimb_source`.
    of_src = {}
    try:
        snap = quotes_snapshot(list(rows))
        for s_, x in snap.items():
            r = rows.get(s_)
            if not r or str(x.get('Date', ''))[:10] != str(r.get('Date', ''))[:10]:
                continue
            if ordimb_of(r) is None and ordimb_of(x) is not None:
                for k in ('BuyCount', 'BuyQuantity', 'SellCount', 'SellQuantity'):
                    r[k] = x.get(k)
                of_src[s_] = 'fireant.Markets/Quotes'
    except Exception as e:
        print('nguon dong tien thu hai loi:', type(e).__name__, e)
    # ---- NGUON THU BA, SAU PHIEN (25/09/2026) ----
    # So LENH dat mua/ban (Dieu kien 9) chi duoc so gd cong bo SAU khi dong cua (do
    # 24-25/09: HOSE co tren FireAnt + Vietstock khoang 18h-19h, HNX tren hnx.vn toi hon).
    # Tu 15h, voi nhung ma dang bung no (bien do >= nguong DK1) ma van chua co so lenh,
    # hoi THANG nguon goc: HOSE -> Vietstock (khop FireAnt 444/444), HNX/UPCoM -> hnx.vn
    # (khop FireAnt 96/96). Vietstock KHONG dung cho HNX (chuoi so khac, 95/96 lech).
    try:
        sau_phien = now.hour + now.minute / 60 >= 15.0
        if sau_phien and os.path.isdir('sources'):
            can = []
            for s_, r in rows.items():
                if ordimb_of(r) is not None or str(r.get('Date', ''))[:10] != today:
                    continue
                sp_ = (syms.get(s_) or {}).get('spec') or {}
                try:
                    pc_ = float(r.get('PriceClose') or 0) / float(r.get('PriceBasic') or 1) - 1
                except Exception:
                    continue
                if sp_.get('thr') is not None and pc_ >= sp_['thr']:
                    can.append(s_)
            for s_ in can[:40]:
                ex_ = (syms.get(s_) or {}).get('exch', 'HOSE')
                try:
                    if ex_ in ('HNX', 'UPCOM'):
                        from sources import hnx as _hx
                        f_ = (_hx.probe(s_, today, market='NY' if ex_ == 'HNX' else 'UC') or {}).get('fields') or {}
                        nguon = 'hnx.vn TK_CungCau'
                    else:
                        from sources import vietstock as _vs
                        f_ = next((x for x in (_vs.probe(s_, today) or []) if x.get('date') == today), {})
                        nguon = 'vietstock gettradingresult'
                    x_ = {k: f_.get(k) for k in ('BuyCount', 'BuyQuantity', 'SellCount', 'SellQuantity')}
                    if ordimb_of(x_) is not None:
                        rows[s_].update(x_); of_src[s_] = nguon
                except Exception as e:
                    print('nguon thu ba loi', s_, type(e).__name__, e)
            if can:
                print(f'sau phien: {len(can)} ma bung no chua co so lenh -> lap duoc {sum(1 for s_ in can if s_ in of_src)}')
    except Exception as e:
        print('nguon dong tien thu ba loi:', type(e).__name__, e)
    if ses != today or not phien_mo:
        phien_mo = False
        frac = 1.0
    # The spec describes the session RIGHT AFTER the nightly build (T['asof']).
    # Evaluating it against an older/already-built session, or after a missed
    # build, would double-count today inside the 20-day windows -> no MUA then.
    def _weekdays_between(a, b):
        try:
            d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        except Exception:
            return 99
        n, d = 0, d0 + dt.timedelta(days=1)
        while d < d1:
            n += d.weekday() < 5 and d.isoformat() not in SP.NGHI
            d += dt.timedelta(days=1)
        return n
    prev_ses = Counter(r.get('_prev') for r in rows.values() if str(r.get('Date', ''))[:10] == ses
                       and r.get('_prev')).most_common(1)
    prev_ses = prev_ses[0][0] if prev_ses else None
    spec_for_session = bool(T.get('asof')) and ses > T['asof'] and (
        prev_ses == T['asof'] if prev_ses else _weekdays_between(T['asof'], ses) == 0)
    if not spec_for_session:
        print(f"dac ta toi {T.get('asof')} khong danh cho phien {ses} — khong bao MUA")
    spec_ok = spec_ok and spec_for_session
    stale = sorted(s for s, r in rows.items() if str(r.get('Date', ''))[:10] != ses)
    fresh = {s: r for s, r in rows.items() if s not in stale}
    obs = flow_obs(ses, now, fresh, syms)
    obs_extra = dict(filled_from_quotes=len(of_src))

    X, xsec = (None, dict(status='NO_SPEC'))
    if spec_ok:
        try:
            X, xsec = cat_ngang(U, ses, fresh, rows, syms, CF)
        except Exception as e:           # hong -> X None: RS / TOP-N khong quyet -> khong MUA
            X, xsec = None, dict(status='ERROR', error=f'{type(e).__name__}: {e}')
        print('cat ngang phien:', {k: v for k, v in xsec.items() if k != 'unknown_syms'})

    # ---- DEN TAM TINH (regime_live, 28/09/2026) ----
    den_tt = None; den_loi = None
    if spec_for_session and ses == today:
        try:
            den_tt, den_loi = den_tam_tinh(T, ses, frac, rows=fresh, phien_mo=phien_mo)
            if den_tt:
                print(f"den tam tinh: {den_tt['light']} (hom truoc {T.get('light')}) · G1 {den_tt['n_g1']} ma "
                      f"· VNI {den_tt['vni']} ({den_tt.get('nguon_vni')}) · ngay phan phoi {den_tt['dcount']}")
            else:
                print('!! den tam tinh KHONG CO:', den_loi)
        except Exception as e:
            den_loi = f'{type(e).__name__}: {e}'
            print('!! den tam tinh loi:', den_loi)
    else:
        den_loi = 'khong phai phien hom nay / dac ta toi khong danh cho phien nay'
    den_live = (den_tt or {}).get('light')

    # ---- CHOT LENH DO 14:25 (R48) ----
    hm_chot = gio_chot(CF) if spec_ok else None
    try:
        chot_rec = chot_phien(CF, syms, fresh, ses, today, now, spec_ok)
    except Exception as e:
        print('!! chot 14:25 loi:', type(e).__name__, e)
        chot_rec = None
    # chot chua XONG (thieu nen phut vai ma) -> chua chot, quet sau tinh lai; trong luc do theo cach cu
    chot_xep = [x['sym'] for x in (chot_rec or {}).get('xep') or []] if (chot_rec or {}).get('xong') else []
    chot_by = {x['sym']: x for x in (chot_rec or {}).get('xep') or [] if x['sym'] in chot_xep}
    t_vn = now.hour + now.minute / 60
    # cua so mua do sau khi chot: ma chot luon la lenh do (gia/KL luc quet co the da doi)
    cua_chot = bool(chot_xep) and ses == today and t_vn < 15.0
    # truoc gio chot (trong phien): ung vien mua do chi la DANG DAN, chua bao mua
    truoc_chot = bool(hm_chot) and ses == today and phien_mo and (now.hour * 100 + now.minute) < hm_chot

    # ---- BAO NGAY KHI DU (R63) ---- ma da bao (ban ghi) giu luot ca phien; chua co thi tim ma vua du
    ngay_ghi = ngay_da_bao(ses) if ses == today else None
    try:
        ngay_moi = bao_ngay_phien(CF, syms, fresh, ses, today, now, spec_ok)
    except Exception as e:
        print('!! bao ngay loi:', type(e).__name__, e)
        ngay_moi = []
    if ngay_ghi:
        ngay_moi = [dict(sym=ngay_ghi['sym'], phut=ngay_ghi.get('phut'), gia=ngay_ghi.get('gia'), volr=ngay_ghi.get('volr'),
                         du_phong=ngay_ghi.get('du_phong'), tran=ngay_ghi.get('tran'))]
    ngay_by = {x['sym']: x for x in ngay_moi}

    hits = []; res_by = {}
    # 04/11/2026 (anh Son): ma DA BAO MUA DO trong phien khong duoc "tu xoa" khoi trang khi truot mot
    # dieu kien (truoc: truot dieu kien tinh -> NOT_ELIGIBLE -> bien mat). Giu o 'Sap du', ghi ro thieu gi.
    bao_do = {k[2:] for k in cu_mua if k.startswith('D:')} if cu_ses == ses else set()
    for s, r in fresh.items():
        t = syms[s]
        sp = t.get('spec')
        try:
            close = float(r.get('PriceClose') or 0); basic = float(r.get('PriceBasic') or 0)
            vol = float(r.get('Volume') or 0); tv = float(r.get('TotalValue') or 0)
        except Exception:
            continue
        if close <= 0 or basic <= 0:
            continue
        pct = close / basic - 1
        vma = t.get('vma20') or 0
        volr = vol / vma if vma else 0.0
        volr_proj = volr / frac if frac > 0 else volr
        tv_proj = tv / frac if frac > 0 else tv
        if spec_ok and sp:
            res = SP.evaluate(sp, r, U, CF, X)
            lvl, why = SP.classify(res, CF)
        else:
            # Old thresholds without a spec: fail SAFE. Nothing can be MUA because the
            # production conditions cannot be proven. Show movers only.
            res = dict(valid=True, all_ok=False, passed=[], missing=['spec'], required=['spec'],
                       values=dict(pct=pct, volr=volr, ordimb=ordimb_of(r),
                                   ordimb_available=ordimb_of(r) is not None, score=t.get('score')))
            lvl, why = (None, 'SPEC_MISSING')
        dang_cam = bool(t.get('dang_cam'))
        if spec_ok and sp:
            res_by[s] = res
        du_phong, vproj_ = (False, None)
        if spec_ok and sp and CF.get('stage1') is not None and phien_mo and not dang_cam:
            du_phong, vproj_ = du_phong_ok(res, CF, float(res['values'].get('volr') or volr), tv, frac)
            if du_phong and lvl != 'MUA':
                lvl, why = 'SAP_DU', 'MUA_DO_DU_PHONG'
        if lvl == 'MUA' and dang_cam:
            lvl, why = 'THEO_DOI', 'ALREADY_HELD'
        lvl, why = chi_watchlist(lvl, why, t.get('state'), res.get('missing', []), dang_cam)
        # CHUONG VANG (sua 14/10/2026): tu khi co dac ta, SP.classify tra 'THEO_DOI' cho gan nhu
        # moi ma (thieu >=2 dieu kien) nen dieu kien cu `lvl is None` khong bao gio dung -> chuong
        # vang chet tu do. Phien 14/10 MBS +2,76% (14:31-14:46, ma trong watchlist, trang thai cho)
        # van chi hien THEO_DOI. Nang THEO_DOI/None len DE_MAT; khong dung toi MUA/SAP_DU.
        if lvl in (None, 'THEO_DOI') and pct * 100 >= DE_MAT_PCT and t.get('state') in ('cho', 'fa'):
            lvl, why = 'DE_MAT', (why or 'WATCHLIST_MOVER')
        if s in bao_do and lvl in (None, 'THEO_DOI', 'DE_MAT'):
            lvl, why = 'SAP_DU', 'DA_BAO_DO'
        if cua_chot and s in chot_by and lvl != 'MUA':
            lvl, why = 'SAP_DU', 'CHOT_%d' % hm_chot
        ng_ = ngay_by.get(s) if not dang_cam else None
        if ng_ and t_vn < 15.0 and lvl != 'MUA':
            lvl, why = 'SAP_DU', 'BAO_NGAY'
        if lvl is None:
            continue
        v = res['values']
        oi = v.get('ordimb')
        hits.append(dict(
            sym=s, name=t['name'], level=lvl, reason=why,
            # 'chua dat co ban' = diem TOI QUA < 45; trong phien diem da len du thi bo nhan (VBB 30/12: vua 'khong mua' vua 'mua')
            fa=(t.get('state') == 'fa' and 'score' not in (res.get('passed') or [])),
            fund=t.get('fund'),
            price=round(close / 1000, 2), ref=round(basic / 1000, 2),
            pct=round(pct * 100, 2), need_px=nguong_gia(basic, t, sp),
            volr=round(v.get('volr') or volr, 2), volr_proj=round(volr_proj, 2),
            need_vol=t['need_vol'], vol=int(vol),
            gtgd=round(tv / 1e9, 1), gtgd_proj=round(tv_proj / 1e9, 1),
            score=(round(v['score'], 1) if v.get('score') is not None else t.get('score')),
            score_prev=t.get('score'), base=t['base'],
            ordimb=(None if oi is None else round(oi, 4)),
            ordimb_min=CF.get('ordimb_min'),
            ordimb_available=bool(v.get('ordimb_available')),
            ordimb_asof=(now.isoformat(timespec='seconds') if oi is not None else None),
            ordimb_source=(of_src.get(s, 'fireant.HistoricalQuotes') if oi is not None else None),
            required_conditions=res.get('required', []),
            passed_conditions=res.get('passed', []),
            missing_conditions=res.get('missing', []),
            # RS / Mom / TOP-N chua quyet duoc vi cat ngang phien thieu ma (khong bao gio MUA)
            undetermined_conditions=res.get('undetermined', []),
            prod_ok=bool(res.get('all_ok')),
            # MUA DO (PROD stage1, 25/09/2026): du DK1-8, DK9 chua co so -> mua ATC, toi xac nhan
            mua_do=bool((CF.get('stage1') is not None and not dang_cam
                         and set(res.get('missing', [])) == {'ordimb'} and not v.get('ordimb_available')) or du_phong
                        or (cua_chot and s in chot_by and not dang_cam) or (ng_ and t_vn < 15.0)),
            # R48: ma chot luc 14:25 (gio, gia luc chot) / truoc 14:25 chi la dang dan
            chot=(chot_by[s]['phut'] if s in chot_by and not ng_ else None),
            chot_gia=(round(chot_by[s]['gia'] / 1000, 2) if s in chot_by and not ng_ else None),
            cho_chot=(hm_chot if truoc_chot and not ng_ else None),
            # R63 BAO NGAY: phut du dieu kien (HHMM), gia luc bao (dong), KL luc do va du phong ca phien (x TB20)
            **(dict(ngay=ng_['phut'], ngay_gia=ng_['gia'], ngay_volr=ng_['volr'], ngay_dp=ng_['du_phong'], ngay_tran=ng_['tran'])
               if ng_ else {}),
            # KL/GTGD chua du luc quet nhung DU PHONG cuoi phien du (toi xac nhan bang so dong cua)
            mua_do_du_phong=bool(du_phong and set(res.get('missing', [])) != {'ordimb'}),
            volr_proj_curve=vproj_,
            # sau phien: da co so DK9 nhung truot -> lenh do phai ban ATC T+2
            truot9=bool(CF.get('stage1') is not None and not dang_cam
                        and set(res.get('missing', [])) == {'ordimb'} and v.get('ordimb_available')),
            size_pct=t.get('size_pct'), size_tran=t.get('size_tran'),
            dang_cam=dang_cam,
            da_bao_do=(s in bao_do),
            cond={SP.labels(CF).get(k, k) if CF else k: (k in res.get('passed', []))
                  for k in res.get('required', [])},
            miss=(thieu_phien_cu(t, CF, pct, volr, tv, oi, not phien_mo and ses <= (T.get('asof') or ''))
                  if res.get('missing') == ['spec'] else [SP.labels(CF).get(k, k) for k in res.get('missing', [])]),
        ))

    # chi khi co so chuong cua CHINH phien nay va kenh dien thoai dang song (khong thi khong biet da bao hay chua)
    if spec_ok and cu_ses == ses and kenh_co():
        tre = ha_ma_tre(hits, cu_mua, T, ses, ses < today or t_vn > MUA_DO_DEN, chot_xep)
        if tre:
            print('ma chi du sau gio chuong (khong bao mua):', tre)
    order = {'MUA': 0, 'SAP_DU': 1, 'DE_MAT': 2, 'THEO_DOI': 3}
    # 22/10/2026: thu tu UU TIEN (R38) + luat toi da 1 lenh mua thu treo ghi thang vao ban ghi
    # (truoc chi co trong Telegram) — chay TRUOC khi sap xep de bang theo dung thu tu mua.
    if ses > str(T.get('asof') or ''):
        T['_gia'] = gia_hom_nay({**rows_pf, **rows}, ses)     # so_phien(): NAV, tran va lenh sap ban theo gia hom nay
    n_khong_mua = danh_dau_max_unconf(hits, T, ses, int(CF.get('sell_from', 3) or 3),
                                      truoc=[x['sym'] for x in ngay_moi] + [s_ for s_ in chot_xep if s_ not in ngay_by],
                                      den=(den_live or T.get('light', 'VANG')), khoa=(ngay_ghi or {}).get('sym')) if spec_ok else 0
    hits.sort(key=lambda x: (order[x['level']], x.get('uu_tien') or 99, -x['pct']))

    cov = len(fresh) / max(1, len(syms))
    oi_cov = obs['ordimb'] / max(1, len(fresh))
    degraded = (cov < MIN_COVERAGE) or (not spec_ok and spec_for_session)
    health = dict(status=('OK' if not degraded else 'DEGRADED'), expected=len(syms), scanned=len(fresh),
                  coverage=round(cov, 3), missing=sorted(set(loi) | set(stale))[:200],
                  stale=stale[:50], price_coverage=round(cov, 3),
                  ordimb_coverage=round(oi_cov, 3), freshness=ses,
                  source=ND.mo_ta() or 'FireAnt HistoricalQuotes (+ Markets/Quotes cho dong tien)',
                  ordimb_filled_from_quotes=obs_extra['filled_from_quotes'],
                  spec_ok=spec_ok, spec_for_session=spec_for_session,
                  # cat ngang phien cho RS / Momentum / TOP-N (SPEC v3)
                  xsec=xsec)
    out = dict(base,
               session=ses, open=phien_mo, frac=round(frac, 3),
               scanned=len(fresh),
               status=('DATA_DEGRADED' if degraded else ('OK' if spec_for_session else
                       ('SPEC_STALE' if ses > (T.get('asof') or '') else 'BUILD_DONE'))),
               source_health=health,
               hits=hits, de_mat_pct=DE_MAT_PCT,
               n_mua=sum(1 for h in hits if h['level'] == 'MUA'),
               n_khong_mua=n_khong_mua,
               n_de_mat=sum(1 for h in hits if h['level'] == 'DE_MAT'),
               n_cho_dong_tien=sum(1 for h in hits if h.get('reason') == 'WAITING_FOR_FLOW_CONFIRMATION'),
               n_mua_do=sum(1 for h in hits if h.get('mua_do')))
    # ---- TOI XAC NHAN LENH MUA DO (28/09/2026) ----
    # Moi ma da bao MUA DO trong phien ('D:' trong alerted): sau 15h15 cham lai bang so DONG CUA.
    # Truot ĐK1-8 (vd KL cuoi phien < 2,0x) -> bo may KHONG co lenh nay -> so ghi tien khong co ->
    # khong co chuong thoat -> phai nhac rieng: ban 100% ATC phien T+sell_from (nhac_ban).
    t_now = now.hour + now.minute / 60
    nhac = [dict(x, ban=ngay_ban(x['mua'], int(CF.get('sell_from', 3) or 3), T, ses, today)) if x.get('mua') else x for x in doc_nhac_ban()]
    nhac = [x for x in nhac if (x.get('ban') or '') >= today]
    xac_nhan = []
    if ses == today and t_now >= 15.25 and cu_ses == ses:
        for key in sorted(k for k in cu_mua if k.startswith('D:')):
            s_ = key[2:]
            res_ = res_by.get(s_)
            if not res_:
                continue
            kq, m18 = xet_dk18(res_, CF)
            # lan quet nay la ket luan MOI NHAT cho phien -> bo dong nhac cu cua chinh ma nay
            nhac = [x for x in nhac if not (x.get('sym') == s_ and x.get('mua') == ses)]
            if kq == 'TRUOT_DK18':
                nb_ = phien_cong(ses, int(CF.get('sell_from', 3) or 3))      # KHONG dat ten 'ngay_ban': trung ten ham
                nhac.append(dict(sym=s_, mua=ses, ban=nb_, ly_do='không đủ ĐK1–8 lúc đóng cửa: ' +
                                 ', '.join(SP.labels(CF).get(k, k) for k in m18)))
                xac_nhan.append(dict(sym=s_, ket_qua='TRUOT_DK18', thieu=m18, ban=nb_))
            elif kq == 'CHUA_RO':
                xac_nhan.append(dict(sym=s_, ket_qua='CHUA_RO', chua_co_so=m18))
            else:
                xac_nhan.append(dict(sym=s_, ket_qua='DAT_DK18'))
    # 04/11/2026 (anh Son: luon theo thu tu moi): ma DA BAO MUA DO, luc dong cua du het dieu kien nhung
    # HET LUOT (ma khac dung truoc, toi da max_unconf lenh do) -> bo may khong co lenh nay -> nhac ban
    # 100% ATC T+sell_from, giong ma truot ĐK1-8.
    if ses == today and t_now >= 15.25 and cu_ses == ses:
        nhac = nhac_het_luot(hits, nhac, cu_mua, ses, int(CF.get('sell_from', 3) or 3))
    da_keu = gui_telegram(hits, ses, cu_mua, cu_ses, T.get('light', 'VANG'), frac, T, den_tt=den_tt,
                          xac_nhan=xac_nhan, nhac=nhac) or []
    # R57 PROD (27/11/2026, anh Son chot A): LENH DU PHONG chuong da bao = lenh that. Ghi lai ma dang GIU LUOT
    # du phong (da gui 'D:') + gia + gio luc bao vao du_phong.json -> ban dung toi (engine2.dp_rows) vao dung
    # ma do, dung gia do. Doi uu tien sang ma du phong khac -> ghi de (bo may chi giu 1 lenh do).
    try:
        ghi_du_phong(hits, ses, set(da_keu) | (set(cu_mua) if cu_ses == ses else set()), now)
    except Exception as e:
        print('ghi du_phong loi:', type(e).__name__, e)
    # 25/11/2026 (loi TCH): ban dung toi KHONG chay cho phien truoc -> ke hoach ban / nguong / so thuc te deu
    # la cua 2 phien truoc ma chuong van chay im lang. Phat hien thi BAO NGAY ve dien thoai, mot lan/phien.
    try:
        _asof = str(T.get('asof') or '')
        # 01/01/2027: phien lien truoc lay tu CHINH du lieu gia (prev_ses), khong doan bang lich — sau ngay le tung bao nham
        _thieu = prev_ses if prev_ses else phien_cong(_asof, 1) if _asof else ''
        if ses == today and _asof and (_thieu > _asof if prev_ses else _thieu < ses):
            out['du_lieu_cu'] = dict(asof=_asof, can=_thieu)
            if 'CU:' + ses not in (cu_mua if cu_ses == ses else set()) and kenh_co() and now.weekday() < 5:
                if gui_tin(f"🚨 DỮ LIỆU CŨ — bản dựng mới nhất là phiên {_asof}, thiếu phiên {_thieu}.\n"
                           "Ngưỡng bán / kế hoạch bán / sổ thực tế hôm nay đang tính trên số CŨ.\n"
                           "Bản dựng tự chạy lại mỗi tối, không cần bấm gì. Hôm nay kiểm lại giá bán trên app công ty chứng khoán trước khi đặt.",
                           md=False, prio=5, tags=['rotating_light']):
                    da_keu = list(da_keu) + ['CU:' + ses]
    except Exception as e:
        print('kiem du lieu cu loi:', type(e).__name__, e)
    try:
        out['exits'] = danh_gia_thoat(PF, {**rows_pf, **rows}, CF, ses, now, light_today=den_live)
        da_keu += gui_telegram_thoat(out['exits'], PF, ses, (cu_mua if cu_ses == ses else set()), now, T) or []
    except Exception as e:
        print('luat thoat trong phien loi:', type(e).__name__, e)
    # 03/10/2026: nhac ATC theo ke hoach ban (so he thong + So tay) va tom tat cuoi ngay
    _cu = (cu_mua if cu_ses == ses else set())
    try:
        da_keu += gui_nhac_atc(T, {**rows_pf, **rows}, ses, _cu, now) or []
    except Exception as e:
        print('nhac ATC loi:', type(e).__name__, e)
    try:
        da_keu += gui_tom_tat(T, PF, ses, _cu, now) or []
    except Exception as e:
        print('tom tat loi:', type(e).__name__, e)
    # CUA V (R50, 11/11/2026): chuong mua thang khi gia cham muc `can` cua bang theo doi toi qua
    try:
        _kv, out['cua_v'], _nv = cua_v_phien(T, CF, ses, now, {**rows_pf, **rows}, _cu, BO,
                                             hop_le=(spec_for_session and ses == today))
        da_keu += _kv
        for x in _nv:
            if not any(y.get('sym') == x['sym'] and y.get('mua') == x['mua'] for y in nhac):
                nhac.append(x)
    except Exception as e:
        print('cua V loi:', type(e).__name__, e)
    # LENH NHOI (13/11/2026): vi the so giao dich thuc te du luat nhoi -> chuong MUA THEM ATC
    try:
        T['_mua_nay'] = phan_mua_nay(T, CF, out.get('cua_v'))
        T['_ban_nay'] = phan_ban_nay(out.get('exits'), CF)
        out['ban_nay'] = round(T['_ban_nay'], 4)
        out['mua_nay'] = round(T['_mua_nay'], 4)      # trang web (p21) tru phan tien nay truoc khi xet nhoi
        _kn, out['nhoi'] = nhoi_phien(T, CF, PF, ses, now, {**rows_pf, **rows}, _cu,
                                      ((den_tt or {}).get('light') or T.get('light')))
        da_keu += _kn
    except Exception as e:
        print('nhoi loi:', type(e).__name__, e)
    out['quyen'] = quyen      # {ma: he so}: trang web nhan vao gia von / nguong cua toi qua
    out['alerted'] = dict(session=ses, syms=sorted((cu_mua if cu_ses == ses else set()) | set(da_keu)))
    out['nhac_ban'] = nhac
    out['chot'] = chot_rec
    out['xac_nhan_mua_do'] = xac_nhan
    out['den_tam_tinh'] = den_tt
    out['den_tam_tinh_loi'] = None if den_tt else den_loi
    out['n_mua_do'] = sum(1 for h in hits if h.get('mua_do'))
    # TELEGRAM CO DUOC CAI KHONG (29/09/2026): tu 18/09 hai secret TELEGRAM_TOKEN / TELEGRAM_CHAT
    # deu RONG trong moi lan chay -> khong mot chuong mua / ban nao toi dien thoai ma khong ai biet.
    # Ghi co nay vao live.json de trang web bao do, va in to trong log.
    out['telegram_cai'] = bool(os.environ.get('TELEGRAM_TOKEN', '').strip() and os.environ.get('TELEGRAM_CHAT', '').strip())
    out['ntfy_cai'] = bool(_ntfy_topic())
    if not out['telegram_cai'] and not out['ntfy_cai']:
        print('!! THIEU TELEGRAM_TOKEN / TELEGRAM_CHAT — chuong Telegram KHONG gui duoc. '
              'Cai o Settings -> Secrets and variables -> Actions cua repo nay.')
    json.dump(out, open('live.json', 'w', encoding='utf-8'), ensure_ascii=False)
    print(f"quét {len(fresh)}/{len(syms)} mã ({cov:.0%}) · phiên {ses} · đã đi {frac*100:.0f}% "
          f"· dòng tiền có {obs['ordimb']}/{len(fresh)} · {out['n_mua']} MUA · "
          f"{out['n_cho_dong_tien']} chờ dòng tiền · trạng thái {out['status']}")
    for h in hits[:10]:
        print(f"  [{h['level']:8s}] {h['sym']:5s} {h['pct']:+6.2f}% vol {h['volr']:.2f}× "
              f"GTGD {h['gtgd']:.0f} tỷ OI {h['ordimb']}" + (f" | thiếu: {', '.join(h['miss'])}" if h['miss'] else ''))


if __name__ == '__main__':
    sys.exit(nhanh()) if '--nhanh' in sys.argv[1:] else main()
