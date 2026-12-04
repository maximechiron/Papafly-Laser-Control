import io
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import Handler
from usb_motion import MotionTest


class ConnectionTests(unittest.TestCase):
    def test_explicit_connection_identifies_without_moving(self):
        motion = MotionTest()
        sent = []
        replies = iter([
            b"FIRMWARE_NAME:Marlin bugfix MACHINE_TYPE:MarlinLaser AXIS_COUNT:2 UUID:example\n",
            b"ok\n",
        ])
        device = SimpleNamespace(port="/dev/ttyUSB0", write=sent.append, readline=lambda: next(replies))
        server = SimpleNamespace(motion=motion, usb_lock=threading.Lock(), sd_monitor=False)
        responses = []
        handler = SimpleNamespace(path="/api/usb-connect", server=server,
                                  authorized=lambda: True, respond=lambda *args: responses.append(args))
        with patch("usb_motion.open_usb", return_value=device) as open_usb:
            for _ in range(2):
                handler.headers = {"Content-Length": "12", "X-Papafly-Request": "1"}
                handler.rfile = io.BytesIO(b"confirm-idle")
                Handler.do_POST(handler)

        open_usb.assert_called_once()
        self.assertEqual(sent, [b"M115\n"])
        self.assertEqual(responses, [(200, {"connected": True, "port": "/dev/ttyUSB0", "focus_pulse": 0})] * 2)
        self.assertIsNone(motion.position)
        self.assertTrue(server.sd_monitor)
        self.assertFalse(server.usb_lock.locked())


    def test_wrong_firmware_does_not_leave_a_published_connection(self):
        motion = MotionTest()
        closed = []
        device = SimpleNamespace(close=lambda: closed.append(True))
        with patch("usb_motion.open_usb", return_value=device), patch("usb_motion.identify_connection", return_value="other"):
            with self.assertRaisesRegex(ValueError, "firmware"):
                motion.connect()
        self.assertIsNone(motion.device)
        self.assertEqual(closed, [True])

    def test_home_request_during_sd_job_keeps_usb_connection(self):
        motion = MotionTest()
        sent = []
        replies = iter([b"SD printing byte 10/20\n", b"ok\n"])
        device = SimpleNamespace(write=sent.append, readline=lambda: next(replies))
        motion.device = device
        server = SimpleNamespace(motion=motion, usb_lock=threading.Lock())
        body = b'{"action":"home","confirm":true}'
        responses = []
        handler = SimpleNamespace(path="/api/usb-motion", server=server,
                                  headers={"Content-Length": str(len(body)), "X-Papafly-Request": "1"},
                                  rfile=io.BytesIO(body), authorized=lambda: True,
                                  respond=lambda *args: responses.append(args))
        Handler.do_POST(handler)

        self.assertEqual(sent, [b"M27\n"])
        self.assertEqual(responses[0][0], 400)
        self.assertIs(motion.device, device)
        self.assertFalse(server.usb_lock.locked())

    def test_short_body_is_rejected_before_it_can_be_imported(self):
        responses = []
        handler = SimpleNamespace(path="/api/dry-file", headers={"Content-Length": "50", "X-Papafly-Request": "1"},
                                  rfile=io.BytesIO(b"G1 X4"), authorized=lambda: True,
                                  respond=lambda *args: responses.append(args))
        Handler.do_POST(handler)
        self.assertEqual(responses, [(400, {"error": "Requête incomplète."})])


    def test_focus_requires_advertised_support_and_idle_controller(self):
        motion = MotionTest()
        sent = []
        with patch.object(motion, "command", side_effect=lambda command, **kw: sent.append(command)):
            with self.assertRaisesRegex(ValueError, "firmware"):
                motion.pulse_focus(2)
            motion.focus_pulse = 1
            with self.assertRaisesRegex(ValueError, "1 à 5"):
                motion.pulse_focus(6)
        self.assertEqual(sent, [])
        with patch.object(motion, "command", return_value=["SD printing byte 10/20"]) as command:
            with self.assertRaises(ValueError):
                motion.pulse_focus(2)
            command.assert_called_once_with("M27")

    def test_focus_uses_a_single_timed_firmware_command(self):
        motion = MotionTest()
        device = SimpleNamespace(close=lambda: None)
        firmware = "FIRMWARE_NAME:Marlin bugfix MACHINE_TYPE:MarlinLaser AXIS_COUNT:2 PAPAFLY_FOCUS:1 UUID:example"
        with patch("usb_motion.open_usb", return_value=device), patch("usb_motion.identify_connection", return_value=firmware):
            motion.connect()
        with patch.object(motion, "command", side_effect=[["Not SD printing"], ["Papafly focus pulse ended"]]) as command:
            motion.pulse_focus(5)
            self.assertEqual([entry.args[0] for entry in command.call_args_list], ["M27", "M799 S12"])
        motion.close()
        self.assertFalse(motion.focus_pulse)


    def test_configurable_firmware_accepts_full_power_with_a_bounded_duration(self):
        motion = MotionTest()
        device = SimpleNamespace(close=lambda: None)
        firmware = "FIRMWARE_NAME:Marlin bugfix MACHINE_TYPE:MarlinLaser AXIS_COUNT:2 PAPAFLY_FOCUS:2 UUID:example"
        with patch("usb_motion.open_usb", return_value=device), patch("usb_motion.identify_connection", return_value=firmware):
            motion.connect()
        with patch.object(motion, "command", side_effect=[["Not SD printing"], ["Papafly focus pulse ended"]]) as command:
            with self.assertRaisesRegex(ValueError, "durée"):
                motion.pulse_focus(100, 1001)
            with self.assertRaisesRegex(ValueError, "durée"):
                motion.pulse_focus(100, 0)
            motion.pulse_focus(100, 350)
            self.assertEqual([entry.args[0] for entry in command.call_args_list], ["M27", "M799 S255 P350"])


if __name__ == "__main__":
    unittest.main()
