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
                                 sd_stopping=False, sd_stop_message="",
                                 usb_lock=threading.Lock(), sd_trace=trace, sd_status_cache={})
        server.usb_lock.acquire()
        Handler.refresh_sd_status(SimpleNamespace(server=server))
        self.assertEqual(commands, ["M27", "M114"])
        data = server.sd_status_cache
        self.assertEqual((data["segments_read"], data["revision"], data["planned_xy"]), (1, 5, [1.0, 0.0]))

    def test_slow_reply_keeps_last_snapshot_and_serial_ownership(self):
        import threading
        from types import SimpleNamespace
        from app import Handler
        from unittest.mock import patch

        release = threading.Event()
        waiting = threading.Event()
        commands = []

        def command(code, timeout):
            commands.append((code, timeout))
            waiting.set()
            release.wait(2)
            return ["Not SD printing"]

        motion = SimpleNamespace(device=object(), command=command, position=[0, 0])
        server = SimpleNamespace(sd_monitor=True, sd_checked=0., motion=motion,
                                 sd_stopping=False, sd_stop_message="",
                                 usb_lock=threading.Lock(), sd_trace=None, sd_polling=False,
                                 sd_status_cache={"state": "reading", "bytes": 20, "size": 200})
        replies = []
        handler = SimpleNamespace(server=server, respond=lambda status, data: replies.append(data))
        handler.refresh_sd_status = lambda: Handler.refresh_sd_status(handler)
        with patch("app.time.monotonic", return_value=10.):
            Handler.sd_status(handler)
        self.assertTrue(waiting.wait(2))
        try:
            with patch("app.time.monotonic", return_value=25.):
                Handler.sd_status(handler)
            self.assertEqual(len(commands), 1)
            self.assertIsNone(commands[0][1])
            self.assertTrue(replies[-1]["waiting"])
            self.assertEqual(replies[-1]["bytes"], 20)
        finally:
            release.set()
        self.assertTrue(server.usb_lock.acquire(timeout=2))
        server.usb_lock.release()
        self.assertEqual(server.sd_status_cache["state"], "idle")

    def test_stop_confirms_sd_idle_and_invalidates_position(self):
        import threading
        from types import SimpleNamespace
        from app import Handler

        commands = []

        def command(code, timeout):
            commands.append(code)
            return ["Not SD printing"] if code == "M27" else []

        trace = SimpleNamespace(active=True)
        motion = SimpleNamespace(command=command, position=[2, 3])
        server = SimpleNamespace(motion=motion, sd_stopping=True, sd_trace=trace, usb_lock=threading.Lock())
        Handler.stop_sd(SimpleNamespace(server=server))
        self.assertEqual(commands, ["M524", "M27", "M5"])
        self.assertEqual(server.sd_status_cache, {"state": "idle"})
        self.assertIsNone(motion.position)
        self.assertFalse(trace.active)
        self.assertFalse(server.sd_stopping)
