import unittest

from dry_run import DryRun, prepare


class PreviewTests(unittest.TestCase):
    def test_preview_keeps_travel_and_cut_and_samples_arcs(self):
        plan = prepare(b"G00 X1 Y2 F1000\nM3 S35\nG02 X3 Y2 I1 J0 F800\nM5", 20, 20, 600)
        self.assertEqual([segment[0] for segment in plan.preview], [False, True])
        self.assertGreater(len(plan.preview[1][1]), 2)
        self.assertEqual(plan.preview[1][1][-1], [3, 2])
        self.assertIn("G2 X3 Y2 I1 J0 F800", plan.sd_lines)
        self.assertIn("M3 S35", plan.sd_lines)
        self.assertIn("G2 X3 Y2 I1 J0 F600", plan.commands)

    def test_sd_download_is_available_after_validation(self):
        run = DryRun()
        run.load(prepare(b"G0 X1 F500\nM3\nG1 X4 F700\nM5", 20, 20, 600), "sample.gcode")
        self.assertEqual(run.download().splitlines()[-1], b"M5")

    def test_material_changes_only_cut_feed(self):
        plan = prepare(b"G0 X1 F500\nM3 S35\nG1 X4 F700\nM5\nG0 X2 F800", 20, 20, 600, 450)
        self.assertIn("G0 X1 Y0 F500", plan.sd_lines)
        self.assertIn("G1 X4 Y0 F450", plan.sd_lines)
        self.assertIn("M3 S35", plan.sd_lines)
        self.assertIn("G0 X2 Y0 F800", plan.sd_lines)

    def test_rejects_powered_rapid_for_sd_export(self):
        plan = prepare(b"G0 X1 F500\nM3\nG0 X4 F700\nM5", 20, 20, 600)
        self.assertIsNone(plan.sd_lines)
