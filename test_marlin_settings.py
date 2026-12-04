import unittest

from marlin_settings import apply_settings


class Marlin:
    position = [20, 10]

    def __init__(self):
        self.commands = []

    def check_idle(self):
        pass

    def command(self, command):
        self.commands.append(command)
        if command == "M503":
            return ["echo:  M203 X120.00 Y120.00", "echo: M205 B20000 J0.02", "echo: M206 X0 Y0"]


class SettingsTests(unittest.TestCase):
    def test_accepts_reported_xy_override_and_explicit_save(self):
        motion = Marlin()
        data = apply_settings(motion, {"M203": {"X": "175.5"}}, save=True)
        self.assertEqual(motion.commands, ["M503", "M5", "M203 X175.5", "M500", "M503"])
        self.assertNotIn("M206", data)
        self.assertIsNone(motion.position)

    def test_validates_all_commands_before_writing(self):
        motion = Marlin()
        with self.assertRaises(ValueError):
            apply_settings(motion, {"M203": {"X": "175"}, "M205": {"B": "1.5"}})
        self.assertEqual(motion.commands, ["M503"])
