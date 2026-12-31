# -*- coding: utf-8 -*-
"""R63 BAO NGAY KHI DU (anh Son chot 31/12/2026: "du dieu kien luc nao bao luc do")."""
import datetime as dt, json, os, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, 'tests'))
import live_scan as LS, signal_spec as SP
from test_chot_1425 import sp_mau, nen, CF as CF0
SES = '2027-01-05'
CF = dict(CF0, chot_phut=1410, ngay_tu='2027-01-04', ngay_kl=0.8, ngay_dp=4.0, ngay_hm=915)
gio = lambda h, m, s=0: dt.datetime(2027, 1, 5, h, m, s)
# TB20 = 7tr; tham chieu 11.950, tran 12.750, muc can +5,6% ~ 12.650. 10:00 da khop 22% phien -> can 28tr x 0,22 ~ 6,2tr
DU = nen(SES, [(915, 12100, 1e6), (950, 12650, 3e6), (1000, 12700, 3.0e6)])
HUT_DP = nen(SES, [(915, 12100, 1e6), (1000, 12700, 4.8e6)])         # 0,83x nhung du phong 3,8x
TRAN = nen(SES, [(915, 12100, 1e6), (1000, 12750, 9e6)])             # nhay thang len tran
ROT = nen(SES, [(915, 12100, 1e6), (1000, 12700, 9e6), (1003, 12200, 1e5)])


def dong(px=12700): return dict(PriceHigh=12750, PriceBasic=11950, PriceClose=px, AdjClose=px)


class Nen(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd(); os.chdir(tempfile.mkdtemp()); self.sent = []; self.bars = {}
        self._g = {k: getattr(LS, k) for k in ('nen_phut_vietcap', 'gio_vn', 'kenh_co', 'gui_tin', 'co_lenh', 'khong_vao_vi', 'quotes_snapshot', 'DA_THU_F')}
        LS.nen_phut_vietcap = lambda s, countback=420: self.bars.get(s, {})
        LS.kenh_co = lambda: True; LS.gui_tin = lambda t, **k: (self.sent.append(t) or True)
        LS.co_lenh = lambda *a, **k: (8.4, 8.4, [], 100e6, 1.0e9); LS.khong_vao_vi = lambda *a, **k: None
        self.T = dict(asof='2027-01-04', cfg=CF, book=dict(positions=[]))

    def tearDown(self):
        os.chdir(self.old)
        for k, v in self._g.items(): setattr(LS, k, v)

    def xet(self, now, cf=CF, ses=SES, **syms):
        S = {s: dict(spec=sp_mau(), **(v or {})) for s, v in syms.items()}
        return LS.bao_ngay_phien(cf, S, {s: dong() for s in S}, ses, ses, now, True)


class Luat(Nen):
    def test_du_thi_bao(self):
        self.bars = dict(AAA=DU); r = self.xet(gio(10, 1), AAA=None)
        self.assertEqual([(x['sym'], x['phut'], x['gia'], x['tran']) for x in r], [('AAA', 1000, 12700.0, False)])
        self.assertGreaterEqual(r[0]['du_phong'], 4.0)

    def test_khong_du(self):
        for b in (HUT_DP, TRAN, ROT): self.bars = dict(AAA=b); self.assertEqual(self.xet(gio(10, 4), AAA=None), [])

    def test_ngoai_gio_chua_hieu_luc_dang_cam(self):
        self.bars = dict(AAA=DU)
        self.assertEqual(self.xet(gio(9, 14), AAA=None), []); self.assertEqual(self.xet(gio(14, 10), AAA=None), [])
        self.assertEqual(self.xet(gio(10, 1), cf=dict(CF, ngay_tu='2027-02-01'), AAA=None), [])
        self.assertEqual(self.xet(gio(10, 1), cf=dict(CF, ngay_tu=None), AAA=None), [])
        self.assertEqual(self.xet(gio(10, 1), AAA=dict(dang_cam=True)), [])

    def test_ma_du_truoc_dung_truoc(self):
        som = nen(SES, [(915, 12100, 1e6), (955, 12700, 7e6)]); self.bars = dict(AAA=DU, BBB=som)
        self.assertEqual([x['sym'] for x in self.xet(gio(10, 1), AAA=None, BBB=None)], ['BBB', 'AAA'])

    def test_duong_kl_giong_live(self):
        self.assertEqual(list(SP.KL_TRONG_NGAY), LS.VOL_CURVE)
        for h, m in ((9, 20), (10, 7), (11, 29), (13, 40), (14, 9)): self.assertAlmostEqual(SP.phan_kl(h * 100 + m), LS.clock_frac(gio(h, m)), 9)

    def test_gia_tran(self):
        self.assertEqual([SP.gia_tran(11950, 'HOSE'), SP.gia_tran(10000, 'HNX'), SP.gia_tran(68000, 'HOSE')], [12750, 11000, 72700])


class Chuong(Nen):
    def h(self, sym, ngay=None, **k):
        d = dict(sym=sym, score=70, volr=1.0, level='SAP_DU', prod_ok=False, mua_do=True, dang_cam=False, price=12.7, pct=6.28, mua_do_du_phong=False)
        if ngay: d.update(ngay=ngay, ngay_gia=12700.0, ngay_volr=1.0, ngay_dp=4.5, ngay_tran=False)
        d.update(k); return d

    def chay(self, hits, now, cu=(), truoc=()):
        LS.gio_vn = lambda: now; gh = LS.ngay_da_bao(SES)
        LS.danh_dau_max_unconf(hits, self.T, SES, 3, truoc=([gh['sym']] if gh else []) + list(truoc), khoa=(gh or {}).get('sym'))
        k = LS.gui_telegram(hits, SES, set(cu), SES, 'VANG', 0.3, self.T) or []
        LS.ghi_du_phong(hits, SES, set(cu) | set(k), now); return set(cu) | set(k)

    def test_ca_phien(self):
        # 10:01 AAA du -> bao ngay + ghi so; ZZZ chi du phong thuong, chua toi 14:10 -> im
        cu = self.chay([self.h('AAA', 1000), self.h('ZZZ', cho_chot=1410)], gio(10, 1), truoc=['AAA'])
        self.assertEqual(len(self.sent), 1); self.assertIn('MUA DÒ NGAY', self.sent[0]); self.assertIn('đủ lúc *10:00*', self.sent[0]); self.assertNotIn('*ZZZ*', self.sent[0])
        r = LS.ngay_da_bao(SES); self.assertEqual((r['sym'], r['gia'], r['phut']), ('AAA', 12700, 1000)); self.assertIn('D:AAA', cu)
        # quet lai: khong bao trung
        cu = self.chay([self.h('AAA', 1000)], gio(10, 8), cu); self.assertEqual(len(self.sent), 1)
        # 14:11 BBB chot voi diem cao hon -> KHONG doi uu tien, chi bao het luot
        cu = self.chay([self.h('AAA', 1000), self.h('BBB', score=95, volr=3.0, chot=1409, chot_gia=20.0)], gio(14, 11), cu, truoc=['BBB'])
        self.assertFalse([x for x in self.sent if 'ĐỔI ƯU TIÊN' in x]); self.assertIn('HẾT LƯỢT', self.sent[-1]); self.assertEqual(LS.ngay_da_bao(SES)['sym'], 'AAA')
        # nhip thieu gia cua AAA -> CCC van het luot
        n = len(self.sent); h = [self.h('CCC', chot=1409, chot_gia=20.0)]; self.chay(h, gio(14, 20), cu); self.assertEqual(h[0]['khong_mua'], 'max_unconf')
        self.assertFalse([x for x in self.sent[n:] if 'CHỐT MUA DÒ' in x])

    def test_khong_ai_bao_ngay_thi_nhu_cu(self):
        self.chay([self.h('BBB', chot=1409, chot_gia=20.0)], gio(14, 11), truoc=['BBB']); self.assertIn('CHỐT MUA DÒ 14:10', self.sent[0]); self.assertIsNone(LS.ngay_da_bao(SES))

    def test_dang_co_lenh_do_treo(self):
        self.T['book'] = dict(positions=[dict(sym='OLD', held=0, probe=True, probe_fail=True, stage=3)])
        h = [self.h('AAA', 1000)]; self.chay(h, gio(10, 1), truoc=['AAA'])
        if h[0].get('khong_mua'): self.assertIsNone(LS.ngay_da_bao(SES)); self.assertNotIn('MUA DÒ NGAY', self.sent[0])


class QuetNhanh(Nen):
    def test_goi_mot_lan(self):
        LS.gio_vn = lambda: gio(10, 1); LS.DA_THU_F = os.path.join(os.getcwd(), 'da.json'); self.bars = dict(AAA=DU)
        LS.quotes_snapshot = lambda s, chunk=40: {'AAA': dict(dong(), Date=SES + 'T10:01:00')}
        json.dump(dict(asof='2027-01-04', cfg=CF, syms=dict(AAA=dict(exch='HOSE', spec=sp_mau()))), open('thresholds.json', 'w'))
        self.assertEqual([LS.nhanh(), LS.nhanh()], [10, 0])
        json.dump({SES: dict(sym='AAA', kieu='ngay')}, open('du_phong.json', 'w')); os.remove(LS.DA_THU_F); self.assertEqual(LS.nhanh(), 0)


if __name__ == '__main__': unittest.main()
