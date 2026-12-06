import unittest

from calibration import broken_stroke, mark_pattern, sample_paths, speed_pattern
from dry_run import prepare


class SpeedCalibrationTests(unittest.TestCase):
    def setUp(self):
        self.params = dict(minimum=500, maximum=850, increment=100,
                           dash_length=15, gap=5, power=30, axis="X")

    def test_marks_each_speed_and_returns_to_origin_with_laser_off(self):
        raw, figure = speed_pattern(self.params, 70, 55)
        plan = prepare(raw, 70, 55, 600, travel_speed=4000, power_cap=25)
        samples = figure["samples"]
        self.assertEqual([sample["speed"] for sample in samples], [500, 600, 700, 800, 850])
        self.assertEqual([(sample["x"], sample["y"]) for sample in samples],
                         [(5, 5), (36, 5), (36, 13), (5, 13), (5, 21)])
        self.assertEqual(plan.effective_power, 63)
        self.assertEqual(plan.source_power, 76)
        feeds = {int(line.rsplit("F", 1)[1]) for line in plan.sd_lines if line.startswith("G1 ")}
        self.assertEqual(feeds, {500, 600, 700, 800, 850})
        self.assertEqual(plan.sd_lines[-3:], ["M5", "G0 X0 Y0 F4000", "M5"])
        self.assertEqual(plan.final_position, [0, 0])
        for index, line in enumerate(plan.sd_lines):
            if line.startswith("G0 "):
                self.assertEqual(plan.sd_lines[index - 1], "M5")
        self.assertIn(b"G1 X31 Y6.5 F500", raw)  # End of the first 15 mm dash.

    def test_rejects_reversed_range_and_figure_too_large(self):
        with self.assertRaisesRegex(ValueError, "maximale"):
            speed_pattern(dict(self.params, maximum=400), 1930, 1575)
        with self.assertRaisesRegex(ValueError, "ne tient pas"):
            speed_pattern(self.params, 20, 20)
        with self.assertRaisesRegex(ValueError, "16 000"):
            speed_pattern(dict(self.params, dash_length=1, gap=1, maximum=5_000, increment=1), 1930, 1575)

    def test_defaults_to_y_and_full_power(self):
        params = {name: value for name, value in self.params.items() if name not in {"axis", "power"}}
        raw, figure = speed_pattern(params, 70, 55)
        self.assertEqual(figure["axis"], "Y")
        self.assertEqual(figure["power"], 100)
        self.assertEqual([(sample["x"], sample["y"]) for sample in figure["samples"]],
                         [(5, 5), (5, 13), (5, 21), (5, 29), (5, 37)])
        self.assertEqual(prepare(raw, 70, 55, 600).effective_power, 255)
        with self.assertRaisesRegex(ValueError, "axe"):
            speed_pattern(dict(params, axis="Z"), 70, 55)


    def test_graphic_uses_cross_and_three_digit_styles(self):
        from math import hypot

        paths = list(sample_paths(5555, 7.5))
        self.assertEqual(paths[:2], [((0, 1.5), (1.2, 1.5)), ((0.6, 0.9), (0.6, 2.1))])
        self.assertGreater(len(paths[2]), 2)
        for index, expected in ((1, 0.65), (2, 0.12), (3, 0.12)):
            start = 2 + 3 * index
            marks = [path for path in paths if start <= path[0][0] <= start + 2]
            self.assertGreater(len(marks), 1)
            lengths = [sum(hypot(b-a,d-c) for (a,c),(b,d) in zip(path,path[1:])) for path in marks]
            self.assertAlmostEqual(max(lengths), expected)
        self.assertEqual(paths[-1], ((14, 1.5), (21.5, 1.5)))

    def test_pointille_spacing_and_delay_are_explicit(self):
        marks = list(broken_stroke(((0, 0), (5, 0)), .65, .9))
        for previous, following in zip(marks, marks[1:]):
            self.assertAlmostEqual(following[0][0] - previous[-1][0], .9)
        params = dict(self.params, stroke_spacing=1.2, startup_delay=2)
        raw, figure = speed_pattern(params, 100, 100)
        commands = raw.splitlines()
        starts = [index for index, line in enumerate(commands) if line.startswith(b"M3 ")]
        self.assertTrue(starts)
        self.assertTrue(all(commands[index+1].startswith(b"G4 P2") and
                            commands[index+2].startswith(b"G1 ") for index in starts))
        self.assertEqual(figure["stroke_spacing"], 1.2)
        self.assertEqual(figure["startup_delay"], 2)
        default, _ = speed_pattern(self.params, 100, 100)
        self.assertNotIn(b"G4", default)

    def test_defaults_to_a_five_mm_dash_at_thirty_percent(self):
        params = dict(self.params)
        del params["dash_length"]
        raw, figure = speed_pattern(params, 70, 55)
        self.assertEqual(figure["dash_length"], 5)
        self.assertEqual(figure["scale"], 30)
        self.assertIn(b"G1 X21 Y6.5 F500", raw)
        self.assertEqual(prepare(raw, 70, 55, 600).final_position, [0, 0])

    def test_scale_doubles_the_marks_and_spacing_at_sixty_percent(self):
        params = dict(self.params, dash_length=5, scale=60, axis="Y")
        raw, figure = speed_pattern(params, 100, 100)
        self.assertEqual(figure["samples"][1]["y"] - figure["samples"][0]["y"], 16)
        self.assertIn(b"G1 X7.4 Y8 F500", raw)  # Cross width is 2.4 mm.
        self.assertIn(b"G1 X37 Y8 F500", raw)  # First dash ends at X37.
        plan = prepare(raw, 100, 100, 600)
        self.assertEqual(plan.final_position, [0, 0])
        self.assertEqual(plan.source_power, 76)
        with self.assertRaisesRegex(ValueError, "ne tient pas"):
            speed_pattern(dict(params, scale=150), 50, 50)


class PointCalibrationTests(unittest.TestCase):
    def test_short_point_series_is_exportable_without_powered_motion(self):
        raw, figure = mark_pattern(dict(minimum=1, maximum=4, increment=2, power=12), 40, 40)
        self.assertEqual([point["duration"] for point in figure["samples"]], [1, 3, 4])
        plan = prepare(raw, 40, 40, 600)
        self.assertEqual([line for line in plan.sd_lines if line.startswith("G4")],
                         ["G4 P1", "G4 P3", "G4 P4"])
        self.assertEqual(plan.final_position, [0, 0])


class MotionCalibrationTests(unittest.TestCase):
    def test_motion_pattern_is_repeatable_without_machine_settings_commands(self):
        from calibration import motion_pattern

        params = dict(speed=2400, x=20, y=30)
        for axis, peak in [("X", (120, 49)), ("Y", (34, 130))]:
            raw, figure = motion_pattern(dict(params, axis=axis), 200, 150)
            self.assertEqual(figure["axis"], axis)
            self.assertEqual(figure["startup_delay"], 0)
            self.assertEqual(raw.count(b"M3 S255\n"), 3)
            self.assertEqual(raw.count(b"G3 "), 2)
            self.assertNotIn(b"G4", raw)
            self.assertNotIn(b"M20", raw)
            plan = prepare(raw, 200, 150, 600)
            self.assertEqual(plan.peak, peak)
            self.assertEqual(plan.effective_power, 255)
            self.assertEqual(plan.final_position, [0, 0])
            self.assertTrue(all(line.endswith("F2400") for line in plan.sd_lines
                                if line.startswith(("G1 ", "G3 "))))
        with self.assertRaisesRegex(ValueError, "dépasse"):
            motion_pattern(dict(params, x=105), 200, 150)


class SpeedCouponTests(unittest.TestCase):
    def test_x_rows_are_stacked_and_only_points_receive_increasing_delays(self):
        from calibration import speed_coupon_pattern

        params = dict(minimum=1200, maximum=1450, increment=100, first_delay=2, delay_step=3)
        raw, figure = speed_coupon_pattern(params, 200, 150)
        self.assertEqual([(point["x"], point["y"], point["speed"], point["duration"])
                          for point in figure["samples"]],
                         [(36, 16, 1200, 2), (36, 40, 1300, 5), (36, 64, 1400, 8), (36, 88, 1450, 11)])
        plan = prepare(raw, 200, 150, 600)
        self.assertEqual(plan.peak, (105, 96))
        self.assertEqual(plan.final_position, [0, 0])
        dwells = [i for i, line in enumerate(plan.sd_lines) if line.startswith("G4 ")]
        self.assertEqual([plan.sd_lines[i] for i in dwells], ["G4 P2", "G4 P5", "G4 P8", "G4 P11"])
        for i in dwells:
            self.assertEqual(plan.sd_lines[i-1:i+2:2], ["M3 S255", "M5"])
        label = b"G0 X67 Y16.5 F3000"
        self.assertIn(label, raw)
        self.assertLess(raw.index(label), raw.index(b"G0 X40 Y10 F3000"))
        with self.assertRaisesRegex(ValueError, "dépasse la table"):
            speed_coupon_pattern(params, 200, 95)
