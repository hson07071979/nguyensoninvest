# -*- coding: utf-8 -*-
"""Mọi lệnh chuông đã báo (ngoài mã chốt) đều có bản ghi cho bộ máy (30/12/2026)."""
import datetime as dt, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import live_scan as L
S = '2026-12-30'
def h(sym, **k): return dict(dict(sym=sym, mua_do=True, mua_do_du_phong=False, chot=None, uu_tien=1, khong_mua=None, price=14.2, volr=2.3, volr_proj_curve=None), **k)
class T(unittest.TestCase):
    def setUp(self): self.cu = os.getcwd(); self.d = tempfile.TemporaryDirectory(); os.chdir(self.d.name)
    def tearDown(self): os.chdir(self.cu); self.d.cleanup()
    def ghi(self, hs, bao, gio): return L.ghi_du_phong(hs, S, set(bao), dt.datetime(2026, 12, 30, *gio))
    def test_du_han_luc_1420(self):
        r = self.ghi([h('ORS')], ['D:ORS'], (14, 20)); self.assertEqual((r['sym'], r['gia']), ('ORS', 14200))
        self.ghi([h('ORS', price=15)], ['D:ORS'], (15, 30))
        self.assertEqual(L.doc_du_phong()[S]['gia'], 14200)      # chiều giá đổi vẫn giữ giá lúc báo
    def test_chieu_khong_doi_sang_ma_khac(self):
        self.ghi([h('ORS')], ['D:ORS'], (14, 20)); self.assertIsNone(self.ghi([h('VND')], ['D:ORS', 'D:VND'], (15, 30)))
        self.assertEqual(L.doc_du_phong()[S]['sym'], 'ORS')
    def test_so_1_bi_tran_nganh_thi_ghi_so_2(self):
        r = self.ghi([h('VND', khong_mua='sector'), h('ORS', uu_tien=2)], ['D:ORS'], (14, 20)); self.assertEqual(r['sym'], 'ORS')
    def test_khong_ghi(self):
        for x, b in ((h('A'), []), (h('A', chot=1409), ['D:A']), (h('A', khong_mua='cash'), ['D:A'])): self.assertIsNone(self.ghi([x], b, (14, 20)))
if __name__ == '__main__': unittest.main()
