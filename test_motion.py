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
        if command == "G1 X5.00 Y0.00 F300":
            self.position = [5, 0]
        return []

    def test_jog_requires_homing(self):
        with self.assertRaises(ValueError):
            self.motion.jog("right", 5)
        self.assertEqual(self.sent, [])

    def test_homed_jog_waits_until_move_complete(self):
        self.motion.position = [0, 0]
        self.assertEqual(self.motion.jog("right", 5), [5, 0])
        self.assertEqual(self.sent, ["M27", "M400", "M114", "M5", "G21", "G90",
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
