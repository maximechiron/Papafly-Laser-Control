import unittest

from dry_run import prepare


class DryRunTests(unittest.TestCase):
    def test_strips_laser_and_z_and_caps_feed(self):
        plan = prepare(b"G21\nG90\nM3\nG01 X5 Z-1 F9000\nM5\n", 10, 10, 600)
        self.assertEqual(plan.commands, ["G1 X5 Y0 F600"])
        self.assertEqual(plan.final_position, [5, 0])

    def test_rejects_arc_between_safe_endpoints_if_it_leaves_table(self):
        with self.assertRaisesRegex(ValueError, "hors de la table"):
            prepare(b"G1 X2 Y0.5\nG3 X4 Y0.5 I1 J0", 10, 10, 600)

    def test_valid_arc_and_relative_xy(self):
        plan = prepare(b"G1 X2 Y3\nG91\nG02 X2 Y0 I1 J0", 10, 10, 600)
        self.assertEqual(plan.final_position, [4, 3])
        self.assertIn("G2 X4 Y3 I1 J0 F600", plan.commands)

    def test_rejects_unexpected_command(self):
        with self.assertRaises(ValueError):
            prepare(b"G1 X1\nM42 P5 S255", 10, 10, 600)

    def test_uses_the_configured_full_table(self):
        plan = prepare(b"G0 X1930 Y1575 F900", 1930, 1575, 600)
        self.assertEqual(plan.peak, (1930, 1575))
        with self.assertRaisesRegex(ValueError, "1930 × 1575 mm"):
            prepare(b"G0 X1930.1 Y1575 F900", 1930, 1575, 600)
        with self.assertRaisesRegex(ValueError, "1930 × 1575 mm"):
            prepare(b"G0 X1930 Y1575.1 F900", 1930, 1575, 600)

    def test_allows_sub_micron_rounding_only_for_arc_extrema(self):
        plan = prepare(b"G1 X1 Y0.9998\nG3 X3 Y0.9998 I1 J0", 10, 10, 600)
        self.assertEqual(len(plan.preview), 2)
        with self.assertRaisesRegex(ValueError, "hors de la table"):
            prepare(b"G1 X1 Y-0.0002", 10, 10, 600)

    def test_refuses_a_feed_that_would_round_to_zero_on_export(self):
        with self.assertRaisesRegex(ValueError, "trop petite"):
            prepare(b"M3\nG1 X5 F0.0000001\nM5", 10, 10, 600)
