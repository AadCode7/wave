import unittest

from wave_app.perception import _attention_scan_regions


class AttentionScanRegionTests(unittest.TestCase):
    def test_regions_cover_entire_screen_in_reading_order(self):
        regions = _attention_scan_regions(1920, 1080)
        self.assertEqual(len(regions), 4)
        self.assertEqual(regions[0][0:2], (0, 0))
        self.assertEqual(regions[1][1], 0)
        self.assertEqual(regions[2][0], 0)
        self.assertEqual(regions[3][0] > 0, True)
        self.assertEqual(regions[3][1] > 0, True)

        covered = set()
        for x, y, width, height in regions:
            covered.add((x, y))
            covered.add((x + width - 1, y + height - 1))
        self.assertIn((0, 0), covered)
        self.assertIn((1919, 1079), covered)

    def test_invalid_dimensions_return_no_regions(self):
        self.assertEqual(_attention_scan_regions(0, 100), [])
        self.assertEqual(_attention_scan_regions(100, -1), [])

    def test_small_screen_overlap_is_bounded(self):
        regions = _attention_scan_regions(80, 60, overlap=24)
        self.assertEqual(len(regions), 4)
        self.assertTrue(all(width > 0 and height > 0 for _, _, width, height in regions))


if __name__ == "__main__":
    unittest.main()
