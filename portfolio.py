# -*- coding: utf-8 -*-
"""SO LENH TU DONG (LIVE PAPER BOOK) — book_id = LIVE_PAPER.

Chay ngay sau `live_scan.py`, trong cung workflow. Moi phien mot lan, sau khi
thi truong dong cua (sau 14h50 gio Viet Nam):

  1. Voi moi vi the dang mo, tai lai nen ke tu ngay mua va CHAY LAI bo thoat
     cua engine2 tren tung phien (cung thu tu, cung nguong, cung quy uoc gia).
  2. Doc `live.json`. CHI nhung ma o muc MUA ma `prod_ok` = True (moi dieu kien
     PROD — ke ca Dieu kien 9 dong tien — da duoc chung minh bang du lieu that,
     cung prod_config_hash voi thresholds.json) moi duoc vao so.
  3. Co lenh = allocator.py — DUNG CHUNG voi engine2 (backtest), chuong Telegram
     va trang web. Khong tu go cong thuc o day.
  4. Kim tu thap (pyramid) nhu engine2, qua cung allocator (ton trong tran ma,
     tran tong von, tran nganh, tien mat).
  5. Ghi `portfolio.json` + bang doi soat ke toan (`checks`).

AUDIT 23/09/2026 — da sua:
  * Vao so MUA ma khong co Dieu kien 9 (PVP 22/09: OrdImb 1,381 < 1,40).
  * pnl_vnd bo sot phi mua trong gia von.
  * So gia von THO voi gia DIEU CHINH sau nay -> lai/lo gia sau co tuc/chia tach.
    Nay moi so sanh deu tren cung mot chuoi da dieu chinh.
  * Lai/lo de xet cat lo tinh tren gia von DA GOM phi mua, nhu engine2 (epx).
  * Den Cam ha 1/3 chi khi den XAU DI so voi luc mua (orange_cut_only_if_worse).
  * Them kim tu thap cho khop engine2.
"""
import datetime as dt
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import requests

from live_scan import BASE, H, gio_vn
import allocator as AL
import exit_rules as ER   # luat thoat dung chung voi engine2 / live_scan / trang web (26/09/2026)

FILE = 'portfolio.json'
BOOK_ID = 'LIVE_PAPER'
NAV0 = 1_000_000_000.0
TEN_DEN = {'XANH': 'Xanh', 'VANG': 'Vàng', 'CAM': 'Cam', 'DO': 'Đỏ'}

# Mac dinh = PROD tai 23/09/2026 (25/09: them momentum mo_by/mo_need, doc tu cfg). Gia tri THAT doc tu thresholds.json['cfg']
# (xuat tu produce2.PROD) — xem cfg() ben duoi.
DEF = dict(fee_buy=0.0015, fee_sell=0.0025, hard_stop=-0.10, stop=-0.07,
           be_trigger=0.08, be_level=0.01, use_be=False, profit_lock=None, t_valve=4, big_win=0.19,
           conf=2, trail_fast=10, trail_ma=30, use_orange_cut=False,
           orange_cut_only_if_worse=True, use_pyramid=True, use_hard_stop=True)

# Lenh da vao so theo LUAT CU, nay chung minh la sai luat PROD -> dong mot lan,
# minh bach, co ly do (khong xoa lich su).
VOID = {('PVP', '2026-09-22'): 'Huỷ: vào sổ bằng luật cũ, Điều kiện 9 không đạt (OrdImb 1,381 < 1,40)'}


def cfg(T):
    C = dict(DEF)
    C.update({k: v for k, v in (T.get('cfg') or {}).items() if v is not None})
    bad = [k for k in ('use_protective_candle', 'use_giveback', 'use_big_sell', 'use_partial_take',
                       'cb_enable') if C.get(k)]
    # Mua do (PROD 25/09/2026): chi ho tro mua DU lenh luc ATC (stage1=1.0) va ban lenh do
    # truot DK9 o gia dong cua T+2 (hang ve chieu T+2). Bien the khac se lech bo may.
    if C.get('stage1') is not None and (float(C['stage1']) != 1.0 or C.get('probe_exit', 'open') != 'close'):
        bad.append('stage1/probe_exit')
    # ceil_vol_floor chi doi LOP VAO (engine) — so ghi tien vao theo signals cua engine nen khong anh huong
    if C.get('mo_by') and not C.get('mo_need'): bad.append('mo_by khong co mo_need')
    if (C.get('entry_mode') or 'close') != 'close': bad.append('entry_mode')
    if C.get('entry_next_open'): bad.append('entry_next_open')
    # Phien ban duoc dau tien (26/09/2026: T+3 theo tai khoan anh Son). hard stop cung tu phien do.
    if int(C.get('hs_from', 2) or 2) != int(C.get('sell_from', 2) or 2): bad.append('hs_from != sell_from')
    if float(C.get('fill_ratio', 1.0) or 1.0) != 1.0: bad.append('fill_ratio')
    # S1 khoa lai (26/09/2026): so ghi tien chi ho tro dang [[dinh, san], ...] cua exit_rules
    try:
        ER.tiers(C)
    except Exception:
        bad.append('profit_lock')
    if float(C.get('slip') or 0) > 0: bad.append('slip')
    if C.get('use_market_gate') is False: bad.append('use_market_gate=False')
    if bad:
        sys.exit(f"HONG: PROD bat {bad} ma so ghi tien chua ho tro — se lech bo may. Dung.")
    return C


def rong():
    return dict(version=2, book_id=BOOK_ID, nav_source='portfolio.json', nav0=NAV0,
                cash=NAV0, nav=NAV0, session_done=None, updated=None,
                open=[], closed=[], log=[])


def nap():
    if os.path.exists(FILE):
        try:
            P = json.load(open(FILE, encoding='utf-8'))
            for k, v in rong().items():
                P.setdefault(k, v)
            return P
        except Exception as e:
            print(f'canh bao: {FILE} hong ({e}) — lam lai tu dau')
    return rong()


def bars(sym, frm, to):
    """Nen ngay: (date, AdjClose, PriceClose, AdjHigh) tang dan theo ngay."""
    for a in range(4):
        try:
            r = requests.get(BASE + '/Companies/HistoricalQuotes',
                             params={'symbol': sym, 'startDate': frm, 'endDate': to},
                             headers=H, timeout=45)
            d = r.json()
            if isinstance(d, list):
                out = []
                for x in d:
                    try:
                        ac = float(x.get('AdjClose') or 0); pc = float(x.get('PriceClose') or 0)
                        ah = float(x.get('AdjHigh') or ac)
                    except Exception:
                        continue
                    if ac > 0 and pc > 0:
                        out.append((str(x.get('Date', ''))[:10], ac, pc, ah))
                out.sort()
                return out
        except Exception:
            pass
    return []


def ma(seq, n, i):
    if i + 1 < n:
        return None
    return sum(seq[i - n + 1:i + 1]) / n


def cost_px(p, C):
    """Gia von 1 cp DA GOM phi mua (VND, gia THO luc mua)."""
    if p.get('cost_px'):
        return float(p['cost_px'])
    if p.get('cost') and p.get('sh'):
        return float(p['cost']) / float(p['sh'])
    return float(p['entry_px']) * (1 + C['fee_buy'])


def dong_vi_the(P, p, ly_do, ngay, px_adj, px_raw, k_adj, C, phan=1.0, hard=None):
    """Ban `phan` vi the. QUY UOC GIA (mot quy uoc duy nhat): vi the do bang so co
    phan LUC MUA; gia tri moi co phieu goc tai phien i = AdjClose[i] / k_adj, voi
    k_adj = AdjClose/PriceClose cua phien mua (lay tu CUNG mot lan tai nen). Co tuc
    tien / co phieu / chia tach vi the duoc tinh nhu tai dau tu — khong con lo gia."""
    sh = int(p['sh'] * phan // 100 * 100) if phan < 1 else p['sh']
    if sh <= 0:
        return False
    # TY TRONG BAN (27/09/2026): phan cua vi the + % NAV cua so ngay truoc khi ban
    _g = lambda q: q.get('last_val') or (q.get('last') or 0) * 1000 or q['entry_px']
    _nav = P['cash'] + sum(q['sh'] * _g(q) for q in P['open'] if q.get('sh', 0) > 0)
    _gia_tri = sh * (px_adj / k_adj)
    thu = sh * (px_adj / k_adj) * (1 - C['fee_sell'])
    cp = cost_px(p, C)
    P['cash'] += thu
    von = sh * cp
    P['closed'].insert(0, dict(
        book_id=BOOK_ID, position_source=p.get('position_source', 'live_scan'),
        sym=p['sym'], name=p.get('name', ''), sector=p.get('sector', ''),
        entry=p['entry'], exit=ngay,
        entry_px=round(p['entry_px'] / 1000, 2), exit_px=round(px_raw / 1000, 2),
        sh=sh, held=p.get('held', 0),
        # Lai/lo THAT vao tui: tru phi mua (trong gia von) + phi ban/thue.
        pnl_pct=round((thu / von - 1) * 100, 2),
        pnl_vnd=round(thu - von),
        reason=ly_do, peak=round(p.get('peak', 0) * 100, 1),
        profit_floor=(None if p.get('_floor') is None else round(p['_floor'] * 100, 2)),
        light=p.get('light', ''), phan=round(phan, 3),
        sh_before=p['sh'], pct_pos=round(100 * sh / p['sh'], 1) if p['sh'] else None,
        pct_nav=round(100 * _gia_tri / _nav, 2) if _nav > 0 else None,
        cond9=p.get('cond9'),
        # LENH HARD (28/10/2026): 'ban' = anh Son ban chu dong; 'mua'/'them' = vi the mo/them bang Hard Buy
        **({'hard': hard or p.get('hard')} if (hard or p.get('hard')) else {})))
    p['sh'] -= sh
    if phan < 1:
        p['part'] = True
    return p['sh'] <= 0


LY_DO_CAM = 'Đèn Cam — hạ 1/3'


def hoan_tac_ha_cam(P, C, ses):
    """BO LUAT DEN CAM (anh Son 30/09/2026): den tam tinh khong chac co trong phien -> khong the
    ha 1/3 trong phien -> luat bi go khoi PROD. Khi use_orange_cut tat, moi lan "Den Cam — ha 1/3"
    con nam trong so ma VI THE VAN MO duoc HOAN TAC: tra so co ve vi the, tru lai dung so tien da
    thu (= gia von + lai da chot), xoa dong lai da chot, bo co part. Chay mot lan (dong da xoa thi
    lan sau khong con gi). Vi the da dong het thi khong dung toi (ghi canh bao). Tra ve nhat ky."""
    if C.get('use_orange_cut'):
        return []
    nk, giu = [], []
    for c in P.get('closed') or []:
        if c.get('reason') != LY_DO_CAM:
            giu.append(c); continue
        p = next((q for q in P['open'] if q['sym'] == c['sym'] and q['entry'] == c['entry']), None)
        if not p:
            giu.append(c)
            nk.append(f"CẢNH BÁO: {c['sym']} (mua {c['entry']}) đã hạ 1/3 ngày {c['exit']} nhưng vị thế đã đóng hết — giữ nguyên lịch sử")
            continue
        thu = c['sh'] * cost_px(p, C) + c['pnl_vnd']
        P['cash'] -= thu
        p['sh'] += int(c['sh']); p['part'] = False
        nk.append(f"HOÀN TÁC hạ 1/3 {c['sym']} ngày {c['exit']} (luật Đèn Cam đã bỏ 30/09): trả {c['sh']:,} cp về vị thế "
                  f"→ {p['sh']:,} cp; bỏ lãi đã chốt {c['pnl_vnd']/1e6:+.2f} tr; trừ tiền {thu/1e6:,.2f} tr")
    if nk:
        P['closed'] = giu
        mv = sum(q['sh'] * (q.get('last_val') or (q.get('last') or 0) * 1000 or q['entry_px']) for q in P['open'])
        P['nav'] = round(P['cash'] + mv)
        P['log'].insert(0, dict(date=ses, items=nk))
        P['stats'] = tinh_stats(P, ses)
        print('\n'.join(nk))
    return nk


def tinh_stats(P, ses):
    tong_ = P['closed']
    thang = [c for c in tong_ if c['pnl_pct'] > 0]
    return dict(
        n_open=len(P['open']), n_closed=len(tong_),
        winrate=round(100 * len(thang) / len(tong_), 1) if tong_ else None,
        total_return=round((P['nav'] / NAV0 - 1) * 100, 2),
        best=max((c['pnl_pct'] for c in tong_), default=None),
        worst=min((c['pnl_pct'] for c in tong_), default=None),
        since=min([p['entry'] for p in P['open']] + [c['entry'] for c in P['closed']] or [ses]))


def main():
    if not os.path.exists('thresholds.json'):
        sys.exit('HONG: chua co thresholds.json — ban dung toi chua dang')
    T = json.load(open('thresholds.json', encoding='utf-8'))
    C = cfg(T)
    # Phien = phien ma ban dung toi vua chot (thresholds.asof), khong phai live.json.
    ses = T.get('asof')
    if not ses:
        print('chua co phien nao — khong lam gi')
        return
    now = gio_vn()
    hom_nay = now.date().isoformat()
    # Chi vao so tren du lieu CUOI PHIEN (loi 2: truoc day chot o lan chay dau tien sau
    # 14h50, lenh MUA den luc 15h40 khong bao gio duoc vao).
    chot = (ses < hom_nay) or (now.hour + now.minute / 60 >= 15.5)
    if not chot:
        print(f'phien {ses} chua dong cua — chua vao so')
        return
    P = nap()
    # DUNG LAI SO MOT LAN (24/09/2026): so cu mo tu 15/09 bang lop quet live cu — bo
    # sot BVH 14/09 (lech nen) va vao sai PVP 22/09 (Dieu kien 9 = 1,381). Dung lai
    # tu 11/09 bang CHINH cac lenh cua bo may (signals_recent) de so ghi tien trung
    # bo may tu dau. Giu ban cu trong `so_cu` de doi chieu, khong xoa dau vet.
    if not P.get('dung_lai_2409') and T.get('light_by_date'):
        cu = {k: P.get(k) for k in ('open', 'closed', 'log', 'cash', 'nav', 'session_done')}
        P = rong()
        P['so_cu'] = cu
        P['dung_lai_2409'] = True
        P['session_done'] = '2026-09-11'
        if '2026-09-14' not in (T.get('light_by_date') or {}):
            print('CANH BAO: cua so light_by_date khong con 14/09 — dung lai so se thieu BVH')
        P['log'] = [dict(date=ses, items=['DỰNG LẠI SỔ: sổ cũ (15–23/09) do lớp quét live cũ ghi — bỏ sót BVH 14/09, '
                                          'vào sai PVP 22/09 (Điều kiện 9 = 1,381 < 1,40). Sổ mới vào đúng các lệnh của '
                                          'bộ máy từ 14/09, vốn 1 tỷ. Bản cũ lưu trong "so_cu".'])]
    _hoan_tac = hoan_tac_ha_cam(P, C, ses)
    if P.get('session_done') == ses and not os.environ.get('LAM_LAI'):
        # PHIEN DA VAO SO — nhung neu cau hinh PROD vua doi (hash khac) hoac vi the thieu
        # truong cua luat thoat dang chay thi phai NANG CAP TRANG THAI, khong duoc im lang
        # tra ve (loi 26/09/2026: deploy TOP110+S1 xong, so van mang hash cu 89c720ebf701,
        # BVH thieu profit_floor/sellable/action).
        luu = False
        if can_nang_cap(P, T):
            nang_cap(P, T, C, ses, now)
            luu = True
        elif _hoan_tac:
            P['checks'] = doi_soat(P, C, T.get('cfg') or {})
            luu = True
        # LENH HARD bam SAU khi phien da vao so (vd 23h, cuoi tuan): bo may da dung lai va khop
        # lenh o dung phien cua no -> so ghi tien vao so ngay bay gio, vi the mua moi duoc cham soc
        # tu ngay mua toi phien da chot (cung vong _cham).
        _cho = hard_cho(P, T)
        if _cho:
            _lights = dict(T.get('light_by_date') or {}); _lights[ses] = T.get('light')
            _nk, _CA = [], {}
            _moi = ap_hard_tre(P, T, C, _cho, '9999-12-31', _lights, _nk, _CA, ses)
            if _moi:
                _ids = {id(q) for q in _moi}
                P['open'] = [q for q in P['open'] if id(q) not in _ids] + _cham(P, C, ses, T.get('light'), _nk, _CA, ses, _moi)
            mv = sum(p['sh'] * (p.get('last_val') or (p.get('last') or 0) * 1000 or p['entry_px']) for p in P['open'])
            P['nav'] = round(P['cash'] + mv)
            P['open'].sort(key=lambda p: p['entry'])
            if _nk:
                P['log'].insert(0, dict(date=ses, items=_nk))
                P['log'].sort(key=lambda x: x['date'], reverse=True)
                print('\n'.join('  ' + x for x in _nk))
            P['checks'] = doi_soat(P, C, T.get('cfg') or {})
            P['stats'] = tinh_stats(P, ses)
            luu = True
        if luu:
            json.dump(P, open(FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        else:
            print(f'phien {ses} da vao so roi')
        kiem_sau(P, T)
        return
    P['version'] = 2; P['book_id'] = BOOK_ID; P['nav_source'] = 'portfolio.json'

    # Den thi truong CUA CHINH PHIEN (engine2 dung den tinh bang dong cua phien do).
    # thresholds.json cua phien nay chi co sau ban dung toi — nen so ghi tien chay
    # trong daily.yml cua repo rieng, SAU khi dang thresholds (loi 3: den tre 1 phien).
    if not T or T.get('asof') != ses:
        print(f"thresholds.json cua phien {ses} chua co (asof={T.get('asof')}) — doi ban dung toi")
        return
    light = T.get('light')
    if light not in ('XANH', 'VANG', 'CAM', 'DO'):
        print('khong co den thi truong hop le — khong vao so'); return
    syms_th = T.get('syms', {})
    from live_scan import loai_so_tay
    loai = set(loai_so_tay())
    if os.path.exists('loai.txt'):
        for line in open('loai.txt', encoding='utf-8'):
            t = line.split('#')[0].strip().upper()
            if t.isalnum() and 3 <= len(t) <= 10:
                loai.add(t)
    nhat_ky = []

    # ---------- CAC PHIEN CHUA XU LY (theo dung thu tu) ----------
    lights = dict(T.get('light_by_date') or {}); lights[ses] = light
    sig_by = {}
    for h in (T.get('signals_recent') or []) + (T.get('signals_today') or []):
        sig_by.setdefault(h.get('date'), {})[h['sym']] = h
    done = P.get('session_done')
    cho = sorted(d for d in lights if (not done or d > done) and d <= ses)
    if done and done < ses and T.get('light_by_date') is None:
        nhat_ky.append(f"CẢNH BÁO: sổ dừng ở {done}; bản dựng không có lịch sử đèn/tín hiệu — chỉ xử lý {ses}")
    CACHE = {}
    # Lo qua nhieu phien (ngoai cua so light_by_date) -> KHONG im lang
    if done and cho and T.get('light_by_date'):
        truoc = min(T['light_by_date'])
        if done < truoc:
            nhat_ky.append(f"CẢNH BÁO: sổ dừng ở {done}, bản dựng chỉ còn lịch sử từ {truoc} — "
                           "các phiên ở giữa không xử lý được lệnh mua / hạ 1/3 / nhồi")
    theo_phien = []
    _hard = hard_cho(P, T)
    for d in (cho or [ses]):
        nk = []
        mot_phien(P, T, C, d, lights.get(d), list(sig_by.get(d, {}).values()), loai, syms_th,
                  nk, CACHE, ses, hard=_hard, lights=lights)
        if nk:
            theo_phien.append((d, nk))


    # ---------- 4. CHOT SO + DOI SOAT ----------
    mv = sum(p['sh'] * (p.get('last_val') or (p.get('last') or 0) * 1000 or p['entry_px']) for p in P['open'])
    P['nav'] = round(P['cash'] + mv)
    P['session_done'] = ses
    P['updated'] = now.isoformat(timespec='seconds')
    P['light'] = light
    P['prod_config_hash'] = T.get('prod_config_hash')
    P['open'].sort(key=lambda p: p['entry'])
    P['closed'] = P['closed'][:400]
    if nhat_ky:
        P['log'].insert(0, dict(date=ses, items=nhat_ky))
    for d, nk in theo_phien:          # moi viec ghi dung ngay phien cua no
        P['log'].insert(0, dict(date=d, items=nk))
    P['log'].sort(key=lambda x: x['date'], reverse=True)
    P['log'] = P['log'][:120]
    P['checks'] = doi_soat(P, C, T.get('cfg') or {})
    P['stats'] = tinh_stats(P, ses)
    json.dump(P, open(FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    kiem_sau(P, T)
    print(f"so lenh · phien {ses} · den {light} · NAV {P['nav']/1e9:.4f} ty "
          f"({P['stats']['total_return']:+.2f}%) · {len(P['open'])} ma dang cam · doi soat "
          f"{'DAT' if P['checks']['ok'] else 'TRUOT'}")
    for x in nhat_ky:
        print('  ' + x)


# ---------------------------------------------------------------------------
# LENH HARD cua anh Son (28/10/2026) — so ghi tien LAM THEO bo may.
# Nguon DUY NHAT: thresholds.json['hard']['fills'] (engine2 da xu ly: phien, gia, khop/tu choi).
# Chi lenh `ok` cua bo may moi vao so; moi lenh vao so DUNG MOT LAN (P['hard_done']).
# Co lenh tinh bang allocator.py cua chinh so nay (cung luat voi engine2): % NAV anh nhap, chan boi
# tran moi ma / tong von / nganh / tien mat / so ma toi da. Ban: phan anh chon, lam tron lo 100 cp,
# con duoi 100 cp thi ban het.
# ---------------------------------------------------------------------------
def hard_cho(P, T):
    xong = set(P.get('hard_done') or [])
    return [f for f in ((T.get('hard') or {}).get('fills') or [])
            if f.get('ok') and f.get('id') and f['id'] not in xong]


def _nen_ngay(sym, ngay, CACHE, ASOF):
    """(AdjClose, PriceClose) cua phien `ngay`; tai them nen neu cache chua co."""
    b = CACHE.get(sym)
    if not b or not any(x[0] == ngay for x in b):
        frm = (dt.date.fromisoformat(ngay) - dt.timedelta(days=75)).isoformat()
        b2 = bars(sym, frm, ASOF)
        if b2:
            gop = {x[0]: x for x in (b or [])}
            gop.update({x[0]: x for x in b2})
            CACHE[sym] = sorted(gop.values())
            b = CACHE[sym]
    for x in (b or []):
        if x[0] == ngay:
            return x[1], x[2]
    return None, None


def ap_hard(P, T, C, f, light_d, nhat_ky, CACHE, ASOF, cung_phien):
    n0 = len(nhat_ky)
    try:
        return _ap_hard(P, T, C, f, light_d, nhat_ky, CACHE, ASOF, cung_phien)
    finally:
        if not cung_phien:
            for k in range(n0, len(nhat_ky)):
                nhat_ky[k] = f"[lệnh phiên {f['phien'][8:10]}/{f['phien'][5:7]}, vào sổ trễ] " + nhat_ky[k]


def _ap_hard(P, T, C, f, light_d, nhat_ky, CACHE, ASOF, cung_phien):
    """Vao so MOT lenh Hard da khop o bo may. cung_phien=True: goi sau buoc 1 cua chinh phien do
    (vi the moi phai co trang thai cua ra ngay). False: vao so tre — vi the mua moi se duoc
    vong cham soc (_cham) chay tu ngay mua. Tra ve vi the mua moi (neu co) de cham soc."""
    cfgT = T.get('cfg') or {}
    sym = f['sym']; d = f['phien']; px = float(f['gia']) * 1000
    P.setdefault('hard_done', []).append(f['id'])
    gia = lambda q: q.get('last_val') or (q.get('last') or 0) * 1000 or q['entry_px']
    p = next((q for q in P['open'] if q['sym'] == sym and q.get('sh', 0) > 0), None)
    if f['loai'] == 'ban':
        if p is None:
            # 30/10/2026 (ca ORS 29/10): bo may cho Hard Sell THANG lenh thoat cua bot cung phien. So ghi tien
            # co the da dong vi the bang lenh bot o phien do (lenh tay bam sau ATC, vao so tre) -> sua lenh ban
            # do thanh Hard Sell dung gia anh dien; phan anh khong ban (25/50%) giu gia bot.
            c = next((x for x in P['closed'] if x['sym'] == sym and x.get('exit') == d and not x.get('hard')), None)
            if c is None:
                nhat_ky.append(f"HARD BÁN {sym} — sổ ghi tiến không cầm mã này, bỏ qua (bộ máy đã khớp)")
                return None
            phan = float(f.get('phan') or 1.0)
            sh_h = c['sh'] if phan >= 1 else int(c['sh'] * phan // 100 * 100)
            if c['sh'] - sh_h < 100:
                sh_h = c['sh']
            fee = C['fee_sell']; old = float(c['exit_px']) * 1000
            von_1 = (c['sh'] * old * (1 - fee) - c['pnl_vnd']) / c['sh']      # gia von 1 cp (gom phi mua)
            P['cash'] += sh_h * (px - old) * (1 - fee)
            bot_ly_do = c.get('reason')
            def _ban(rec, n, gia_ban):
                thu = n * gia_ban * (1 - fee); von = n * von_1
                rec.update(sh=n, exit_px=round(gia_ban / 1000, 2), pnl_vnd=round(thu - von),
                           pnl_pct=round((thu / von - 1) * 100, 2) if von else None)
            if sh_h < c['sh']:
                con = dict(c); _ban(con, c['sh'] - sh_h, old)
                con['pct_pos'] = round(100 * con['sh'] / c['sh_before'], 1) if c.get('sh_before') else None
                P['closed'].insert(P['closed'].index(c) + 1, con)
            _pn = c.get('pct_nav')
            _ban(c, sh_h, px)
            c.update(reason='Hard Sell — anh Sơn bán chủ động (thay lệnh bot cùng phiên: ' + str(bot_ly_do) + ')',
                     hard='ban', hard_id=f['id'], bot_reason=bot_ly_do, bot_exit_px=round(old / 1000, 2))
            if sh_h < (c.get('sh_before') or sh_h) and _pn is not None and c.get('sh_before'):
                c['pct_nav'] = round(_pn * sh_h / (sh_h + (c.get('sh_before') - sh_h)), 2)
            # dòng nhật ký cũ của lệnh bot (đã bị thay) -> bỏ, không thì trang vẫn hiện lãi theo giá bot
            for _lg in P.get('log') or []:
                if _lg.get('date') == d:
                    _lg['items'] = [x for x in (_lg.get('items') or []) if not str(x).startswith(f"BÁN {sym} ")]
            P['log'] = [_lg for _lg in (P.get('log') or []) if _lg.get('items')]
            nhat_ky.append(f"HARD BÁN {sym} {px/1000:.2f} — thay lệnh bot cùng phiên {d} ({bot_ly_do}, "
                           f"{old/1000:.2f}); {sh_h:,} cp, lãi/lỗ sau phí {c['pnl_pct']:+.2f}%")
            return None
        adj_d, raw_d = _nen_ngay(sym, d, CACHE, ASOF)
        if not adj_d or not raw_d:
            nhat_ky.append(f"CẢNH BÁO: HARD BÁN {sym} phiên {d} — không tải được nến ngày đó, bỏ qua")
            return None
        k_adj = p.get('k_adj')
        if not k_adj:
            nhat_ky.append(f"CẢNH BÁO: HARD BÁN {sym} — vị thế chưa có k_adj (chưa chăm sóc phiên nào), bỏ qua")
            return None
        phan = float(f.get('phan') or 1.0)
        if phan < 1 and p['sh'] - int(p['sh'] * phan // 100 * 100) < 100:
            phan = 1.0                                      # phan con lai duoi 100 cp -> ban het
        if phan < 1 and int(p['sh'] * phan // 100 * 100) < 100:
            nhat_ky.append(f"HARD BÁN {sym} — không đủ 1 lô để bán {phan*100:.0f}%, bỏ qua")
            return None
        het = dong_vi_the(P, p, 'Hard Sell — anh Sơn bán chủ động', d, px * adj_d / raw_d, px, k_adj, C,
                          phan, hard='ban')
        _c = P['closed'][0]
        nhat_ky.append(f"HARD BÁN {sym} {px/1000:.2f} — {_c['pct_pos']:.0f}% vị thế = {_c['sh']:,} cp ≈ "
                       f"{_c['pct_nav']:.1f}% NAV (lãi/lỗ sau phí {_c['pnl_pct']:+.2f}%)")
        if het:
            P['open'] = [q for q in P['open'] if q.get('sh', 0) > 0]
        return None
    # ---- mua ----
    inv = sum(q['sh'] * gia(q) for q in P['open']); nav = P['cash'] + inv
    nganh = (p.get('sector') if p else None) or f.get('sector') or ((T.get('syms') or {}).get(sym) or {}).get('sector') or 'Khác'
    if p is None and len([q for q in P['open'] if q.get('sh', 0) > 0]) >= int(cfgT.get('max_pos_n', 12)):
        nhat_ky.append(f"HARD MUA {sym} — sổ ghi tiến đủ số mã tối đa, bỏ qua (bộ máy đã khớp)")
        return None
    sec = sum(q['sh'] * gia(q) for q in P['open'] if (q.get('sector') or 'Khác') == nganh)
    muon = nav * float(f.get('pct_nav') or 0) / 100
    room, why = AL.addon_capacity(nav, P['cash'], inv, sec, (p['sh'] * gia(p) if p else 0.0), cfg=cfgT)
    c_px = px * (1 + C['fee_buy'])
    sh = AL.lots(min(muon, room), c_px)
    if sh < 100:
        nhat_ky.append(f"HARD MUA {sym} — không đủ 1 lô sau khi áp {AL.REASON_VI.get(why, why)}, bỏ qua")
        return None
    chi = sh * c_px
    if p is not None:
        # mua them: quy co phieu mua hom nay ve don vi "co phieu goc" cua vi the (nhu lenh nhoi)
        adj_d, raw_d = _nen_ngay(sym, d, CACHE, ASOF)
        k = p.get('k_adj')
        v_goc = (adj_d / k) if (adj_d and k) else None        # gia tri 1 co phieu goc phien d
        add_u = int(round(sh * raw_d / v_goc)) if (v_goc and raw_d) else sh
        P['cash'] -= chi
        p['cost_px'] = (cost_px(p, C) * p['sh'] + chi) / (p['sh'] + add_u)
        p['sh'] = p['sh'] + add_u
        p['cost'] = round(p['cost_px'] * p['sh'])
        p.setdefault('hard', 'them')
        p['xp'] = ty_trong(P, sym, nganh, d, gia)
        _x = p['xp']
        nhat_ky.append(f"HARD MUA THÊM {sym} {px/1000:.2f} × {sh:,} cp ({chi/nav*100:.1f}% NAV) — sau mua mã "
                       f"{_x['pos_pct']:.1f}% NAV · ngành {_x['sector_pct']:.1f}% · tổng {_x['total_pct']:.1f}%")
        return None
    P['cash'] -= chi
    q = dict(book_id=BOOK_ID, position_source='hard', nav_source='portfolio.json', hard='mua',
             sym=sym, name=((T.get('syms') or {}).get(sym) or {}).get('name', ''), sector=nganh,
             entry=d, entry_px=px, cost_px=c_px, sh=sh, cost=round(chi),
             peak=0.0, b10=0, b20=0, part=False, pyr=False, held=0,
             light=light_d, score=None, ordimb=None, probe_fail=False, cond9=None,
             ordimb_min=C.get('ordimb_min', 1.4), prod_config_hash=T.get('prod_config_hash'),
             size_theo=round(muon / nav * 100, 2) if nav else None, size_reasons=([] if muon <= room else [why]),
             hard_id=f['id'], last=round(px / 1000, 2), last_day=d, pnl=0.0)
    P['open'].append(q)
    q['x0'] = ty_trong(P, sym, nganh, d, gia)
    if cung_phien:
        q.update(ER.status(C, px / c_px - 1, 0.0, 0, probe_fail=False, light_today=light_d, light_entry=light_d))
        q['earliest_sell'] = f"T+{int(C.get('sell_from', 2) or 2)}"
    _x = q['x0']
    nhat_ky.append(f"HARD MUA {sym} {px/1000:.2f} × {sh:,} cp ({chi/nav*100:.1f}% NAV · ngành {_x['sector_pct']:.1f}% · "
                   f"tổng cổ phiếu {_x['total_pct']:.1f}% NAV · anh Sơn nhập {float(f.get('pct_nav') or 0):.1f}%)")
    return None if cung_phien else q


def ap_hard_tre(P, T, C, cho, truoc, lights, nhat_ky, CACHE, ASOF):
    """Lenh Hard cua cac phien < `truoc` chua vao so (vd bam sau khi trang da dung xong phien do):
    vao so ngay bay gio, theo dung thu tu phien/lan bam. Tra ve cac vi the MUA MOI — nguoi goi dua
    chung qua _cham (cham soc tu ngay mua toi phien dang xu ly)."""
    moi = []
    for f in [x for x in cho if x['phien'] < truoc and x['id'] not in set(P.get('hard_done') or [])]:
        q = ap_hard(P, T, C, f, lights.get(f['phien']) or T.get('light'), nhat_ky, CACHE, ASOF, cung_phien=False)
        if q is not None:
            moi.append(q)
    return moi


def _door(p):
    """Vi the mo bang CUA V (R50, 11/11/2026) mang door='V' -> exit_rules them tran thoi gian v_hold_cap.
    Chi truyen khi co, de vi the thuong goi exit_rules dung nhu cu."""
    return {'door': p['door']} if p.get('door') else {}


def _cham(P, C, ses, light, nhat_ky, CACHE, ASOF, mo):
    """CHAM SOC cac vi the `mo` toi het phien `ses` (luat thoat exit_rules.decide, xu ly tang dan
    tu last_done). Tra ve cac vi the con giu. Tach khoi mot_phien ngay 28/10/2026 de lenh Hard
    vao so tre (sau khi phien da chot) cung di qua DUNG mot vong cham soc nay."""
    need = [p for p in mo if p['sym'] not in CACHE]
    if need:
        frm = (min(dt.date.fromisoformat(p['entry']) for p in need) - dt.timedelta(days=75)).isoformat()
        with ThreadPoolExecutor(max_workers=6) as ex:
            CACHE.update(zip([p['sym'] for p in need], ex.map(lambda p: bars(p['sym'], frm, ASOF), need)))
    # chi dung nen TOI phien dang xu ly (xu ly bu nhieu phien bi lo theo dung thu tu)
    hist = {p['sym']: [x for x in (CACHE.get(p['sym']) or []) if x[0] <= ses] for p in mo}

    con_lai = []
    for p in mo:
        p.setdefault('book_id', BOOK_ID); p.setdefault('position_source', 'live_scan')
        p.setdefault('nav_source', 'portfolio.json')
        if 'cond9' not in p:     # vi the mo truoc 27/09: suy tu OrdImb da ghi luc mua
            p['cond9'] = ('CHUA_CO' if p.get('ordimb') is None else
                          ('TRUOT' if (p.get('probe_fail') or p['ordimb'] < C.get('ordimb_min', 1.4)) else 'DAT'))
            p.setdefault('ordimb_min', C.get('ordimb_min', 1.4))
        if 'cost_px' not in p:
            p['cost_px'] = cost_px(p, C)
        b = hist.get(p['sym']) or []
        if not b:
            print(f"  ! {p['sym']}: khong tai duoc nen, giu nguyen")
            con_lai.append(p)
            continue
        ngays = [x[0] for x in b]; adj = [x[1] for x in b]; raw = [x[2] for x in b]; ahi = [x[3] for x in b]
        try:
            i0 = ngays.index(p['entry'])
        except ValueError:
            i0 = max(0, len([d for d in ngays if d < p['entry']]) - 1)
        # quy doi gia von THO sang thang gia DIEU CHINH hien tai
        k_adj = adj[i0] / raw[i0] if raw[i0] else 1.0
        epx_adj = p['cost_px'] * k_adj           # = engine2 epx (gom phi mua)
        if p.get('void') and (len(ngays) - 1 - i0) < int(C.get('sell_from', 2) or 2):
            # chua toi phien ban duoc dau tien — huy o phien ban duoc dau tien
            p.update(held=len(ngays) - 1 - i0, last=round(raw[-1] / 1000, 2),
                     last_val=round(adj[-1] / k_adj, 2), k_adj=round(k_adj, 6), last_day=ngays[-1])
            con_lai.append(p)
            continue
        if p.get('void'):
            dong_vi_the(P, p, p['void'], ngays[-1], adj[-1], raw[-1], k_adj, C)
            p['void_done'] = True
            nhat_ky.append(f"HUỶ {p['sym']} — {p['void']}")
            continue
        # XU LY TANG DAN (audit 24/09, loi 1): chi xet cac phien CHUA xu ly. Chay lai tu
        # ngay mua bang gia von / so co HIEN TAI (sau khi nhoi) tung ban lai o qua khu
        # mot vi the dang lai (-46 tr trong kich ban kiem thu). Nay mang peak/b10/b20
        # sang tu lan truoc, dung nhu engine2 cap nhat tung phien mot.
        ld = p.get('last_done')
        if ld and ld in ngays:
            start = ngays.index(ld) + 1
            peak = float(p.get('peak') or 0.0); b10 = int(p.get('b10') or 0); b20 = int(p.get('b20') or 0)
        else:
            start = i0; peak = 0.0; b10 = 0; b20 = 0
        da_dong = False
        for i in range(start, len(ngays)):
            px = adj[i]
            held = i - i0
            gain = px / epx_adj - 1
            peak = max(peak, gain)
            mF = ma(adj, C['trail_fast'], i); mS = ma(adj, C['trail_ma'], i)
            b10 = b10 + 1 if (mF is not None and px < mF) else 0
            b20 = b20 + 1 if (mS is not None and px < mS) else 0
            p.update(peak=peak, b10=b10, b20=b20, held=held,
                     last=round(raw[i] / 1000, 2), last_adj=round(px / 1000, 4), last_day=ngays[i],
                     last_val=round(px / k_adj, 2), k_adj=round(k_adj, 6),
                     pnl=round((px * (1 - C['fee_sell']) / epx_adj - 1) * 100, 2),
                     last_done=ngays[i])
            # MOT DINH NGHIA DUY NHAT: exit_rules.decide (= engine2, cung thu tu uu tien). Truoc
            # T+sell_from khong ban gi ca (tra ve rule=None, pending = luat dang cham).
            dq = ER.decide(C, gain, peak, held, probe_fail=bool(p.get('probe_fail')), b10=b10, b20=b20,
                           light_today=(light if ngays[i] == ses else None), light_entry=p.get('light'),
                           part=bool(p.get('part')), **_door(p))
            r, phan = dq['rule'], dq['phan']
            if r:
                p['_floor'] = dq['floor']
                het = dong_vi_the(P, p, r, ngays[i], px, raw[i], k_adj, C, phan)
                _c = P['closed'][0]
                nhat_ky.append(f"BÁN {p['sym']} {raw[i]/1000:.2f} — {_c['pct_pos']:.0f}% vị thế = {_c['sh']:,} cp ≈ "
                               f"{_c['pct_nav']:.1f}% NAV (lãi/lỗ sau phí {_c['pnl_pct']:+.2f}%) — {r}")
                if het:
                    da_dong = True
                    break
        if not da_dong and p.get('sh', 0) > 0:
            p['_hi10'] = max(ahi[max(0, len(ahi) - 10):]) if ahi else None
            p['_gain'] = adj[-1] / epx_adj - 1
            # TRANG THAI CUA RA sau phien (S1): dinh lai luu BEN VUNG trong `peak` (mang sang
            # lan chay sau qua last_done), san dang bat, ban duoc chua, luat dang cham.
            _h = len(ngays) - 1 - i0; _sf = int(C.get('sell_from', 2) or 2)
            p.update(ER.status(C, p['_gain'], float(p.get('peak') or 0.0), _h,
                               probe_fail=bool(p.get('probe_fail')), b10=int(p.get('b10') or 0),
                               b20=int(p.get('b20') or 0), light_today=(light if ngays[-1] == ses else None),
                               light_entry=p.get('light'), part=bool(p.get('part')), **_door(p)))
            p['earliest_sell'] = ngays[i0 + _sf] if i0 + _sf < len(ngays) else f"T+{_sf}"
            p['cost_basis'] = 'cost_px = gia khop x (1 + phi mua); gain = AdjClose / (cost_px x k_adj) - 1'
            # 30 gia dong cua dieu chinh gan nhat: de lop quet trong phien tinh MA10/MA30 voi gia hom nay
            p['tail_adj'] = [round(x, 2) for x in adj[-30:]]
            con_lai.append(p)
    return con_lai


def mot_phien(P, T, C, ses, light, signals, loai, syms_th, nhat_ky, CACHE, ASOF, hard=None, lights=None):
    """Xu ly MOT phien: huy lenh sai luat, thoat lenh (tang dan), vao lenh bo may,
    nhoi lenh. Goi lan luot cho moi phien chua xu ly (audit 24/09, loi D3: truoc day
    bo lo mot dem la mat lenh mua va lan ha 1/3 cua phien do)."""
    # ---------- 0. HUY LENH SAI LUAT (mot lan) ----------
    for p in P['open']:
        k = (p['sym'], p['entry'])
        if k in VOID and p.get('sh', 0) > 0 and not p.get('void_done'):
            p['void'] = VOID[k]

    # ---------- 0b. LENH HARD CUA PHIEN TRUOC CHUA VAO SO (vao tre) ----------
    if hard:
        ap_hard_tre(P, T, C, hard, ses, lights or {}, nhat_ky, CACHE, ASOF)
    # MA DANG CAM KHONG MUA THEM (ca PAN 15/12/2026): lenh mua dat TRUOC ATC, lenh ban khop ATC -> ma con cam luc dau phien
    # thi ca phien khong mua, du buoc 1 duoi day vua ban het. Cung luat voi engine2 (cfg cam_dau_phien).
    cam_dau = {p['sym'] for p in P['open'] if p.get('sh', 0) > 0} if C.get('cam_dau_phien') else set()
    # ---------- 1. CHAM SOC CAC VI THE DANG MO ----------
    P['open'] = _cham(P, C, ses, light, nhat_ky, CACHE, ASOF, [p for p in P['open'] if p.get('sh', 0) > 0])

    # ---------- 1b. LENH HARD CUA CHINH PHIEN NAY ----------
    # Dung thu tu engine2: sau cua ra cua bot (gia dong cua), truoc lenh mua theo tin hieu.
    for f in (hard or []):
        if f['phien'] == ses and f['id'] not in set(P.get('hard_done') or []):
            ap_hard(P, T, C, f, light, nhat_ky, CACHE, ASOF, cung_phien=True)

    def gia(p):
        return p.get('last_val') or (p.get('last') or 0) * 1000 or p['entry_px']

    def tong():
        return sum(p['sh'] * gia(p) for p in P['open'])

    # ---------- 2. LENH MUA CUA BO MAY TRONG PHIEN NAY -> VAO SO ----------
    # Nguon DUY NHAT: thresholds.json['signals_today'] = cac lenh engine2 THUC SU mua
    # o phien `ses` (du dieu kien PROD, ke ca Dieu kien 9 da lap du tu nguon chinh
    # thuc). Khong con doc muc MUA cua live.json — lop do de keu chuong trong phien,
    # con so ghi tien phai la ban sao cua bo may (audit 24/09).
    dang_cam = {p['sym'] for p in P['open']}
    muon_mua = []
    for h in (signals or []):
        if h.get('date') != ses:
            continue
        la_v = h.get('door') == 'V'      # CUA V: mua thang, khong qua lenh do / DK9
        dat9 = (h.get('ordimb') or 0) >= C.get('ordimb_min', 1.4)
        if C.get('use_ordimb', True) and not dat9 and C.get('stage1') is None and not la_v:
            nhat_ky.append(f"TỪ CHỐI {h['sym']} — Điều kiện 9 không đạt ({h.get('ordimb')})")
            continue
        if h['sym'] in cam_dau and h['sym'] not in dang_cam:
            nhat_ky.append(f"BỎ QUA {h['sym']} — đầu phiên còn cầm mã này, không mua thêm (lô cũ bán ATC cùng phiên)")
            continue
        if h['sym'] in dang_cam or h['sym'] in loai:
            continue
        muon_mua.append(dict(h, price=float(h['price']) / 1000,
                             # R48 chot 14:25: ma chot ma dong cua rot DK1-8 -> lenh do truot nhu engine2 (oi_ok=False)
                             _probe_fail=bool((not la_v) and C.get('stage1') is not None and C.get('use_ordimb', True)
                                              and (not dat9 or h.get('dat_dk18_dong_cua') is False))))
    # thu tu uu tien = DUNG thu tu bo may da xep (signals_today.uu_tien, engine2.rank_rows theo
    # cfg.rank_mode — PROD 'score_volr' tu 22/10/2026). Ban thresholds cu chua co uu_tien -> lui ve
    # allocator.xep_uu_tien (cung cong thuc), roi diem giam dan.
    # CUA V dung SAU cua chinh (engine2: cua chinh luon duoc dung tien truoc), giu thu tu bo may da ghi.
    mua_v = [h for h in muon_mua if h.get('door') == 'V']
    muon_mua = [h for h in muon_mua if h.get('door') != 'V']
    if all(h.get('uu_tien') is not None for h in muon_mua):
        muon_mua.sort(key=lambda h: (h['uu_tien'], h['sym']))
    else:
        _thu = {x['sym']: x['uu_tien'] for x in AL.xep_uu_tien(muon_mua, C)}
        muon_mua.sort(key=lambda h: (_thu[h['sym']], h['sym']))
    muon_mua += mua_v

    for h in muon_mua:
        px = float(h['price']) * 1000
        if px <= 0:
            continue
        # TOI DA N LENH DO TREO (cfg.max_unconf; PROD max 1 tu 03/10/2026, max 2 tu 23/10/2026 — R31) — cung dinh nghia engine2 stage 1/3:
        # lenh mua trong phien nay (chua co DK9 luc ATC) + lenh da truot DK9 chua ban (buoc 1 da
        # ban cac lenh toi T+3, nen probe_fail con trong so = con treo).
        la_v = h.get('door') == 'V'
        # Hard Buy cung phien KHONG phai lenh do (engine2: stage 0) — truoc 01/01/2027 bi dem nham, so bo lo lenh bot mua hom do.
        n_treo = sum(1 for p in P['open'] if (p.get('entry') == ses and p.get('door') != 'V' and p.get('position_source') != 'hard')
                     or p.get('probe_fail'))
        if not la_v and AL.unconf_blocked(n_treo, C):
            nhat_ky.append(f"BỎ QUA {h['sym']} — {AL.REASON_VI.get('max_unconf')} "
                           f"({n_treo} lệnh treo, tối đa {C.get('max_unconf')})")
            continue
        th = syms_th.get(h['sym'], {})
        sp = dict(rmul=h.get('rmul', 1.0), base=h.get('base'))
        nganh = h.get('sector') or th.get('sector') or 'Khác'
        # DOI NGUA (PROD tu phien 10/11/2026, anh Son chot 08/11, R49b): bo may da ban het ma lai thap
        # nhat de nhuong von cho lenh nay (signals_today.ban_doi) -> so ban DUNG ma do, gia dong cua phien.
        _bd = h.get('ban_doi')
        if _bd and _bd.get('sym'):
            q_ = next((x for x in P['open'] if x['sym'] == _bd['sym'] and x.get('sh', 0) > 0), None)
            if q_ is None:
                nhat_ky.append(f"CẢNH BÁO: ĐỔI NGỰA {_bd['sym']} → {h['sym']} — sổ không còn cầm {_bd['sym']}, bỏ qua bán")
            else:
                adj_d, raw_d = _nen_ngay(_bd['sym'], ses, CACHE, ASOF)
                if adj_d and raw_d and q_.get('k_adj'):
                    _px = float(_bd.get('px') or raw_d)
                    dong_vi_the(P, q_, 'Đổi ngựa — nhường vốn cho ' + h['sym'], ses,
                                _px * adj_d / raw_d, _px, q_['k_adj'], C)
                    _c = P['closed'][0]
                    nhat_ky.append(f"ĐỔI NGỰA: BÁN {_bd['sym']} {_px/1000:.2f} — {_c['sh']:,} cp, lãi/lỗ sau phí "
                                   f"{_c['pnl_pct']:+.2f}% → nhường vốn cho {h['sym']}")
                    P['open'] = [x for x in P['open'] if x.get('sh', 0) > 0]
                else:
                    nhat_ky.append(f"CẢNH BÁO: ĐỔI NGỰA {_bd['sym']} — không tải được nến / thiếu k_adj, bỏ qua bán")
        inv = tong(); nav = P['cash'] + inv
        sec = sum(p['sh'] * gia(p) for p in P['open'] if (p.get('sector') or 'Khác') == nganh)
        _cfgT = T.get('cfg') or {}
        if la_v:
            # co rieng cua cua V: v_size x NAV, khong nhan den, khong 'lenh thu 3' — van qua moi tran cua allocator
            A = AL.entry_target(nav, P['cash'], inv, sec, 0, None, risk_mul=sp.get('rmul', 1.0), base_rng=None,
                                cfg=dict(_cfgT, base_size=float(_cfgT.get('v_size') or C.get('v_size') or 0.15),
                                         nth_mul=None, max_pos_n=10 ** 9), light_mul=1.0)
        else:
            # so ma dang cam KHONG tinh vi the cua V (engine2 _npos) -> he so 'lenh thu 3' dung nhu bo may
            A = AL.entry_target(nav, P['cash'], inv, sec, sum(1 for p in P['open'] if p.get('door') != 'V'), light,
                                risk_mul=sp.get('rmul', 1.0), base_rng=sp.get('base'), cfg=_cfgT)
        if not A['ok']:
            nhat_ky.append(f"BỎ QUA {h['sym']} — {AL.REASON_VI.get(A['binding'], A['binding'])}")
            continue
        c_px = px * (1 + C['fee_buy'])
        sh = AL.lots(A['actual'], c_px)
        if sh < 100:
            nhat_ky.append(f"BỎ QUA {h['sym']} — không đủ 1 lô")
            continue
        chi = sh * c_px
        P['cash'] -= chi
        P['open'].append(dict(
            book_id=BOOK_ID, position_source='engine_signal', nav_source='portfolio.json',
            sym=h['sym'], name=h.get('name') or th.get('name', ''), sector=nganh,
            entry=ses, entry_px=px, cost_px=c_px, sh=sh, cost=round(chi),
            # cua V khong nhoi (pyr=True chan lop kim tu thap, nhu engine2)
            peak=0.0, b10=0, b20=0, part=False, pyr=bool(la_v), held=0,
            light=light, score=h.get('score'), ordimb=h.get('ordimb'),
            probe_fail=h.get('_probe_fail', False),
            # DK9 tu so toi ngay mua: DAT / TRUOT / CHUA_CO (27/09/2026 — cot DK9 o Danh muc); cua V: khong ap dung
            cond9=('CUA_V' if la_v else
                   ('CHUA_CO' if h.get('ordimb') is None else ('DAT' if h['ordimb'] >= C.get('ordimb_min', 1.4) else 'TRUOT'))),
            **({'door': 'V', 'v_low': h.get('v_low'), 'v_up': h.get('v_up')} if la_v else {}),
            ordimb_min=C.get('ordimb_min', 1.4),
            prod_config_hash=T.get('prod_config_hash'),
            size_theo=round(A['theoretical'] / nav * 100, 2), size_reasons=A['reasons'],
            last=round(px / 1000, 2), last_day=ses, pnl=0.0))
        P['open'][-1]['x0'] = ty_trong(P, h['sym'], nganh, ses, gia)
        # vi the vua mua cung phai co trang thai cua ra (T+0: chua ban duoc)
        P['open'][-1].update(ER.status(C, px / c_px - 1, 0.0, 0, probe_fail=bool(h.get('_probe_fail')),
                                       light_today=light, light_entry=light, **_door(P['open'][-1])))
        P['open'][-1]['earliest_sell'] = f"T+{int(C.get('sell_from', 2) or 2)}"
        if h.get('_probe_fail'):
            nhat_ky.append(f"MUA DÒ {h['sym']} " + (f"lúc chốt {int(C.get('chot_phut') or 1425) // 100:02d}:{int(C.get('chot_phut') or 1425) % 100:02d}" if h.get('chot') else "lúc ATC") +
                           (" — đóng cửa không còn đủ ĐK1–8" if h.get('dat_dk18_dong_cua') is False else "") +
                           f" — tối ĐK9 = {h.get('ordimb')} (cần ≥ {C.get('ordimb_min', 1.4)}): "
                           f"không xác nhận, bán ATC T+{int(C.get('sell_from', 2) or 2)}")
        _x = P['open'][-1]['x0']
        if la_v:
            nhat_ky.append(f"MUA {h['sym']} {px/1000:.2f} × {sh:,} cp — CỬA V (thủng nền rồi bật lại "
                           f"{(h.get('v_up') or 0)*100:.0f}% từ đáy {h.get('v_low')}) · {chi/nav*100:.1f}% NAV · "
                           f"ngành {_x['sector_pct']:.1f}% · tổng cổ phiếu {_x['total_pct']:.1f}% NAV · "
                           f"lý thuyết {A['theoretical']/nav*100:.1f}% · mua thẳng, không qua lệnh dò")
        else:
            nhat_ky.append(f"MUA {h['sym']} {px/1000:.2f} × {sh:,} cp ({chi/nav*100:.1f}% NAV · ngành {_x['sector_pct']:.1f}% · "
                           f"tổng cổ phiếu {_x['total_pct']:.1f}% NAV · "
                           f"lý thuyết {A['theoretical']/nav*100:.1f}% · đèn {TEN_DEN.get(light, light)} · "
                           f"OrdImb {h.get('ordimb')})")

    # ---------- 3. KIM TU THAP (engine2 lop 9, qua allocator) ----------
    if C.get('use_pyramid') and light == 'XANH':
        for p in P['open']:
            if p.get('pyr') or p['entry'] == ses or p.get('probe_fail'):
                continue
            held = p.get('held', 0); g = p.get('_gain')
            lastp = gia(p); hi10 = p.get('_hi10')
            if not (4 <= held <= 7) or g is None or g < 0.10 or not hi10:
                continue
            if (p.get('last_adj') or 0) * 1000 < 0.999 * hi10:      # gan dinh 10 phien
                continue
            inv = tong(); nav = P['cash'] + inv
            sec = sum(q['sh'] * gia(q) for q in P['open'] if q.get('sector') == p.get('sector'))
            if (T.get('cfg') or {}).get('pyr_caps'):
                room, why = AL.addon_capacity(nav, P['cash'], inv, sec, p['sh'] * lastp, cfg=T.get('cfg') or {})
            else:
                # = engine2 PROD (pyr_caps=False): lenh nhoi chi xet tran moi ma + tien mat
                _mp = (T.get('cfg') or {}).get('max_pos', 0.5)
                room, why = min((nav * _mp - p['sh'] * lastp, 'max_pos'), (P['cash'], 'cash'), key=lambda t: t[0])
                room = max(0.0, room)
            raw_now = (p.get('last') or 0) * 1000
            c2 = raw_now * (1 + C['fee_buy'])
            cur_sh = p['sh'] * lastp / raw_now if raw_now else p['sh']   # so co HIEN TAI (sau chia tach)
            add = int(cur_sh * 0.5 // 100 * 100)
            if (T.get('cfg') or {}).get('pyr_caps'):
                add = min(add, AL.lots(room, c2))
            elif (p['sh'] * lastp + add * raw_now > nav * (T.get('cfg') or {}).get('max_pos', 0.5)
                  or add * c2 > P['cash']):   # = engine2: tran moi ma tinh KHONG phi, tien mat CO phi
                continue
            if add < 100 or raw_now <= 0:
                continue
            # quy doi co phieu mua hom nay sang don vi "co phieu goc" cua vi the
            k = p.get('k_adj') or 1.0
            add_u = int(round(add * raw_now / lastp)) if lastp else add
            p['cost_px'] = (p['cost_px'] * p['sh'] + c2 * add) / (p['sh'] + add_u)
            P['cash'] -= add * c2; p['sh'] = p['sh'] + add_u; p['pyr'] = True
            p['cost'] = round(p['cost_px'] * p['sh'])
            p['xp'] = ty_trong(P, p['sym'], p.get('sector'), ses, gia)
            _x = p['xp']
            nhat_ky.append(f"NHỒI {p['sym']} +{add:,} cp @ {raw_now/1000:.2f} — sau nhồi mã {_x['pos_pct']:.1f}% NAV · "
                           f"ngành {_x['sector_pct']:.1f}% NAV · tổng {_x['total_pct']:.1f}% NAV "
                           f"(giới hạn: {AL.REASON_VI.get(why, why)})")
    for p in P['open']:
        p.pop('_hi10', None); p.pop('_gain', None)


# Truong bat buoc tren moi vi the dang mo = cac truong exit_rules.status xuat ra.
TRUONG_BAT_BUOC = ('peak_gain', 'gain', 'profit_lock_active', 'profit_floor', 'sellable',
                   'pending_exit', 'action')


def thieu_truong(P):
    return [(p.get('sym'), k) for p in P.get('open') or [] if p.get('sh', 0) > 0
            for k in TRUONG_BAT_BUOC if k not in p]


def can_nang_cap(P, T):
    return (P.get('prod_config_hash') != T.get('prod_config_hash')) or bool(thieu_truong(P))


def ty_trong(P, sym, nganh, ngay, gia):
    """Ty trong SAU khi khop, tren NAV cung phien: ma / nganh / tong co phieu (%)."""
    inv = sum(q['sh'] * gia(q) for q in P['open'])
    nav = P['cash'] + inv
    me = sum(q['sh'] * gia(q) for q in P['open'] if q['sym'] == sym)
    se = sum(q['sh'] * gia(q) for q in P['open'] if (q.get('sector') or 'Khác') == (nganh or 'Khác'))
    f = lambda v: round(100 * v / nav, 2) if nav > 0 else None
    return dict(date=ngay, pos_pct=f(me), sector_pct=f(se), total_pct=f(inv), nav=round(nav))


def nang_cap(P, T, C, ses, now):
    """NANG CAP TRANG THAI khi prod_config_hash doi (hoac thieu truong):
    KHONG mua/ban lai, KHONG sua lich su. Voi moi vi the dang mo: tai lai nen tu ngay
    mua toi `ses`, tinh lai peak / b10 / b20 / held theo dung quy uoc gia cua so,
    roi gan trang thai cua ra theo luat MOI (exit_rules.status). Neu luat moi le ra
    da ban o mot phien truoc -> ghi CANH BAO vao nhat ky (khong tu ban lui ngay)."""
    cu = P.get('prod_config_hash'); moi = T.get('prod_config_hash')
    light = T.get('light'); nk = []
    for p in P['open']:
        if p.get('sh', 0) <= 0:
            continue
        frm = (dt.date.fromisoformat(p['entry']) - dt.timedelta(days=75)).isoformat()
        b = [x for x in bars(p['sym'], frm, ses) if x[0] <= ses]
        if not b or p['entry'] > b[-1][0]:
            sys.exit(f"HONG: nang cap so — khong tai duoc nen {p['sym']}, khong the gan trang thai luat moi")
        ngays = [x[0] for x in b]; adj = [x[1] for x in b]; raw = [x[2] for x in b]
        i0 = ngays.index(p['entry']) if p['entry'] in ngays else max(0, len([d for d in ngays if d < p['entry']]) - 1)
        k_adj = adj[i0] / raw[i0] if raw[i0] else 1.0
        epx_adj = cost_px(p, C) * k_adj
        peak = 0.0; b10 = b20 = 0; som = None
        _sf = int(C.get('sell_from', 2) or 2)
        for i in range(i0, len(ngays)):
            px = adj[i]; held = i - i0; gain = px / epx_adj - 1; peak = max(peak, gain)
            mF = ma(adj, C['trail_fast'], i); mS = ma(adj, C['trail_ma'], i)
            b10 = b10 + 1 if (mF is not None and px < mF) else 0
            b20 = b20 + 1 if (mS is not None and px < mS) else 0
            if i < len(ngays) - 1 and som is None:
                dq = ER.decide(C, gain, peak, held, probe_fail=bool(p.get('probe_fail')), b10=b10, b20=b20,
                               light_today=None, light_entry=p.get('light'), part=bool(p.get('part')), **_door(p))
                if dq['rule']:
                    som = (ngays[i], dq['rule'])
        if abs(peak - float(p.get('peak') or 0)) > 0.001:
            nk.append(f"NÂNG CẤP {p['sym']}: đỉnh lãi tính lại {peak*100:+.2f}% (sổ cũ ghi {float(p.get('peak') or 0)*100:+.2f}%)")
        gain = adj[-1] / epx_adj - 1; held = len(ngays) - 1 - i0
        p.update(peak=peak, b10=b10, b20=b20, held=held, last=round(raw[-1] / 1000, 2),
                 last_adj=round(adj[-1] / 1000, 4), last_val=round(adj[-1] / k_adj, 2), k_adj=round(k_adj, 6),
                 last_day=ngays[-1], last_done=ngays[-1],
                 pnl=round((adj[-1] * (1 - C['fee_sell']) / epx_adj - 1) * 100, 2))
        p.update(ER.status(C, gain, peak, held, probe_fail=bool(p.get('probe_fail')), b10=b10, b20=b20,
                           light_today=(light if ngays[-1] == ses else None), light_entry=p.get('light'),
                           part=bool(p.get('part')), **_door(p)))
        p['earliest_sell'] = ngays[i0 + _sf] if i0 + _sf < len(ngays) else f"T+{_sf}"
        p['cost_basis'] = 'cost_px = gia khop x (1 + phi mua); gain = AdjClose / (cost_px x k_adj) - 1'
        p['tail_adj'] = [round(x, 2) for x in adj[-30:]]
        p['cfg_hash_state'] = moi          # hash cua luat dang gan trang thai (prod_config_hash = hash luc mua)
        if som:
            nk.append(f"CẢNH BÁO {p['sym']}: luật mới lẽ ra đã bán phiên {som[0]} ({som[1]}) — "
                      "sổ KHÔNG bán lùi ngày; xử lý ở phiên kế tiếp theo đúng luật")
        nk.append(f"NÂNG CẤP {p['sym']}: đỉnh {p['peak_gain']:+.2f}% · hiện {p['gain']:+.2f}% · sàn "
                  f"{'—' if p['profit_floor'] is None else ('%+.2f%%' % p['profit_floor'])} · {p['action']}")
    P['prod_config_hash'] = moi
    P.setdefault('migrations', []).insert(0, dict(at=now.isoformat(timespec='seconds'), session=ses,
                                                  from_hash=cu, to_hash=moi,
                                                  n_open=len([p for p in P['open'] if p.get('sh', 0) > 0])))
    P['log'].insert(0, dict(date=ses, items=[f"NÂNG CẤP TRẠNG THÁI SỔ: cấu hình {cu} → {moi} "
                                             "(không mua/bán lại, không sửa lịch sử)"] + nk))
    P['log'].sort(key=lambda x: x['date'], reverse=True)
    # 08/11/2026: nang cap DANH DAU LAI gia vi the (last_val) -> NAV phai tinh lai theo dung gia do,
    # neu khong bat bien NAV = tien mat + gia tri thi truong truot (lan doi cau hinh R49, VND).
    _gv = lambda p: p.get('last_val') or (p.get('last') or 0) * 1000 or p['entry_px']
    P['nav'] = round(P['cash'] + sum(p['sh'] * _gv(p) for p in P['open']))
    P['checks'] = doi_soat(P, C, T.get('cfg') or {})
    for x in P['log'][0]['items']:
        print('  ' + x)


def kiem_sau(P, T):
    """CHOT CUNG sau moi lan chay: so phai cung hash voi thresholds.json, moi vi the
    dang mo du truong cua luat thoat dang chay, doi soat DAT. Truot -> thoat ma 1,
    workflow dung, khong dang."""
    loi = []
    if P.get('prod_config_hash') != T.get('prod_config_hash'):
        loi.append(f"hash so {P.get('prod_config_hash')} != thresholds {T.get('prod_config_hash')}")
    t = thieu_truong(P)
    if t:
        loi.append(f"vi the thieu truong: {t[:6]}")
    if not (P.get('checks') or {}).get('ok'):
        loi.append(f"doi soat truot: {P.get('checks')}")
    if loi:
        sys.exit('HONG so ghi tien: ' + ' | '.join(loi))
    print(f"kiem so: DAT (hash {P.get('prod_config_hash')}, {len(P.get('open') or [])} vi the du truong)")


def doi_soat(P, C, cfg=None):
    """Bat bien ke toan + gioi han von cua so (moi lan chay):
      NAV = tien mat + gia tri thi truong; NAV - NAV0 = lai/lo da chot + chua chot
      tien mat >= 0
      TAI THOI DIEM VAO LENH / NHOI (anh chup x0 / xp): ma <= max_pos, tong <= max_total,
      nganh <= sector_cap cho lenh MOI. Lenh NHOI: PROD pyr_caps=False -> chi ma + tien mat
      (dung luat engine2) — nganh vuot 30% khi nhoi duoc LIET KE ro, khong an.
      Khong con dung sai x1,25 cho max_pos. Ty trong hien tai (troi theo gia) chi de xem."""
    cfg = cfg or {}
    mp = float(cfg.get('max_pos', 0.5)); mt = float(cfg.get('max_total', 1.0)); sc = float(cfg.get('sector_cap', 0.3))
    TOL = 0.5   # diem %: lam tron lo 100 cp + phi mua
    g = lambda p: p.get('last_val') or (p.get('last') or 0) * 1000 or p['entry_px']
    mv = sum(p['sh'] * g(p) for p in P['open'])
    real = sum(c.get('pnl_vnd', 0) for c in P['closed'])
    unreal = sum(p['sh'] * g(p) - p['sh'] * cost_px(p, C) for p in P['open'])
    nav = P['cash'] + mv
    gap = (nav - P['nav0']) - (real + unreal)
    vao = [(p['sym'], p['x0']) for p in P['open'] if p.get('x0')]
    nhoi = [(p['sym'], p['xp']) for p in P['open'] if p.get('xp')]
    cu = [p for p in P['open'] if not p.get('x0')]      # vi the truoc 26/09 chua co anh chup
    out = dict(nav_identity=abs(nav - P['nav']) < 1.0,
               pnl_reconcile_gap_vnd=round(gap),
               cash_nonneg=P['cash'] >= -1.0,
               # lenh moi: ma / tong / nganh luc vao; vi the cu: gia von tren NAV hien tai
               max_pos_ok=(all(x['pos_pct'] <= 100 * mp + TOL for _, x in vao + nhoi)
                           and all(p['sh'] * cost_px(p, C) <= mp * nav + 1 for p in cu)),
               max_total_ok=all(x['total_pct'] <= 100 * mt + TOL for _, x in vao + nhoi),
               sector_cap_ok=all(x['sector_pct'] <= 100 * sc + TOL for _, x in vao))
    if cfg.get('pyr_caps'):
        out['sector_cap_ok'] = out['sector_cap_ok'] and all(x['sector_pct'] <= 100 * sc + TOL for _, x in nhoi)
    out['pyr_sector_over'] = [dict(sym=s, **x) for s, x in nhoi if x['sector_pct'] > 100 * sc + TOL]
    sec = {}
    for p in P['open']:
        sec[p.get('sector') or 'Khác'] = sec.get(p.get('sector') or 'Khác', 0) + p['sh'] * g(p)
    out['now'] = dict(max_pos_pct=round(100 * max([p['sh'] * g(p) for p in P['open']] or [0]) / nav, 2) if nav else None,
                      max_sector_pct=round(100 * max(sec.values() or [0]) / nav, 2) if nav else None,
                      total_pct=round(100 * mv / nav, 2) if nav else None)
    # Lich su truoc ban va 23/09 ghi pnl_vnd thieu phi mua -> chenh lech lich su,
    # khong phai loi moi: chi coi la TRUOT neu lech > 0,1% NAV.
    out['pnl_reconcile_ok'] = abs(gap) <= 0.001 * P['nav0']
    out['ok'] = all(v for k, v in out.items() if isinstance(v, bool))
    return out


if __name__ == '__main__':
    main()
