import io
import unittest

from usb_probe import read_identification


class UsbProbeTests(unittest.TestCase):
    def test_reads_firmware_and_waits_for_ack(self):
        device = io.BytesIO(b"start\necho:busy: processing\nFIRMWARE_NAME:Marlin MACHINE_TYPE:MarlinLaser\nok\n")
        self.assertIn("MACHINE_TYPE:MarlinLaser", read_identification(device, .05))

    def test_rejects_stray_ack(self):
        with self.assertRaises(TimeoutError):
            read_identification(io.BytesIO(b"ok\n"), .01)

    def test_rejects_incomplete_reply(self):
        with self.assertRaises(TimeoutError):
            read_identification(io.BytesIO(b"FIRMWARE_NAME:Marlin\n"), .01)
