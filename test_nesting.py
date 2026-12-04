import unittest

from dry_run import prepare
from dxf_import import entity_records, sections
from nesting import nesting_dxf, nesting_gcode, parse_nesting, validate_nesting


def shape(layer, points):
    body = [(0, "LWPOLYLINE"), (8, layer), (90, len(points)), (70, 1)]
    for x, y in points:
        body.extend(((10, x), (20, y)))
    return body


def dot(layer, x, y):
    return [(0, "POINT"), (8, layer), (10, x), (20, y)]


def dxf(*entities, unit=4):
    pairs = [(0, "SECTION"), (2, "HEADER"), (9, "$INSUNITS"), (70, unit),
             (0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES")]
    for item in entities:
        pairs.extend(item)
    pairs.extend(((0, "ENDSEC"), (0, "EOF")))
    return ("\n".join(f"{key}\n{value}" for key, value in pairs) + "\n").encode()


def place(x, y, angle=0, id="p1"):
    return {"id": id, "x": x, "y": y, "angle": angle}


class NestingTests(unittest.TestCase):
    def setUp(self):
        outer = shape("CUT_OUTLINE", [(10, 10), (40, 10), (40, 30), (10, 30)])
        inner = shape("CUT_INNER", [(14, 14), (18, 14), (18, 18), (14, 18)])
        self.model = parse_nesting(dxf(outer, inner, dot("MARK_LASER", 20, 15), dot("MARK_LASER", 100, 100)))

    def test_imports_normalized_parts_and_keeps_track_of_unassigned_marks(self):
        self.assertEqual(len(self.model["pieces"]), 1)
        piece = self.model["pieces"][0]
        self.assertEqual(piece["origin"], [10, 10])
        self.assertEqual(piece["outline"], [[0, 0], [30, 0], [30, 20], [0, 20], [0, 0]])
        self.assertEqual(piece["marks"][1], {"layer": "MARK_LASER", "points": [[10, 5]]})
        self.assertEqual(self.model["layers"][-1], {"name": "MARK_LASER", "count": 2, "unassigned": 1})
        inch = parse_nesting(dxf(shape("CUT_OUTLINE", [(0, 0), (1, 0), (1, 1), (0, 1)]), unit=1))
        self.assertEqual(inch["pieces"][0]["outline"][2], [25.4, 25.4])

    def test_export_applies_rotation_to_piece_and_mark(self):
        output = nesting_dxf(self.model, [place(1, 2, 90)], ["MARK_LASER"])
        records = list(entity_records(sections(output)["ENTITIES"]))
        self.assertEqual([dict(fields)[8] for _, fields in records], ["CUT_OUTLINE", "MARK_LASER"])
        mark = dict(records[-1][1])
        self.assertEqual((mark[10], mark[20]), ("16", "12"))
        self.assertEqual(len(parse_nesting(output)["pieces"]), 1)

    def test_validates_overlap_gap_and_roll_bounds(self):
        self.assertEqual(validate_nesting(self.model, [place(3, 5), place(35, 5)], 100, 100, 2, 2),
                         {"used_length": 27})
        validate_nesting(self.model, [place(3, 5), place(33, 5)], 100, 100, 2, 0)
        with self.assertRaisesRegex(ValueError, "espacement"):
            validate_nesting(self.model, [place(3, 5), place(34.5, 5)], 100, 100, 2, 2)
        with self.assertRaisesRegex(ValueError, "chevauche"):
            validate_nesting(self.model, [place(3, 5), place(3, 5)], 100, 100, 2, 0)
        with self.assertRaisesRegex(ValueError, "dépasse"):
            validate_nesting(self.model, [place(79, 5, 90)], 100, 100, 2, 2)

    def test_accepts_concave_placement_strictly_outside_solid_outline(self):
        concave = shape("CUT_OUTLINE", [(0, 0), (50, 0), (50, 10), (10, 10), (10, 50), (0, 50)])
        insert = shape("CUT_OUTLINE", [(70, 0), (90, 0), (90, 20), (70, 20)])
        parsed = parse_nesting(dxf(concave, insert))
        validate_nesting(parsed, [place(0, 0), place(12, 12, id="p2")], 70, 70, 0, 2)
        with self.assertRaisesRegex(ValueError, "chevauche"):
            validate_nesting(parsed, [place(0, 0), place(9, 12, id="p2")], 70, 70, 0, 0)

    def test_gcode_places_point_marks_and_holes_before_contour(self):
        output = nesting_gcode(self.model, [place(5, 6)], ["MARK_LASER", "CUT_INNER"], 1000, 40, 600, 3, 2500)
        lines = output.decode().splitlines()
        self.assertEqual(lines[3:7], ["G0 X15 Y11 F2500", "M3 S7", "G4 P20", "M5"])
        self.assertLess(lines.index("G0 X9 Y10 F2500"), lines.index("G0 X5 Y6 F2500"))
        self.assertEqual(lines[-1], "M5")
        self.assertIsNotNone(prepare(output, 100, 100, 600).sd_lines)

    def test_reads_r12_outer_contours_and_keeps_inner_layer(self):
        def polyline(layer, vertices):
            return [(0, "POLYLINE"), (8, layer), (70, 0), (66, 1),
                    *(tag for x, y in vertices for tag in
                      [(0, "VERTEX"), (8, layer), (10, x), (20, y), (70, 0)]),
                    (0, "SEQEND")]

        drawing = dxf(polyline("CUT_OUTLINE", [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]),
                      polyline("CUT_INNER", [(3, 3), (4, 3), (4, 4), (3, 4), (3, 3)]))
        result = parse_nesting(drawing)
        self.assertEqual(len(result["pieces"]), 1)
        self.assertEqual(result["pieces"][0]["marks"][0]["layer"], "CUT_INNER")
        self.assertEqual(result["layers"], [{"name": "CUT_OUTLINE", "count": 1, "unassigned": 0},
                                            {"name": "CUT_INNER", "count": 1, "unassigned": 0}])
