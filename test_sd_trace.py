import unittest

from dry_run import prepare
from sd_job import SDTrace


class SDTraceTests(unittest.TestCase):
    def setUp(self):
        self.plan = prepare(b"G0 X1 F500\nM3\nG1 X4 F700\nM5", 20, 20, 600)

    def test_counts_only_whole_movement_lines_in_both_formats(self):
        trace = SDTrace(self.plan, revision=5)
        for newline in ("\n", "\r\n"):
            lines = [line + newline for line in self.plan.sd_lines]
            size = sum(map(len, lines))
            first_move_end = sum(map(len, lines[:4]))
            self.assertEqual(trace.progress(first_move_end - 1, size), 0)
            self.assertEqual(trace.progress(first_move_end, size), 1)
            self.assertEqual(trace.progress(size, size), 2)

    def test_does_not_map_an_unrecognized_size(self):
        trace = SDTrace(self.plan, revision=5)
        self.assertIsNone(trace.progress(256, 512))


class SDStatusTests(unittest.TestCase):
    def test_reads_position_without_waiting_for_planner(self):
        import threading
        from types import SimpleNamespace
        from app import Handler
        from unittest.mock import patch

        plan = prepare(b"G0 X1 F500\nM3\nG1 X4 F700\nM5", 20, 20, 600)
        trace = SDTrace(plan, revision=5)
        size = sum(len(line) + 2 for line in plan.sd_lines)
        byte = sum(len(line) + 2 for line in plan.sd_lines[:4])
        commands = []

        def command(code, timeout):
            commands.append(code)
            return [f"SD printing byte {byte}/{size}"] if code == "M27" else ["X:1.00 Y:0.00 Count X:80 Y:0"]

        motion = SimpleNamespace(device=object(), command=command, position=[0, 0])
        server = SimpleNamespace(sd_monitor=True, sd_checked=0., motion=motion,
                                 usb_lock=threading.Lock(), sd_trace=trace, sd_status_cache={})
        response = []
        with patch("app.time.monotonic", return_value=10.):
            Handler.sd_status(SimpleNamespace(server=server, respond=lambda status, data: response.append((status, data))))
        self.assertEqual(commands, ["M27", "M114"])
        status, data = response[0]
        self.assertEqual(status, 200)
        self.assertEqual((data["segments_read"], data["revision"], data["planned_xy"]), (1, 5, [1.0, 0.0]))
