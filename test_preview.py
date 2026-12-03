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

    def test_sd_download_requires_a_complete_dry_run(self):
        run = DryRun()
        run.load(prepare(b"G0 X1 F500\nM3\nG1 X4 F700\nM5", 20, 20, 600), "sample.gcode")
        with self.assertRaises(ValueError):
            run.download()
        run.state = "done"
        self.assertEqual(run.download().splitlines()[-1], b"M5")

    def test_rejects_powered_rapid_for_sd_export(self):
        plan = prepare(b"G0 X1 F500\nM3\nG0 X4 F700\nM5", 20, 20, 600)
        self.assertIsNone(plan.sd_lines)
