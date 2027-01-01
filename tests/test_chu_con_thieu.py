# -*- coding: utf-8 -*-
"""Cot 'Con thieu' tren trang chi duoc hien chu nguoi doc hieu (anh Son 01/01/2027: 'Con thieu: spec')."""
import os, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import live_scan as LS
import signal_spec as SP

CF = dict(vol_floor=2.0, gtgd_min=15e9, ordimb_min=1.4, use_ordimb=True, volat_min=0.015, min_mktcap=1e12, min_history=250,
          base_range=0.24, score_floor=45, top_n=120)
L = SP.labels(CF)


class ConThieu(unittest.TestCase):
    def test_sau_phien(self):
        f = LS.thieu_phien_cu
        self.assertEqual(f(dict(thr=5.6, miss=[]), CF, 0.0649, 1.11, 49.6e9, 0.695, True), [L['vol'], L['ordimb']])        # NAB 31/12
        self.assertEqual(f(dict(thr=5.6, miss=[]), CF, 0.0302, 0.74, 111.8e9, 1.409, True), [L['pct'], L['vol']])          # GMD 31/12
        self.assertEqual(f(dict(thr=5.6, miss=['điểm CANSLIM 30 < 45']), CF, 0.06, 2.5, 20e9, None, True), [L['ordimb'], 'điểm CANSLIM 30 < 45'])

    def test_thieu_bang_dieu_kien(self):
        self.assertNotIn('spec', ' '.join(LS.thieu_phien_cu({}, CF, 0.05, 1, 1e9, None, False)))

    def test_moi_dieu_kien_deu_co_ten(self):
        for c in (CF, dict(CF, use_cond8=True, dk5_lo=0.0, dk5_hi=0.25)):
            self.assertEqual([k for k in SP.required_conditions(c) if k not in SP.labels(c)], [])


if __name__ == '__main__':
    unittest.main()
