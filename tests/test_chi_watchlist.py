# -*- coding: utf-8 -*-
"""'Sắp đủ' chỉ gồm mã watchlist đạt chuẩn (30/12/2026, ca FTS 29/12)."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from live_scan import chi_watchlist as W


class T(unittest.TestCase):
    def test_ca_2912(self):
        self.assertIsNone(W('SAP_DU', 'NEAR', 'khongdat', ['score', 'ordimb'])[0])            # FTS
        self.assertIsNone(W('SAP_DU', 'NEAR', 'khongdat', ['pct', 'ordimb'])[0])              # SAB
        self.assertEqual(W('SAP_DU', 'NEAR', 'fa', ['score', 'ordimb'])[0], 'THEO_DOI')       # VBB

    def test_watchlist_giu_nguyen(self):
        for lvl, why, m in (('SAP_DU', 'NEAR', ['vol', 'ordimb']), ('THEO_DOI', 'PARTIAL', ['pct', 'vol', 'ordimb'])):
            self.assertEqual(W(lvl, why, 'cho', m), (lvl, why))

    def test_khong_dung_lenh_that(self):
        for st in ('khongdat', 'fa', 'chan', None):
            for lvl, why, m in (('MUA', None, []), ('SAP_DU', 'WAITING_FOR_FLOW_CONFIRMATION', ['ordimb']), ('SAP_DU', 'MUA_DO_DU_PHONG', ['vol', 'ordimb']),
                                ('SAP_DU', 'CROSS_SECTION_INCOMPLETE', ['score', 'ordimb']), ('SAP_DU', 'NEAR', ['ordimb']), ('THEO_DOI', 'ALREADY_HELD', [])):
                self.assertEqual(W(lvl, why, st, m), (lvl, why))
            self.assertEqual(W('SAP_DU', 'NEAR', st, ['score'], True), ('SAP_DU', 'NEAR'))    # đang cầm


if __name__ == '__main__':
    unittest.main()
