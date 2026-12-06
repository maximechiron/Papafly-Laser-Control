import unittest

from dry_run import prepare
from dxf_import import FINISH_LAYER, convert_dxf, entity_records, sections
from nesting import combine_nesting, finishing_path, group_nesting, nesting_dxf, nesting_gcode, parse_gcode_nesting, parse_nesting, validate_nesting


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

    def test_accepts_cuts_layer_with_small_gap_and_empty_reference_geometry(self):
        outline = [(0, "LWPOLYLINE"), (8, "cuts"), (90, 5), (70, 0)]
        for x, y in ((0, 0), (30, 0), (30, 20), (0, 20), (0, 0.011)):
            outline.extend(((10, x), (20, y)))
        empty = [(0, "LINE"), (8, "text"), (10, 4), (20, 4), (11, 4), (21, 4)]
        model = parse_nesting(dxf(outline, dot("marks", 5, 5), empty))
        self.assertEqual(model["outline_layer"], "cuts")
        self.assertEqual(len(model["pieces"]), 1)
        ring = model["pieces"][0]["outline"]
        self.assertEqual(ring[0], ring[-1])
        self.assertEqual(model["pieces"][0]["marks"][0]["layer"], "marks")
        self.assertEqual(model["layers"][-1]["unassigned"], 1)
        outline[-1] = (20, 0.1)
        with self.assertRaisesRegex(ValueError, "contour fermé"):
            parse_nesting(dxf(outline))

    def test_gcode_import_extracts_arcs_holes_and_marks_without_travel(self):
        raw = (b"G21\nG90\nG0 X-10 Y-10 F3000\nM3 S70\n"
               b"G1 X20 Y-10 F800\nG1 X20 Y20\nG1 X-10 Y20\nG1 X-10 Y-10\nM5\n"
               b"G0 X8 Y5\nM3 S70\nG3 X8 Y5 I-3 J0 F800\nM5\n"
               b"G0 X0 Y5\nM3 S50\nG4 P2\nM5\nG0 X40 Y40\n")
        model = parse_gcode_nesting(raw)
        piece, = model["pieces"]
        self.assertEqual(piece["origin"], [-10, -10])
        self.assertEqual(piece["outline"][-1], [0, 0])
        holes, points = piece["marks"]
        self.assertEqual(holes["layer"], "CUT_INNER")
        self.assertGreater(len(holes["points"]), 20)
        self.assertEqual(points, {"layer": "MARK_GCODE", "points": [[10, 15]]})
        with self.assertRaisesRegex(ValueError, "Aucun contour fermé"):
            parse_gcode_nesting(b"G0 X10 F3000\nM3 S60\nG1 X20 F800\nM5\n")

    def test_gcode_blocks_finish_before_moving_to_the_next_source(self):
        raw = (b"G90\nG0 X2 Y2 F3000\nM3 S35\nG4 P2\nM5\n"
               b"G0 X4 Y4\nM3 S80\nG2 X4 Y4 I1 J0 F800\nM5\n"
               b"G0 X0 Y0\nM3 S80\nG1 X10 F800\nG1 Y10\nG1 X0\nG1 Y0\nM5\n")
        model = combine_nesting([("A.nc", parse_gcode_nesting(raw)), ("B.nc", parse_gcode_nesting(raw))])
        data = nesting_gcode(model, [place(30, 0, id="s2-p1"), place(0, 0)],
                             ["MARK_GCODE", "CUT_INNER"], 1000, 35, None, 10, 2500,
                             finish=[(45, 0), (45, 80)])
        starts = [float(line.split()[1][1:]) for line in data.decode().splitlines() if line.startswith("G0 ")]
        self.assertEqual(starts[0], 2)
        self.assertTrue(4 <= starts[1] < 5)
        self.assertEqual(starts[2], 0)
        self.assertEqual(starts[3], 32)
        self.assertTrue(34 <= starts[4] < 35)
        self.assertEqual(starts[5], 30)
        self.assertEqual(starts[6:], [45])
        self.assertIn(b"G1 X45 Y80 F1000", data)

    def test_group_uses_one_footprint_but_exports_original_outlines(self):
        drawing = dxf(shape("CUT_OUTLINE", [(0, 0), (10, 0), (10, 10), (0, 10)]),
                      shape("CUT_OUTLINE", [(15, 0), (25, 0), (25, 10), (15, 10)]),
                      dot("marks", 5, 5))
        model = parse_nesting(drawing)
        group = {"id": "group-1", "members": ["p1", "p2"]}
        grouped = group_nesting(model, [group])
        piece, = grouped["pieces"]
        self.assertEqual(piece["outline"][2], [25, 10])
        self.assertEqual(len(piece["cut_outlines"]), 2)
        with self.assertRaises(ValueError):
            group_nesting(model, [group, dict(group, id="group-2")])
        placements = [dict(place(5, 5, 90, "group-1"), mirror=True), place(30, 5, 0, "group-1")]
        validate_nesting(grouped, placements, 100, 100, 5, 1)
        exported = parse_nesting(nesting_dxf(grouped, placements, ["marks"]))
        self.assertEqual(len(exported["pieces"]), 4)
        self.assertEqual(sorted(len(piece["marks"]) for piece in exported["pieces"]), [0, 0, 1, 1])
        gcode = nesting_gcode(grouped, placements, [], 700, 30, None, None, 3000)
        self.assertEqual(gcode.count(b"M3 S76"), 4)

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
                         {"used_length": 27, "used_x": 67})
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
        self.assertEqual(lines[7], "G0 X13 Y10 F2500")
        self.assertIn("G1 X35 Y6 F1000", lines[14:])
        self.assertEqual(lines[-1], "M5")
        self.assertIsNotNone(prepare(output, 100, 100, 600).sd_lines)

    def test_calibrated_dwell_after_every_laser_activation(self):
        outer = shape("CUT_OUTLINE", [(0, 0), (40, 0), (40, 30), (0, 30)])
        label = [(0, "LINE"), (8, "MARK_TEXT"), (10, 4), (20, 4), (11, 6), (21, 6)]
        model = parse_nesting(dxf(outer, label, dot("MARK_TEXT", 8, 8)))
        data = nesting_gcode(model, [place(5, 5)], ["MARK_TEXT"], 1000, 50, 400, 10, 2500,
                             mark_duration=2, finish=[(50, 0), (50, 50)])
        lines = data.decode().splitlines()
        activations = [index for index, line in enumerate(lines) if line.startswith("M3 ")]
        self.assertEqual(len(activations), 4)
        self.assertTrue(all(lines[index + 1] == "G4 P2" for index in activations))
        self.assertTrue(any(line.endswith("F400") for line in lines))
        self.assertIsNotNone(prepare(data, 100, 100, 600).sd_lines)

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


    def test_placement_can_touch_origin_with_margin_at_far_edges(self):
        drawing = dxf(shape("CUT_OUTLINE", [(0, 0), (95, 0), (95, 75), (0, 75)]))
        model = parse_nesting(drawing)
        layout = validate_nesting(model, [place(0, 0)], 100, 80, 5, 5)
        self.assertEqual(layout, {"used_length": 80, "used_x": 100})
        for x, y in ((1, 0), (0, 1)):
            with self.assertRaisesRegex(ValueError, "dépasse"):
                validate_nesting(model, [place(x, y)], 100, 80, 5, 5)

    def test_roll_finishing_cut_uses_actual_x_and_runs_last(self):
        placement = [place(9, 6, 90)]
        layout = validate_nesting(self.model, placement, 100, 80, 5, 5)
        finish = finishing_path("roll", used_x=layout["used_x"], length=80, margin=5)
        self.assertEqual(finish, ((34, 0), (34, 80)))
        program = nesting_gcode(self.model, placement, ["CUT_INNER"], 810, 90, None, None, 3100,
                               power_cap=18, finish=finish)
        self.assertEqual(program.splitlines()[-4:], [b"G0 X34 Y0 F3100", b"M3 S45", b"G1 X34 Y80 F810", b"M5"])
        self.assertIsNotNone(prepare(program, 100, 80, 600).sd_lines)

    def test_frame_is_on_reserved_layer_and_clears_the_origin(self):
        placement = [place(5, 6)]
        finish = finishing_path("frame", used_x=40, length=80, margin=5)
        self.assertEqual(finish, ((40, 0), (40, 80), (0, 80)))
        drawing = nesting_dxf(self.model, placement, ["CUT_INNER"], finish=finish)
        self.assertEqual([dict(fields)[8] for _, fields in entity_records(sections(drawing)["ENTITIES"])],
                         ["CUT_OUTLINE", "CUT_INNER", FINISH_LAYER])
        self.assertEqual([layer["name"] for layer in parse_nesting(drawing)["layers"]], ["CUT_OUTLINE", "CUT_INNER"])
        converted = convert_dxf(drawing, 810, 50)
        self.assertEqual(converted.splitlines()[-5:], [
            b"G0 X40 Y0 F3000", b"M3 S127", b"G1 X40 Y80 F810",
            b"G1 X0 Y80 F810", b"M5"])

    def test_active_finishing_cut_requires_clearance(self):
        with self.assertRaisesRegex(ValueError, "marge"):
            finishing_path("roll", used_x=40, length=80, margin=0)
        with self.assertRaisesRegex(ValueError, "Finition"):
            finishing_path("other", used_x=40, length=80, margin=5)
        self.assertEqual(finishing_path("none", used_x=40, length=80, margin=0), ())


    def test_reflection_precedes_rotation_and_moves_marks_with_the_asymmetric_outline(self):
        points = [(0, 0), (10, 0), (10, 3), (3, 3), (3, 10), (0, 10)]
        model = parse_nesting(dxf(shape("CUT_OUTLINE", points), dot("MARK_LASER", 2, 7)))
        placement = [dict(place(5, 6, 90), mirror=True)]
        validate_nesting(model, placement, 30, 30, 3, 2)
        drawing = nesting_dxf(model, placement, ["MARK_LASER"])
        records = list(entity_records(sections(drawing)["ENTITIES"]))
        outline = [(10, "15"), (20, "16"), (10, "15"), (20, "6"), (10, "12"), (20, "6"),
                   (10, "12"), (20, "13"), (10, "5"), (20, "13"), (10, "5"), (20, "16")]
        self.assertEqual([pair for pair in records[0][1] if pair[0] in (10, 20)], outline)
        mark = dict(records[1][1])
        self.assertEqual((mark[10], mark[20]), ("8", "14"))
        gcode = nesting_gcode(model, placement, ["MARK_LASER"], 800, 40, 600, 5, 2500)
        self.assertIn(b"G0 X8 Y14 F2500", gcode)
        self.assertIn(b"G1 X12 Y13 F800", gcode)
        self.assertIsNotNone(prepare(gcode, 30, 30, 600).sd_lines)

    def test_placement_validation_accounts_for_reflected_notch(self):
        points = [(0, 0), (10, 0), (10, 3), (3, 3), (3, 10), (0, 10)]
        small = [(30, 0), (32, 0), (32, 2), (30, 2)]
        model = parse_nesting(dxf(shape("CUT_OUTLINE", points), shape("CUT_OUTLINE", small)))
        insert = place(2, 6, id="p2")
        validate_nesting(model, [dict(place(1, 1), mirror=True), insert], 30, 30, 0, 1)
        with self.assertRaisesRegex(ValueError, "chevauche"):
            validate_nesting(model, [place(1, 1), insert], 30, 30, 0, 1)
        with self.assertRaisesRegex(ValueError, "miroir"):
            validate_nesting(model, [dict(place(1, 1), mirror=1)], 30, 30, 0, 1)

