import unittest

from dry_run import prepare
from dxf_import import convert_dxf


def dxf(*entities, unit=4):
    prefix = [(0, "SECTION"), (2, "HEADER"), (9, "$INSUNITS"), (70, unit),
              (0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES")]
    pairs = [*prefix, *entities, (0, "ENDSEC"), (0, "EOF")]
    return ("\n".join(f"{key}\n{value}" for key, value in pairs) + "\n").encode()


class DXFImportTests(unittest.TestCase):
    def test_inch_circle_keeps_diameter_and_fits_the_validated_preview(self):
        drawing = dxf((0, "CIRCLE"), (10, -5), (20, 2), (40, 1), unit=1)
        source = convert_dxf(drawing, 800, 25)
        plan = prepare(source, 100, 100, 600)
        self.assertIn("G3 X55.8 Y30.4 I-25.4 J0 F800", plan.sd_lines)
        self.assertIn("M3 S63", plan.sd_lines)
        self.assertEqual(plan.sd_lines[-1], "M5")
        self.assertAlmostEqual(plan.peak[0], 55.8)

    def test_polyline_keeps_closure_and_signed_arcs(self):
        drawing = dxf((0, "LWPOLYLINE"), (90, 3), (70, 1), (10, 0), (20, 0), (42, -1),
                      (10, 10), (20, 0), (10, 5), (20, 8))
        data = convert_dxf(drawing, 600, 50)
        plan = prepare(data, 100, 100, 600)
        self.assertIn("G2 X15 Y5 I5 J0 F600", plan.sd_lines)
        self.assertEqual(plan.final_position, [5, 5])

    def test_rejects_unsupported_and_out_of_bounds_without_partial_conversion(self):
        drawing = dxf((0, "LINE"), (10, 0), (20, 0), (11, 100), (21, 0), (0, "SPLINE"))
        with self.assertRaisesRegex(ValueError, "SPLINE"):
            convert_dxf(drawing, 600, 50)
        drawing = dxf((0, "LINE"), (10, 0), (20, 0), (11, 100), (21, 0))
        with self.assertRaisesRegex(ValueError, "hors de la table"):
            prepare(convert_dxf(drawing, 600, 50), 90, 90, 600)

    def test_imports_r12_vertex_sequences_and_keeps_closed_contours(self):
        drawing = dxf((0, "POLYLINE"), (66, 1), (70, 1),
                      (0, "VERTEX"), (10, 0), (20, 0), (42, 1),
                      (0, "VERTEX"), (10, 10), (20, 0),
                      (0, "VERTEX"), (10, 10), (20, 10),
                      (0, "SEQEND"),
                      (0, "LINE"), (10, 20), (20, 0), (11, 25), (21, 0))
        plan = prepare(convert_dxf(drawing, 800, 30), 100, 100, 600)
        self.assertIn("G3 X15 Y10 I5 J0 F800", plan.sd_lines)
        self.assertIn("G1 X5 Y10 F800", plan.sd_lines)
        self.assertLess(plan.sd_lines.index("G1 X30 Y10 F800"), plan.sd_lines.index("G3 X15 Y10 I5 J0 F800"))
        self.assertEqual(plan.final_position, [5, 10])

    def test_rejects_unterminated_sequences_and_three_dimensional_polylines(self):
        with self.assertRaisesRegex(ValueError, "SEQEND"):
            convert_dxf(dxf((0, "POLYLINE"), (70, 0), (0, "VERTEX"), (10, 0), (20, 0)), 800, 30)
        with self.assertRaisesRegex(ValueError, "2D"):
            convert_dxf(dxf((0, "POLYLINE"), (70, 8), (0, "SEQEND")), 800, 30)

    def test_orders_marks_and_nested_contours_before_outer_cut(self):
        drawing = dxf((0, "CIRCLE"), (10, 0), (20, 0), (40, 20),
                      (0, "CIRCLE"), (10, 5), (20, 0), (40, 3),
                      (0, "CIRCLE"), (10, -5), (20, 0), (40, 1),
                      (0, "LINE"), (10, 4), (20, 0), (11, 4.5), (21, 0))
        result = prepare(convert_dxf(drawing, 800, 30), 100, 100, 600)
        cut = [line for line in result.sd_lines if line.startswith(("G1 ", "G3 "))]
        self.assertEqual(cut, ["G3 X21 Y25 I-1 J0 F800",
                               "G1 X29.5 Y25 F800", "G3 X33 Y25 I-3 J0 F800",
                               "G3 X45 Y25 I-20 J0 F800"])
