# -*- coding: utf-8 -*-
"""MÃ ĐANG CẦM KHÔNG MUA THÊM (anh Sơn 31/12/2026, ca PAN 15/12/2026): lô cũ bán ATC, lệnh mua đặt trước ATC -> mã còn cầm
lúc đầu phiên thì cả phiên không mua. Sổ thực tế (portfolio.py) + chuông tối (live_scan.py) cùng luật với bộ máy.
Run: python3 -m unittest tests/test_dang_cam.py -v"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_s1 as S1T   # noqa: E402
D, E0 = S1T.DAYS, S1T.ENTRY


class So(S1T.Book):
    def chay(self, bat, ngay_mua_lai):
        """AAA mua dò D0 trượt ĐK9 -> bán ATC D3 (T+3); bộ máy (giả) gửi tín hiệu mua AAA phiên `ngay_mua_lai`."""
        C = self.P.cfg(dict(cfg=dict(S1T.CFG, cam_dau_phien=bat))); T = dict(cfg=C, prod_config_hash='x')
        self.P.bars = lambda sym, frm, to: [(d, E0, E0, E0) for d in D if d <= to]
        P = self.P.rong(); CA = {}; nk = []
        s = lambda d, oi: dict(sym='AAA', date=d, price=E0, score=60, ordimb=oi, sector='X', rmul=1.0, base=0.1, uu_tien=1)
        for d in D[:5]:
            sig = [s(d, 1.0)] if d == D[0] else ([s(d, 1.6)] if d == ngay_mua_lai else [])
            self.P.mot_phien(P, T, C, d, 'XANH', sig, set(), {}, nk, CA, D[4])
        return P, nk
    def test_phien_ban_atc_khong_mua_lai(self):
        P, nk = self.chay(1, D[3]); self.assertEqual(len(P['closed']), 1); self.assertEqual(P['closed'][0]['exit'], D[3]); self.assertEqual(P['open'], [])
        self.assertTrue(any('đầu phiên còn cầm' in x for x in nk), nk)
    def test_phien_sau_duoc_mua(self):
        P, _ = self.chay(1, D[4]); self.assertEqual([p['entry'] for p in P['open']], [D[4]])
    def test_bai_kiem_bat_duoc_loi_cu(self):
        P, _ = self.chay(0, D[3]); self.assertEqual([p['entry'] for p in P['open']], [D[3]])

    def test_hard_buy_cung_phien_khong_chiem_luot_do(self):
        """Sơn Hard Buy BBB buổi sáng, bot mua AAA 14:10 cùng phiên: bộ máy + chuông vẫn mua AAA -> sổ thực tế cũng phải mua."""
        C = self.P.cfg(dict(cfg=dict(S1T.CFG, max_unconf=1))); T = dict(cfg=C, prod_config_hash='x'); d = D[0]
        self.P.bars = lambda sym, frm, to: [(x, E0, E0, E0) for x in D if x <= to]
        f = dict(id='H1', loai='mua', sym='BBB', ngay=d, phien=d, gia=E0 / 1000, pct_nav=10.0, phan=None, ok=True, sector='Y')
        P = self.P.rong(); nk = []
        self.P.mot_phien(P, T, C, d, 'XANH', [dict(sym='AAA', date=d, price=E0, score=60, ordimb=1.6, sector='X', rmul=1.0, base=0.1, uu_tien=1)],
                         set(), {}, nk, {}, d, hard=[f])
        self.assertEqual(sorted(p['sym'] for p in P['open']), ['AAA', 'BBB'], nk)


class ChuongToi(unittest.TestCase):
    def danh_dau(self, cam_dau, bat=1):
        import live_scan as LS
        S = '2026-12-15'; h = dict(sym='PAN', score=56.9, volr=2.37, level='SAP_DU', prod_ok=False, mua_do=False, truot9=True, dang_cam=False)
        T = dict(asof=S, cfg=dict(max_unconf=1, sell_from=3, rank_mode='score_volr', stage1=1.0, cam_dau_phien=bat), signals_today=[],
                 book=dict(positions=[], cam_dau_phien=cam_dau))
        LS.danh_dau_max_unconf([h], T, S, 3); return h.get('khong_mua'), LS.LY_DO_KV
    def test_ghi_dung_ly_do(self):
        k, ly = self.danh_dau(['PAN']); self.assertEqual(k, 'dang_cam'); self.assertIn('còn cầm', ly[k])
        self.assertNotEqual(self.danh_dau([])[0], 'dang_cam')
    def test_hard_va_cua_v_khong_phai_lenh_do(self):
        import live_scan as LS
        S = '2026-12-15'
        for k in (dict(hard='mua'), dict(door='V')):
            h = dict(sym='PAN', score=56.9, volr=2.37, level='SAP_DU', prod_ok=False, mua_do=False, truot9=True, dang_cam=False)
            T = dict(asof=S, cfg=dict(max_unconf=1, sell_from=3, stage1=1.0), signals_today=[], book=dict(positions=[dict(sym='ZZZ', held=0, **k)]))
            LS.danh_dau_max_unconf([h], T, S, 3); self.assertNotEqual(h.get('khong_mua'), 'max_unconf')


class DoiNgua(unittest.TestCase):
    def goi(self, nganh_giu):
        import live_scan as LS
        g = lambda s, ng, v, gain: dict(sym=s, sector=ng, value=v, held=5, stage=2, gain=gain, shares=100, probe_fail=False)
        T = dict(asof='2026-12-30', _ses='2026-12-31', syms={'VCI': dict(spec=dict(sector='CK', rmul=1.0, base=0.15))},
                 cfg=dict(S1T.CFG, rot_mode='duoi5', rot_short=0.5, rot_per_day=1, min_size=0.02),
                 book=dict(nav=1e9, cash=2e7, positions=[g('SHB', 'NH', 2.5e8, 0.01), g('VIX', nganh_giu, 3.6e8, 0.2), g('FPT', 'CN', 3.7e8, 0.3)]))
        return LS.doi_ngua_live(dict(sym='VCI'), T, 'XANH', quotes={})
    def test_khong_bao_ban_khi_ma_moi_van_vuong_tran_nganh(self):
        self.assertEqual(self.goi('BDS')['sym'], 'SHB')      # nganh con cho -> doi ngua binh thuong
        self.assertIsNone(self.goi('CK'))                    # nganh CK da 36% -> ban SHB cung khong mua duoc VCI


if __name__ == '__main__': unittest.main()
