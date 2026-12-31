# -*- coding: utf-8 -*-
"""GIÁ TRONG PHIÊN DỰ PHÒNG cho bộ quét (24/12/2026). Nguồn chính vẫn là FireAnt.

FireAnt không trả lời, hoặc trả lời nhưng thiếu mã -> lấy bảng giá Vietcap (có ngày giao dịch), rồi VPS. Trả về ĐÚNG khuôn dòng
HistoricalQuotes nên phần xét điều kiện phía sau không đổi. Không có số lệnh đặt (Điều kiện 9): giống FireAnt trong phiên, buổi tối
nguồn khác lấp. VN-Index: DNSE hỏng -> VNDIRECT -> VPS, khối lượng quy về thang DNSE bằng phiên liền trước.
Mọi hàm ở đây hỏng thì trả None, không bao giờ đoán."""
import datetime as dt
import json
import os
import threading
import time

import requests

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0 Safari/537.36', 'Accept': 'application/json'}
VC = {**UA, 'Referer': 'https://trading.vietcap.com.vn/', 'Origin': 'https://trading.vietcap.com.vn', 'Content-Type': 'application/json'}
_khoa = threading.Lock()
_S = dict(chet=None, bang=None, nguon=None)


def _hom():
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7)).date().isoformat()


def fireant_chet():
    """Thử 3 mã lớn, mỗi mã 1 lần, chờ 8 giây. Hỏi một lần rồi nhớ: FireAnt treo mà cứ thử từng mã thì hết cả phiên."""
    with _khoa:
        if _S['chet'] is None and os.environ.get('NSI_BANG_NHANH') == '1':
            _S['chet'] = True           # R63: vừa có mã đủ điều kiện -> lấy cả bảng một lần (Vietcap / VPS, vài giây) để kêu chuông ngay
        if _S['chet'] is None:
            _S['chet'] = True
            h = _hom()
            fr = (dt.date.fromisoformat(h) - dt.timedelta(days=21)).isoformat()
            for s in ('FPT', 'HPG', 'VCB'):
                try:
                    r = requests.get('https://www.fireant.vn/api/Data/Companies/HistoricalQuotes', params=dict(symbol=s, startDate=fr, endDate=h),
                                     headers={**UA, 'Referer': 'https://fireant.vn/'}, timeout=8)
                    if r.status_code == 200 and r.json():
                        _S['chet'] = False
                        break
                except Exception:
                    pass
            if _S['chet']:
                print('!! FireAnt KHÔNG TRẢ LỜI -> bộ quét dùng bảng giá Vietcap / VPS')
        return _S['chet']


def _ma_can():
    """Mọi mã bộ quét có thể hỏi: rổ, cắt ngang RS/TOP-N, chỉ số chung, sổ đang cầm."""
    T = json.load(open('thresholds.json', encoding='utf-8'))
    m = set(T.get('syms') or {}) | set(((T.get('spec_u') or {}).get('xs')) or {}) | set(((T.get('regime_live') or {}).get('g1_syms')) or [])
    try:
        m |= {p['sym'] for p in json.load(open('portfolio.json', encoding='utf-8')).get('open') or []}
    except Exception:
        pass
    return sorted(m)


def _f(x):
    try:
        v = float(x)
        return v if v == v else 0.0
    except (TypeError, ValueError):
        return 0.0


def dong_vietcap(x):
    """Một mã của symbols/getList -> dòng khuôn HistoricalQuotes. Chưa khớp lệnh nào: giá = tham chiếu, khối lượng 0 —
    đúng như FireAnt ghi (đo 24/12/2026: 413 mã không khớp, 412 mã FireAnt có dòng kiểu này)."""
    L, M = x.get('listingInfo') or {}, x.get('matchPrice') or {}
    s, d, c, b, v = L.get('symbol'), str(L.get('tradingDate') or '')[:10], _f(M.get('matchPrice')), _f(L.get('refPrice')), _f(M.get('accumulatedVolume'))
    if not s or len(d) != 10 or not b:
        return None
    if not c or not v:
        c, v, M = b, 0.0, {}
    ave = _f(M.get('avgMatchPrice')) or c
    o, h, l = (_f(M.get(k)) or c for k in ('openPrice', 'highest', 'lowest'))
    sh = _f(L.get('listedShare'))
    return s, dict(Date=d + 'T00:00:00', Symbol=s, PriceOpen=o, PriceHigh=h, PriceLow=l, PriceClose=c, PriceBasic=b, PriceAverage=ave, Volume=v, TotalValue=v * ave,
                   AdjRatio=1.0, AdjOpen=o, AdjHigh=h, AdjLow=l, AdjClose=c, MarketCap=sh * c if sh else None,
                   BuyForeignQuantity=_f(M.get('foreignBuyVolume')), SellForeignQuantity=_f(M.get('foreignSellVolume')), _prev=None, _nguon='vietcap')


def dong_vps(x, ngay):
    c, b, v = _f(x.get('lastPrice')) * 1000, _f(x.get('r')) * 1000, _f(x.get('lot')) * 10
    if not x.get('sym') or not c or not b or not v:
        return None
    ave = _f(x.get('avePrice')) * 1000 or c
    o, h, l = (_f(x.get(k)) * 1000 or c for k in ('openPrice', 'highPrice', 'lowPrice'))
    return x['sym'], dict(Date=ngay + 'T00:00:00', Symbol=x['sym'], PriceOpen=o, PriceHigh=h, PriceLow=l, PriceClose=c, PriceBasic=b, PriceAverage=ave, Volume=v,
                          TotalValue=v * ave, AdjRatio=1.0, AdjOpen=o, AdjHigh=h, AdjLow=l, AdjClose=c, MarketCap=None, BuyForeignQuantity=_f(x.get('fBVol')) * 10,
                          SellForeignQuantity=_f(x.get('fSVolume')) * 10, _prev=None, _nguon='vps')


def _tai():
    ma, out, loi = _ma_can(), {}, None
    for k in range(0, len(ma), 50):
        for a in range(2):
            try:
                r = requests.post('https://trading.vietcap.com.vn/api/price/symbols/getList', json={'symbols': ma[k:k + 50]}, headers=VC, timeout=20)
                for x in r.json():
                    y = dong_vietcap(x)
                    if y:
                        out[y[0]] = y[1]
                break
            except Exception as e:
                loi = f'{type(e).__name__}: {str(e)[:80]}'
                time.sleep(1)
        if k == 100 and not out:
            break                       # ba lô đầu đều rỗng: Vietcap cũng hỏng
    n_vc = len(out)
    thieu = [s for s in ma if s not in out]
    # VPS không ghi ngày: chỉ dùng khi biết chắc hôm nay có phiên (Vietcap ghi ngày hôm nay, hoặc VN-Index đã có nến hôm nay)
    hom = _hom()
    co_phien = any(r['Date'][:10] == hom for r in out.values()) or (vni_chuoi() or [('',)])[-1][0] == hom
    if co_phien and len(thieu) > 0.05 * len(ma):
        for k in range(0, len(thieu), 100):
            try:
                for x in requests.get('https://bgapidatafeed.vps.com.vn/getliststockdata/' + ','.join(thieu[k:k + 100]), headers=UA, timeout=20).json():
                    y = dong_vps(x, hom)
                    if y:
                        out.setdefault(y[0], y[1])
            except Exception:
                pass
    # phiên liền trước: bộ quét đối chiếu với ngày của đặc tả đêm qua, thiếu là coi như không biết và không báo MUA
    lich = [d for d, _, _ in vni_chuoi() or []]
    for r in out.values():
        r['_prev'] = max((d for d in lich if d < r['Date'][:10]), default=None)
    print(f'bảng giá dự phòng: Vietcap {n_vc} + VPS {len(out) - n_vc} / {len(ma)} mã' + (f' · lỗi: {loi}' if loi else ''))
    _S['nguon'] = f'Vietcap {n_vc} mã' + (f' + VPS {len(out) - n_vc} mã' if len(out) > n_vc else '')
    return out


def dong(sym, tu=None, den=None):
    """Dòng phiên gần nhất của mã trong khoảng [tu, den], None nếu không có."""
    with _khoa:
        if _S['bang'] is None:
            try:
                _S['bang'] = _tai()
            except Exception as e:
                print('!! bảng giá dự phòng lỗi:', type(e).__name__, e); _S['bang'] = {}
    r = _S['bang'].get(sym)
    return dict(r) if r and (not tu or r['Date'][:10] >= tu) and (not den or r['Date'][:10] <= den) else None


def khong_co_phien(sym, ses):
    """True khi bảng giá nói rõ mã đã ngừng giao dịch (ngày giao dịch cuối cách phiên > 5 ngày) — khác với "không biết"."""
    r = dong(sym)
    return bool(r) and (dt.date.fromisoformat(ses) - dt.date.fromisoformat(r['Date'][:10])).days > 5


def vni_chuoi():
    """[(ngày, đóng cửa, khối lượng)] VN-Index từ VNDIRECT hoặc VPS."""
    to = int(time.time())
    for u in ('https://dchart-api.vndirect.com.vn/dchart/history?resolution=D', 'https://histdatafeed.vps.com.vn/tradingview/history?resolution=1D'):
        try:
            j = requests.get(f'{u}&symbol=VNINDEX&from={to - 20 * 86400}&to={to}', headers=UA, timeout=15).json()
            x = [(dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(), float(c), float(v)) for t, c, v in zip(j['t'], j['c'], j['v']) if c]
            if x:
                return x
        except Exception as e:
            print('VN-Index dự phòng', u.split('/')[2], type(e).__name__)
    return None


def vni(ses, phien_truoc, kl_truoc):
    """(giá, khối lượng thang DNSE) của VN-Index phiên `ses`, None nếu không quy được thang."""
    x = {d: (c, v) for d, c, v in vni_chuoi() or []}
    if ses not in x or phien_truoc not in x or not kl_truoc or not x[phien_truoc][1]:
        return None
    return x[ses][0], x[ses][1] * kl_truoc / x[phien_truoc][1]


def mo_ta():
    """Chữ ghi vào live.json: đang chạy bằng nguồn nào."""
    if _S['bang'] is None:
        return None
    return ('FireAnt KHÔNG TRẢ LỜI — đang dùng ' if _S['chet'] else 'FireAnt thiếu mã, bù bằng ') + str(_S['nguon'])
