import unittest

from sd_job import list_files, prepared_file, start_file


class Marlin:
    def __init__(self, lines, present=True):
        self.sent = []
        self.position = [0, 0]
        self.name, data = prepared_file(lines)
        self.size = len(data)
        self.present = present

    def check_idle(self):
        pass

    def read_position(self):
        return [0, 0]

    def command(self, command, timeout=15):
        self.sent.append(command)
        if command == "M20":
            files = [f"{self.name} {self.size}"] if self.present else ["SUB/A.GCO 10"]
            return ["Begin file list", *files, "End file list"]
        if command == "M23 /" + self.name:
            return [f"File opened: {self.name} Size: {self.size}", "File selected"]
        return []


class SDJobTests(unittest.TestCase):
    def test_selects_verified_file_then_starts(self):
        device = Marlin(["M5"])
        self.assertEqual(start_file(device, ["M5"]), device.name)
        self.assertEqual(device.sent[-2:], ["M23 /" + device.name, "M24"])

    def test_missing_file_does_not_start(self):
        device = Marlin(["M5"], present=False)
        with self.assertRaises(ValueError):
            start_file(device, ["M5"])
        self.assertNotIn("M24", device.sent)
        self.assertEqual(list_files(device), [])
