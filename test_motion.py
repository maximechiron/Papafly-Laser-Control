import unittest

from usb_motion import MotionTest


class MotionTestCases(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.position = [0, 0]
        self.busy = False
        self.motion = MotionTest()
        self.motion.device = object()
        self.motion.command = self.command

    def command(self, command, timeout=15):
        self.sent.append(command)
        if command == "M27":
            return ["SD printing byte 1/100" if self.busy else "Not SD printing"]
        if command == "M114":
            return ["X:%.2f Y:%.2f Count X:0 Y:0" % tuple(self.position)]
        if command.startswith("G1 X"):
            x, y = command.split()[1:3]
            self.position = [float(x[1:]), float(y[1:])]
        return []

    def test_jog_requires_homing(self):
        with self.assertRaises(ValueError):
            self.motion.jog("right", 5)
        self.assertEqual(self.sent, [])

    def test_homed_jog_waits_until_move_complete(self):
        self.motion.position = [0, 0]
        self.assertEqual(self.motion.jog("right", 5), [5, 0])
        self.assertEqual(self.sent, ["M27", "M400", "M114", "M5", "G21", "G90", "M203", "M201", "M204", "M220",
                                     "G1 X5.00 Y0.00 F300", "M400", "M114"])

    def test_blocks_negative_travel(self):
        self.motion.position = [0, 0]
        with self.assertRaises(ValueError):
            self.motion.jog("left", 5)
        self.assertFalse(any(line.startswith("G1") for line in self.sent))

    def test_blocks_active_sd_job(self):
        self.motion.position = [0, 0]
        self.busy = True
        with self.assertRaises(ValueError):
            self.motion.jog("right", 5)
        self.assertEqual(self.sent, ["M27"])


    def test_jog_uses_the_configured_machine_table(self):
        self.motion.position = [0, 0]
        self.assertEqual(self.motion.jog("right", 50, bounds=(1930, 1575)), [50, 0])
        self.assertIn("G1 X50.00 Y0.00 F300", self.sent)

    def test_jog_cannot_pass_the_configured_table_edge(self):
        self.motion.position = self.position = [1929, 0]
        with self.assertRaisesRegex(ValueError, "1930"):
            self.motion.jog("right", 5, bounds=(1930, 1575))
        self.assertFalse(any(line.startswith("G1") for line in self.sent))

    def test_move_to_accepts_an_absolute_point(self):
        self.motion.position = [0, 0]
        self.assertEqual(self.motion.move_to(122.25, 55.8, 900, bounds=(1930, 1575)), [122.25, 55.8])
        self.assertIn("G1 X122.25 Y55.80 F900", self.sent)

    def test_move_to_rejects_non_finite_or_outside_points(self):
        self.motion.position = [0, 0]
        for x, y in ((-0.1, 0), (0, 1576), (float("nan"), 1), (True, 1)):
            with self.subTest(x=x, y=y), self.assertRaises(ValueError):
                self.motion.move_to(x, y, bounds=(1930, 1575))
        self.assertFalse(any(line.startswith("G1") for line in self.sent))

    def test_requested_feed_can_exceed_old_manual_cap(self):
        self.motion.position = [0, 0]
        self.assertEqual(self.motion.move_to(122, 0, speed=12000), [122, 0])
        self.assertIn("G1 X122.00 Y0.00 F6000", self.sent)

    def test_reads_reported_axis_limits_and_speed_factor(self):
        original = self.motion.command

        def command(code, timeout=15):
            table = {"M203": ["echo:  M203 X50.00 Y70.00"], "M220": ["FR:50%"]}
            return table[code] if code in table else original(code, timeout)

        self.motion.command = command
        self.motion.position = [0, 0]
        self.assertEqual(self.motion.move_to(122, 0, speed=12000), [122, 0])
        self.assertIn("G1 X122.00 Y0.00 F6000", self.sent)

    def test_estimates_profile_using_marlin_configuration(self):
        from usb_motion import MoveEstimate

        track = MoveEstimate.between([0, 0], [100, 0], 200, [80, 90], [500, 500], 200)
        self.assertEqual(track.speed, 80)
        self.assertAlmostEqual(track.ramp, .4)
        self.assertAlmostEqual(track.duration, 1.65)

    def test_home_estimate_follows_x_then_y_when_position_is_known(self):
        self.motion.position = self.position = [80, 120]
        snapshots = []
        original = self.motion.command

        def command(code, timeout=15):
            if code == "G28 X Y":
                snapshots.append(self.motion.move_snapshot())
                self.position = [0, 0]
            return original(code, timeout)

        self.motion.command = command
        self.motion.home()
        self.assertEqual(snapshots[0]["kind"], "home")
        self.assertEqual(snapshots[0]["from"], [80, 120])
        self.assertEqual(snapshots[0]["legs"][0]["to"], [0, 120])
        self.assertEqual(snapshots[0]["legs"][-1]["to"], [0, 0])
        self.assertIsNone(self.motion.move_snapshot())

    def test_first_home_reports_unknown_position_until_g28_has_finished(self):
        snapshots = []
        original = self.motion.command

        def command(code, timeout=15):
            if code == "G28 X Y":
                snapshots.append(self.motion.move_snapshot())
            return original(code, timeout)

        self.motion.command = command
        self.motion.home()
        self.assertEqual(snapshots[0]["kind"], "home")
        self.assertIsNone(snapshots[0]["from"])
        self.assertEqual(snapshots[0]["legs"], [])
        self.assertEqual(self.motion.position, [0, 0])

class SerialReplyTests(unittest.TestCase):
    def test_waits_until_a_split_acknowledgement_is_complete(self):
        from collections import deque
        from types import SimpleNamespace
        from usb_motion import MotionTest

        pending = deque([b"X:1 Y:", b"2\n", b"o", b"k\n"])
        writes = []
        motion = MotionTest()
        motion.device = SimpleNamespace(write=writes.append, readline=pending.popleft)
        self.assertEqual(motion.command("M114", timeout=None), ["X:1 Y:2"])
        self.assertEqual(writes, [b"M114\n"])
