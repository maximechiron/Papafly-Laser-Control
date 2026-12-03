import unittest

from dry_run import prepare
from jobs import parse_job
from sd_job import SDTrace


class DwellTests(unittest.TestCase):
    def test_keeps_laser_start_dwell_in_sd_without_creating_a_move(self):
        raw = b"G00 X1 Y2 F1000\nM3\nG04 P50\nG01 X3 Y2 F800\nM5"
        plan = prepare(raw, 20, 20, 600)
        self.assertIn("G04 P50", parse_job(raw))
        self.assertEqual(len(plan.preview), 2)
        self.assertEqual(len(plan.commands), 2)
        self.assertEqual(plan.sd_lines[4:7], ["M3", "G4 P50", "G1 X3 Y2 F800"])
        trace = SDTrace(plan, 1)
        size = sum(len(line) + 2 for line in plan.sd_lines)
        dwell_end = sum(len(line) + 2 for line in plan.sd_lines[:6])
        self.assertEqual(trace.progress(dwell_end, size), 1)

    def test_rejects_invalid_dwell_parameters(self):
        for command in (b"G4 P-1", b"G4 P0.1", b"G4 X50", b"G4 P30 S1"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                prepare(b"G1 X1\n" + command, 20, 20, 600)
