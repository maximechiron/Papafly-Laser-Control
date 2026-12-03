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


class SDTransferTests(unittest.TestCase):
    def setUp(self):
        from sd_job import upload_file

        self.upload = upload_file
        self.lines = ["M5", "G21", "G90", "M3 S35", "G1 X5 Y5 F450", "M5"]

    def test_transfer_checks_open_close_and_crlf_size(self):
        from sd_job import numbered

        name, _ = prepared_file(self.lines)
        expected = sum(len(line) + 2 for line in self.lines)
        wire = []

        class Serial:
            position = [0, 0]

            def check_idle(self):
                pass

            def command(self, command, timeout=15):
                wire.append(command)
                if command.startswith("M28 "):
                    return [f"Writing to file: {name}"]
                if command == "M29":
                    return ["Done saving file."]
                if command == "M20":
                    return ["Begin file list", f"{name} {expected}", "End file list"]
                return []

        self.assertEqual(self.upload(Serial(), self.lines, first=200000), name)
        self.assertIn(numbered(200004, "M3 S35"), wire)
        self.assertNotIn("M24", wire)
        self.assertNotIn("M3 S35", wire)

    def test_rejects_writing_without_open_confirmation(self):
        wire = []

        class Serial:
            def check_idle(self):
                pass

            def command(self, command, timeout=15):
                wire.append(command)
                return []

        with self.assertRaisesRegex(ValueError, "ouvert"):
            self.upload(Serial(), self.lines, first=200000)
        self.assertFalse(any("M3 S35" in command for command in wire))


class BackgroundTransferTests(unittest.TestCase):
    def test_keeps_the_usb_lock_and_reports_progress_after_request(self):
        import threading
        import time
        from types import SimpleNamespace
        from unittest.mock import patch
        from sd_job import SDTransfer

        motion = SimpleNamespace(connect=lambda: None)
        server = SimpleNamespace(motion=motion, usb_lock=threading.Lock(),
                                 sd_monitor=False, sd_checked=0.)
        gate = threading.Event()
        wrote = threading.Event()

        def mock_upload(device, lines, on_progress):
            self.assertIs(device, motion)
            on_progress(1)
            wrote.set()
            gate.wait(2)
            return "PF123456.GCO"

        transfer = SDTransfer()
        with patch("sd_job.upload_file", side_effect=mock_upload):
            state = transfer.start(server, 4, ["M5", "G21"])
            self.assertEqual(state["state"], "writing")
            self.assertTrue(wrote.wait(2))
            self.assertEqual(transfer.status()["written"], 1)
            self.assertFalse(server.usb_lock.acquire(blocking=False))
            gate.set()
            for _ in range(100):
                if not server.usb_lock.locked():
                    break
                time.sleep(.01)
            self.assertEqual(transfer.status()["state"], "done")
            self.assertEqual(transfer.status()["revision"], 4)
            self.assertTrue(server.sd_monitor)
