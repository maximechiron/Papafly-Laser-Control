import unittest

from dry_run import DryRun, prepare


PROGRAM = b"G0 X1 F1000\nM3\nG1 X2\nM3 S70\nG1 X3\nM3 S0\nG0 X4\nM5\n"


class LaserPowerTests(unittest.TestCase):
    def test_default_preserves_original_power_commands(self):
        plan = prepare(PROGRAM, 100, 100, 600)
        self.assertEqual([line for line in plan.sd_lines if line.startswith("M3")],
                         ["M3", "M3 S70", "M3 S0"])
        self.assertEqual((plan.source_power, plan.effective_power), (255, 255))

    def test_cap_lowers_implicit_full_power_without_raising_lower_values(self):
        plan = prepare(PROGRAM, 100, 100, 600, power_cap=50)
        self.assertEqual([line for line in plan.sd_lines if line.startswith("M3")],
                         ["M3 S127", "M3 S70", "M3 S0"])
        self.assertEqual((plan.source_power, plan.effective_power), (255, 127))
        self.assertEqual(plan.sd_lines[-1], "M5")
        run = DryRun()
        run.load(plan, "Logo.gcode")
        self.assertEqual(run.download_with_name()[0], "Logo - Laser max 50pct.gcode")
        self.assertEqual(run.status()["power_cap"], 50)

    def test_rejects_an_invalid_cap(self):
        with self.assertRaisesRegex(ValueError, "Plafond laser"):
            prepare(PROGRAM, 100, 100, 600, power_cap=101)
