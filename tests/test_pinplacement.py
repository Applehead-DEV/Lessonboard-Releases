"""Pixel geometry for pinning a still, independent of GTK and WebKit."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pinplacement import fallback, placement


class PlacementTests(unittest.TestCase):
    def test_full_size_prefers_right_and_then_clear_edges(self):
        source = 300, 200, 240, 150
        bounds = 10, 20, 850, 580
        pins = []
        for x, y in ((556, 200), (44, 200), (300, 366), (300, 34)):
            pin = placement(source, bounds, pins)
            self.assertEqual(pin, (x, y, 240, 150))
            pins.append(pin)

    def test_full_size_below_beats_smaller_right(self):
        self.assertEqual(placement((10, 40, 400, 250), (10, 40, 700, 600)),
                         (10, 306, 400, 250))

    def test_crowded_page_keeps_original_size_and_visible_corner(self):
        source = 30, 60, 400, 250
        bounds = 30, 60, 716, 400
        self.assertIsNone(placement(source, bounds))
        self.assertEqual(fallback(source, bounds), (54, 84, 400, 250))

    def test_fractional_crop_preserves_exact_dimensions(self):
        source = 20, 10, 123.75, 64.25
        self.assertEqual(placement(source, (20, 10, 263.5, 100)),
                         (159.75, 10, 123.75, 64.25))
        self.assertIsNone(placement(source, (20, 10, 263.49, 100)))

    def test_clipped_source_uses_true_edge_and_visible_alignment(self):
        source = -240, -100, 800, 500
        self.assertIsNone(placement(source, (0, 0, 1280, 720)))
        self.assertEqual(placement(source, (0, 0, 1440, 720)),
                         (576, 0, 800, 500))
        self.assertEqual(placement((400, -80, 200, 160), (40, 10, 450, 190)),
                         (184, 10, 200, 160))

    def test_slide_along_edge_around_existing_work(self):
        source = 0, 0, 300, 200
        self.assertEqual(placement(source, (0, 0, 650, 300), [(320, 10, 20, 80)]),
                         (316, 100, 300, 200))

    def test_repeated_pins_never_shrink_to_fill_a_gap(self):
        source = 0, 0, 300, 200
        bounds = 0, 0, 616, 300
        first = placement(source, bounds)
        self.assertEqual(first, (316, 0, 300, 200))
        self.assertIsNone(placement(source, bounds, [first]))

    def test_no_hidden_or_unreadable_pin(self):
        bounds = 0, 0, 1280, 720
        source = 240, 110, 800, 500
        self.assertIsNone(placement(source, bounds))
        self.assertIsNone(placement((-600, -400, 2000, 1200), bounds))
        self.assertIsNone(placement((1300, 20, 100, 100), bounds))
        self.assertIsNone(placement((20, 20, 100, 100), bounds, [bounds]))

    def test_fallback_finds_clear_area_away_from_blocked_edges(self):
        source = 0, 0, 200, 150
        bounds = 0, 0, 650, 500
        obstacles = [(200, 0, 230, 150), (0, 150, 200, 180)]
        self.assertIsNone(placement(source, bounds, obstacles))
        x, y, w, h = fallback(source, bounds, obstacles)
        self.assertEqual((w, h), (200, 150))
        self.assertGreaterEqual(x, 200)
        self.assertGreaterEqual(y, 150)

    def test_fallback_staggers_when_all_corners_overlap_source(self):
        bounds = 0, 0, 1280, 720
        source = 240, 110, 800, 500
        obstacles = [(0, 0, 100, 720), (0, 0, 1280, 80)]
        self.assertEqual(fallback(source, bounds, obstacles), (264, 134, 800, 500))

    def test_fallback_keeps_size_even_if_completely_blocked(self):
        bounds = 20, 30, 800, 500
        source = 20, 30, 700, 450
        self.assertEqual(fallback(source, bounds, [bounds]), (44, 54, 700, 450))
        self.assertEqual(fallback(bounds, bounds), bounds)

    def test_fallback_clamps_fractional_zoomed_source_to_page(self):
        source = -210.5, -150.25, 780.5, 420.25
        bounds = 20, 30, 800, 500
        self.assertEqual(fallback(source, bounds), (20, 30, 780.5, 420.25))

    def test_repeated_overlap_staggers_inward_at_the_corner(self):
        source = 400, 220, 800, 500
        pins = []
        for step in (24, 48, 72):
            pin = fallback(source, (0, 0, 1200, 720), pins)
            self.assertEqual(pin, (400-step, 220-step, 800, 500))
            pins.append(pin)

    def test_degenerate_bounds(self):
        self.assertIsNone(placement((0, 0, 0, 90), (0, 0, 400, 300)))
        self.assertIsNone(placement((0, 0, 90, 90), (0, 0, 0, 300)))


if __name__ == "__main__":
    unittest.main()
