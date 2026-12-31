# -*- coding: utf-8 -*-
"""R65 (01/01/2027) — loi tim duoc khi doi chieu chuong that voi bo may 50 vong:
  * ngay giao dich khong huong quyen: gia tut dung bang phan quyen -> khong duoc bao cat lo / nguong ban nham;
  * ngay le: dem phien T+3, 'phien ke tiep', 'du lieu cu' khong duoc tinh ngay nghi;
  * NAV va tien dung gia HOM NAY; tien ban ATC hom nay dung duoc cho lenh nhoi (= bo may), tien da danh cho lenh mua thi khong;
  * main() chay tron voi dong nhac ban co 'mua' (tung vo vi ten bien trung ten ham).
Chay: python -m unittest tests/test_ngay_quyen_le_tien.py -v"""
import copy, datetime as dt, json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_live_xsec as X  # noqa: E402

CF = dict(sell_from=3, hs_from=3, stop=-.07, hard_stop=-.10, use_hard_stop=True, mo_by=3, mo_need=.01, t_valve=4, valve_min=0.0, big_win=.2, conf=2,
          trail_fast=10, trail_ma=30, profit_lock=[[.08, .02], [.12, .06], [.15, .08]], fee_sell=.0025, fee_buy=.0015, max_pos=.5, chot_phut=1410)


def dong(ses, gia, tc, cu, **k):
    return dict(dict(Date=ses + 'T00:00:00', PriceClose=gia, PriceBasic=tc, PriceHigh=gia, PriceLow=gia, AdjClose=gia, AdjHigh=gia, AdjLow=gia, _gia_prev=cu, _tl_prev=1.0), **k)


class R65(X.LiveXsec):
    A, S = '2026-11-09', '2026-11-10'

    def so(self, **k):
        p = dict(sym='VPI', entry='2026-10-23', sh=1000, entry_px=54917.6, cost_px=55000.0, last=62.0, last_val=62000.0, last_done=self.A, held=11, peak=.14, gain=12.7,
                 b10=0, b20=0, tail_adj=[60000.0] * 30, k_adj=1.0, door=None, probe_fail=False, part=False, light='XANH')
        p.update(k); return dict(nav=2e8, cash=138e6, open=[p])

    def bo(self):
        return dict(asof=self.A, syms={'VPI': dict(exch='HOSE', spec=dict(ref=62000.0))}, light='XANH', nhoi=dict(bat=True, gia={'VPI': dict(h9=62500.0)}),
                    cua_v=dict(bat=True, ds=[dict(sym='VPI', can=66000.0, day=56000.0)]),
                    book=dict(nav=2e8, cash=138e6, positions=[dict(sym='VPI', value=62e6, held=11, ke_hoach=dict(sym='VPI', viec='NGUONG', nguong=58.3, gia_von=55.0, moc=dict(khoa_lai=58.3)))]))

    def test_ngay_chia_quyen_khong_bao_ban_nham(self):
        L, T, P = self.L, self.bo(), self.so()
        T0, P0 = copy.deepcopy(T), copy.deepcopy(P)
        r = {'VPI': dong(self.S, 56400.0, 56300.0, 62000.0)}        # -9,2% la phan quyen, thuc te gia tang nhe
        ses = self.S; now = dt.datetime(2026, 11, 10, 14, 20)
        cu = L.danh_gia_thoat(P, copy.deepcopy(r), CF, ses, now, 'XANH')[0]
        self.assertTrue(cu['exit_reason'])                          # cach cu: bao ban
        T2, P2, Q = L.quy_doi_quyen(T, P, r, ses)
        self.assertAlmostEqual(Q['VPI'], 56300 / 62000, 5)
        x = L.danh_gia_thoat(P2, r, CF, ses, now, 'XANH')[0]
        self.assertIsNone(x['exit_reason']); self.assertAlmostEqual(x['gain'], (56400 / 56300 * 62000 / 55000 - 1) * 100, 1)
        self.assertAlmostEqual(T2['book']['positions'][0]['ke_hoach']['nguong'], 58.3 * 56300 / 62000, 2)
        self.assertAlmostEqual(T2['nhoi']['gia']['VPI']['h9'], 62500 * 56300 / 62000, 0)
        self.assertAlmostEqual(T2['cua_v']['ds'][0]['can'], 66000 * 56300 / 62000, 0)
        self.assertEqual((T, P), (T0, P0))                          # khong sua ban goc
        # so he thong: khong con coi VPI la 'sap ban ATC'
        T2.update(_ses=ses, _gia=L.gia_hom_nay(r, ses), cfg=CF)
        self.assertEqual([p['sym'] for p in L.so_phien(T2)[0]], ['VPI'])

    def test_he_so_theo_san(self):
        f = self.L.he_so_quyen
        self.assertEqual(f(dong(self.S, 20000, 20000, 20000), 'HOSE'), 1.0)
        self.assertEqual(f(dong(self.S, 20000, 19500, 20000), 'UPCOM'), 1.0)               # UPCOM: tham chieu la gia binh quan, khong phai chia quyen
        self.assertAlmostEqual(f(dong(self.S, 20000, 19500, 20000, _tl_prev=.9), 'UPCOM'), .9)
        self.assertAlmostEqual(f(dong(self.S, 20000, 20000, 20000, _tl_prev=.95), 'HOSE'), .95)      # nguon quen sua gia tham chieu
        self.assertEqual(f({}, 'HOSE'), 1.0)

    def test_ngay_le(self):
        L = self.L
        self.assertEqual(L.phien_cong('2026-12-31', 1), '2027-01-04')
        self.assertEqual(L.phien_cong('2026-12-30', 3), '2027-01-05')
        self.assertEqual(L.SP.phien_ke('2027-02-03'), '2027-02-11')

    def test_nhoi_dung_tien_ban_va_gia_hom_nay(self):
        L = self.L; now = dt.datetime(2026, 11, 10, 14, 20); den = 'XANH'
        a = dict(sym='AAA', sh=1000, last=20.0, last_val=20000.0, last_done=self.A, held=4, gain=15.0, cost_px=17391.0, k_adj=1.0, pyr=False)
        b = dict(sym='BBB', sh=1000, last=30.0, last_val=30000.0, last_done=self.A, held=9, gain=-1.0, cost_px=30300.0, k_adj=1.0)
        P = dict(nav=52e6, cash=2e6, open=[a, b]); r = {'AAA': dong(self.S, 21000.0, 20000.0, 20000.0), 'BBB': dong(self.S, 29000.0, 30000.0, 30000.0)}
        T = dict(asof=self.A, nhoi=dict(bat=True, gia={'AAA': dict(h9=20500.0)}))
        self.assertAlmostEqual(L.nav_hom_nay(P, r, self.S)[0], 2e6 + 21e6 + 29e6)
        kq = lambda **k: L.nhoi_phien(dict(T, **k), dict(CF, max_pos=.7), P, self.S, now, r, set(), den)[1]['dat']
        self.assertEqual(kq(), [])                                              # chi co 2 trieu
        ban = L.phan_ban_nay([dict(sym='BBB', exit_reason='Van thời gian T+4', sellable=True, sell_pct_nav=100 * 29e6 / 52e6)], CF)
        self.assertEqual(kq(_ban_nay=ban), ['AAA'])                             # BBB ban ATC hom nay -> du tien
        self.assertEqual(kq(_ban_nay=ban, _mua_nay=.55), [])                    # tien do da danh cho lenh mua khac

    def test_main_chay_tron_voi_nhac_ban(self):
        json.dump(dict(session=X.ASOF, hits=[], alerted=dict(session=X.ASOF, syms=[]), nhac_ban=[dict(sym='ZZZ', mua='2026-09-24', ban='2026-09-29', ly_do='thử')]), open('live.json', 'w'))
        for gio in ((14, 5), (14, 20), (15, 30), (19, 0)):
            self.L.gio_vn = lambda g=gio: dt.datetime(2026, 9, 28, *g)
            out = self.scan({'S%02d' % i: i / 100 for i in range(100)})
            self.assertEqual([x['ban'] for x in out['nhac_ban'] if x['sym'] == 'ZZZ'], ['2026-09-29'])
            self.assertIn('quyen', out); self.assertIn('ban_nay', out)


for _t in [k for k in dir(X.LiveXsec) if k.startswith('test_')]:      # khong chay lai bai cua lop cha
    setattr(R65, _t, None)
if __name__ == '__main__':
    unittest.main()
