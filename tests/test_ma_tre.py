# -*- coding: utf-8 -*-
"""Mã chỉ đủ điều kiện sau giờ chuông không được hiện 'mua' (30/12/2026, ca VBB)."""
import os, sys, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import live_scan as L
S = '2026-12-30'
def h(sym='VBB', **k): return dict(dict(sym=sym, level='SAP_DU', reason='WAITING_FOR_FLOW_CONFIRMATION', mua_do=True, truot9=False, dang_cam=False, chot=None, miss=[], prod_ok=False), **k)
def ha(x, cu=(), T=None, qua=True, chot=(), dp=None):
    with mock.patch.object(L, 'doc_du_phong', return_value=({S: dict(sym=dp)} if dp else {})):
        return L.ha_ma_tre([x], set(cu), T or {}, S, qua, chot)

class T_(unittest.TestCase):
    def test_vbb(self):
        for k in (dict(), dict(level='MUA', mua_do=False, prod_ok=True), dict(mua_do=False, truot9=True)):      # chiều, tối đạt ĐK9, tối trượt ĐK9
            x = h(**k); self.assertEqual(ha(x), ['VBB'])
            self.assertEqual((x['level'], x['mua_do'], x['truot9'], x['prod_ok']), ('DE_MAT', False, False, False)); self.assertIn('không mua', x['miss'][0])

    def test_lenh_that_giu_nguyen(self):
        for kw in (dict(cu=['D:VBB']), dict(cu=['DK:VBB']), dict(cu=['KV:VBB:cash']), dict(chot=['VBB']), dict(dp='VBB'), dict(qua=False),
                   dict(T=dict(signals_today=[dict(sym='VBB', date=S)]))):
            x = h(); y = dict(x); self.assertEqual(ha(x, **kw), []); self.assertEqual(x, y)
        for k in (dict(chot=1409), dict(dang_cam=True)):
            x = h(**k); self.assertEqual(ha(x), [])

    def test_ma_khac_ten(self): self.assertEqual(ha(h(), cu=['D:VBBX', 'KV:VB:cash']), ['VBB'])
    def test_khong_phai_mua(self): self.assertEqual(ha(h(level='THEO_DOI', mua_do=False)), [])

if __name__ == '__main__': unittest.main()
