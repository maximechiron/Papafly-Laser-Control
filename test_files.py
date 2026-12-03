import unittest

from jobs import parse_job


class JobTests(unittest.TestCase):
    def test_papafly_program(self):
        self.assertEqual(parse_job(b"; demo\r\nG21\r\nM3\r\nG2 X12 Y8 I4 J0\r\nM5"), [
            "G21", "M3", "G2 X12 Y8 I4 J0", "M5",
        ])

    def test_rejects_controller_commands_and_hidden_suffix(self):
        for command in (b"M29", b"m112", b"G1 X2:M29", b"M3 I", b"G1 A2", b"M3 S256", b"M5\x00"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                parse_job(b"G21\n" + command + b"\nM5")

    def test_imports_zero_padded_codes_and_exporter_z_words(self):
        source = b"G00 X1 Y2\nM3\nG01 X3 Z-1\nG02 X4 Y2 I0.5 J0 Z-1\nG03 X3 Y2 I-0.5 J0\nM5"
        self.assertEqual(len(parse_job(source)), 6)

    def test_requires_laser_off_at_end(self):
        with self.assertRaises(ValueError):
            parse_job(b"M3\nG1 X20")


if __name__ == "__main__":
    unittest.main()
