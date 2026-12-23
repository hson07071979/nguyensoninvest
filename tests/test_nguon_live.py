"""Nguồn giá dự phòng trong phiên: đúng khuôn, không đoán, FireAnt chết thì bộ quét vẫn có giá (24/12/2026)."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nguon_live as NL
import live_scan as LS

VCI = dict(listingInfo=dict(symbol='HPG', refPrice=19250, tradingDate='2026-12-23', listedShare=8442964520),
           matchPrice=dict(accumulatedVolume=15568200, avgMatchPrice=19084.459346616823, highest=19300, lowest=18850, matchPrice=18900, openPrice=19250, foreignBuyVolume=3038105, foreignSellVolume=3551152))
VPS = dict(sym='HPG', r=19.25, lastPrice=18.9, lot=1556820, avePrice='19.08', highPrice='19.3', lowPrice='18.85', openPrice='19.25', fBVol='303810', fSVolume='355115')


class T(unittest.TestCase):
    def setUp(self):
        self._s, self._v = dict(NL._S), NL.vni_chuoi

    def tearDown(self):
        NL._S.update(self._s); NL.vni_chuoi = self._v

    def test_khuon_khop_fireant(self):
        # số thật 23/12/2026 của HPG trên FireAnt Markets/Quotes
        s, r = NL.dong_vietcap(VCI)
        self.assertEqual((s, r['Date'][:10], r['PriceClose'], r['PriceBasic'], r['PriceHigh'], r['PriceLow'], r['Volume']), ('HPG', '2026-12-23', 18900, 19250, 19300, 18850, 15568200))
        self.assertAlmostEqual(r['TotalValue'] / 297110680000, 1, places=6)
        _, p = NL.dong_vps(VPS, '2026-12-23')
        for k in ('PriceClose', 'PriceBasic', 'PriceHigh', 'PriceLow', 'PriceOpen', 'Volume'):
            self.assertAlmostEqual(p[k], r[k], places=3)
        self.assertNotIn('BuyCount', r)          # không có số lệnh đặt thì không bịa

    def test_chua_khop_lenh(self):
        # như FireAnt: giá = tham chiếu, khối lượng 0
        r = NL.dong_vietcap(dict(VCI, matchPrice=dict(VCI['matchPrice'], accumulatedVolume=0, matchPrice=0)))[1]
        self.assertEqual((r['PriceClose'], r['PriceHigh'], r['Volume'], r['TotalValue']), (19250, 19250, 0, 0))
        self.assertIsNone(NL.dong_vietcap(dict(VCI, listingInfo=dict(VCI['listingInfo'], refPrice=0))))
        self.assertIsNone(NL.dong_vps(dict(VPS, lastPrice=0), '2026-12-23'))

    def test_fireant_chet_bo_quet_van_co_gia(self):
        NL._S.update(chet=True, bang={'HPG': NL.dong_vietcap(VCI)[1]}, nguon='Vietcap 1 mã')
        self.assertEqual(LS.latest_row('HPG', '2026-12-02', '2026-12-23')['PriceClose'], 18900)
        self.assertEqual(LS.phien_row('HPG', '2026-12-23')['PriceClose'], 18900)
        self.assertIs(LS.phien_row('HPG', '2026-12-24'), LS.KHONG_RO)     # phiên khác: không biết, không trả dòng cũ
        self.assertIs(LS.phien_row('ZZZ', '2026-12-23'), LS.KHONG_RO)
        self.assertEqual(set(LS.quotes_snapshot(['HPG', 'ZZZ'])), {'HPG'})
        self.assertIn('KHÔNG TRẢ LỜI', NL.mo_ta())
        self.assertIsNone(LS.phien_row('HPG', '2027-01-04'))              # ngừng giao dịch lâu ngày: biết chắc không có dòng

    def test_vni_quy_ve_thang_dnse(self):
        NL.vni_chuoi = lambda: [('2026-12-22', 1619.59, 462e6), ('2026-12-23', 1605.59, 360e6)]
        c, v = NL.vni('2026-12-23', '2026-12-22', 653e6)
        self.assertEqual(c, 1605.59); self.assertAlmostEqual(v, 360e6 * 653 / 462)
        self.assertIsNone(NL.vni('2026-12-24', '2026-12-23', 1))
        self.assertIsNone(NL.vni('2026-12-23', '2026-12-21', 653e6))


if __name__ == '__main__':
    unittest.main()
