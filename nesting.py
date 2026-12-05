"""Read Papafly pattern pieces and export validated textile layouts."""

from collections import Counter
import math

from dry_run import arc_geometry, arc_sample_count, numeric, prepare
from dxf_import import FINISH_LAYER, UNIT_MM, entity_path, geometry_records, group_number, inside, point, sections
from workspace import bounded, positive


OUTLINE = "CUT_OUTLINE"
INNER = "CUT_INNER"
EPSILON = 0.000001
CUTS_CLOSURE_MM = 0.02


def bounds(points):
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def encloses(outer, inner, gap=0):
    a, b, c, d = outer
    x, y, z, w = inner
    return (a + gap - EPSILON <= x and b + gap - EPSILON <= y
            and z <= c - gap + EPSILON and w <= d - gap + EPSILON)


def signed_area(points):
    x, y = points[0]
    return sum((a - x) * (d - y) - (b - y) * (c - x)
               for (a, b), (c, d) in zip(points, points[1:])) / 2


def distance_to_edge_squared(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length)) if length else 0
    return (p[0] - a[0] - t * dx) ** 2 + (p[1] - a[1] - t * dy) ** 2


def on_boundary(p, polygon):
    return any(distance_to_edge_squared(p, a, b) <= EPSILON ** 2
               for a, b in zip(polygon, polygon[1:]))


def within(p, polygon):
    return inside(p, polygon) or on_boundary(p, polygon)


def flatten(path, factor):
    """Sample curves to a maximum sagitta of 0.02 mm for the polygon model."""
    points = [path[0][0]]
    for start, end, center, clockwise in path:
        if center is not None:
            angle, direction, sweep, radius = arc_geometry(start, end, center, clockwise)
            count = arc_sample_count(radius * factor, sweep, .02)
            x, y = center
            points.extend((x + radius * math.cos(angle + direction * sweep * i / count),
                           y + radius * math.sin(angle + direction * sweep * i / count))
                          for i in range(1, count))
        points.append(end)
    return [(x * factor, y * factor) for x, y in points]


def contour(data, kind, fields, factor, vertices):
    if kind == "POINT":
        if (group_number(data, 30, 0) != 0 or int(data.get(67, 0))
                or tuple(group_number(data, code, default) for code, default in
                         ((210, 0), (220, 0), (230, 1))) != (0, 0, 1)):
            raise ValueError("POINT : le marquage doit être dans le plan XY de l’espace objet.")
        return [tuple(n * factor for n in point(data, 10, 20))]
    path = entity_path(kind, fields, vertices)
    return flatten(path, factor) if path else []


def local_points(points, origin):
    x, y = origin
    return [[round(a - x, 6), round(b - y, 6)] for a, b in points]


def parse_nesting(raw):
    try:
        split = sections(raw)
        header = split.get("HEADER", [])
        units = next((int(header[i + 1][1]) for i, pair in enumerate(header[:-1])
                      if pair == (9, "$INSUNITS") and header[i + 1][0] == 70), 0)
        if units not in UNIT_MM:
            raise ValueError("Unité DXF non prise en charge. Exporte le dessin en millimètres.")
        factor = UNIT_MM[units]
        piece_shapes, annotations = [], []
        counts, unassigned = Counter(), Counter()
        records = list(geometry_records(split["ENTITIES"]))
        layer_names = {dict(fields).get(8, "0") for _, fields, _ in records}
        outline_layer = OUTLINE if OUTLINE in layer_names else next(
            (name for name in sorted(layer_names) if name.casefold() == "cuts"), OUTLINE)
        for kind, fields, vertices in records:
            tags = dict(fields)
            source_layer = tags.get(8, "0")
            layer = OUTLINE if source_layer == outline_layer else source_layer
            if layer == FINISH_LAYER:
                continue
            counts[layer] += 1
            if kind not in {"LWPOLYLINE", "POLYLINE", "LINE", "CIRCLE", "ARC", "POINT"}:
                if layer == OUTLINE:
                    raise ValueError(f"{OUTLINE} : entité {kind} non prise en charge.")
                unassigned[layer] += 1
                continue
            points = contour(tags, kind, fields, factor, vertices)
            if not points and layer != OUTLINE:
                unassigned[layer] += 1
                continue
            if not points or any(not math.isfinite(n) or abs(n) > 10 ** 9 for xy in points for n in xy):
                raise ValueError(f"{layer} : tracé DXF dégénéré ou dimensions hors plage.")
            if layer == OUTLINE:
                if (outline_layer != OUTLINE and kind in {"POLYLINE", "LWPOLYLINE"}
                        and len(points) >= 3 and points[0] != points[-1]
                        and math.dist(points[-1], points[0]) <= CUTS_CLOSURE_MM):
                    points.append(points[0])
                if len(points) < 4 or points[0] != points[-1] or abs(signed_area(points)) <= EPSILON:
                    raise ValueError(f"{outline_layer} : chaque pièce doit avoir un contour fermé.")
                if len(piece_shapes) >= 500:
                    raise ValueError("Le fichier contient plus de 500 pièces.")
                piece_shapes.append((points, bounds(points)))
            else:
                annotations.append((layer, points))
    except (TypeError, OverflowError) as error:
        raise ValueError("Géométrie DXF invalide.") from error
    if not piece_shapes:
        raise ValueError(f"Aucune pièce trouvée sur le calque {OUTLINE}.")
    pieces = [{"id": f"p{i}", "label": f"Pièce {i}", "origin": list(box[:2]),
               "outline": local_points(polygon, box[:2]), "marks": []}
              for i, (polygon, box) in enumerate(piece_shapes, 1)]
    for layer, points in annotations:
        box = bounds(points)
        owners = [
            i for i, (polygon, piece_box) in enumerate(piece_shapes)
            if encloses(piece_box, box) and all(within(p, polygon) for p in points)
            and not proper_crossing(points, polygon)
        ]
        if len(owners) != 1:
            unassigned[layer] += 1
            continue
        i = owners[0]
        pieces[i]["marks"].append({"layer": layer, "points": local_points(points, piece_shapes[i][1][:2])})
    return {"pieces": pieces, "outline_layer": outline_layer,
            "layers": [{"name": layer, "count": count, "unassigned": unassigned[layer]}
                       for layer, count in counts.items()]}


GCODE_MARKS = "MARK_GCODE"


def parse_gcode_nesting(raw):
    paths = []
    prepare(raw, 2500, 1700, 600, geometry_paths=paths)
    for points in paths:
        if len(points) >= 4 and math.dist(points[0], points[-1]) <= CUTS_CLOSURE_MM:
            points[-1] = points[0]
    rings = [(points, bounds(points), abs(signed_area(points))) for points in paths
             if len(points) >= 4 and points[0] == points[-1] and abs(signed_area(points)) > EPSILON]
    if not rings:
        raise ValueError("Aucun contour fermé parcouru laser allumé dans ce G-code.")
    if len(rings) > 500:
        raise ValueError("Le fichier contient plus de 500 contours fermés.")

    def contains(outer, inner, box):
        return encloses(outer[1], box) and all(within(p, outer[0]) for p in inner) and not proper_crossing(inner, outer[0])

    # The smallest enclosing ring is the parent. Odd levels are cutouts;
    # shapes at even levels are individual pieces.
    depths = {}
    pieces, by_ring = [], {}
    counts, unassigned = Counter(), Counter()
    for index in sorted(range(len(rings)), key=lambda index: -rings[index][2]):
        points, box, area = rings[index]
        possible = [other for other in depths if rings[other][2] > area + EPSILON
                    and contains(rings[other], points, box)]
        parent = min(possible, key=lambda other: rings[other][2], default=None)
        depth = depths[index] = 0 if parent is None else depths[parent] + 1
        if depth % 2:
            counts[INNER] += 1
            owner = by_ring[parent]
            owner["marks"].append({"layer": INNER, "points": local_points(points, owner["origin"])})
        else:
            counts[OUTLINE] += 1
            piece = {"id": f"p{len(pieces) + 1}", "label": f"Pièce {len(pieces) + 1}",
                     "origin": list(box[:2]), "outline": local_points(points, box[:2]), "marks": [], "gcode_source": 1}
            by_ring[index] = piece
            pieces.append(piece)

    ring_ids = {id(points) for points, _, _ in rings}
    for path in paths:
        if id(path) in ring_ids:
            continue
        counts[GCODE_MARKS] += 1
        box = bounds(path)
        owners = [index for index in by_ring if contains(rings[index], path, box)]
        if len(owners) != 1:
            unassigned[GCODE_MARKS] += 1
        else:
            piece = by_ring[owners[0]]
            piece["marks"].append({"layer": GCODE_MARKS, "points": local_points(path, piece["origin"])})
    return {"pieces": pieces, "outline_layer": "Contours G-code",
            "layers": [{"name": layer, "count": count, "unassigned": unassigned[layer]}
                       for layer, count in counts.items()]}


def combine_nesting(models):
    if len(models) == 1:
        return models[0][1]
    result = {"pieces": [], "outline_layer": "Contours importés", "layers": []}
    layers = {}
    offset = 0
    for source_index, (name, model) in enumerate(models, 1):
        left = min(piece["origin"][0] for piece in model["pieces"])
        bottom = min(piece["origin"][1] for piece in model["pieces"])
        right = left
        for piece in model["pieces"]:
            x, y = piece["origin"]
            right = max(right, x + max(px for px, _ in piece["outline"]))
            identifier = piece["id"] if source_index == 1 else f"s{source_index}-{piece['id']}"
            info = dict(piece, id=identifier, label=f"{name} · {piece['label']}",
                        origin=[x - left + offset, y - bottom])
            if "gcode_source" in piece:
                info["gcode_source"] = source_index
            result["pieces"].append(info)
        offset += right - left + 30
        for layer in model["layers"]:
            entry = layers.setdefault(layer["name"], dict(name=layer["name"], count=0, unassigned=0))
            entry["count"] += layer["count"]
            entry["unassigned"] += layer["unassigned"]
    if len(result["pieces"]) > 500:
        raise ValueError("Les fichiers sélectionnés contiennent plus de 500 pièces.")
    result["layers"] = list(layers.values())
    return result


def group_nesting(model, groups):
    if not isinstance(groups, list) or len(groups) > 250:
        raise ValueError("Groupes de pièces invalides.")
    pieces = {piece["id"]: piece for piece in model["pieces"]}
    grouped = set()
    composite = []
    identifiers = set(pieces)
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("Groupe invalide.")
        identifier, members = group.get("id"), group.get("members")
        if (not isinstance(identifier, str) or not identifier.startswith("group-") or len(identifier) > 30
                or identifier in identifiers or not isinstance(members, list) or not 2 <= len(members) <= 500
                or any(not isinstance(member, str) or member not in pieces for member in members)
                or len(set(members)) != len(members) or grouped.intersection(members)):
            raise ValueError("Un groupe doit réunir des pièces distinctes du patron.")
        identifiers.add(identifier)
        grouped.update(members)
        selected = [pieces[member] for member in members]
        absolute = lambda path, origin: [(x + origin[0], y + origin[1]) for x, y in path]
        outlines = [absolute(piece["outline"], piece["origin"]) for piece in selected]
        x, y, right, top = bounds([point for outline in outlines for point in outline])
        width, height = right - x, top - y
        composite.append(dict(id=identifier, label=f"Groupe de {len(members)} pièces", origin=[x, y],
                              outline=[[0, 0], [width, 0], [width, height], [0, height], [0, 0]],
                              cut_outlines=[local_points(path, (x, y)) for path in outlines],
                              marks=[dict(mark, points=local_points(absolute(mark["points"], piece["origin"]), (x, y)))
                                     for piece in selected for mark in piece["marks"]]))
    return dict(model, pieces=[piece for piece in model["pieces"] if piece["id"] not in grouped] + composite)


def finite(value):
    return type(value) in (float, int) and abs(value) <= 10 ** 6


def rotation(point, angle, mirror=False):
    x, y = point
    if mirror:
        x = -x
    if angle == 90:
        return -y, x
    if angle == 180:
        return -x, -y
    if angle == 270:
        return y, -x
    return x, y


def placed_pieces(model, placements):
    if not isinstance(placements, list) or not 1 <= len(placements) <= 500:
        raise ValueError("Indique de 1 à 500 placements à exporter.")
    by_id = {piece["id"]: piece for piece in model["pieces"]}
    for placement in placements:
        if not isinstance(placement, dict):
            raise ValueError("Placement invalide.")
        identifier = placement.get("id")
        if not isinstance(identifier, str) or identifier not in by_id:
            raise ValueError("Pièce inconnue dans le placement.")
        x, y, angle = (placement.get(key) for key in ("x", "y", "angle"))
        if not finite(x) or not finite(y) or min(x, y) < 0 or type(angle) is not int or angle not in (0, 90, 180, 270):
            raise ValueError("Position ou rotation invalide.")
        mirror = placement.get("mirror", False)
        if type(mirror) is not bool:
            raise ValueError("Symétrie miroir invalide.")
        piece = by_id[identifier]
        rotated = [rotation(p, angle, mirror) for p in piece["outline"]]
        a, b, _, _ = bounds(rotated)

        def transform(u, v):
            return round(x + u - a, 6), round(y + v - b, 6)

        outline = [transform(*p) for p in rotated]
        yield {"label": piece["label"], "outline": outline,
               "gcode_source": piece.get("gcode_source"), "group_instance": "cut_outlines" in piece,
               "cut_outlines": [[transform(*rotation(p, angle, mirror)) for p in path]
                                for path in piece["cut_outlines"]] if "cut_outlines" in piece else [outline],
               "marks": [{"layer": mark["layer"], "points": [transform(*rotation(p, angle, mirror)) for p in mark["points"]]}
                         for mark in piece["marks"]]}


def cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def opposite(a, b):
    return a < -EPSILON and b > EPSILON or b < -EPSILON and a > EPSILON


def near_boxes(a, b, gap):
    return (a[0] <= b[2] + gap and b[0] <= a[2] + gap
            and a[1] <= b[3] + gap and b[1] <= a[3] + gap)


def proper_crossing(path, polygon):
    edges = [(c, d, bounds((c, d))) for c, d in zip(polygon, polygon[1:])]
    for a, b in zip(path, path[1:]):
        box = bounds((a, b))
        if any(near_boxes(box, edge_box, 0) and opposite(cross(a, b, c), cross(a, b, d))
               and opposite(cross(c, d, a), cross(c, d, b)) for c, d, edge_box in edges):
            return True
    return False


def collision(first, second, gap):
    area_direction = signed_area(first) * signed_area(second)
    squared = max(0, gap - EPSILON) ** 2
    edges = [(c, d, bounds((c, d))) for c, d in zip(second, second[1:])]
    for a, b in zip(first, first[1:]):
        box = bounds((a, b))
        dx, dy = b[0] - a[0], b[1] - a[1]
        axis = 0 if abs(dx) >= abs(dy) else 1
        span = b[axis] - a[axis]
        contacts = []
        for c, d, edge_box in edges:
            if not near_boxes(box, edge_box, gap):
                continue
            c_side, d_side = cross(a, b, c), cross(a, b, d)
            if opposite(c_side, d_side) and opposite(cross(c, d, a), cross(c, d, b)):
                return True
            if squared and any(distance_to_edge_squared(p, start, end) < squared
                               for p, start, end in ((c, a, b), (d, a, b), (a, c, d), (b, c, d))):
                return True
            if not squared and span:
                for p, side in ((c, c_side), (d, d_side)):
                    if abs(side) <= EPSILON and box[axis] < p[axis] < box[axis + 2]:
                        contacts.append((p[axis] - a[axis]) / span)
            if abs(c_side) <= EPSILON and abs(d_side) <= EPSILON:
                common = min(box[axis + 2], edge_box[axis + 2]) - max(box[axis], edge_box[axis])
                # Coincident edges can separate adjacent pieces. Interiors
                # on the same side of a shared edge imply an overlap.
                if common > EPSILON and (dx * (d[0] - c[0]) + dy * (d[1] - c[1])) * area_direction > 0:
                    return True
        if contacts:
            # A segment can enter through the exact vertex of a second
            # polygon without recording a proper edge crossing.
            intervals = [0, *sorted(set(contacts)), 1]
            for low, high in zip(intervals, intervals[1:]):
                t = (low + high) / 2
                p = (a[0] + dx * t, a[1] + dy * t)
                if inside(p, second) and not on_boundary(p, second):
                    return True
    return (any(inside(p, second) and not on_boundary(p, second) for p in first[:-1])
            or any(inside(p, first) and not on_boundary(p, first) for p in second[:-1]))


def validate_nesting(model, placements, width, length, margin, gap):
    if not all(finite(n) for n in (width, length, margin, gap)) or min(width, length) <= 0 or min(margin, gap) < 0:
        raise ValueError("Dimensions, marge ou espacement invalides.")
    roll = 0, 0, width, length
    checked = []
    used_x = used_y = 0
    for piece in placed_pieces(model, placements):
        polygon = piece["outline"]
        box = bounds(polygon)
        if not encloses(roll, box, margin):
            raise ValueError(f"{piece['label']} dépasse la zone de placement.")
        for other_polygon, other_box in checked:
            if near_boxes(box, other_box, gap) and collision(polygon, other_polygon, gap):
                raise ValueError(f"{piece['label']} chevauche une pièce ou ne respecte pas l’espacement.")
        checked.append((polygon, box))
        used_x, used_y = max(used_x, box[2]), max(used_y, box[3])
    return {"used_length": round(used_y + margin, 6),
            "used_x": min(width, round(used_x + margin, 6))}


def finishing_path(mode, *, used_x, length, margin):
    if mode not in ("none", "roll", "frame"):
        raise ValueError("Finition de planche invalide.")
    if mode == "none":
        return ()
    if margin <= EPSILON:
        raise ValueError("Prévois une marge périphérique positive pour la finition.")
    right, top = (used_x, 0), (used_x, length)
    if mode == "roll":
        return right, top
    return (0, 0), right, top, (0, length), (0, 0)


def selection(model, layers):
    names = {layer["name"] for layer in model["layers"]}
    if not isinstance(layers, list) or any(not isinstance(layer, str) or layer not in names for layer in layers):
        raise ValueError("Sélection de calques invalide.")
    return set(layers)


def nesting_dxf(model, placements, layers, *, finish=()):
    chosen = selection(model, layers)
    layer_names = chosen | {OUTLINE, "0"}
    if finish:
        layer_names.add(FINISH_LAYER)
    lines = []

    def emit(*values):
        lines.extend(str(v) for v in values)

    def layer_text(value):
        return "".join(c if ord(c) < 128 else r"\U+%04X" % ord(c) for c in value)

    emit(0, "SECTION", 2, "HEADER", 9, "$ACADVER", 1, "AC1015", 9, "$INSUNITS", 70, 4, 0, "ENDSEC")
    emit(0, "SECTION", 2, "TABLES", 0, "TABLE", 2, "LAYER", 70, len(layer_names))
    for layer in sorted(layer_names):
        emit(0, "LAYER", 100, "AcDbSymbolTableRecord", 100, "AcDbLayerTableRecord",
             2, layer_text(layer), 70, 0, 62, 7, 6, "CONTINUOUS")
    emit(0, "ENDTAB", 0, "ENDSEC", 0, "SECTION", 2, "ENTITIES")
    def write_geometry(layer, points):
        if len(points) == 1:
            x, y = points[0]
            emit(0, "POINT", 100, "AcDbEntity", 8, layer_text(layer), 100, "AcDbPoint",
                 10, numeric(x), 20, numeric(y), 30, 0)
            return
        closed = points[0] == points[-1]
        vertices = points[:-1] if closed else points
        emit(0, "LWPOLYLINE", 100, "AcDbEntity", 8, layer_text(layer), 100, "AcDbPolyline",
             90, len(vertices), 70, int(closed))
        for x, y in vertices:
            emit(10, numeric(x), 20, numeric(y))

    for piece in placed_pieces(model, placements):
        for outline in piece["cut_outlines"]:
            write_geometry(OUTLINE, outline)
        for mark in piece["marks"]:
            if mark["layer"] in chosen:
                write_geometry(mark["layer"], mark["points"])
    if finish:
        write_geometry(FINISH_LAYER, finish)
    emit(0, "ENDSEC", 0, "EOF")
    return ("\n".join(lines) + "\n").encode("ascii")


def nesting_gcode(model, placements, layers, feed, power, mark_feed, mark_power, travel, *,
                  power_cap=None, mark_duration=None, finish=()):
    chosen = selection(model, layers)
    positive(feed, "Vitesse de coupe")
    positive(travel, "Vitesse à vide")
    limit = 100 if power_cap is None else bounded(power_cap, 1, 100, "Plafond matière (%)")
    cut = min(bounded(power, 1, 100, "Puissance de coupe (%)"), limit) * 255 // 100
    delay = None if mark_duration is None else bounded(mark_duration, 1, 1000, "Impulsion matière (ms)")
    placed = list(placed_pieces(model, placements))
    marks = [mark["points"] for piece in placed for mark in piece["marks"]
             if mark["layer"] in chosen - {OUTLINE, INNER}]
    if marks:
        if any(len(points) > 1 for points in marks):
            positive(mark_feed, "Vitesse de marquage")
        engrave = min(bounded(mark_power, 1, 100, "Puissance de marquage (%)"), limit) * 255 // 100

    lines = ["G21", "G90", "M5"]
    position = (0, 0)

    def xy(p):
        return f"X{numeric(p[0])} Y{numeric(p[1])}"

    def write_path(points, pwm, speed):
        nonlocal position
        lines.extend((f"G0 {xy(points[0])} F{travel}", f"M3 S{pwm}"))
        if delay is not None or len(points) == 1:
            lines.append(f"G4 P{delay if delay is not None else 20}")
        lines.extend(f"G1 {xy(p)} F{speed}" for p in points[1:])
        lines.append("M5")
        position = points[-1]

    def distance(point):
        return (point[0] - position[0]) ** 2 + (point[1] - position[1]) ** 2

    def entry(points):
        if len(points) > 2 and points[0] == points[-1]:
            return min(range(len(points) - 1), key=lambda index: distance(points[index]))
        return -1 if distance(points[-1]) < distance(points[0]) else 0

    def begin_nearby(points, start):
        if start == -1:
            return points[::-1]
        if start:
            return points[start:-1] + points[:start + 1]
        return points

    def write_group(paths, pwm, speed):
        pending = list(paths)
        while pending:
            choices = ((index, entry(points)) for index, points in enumerate(pending))
            index, start = min(choices, key=lambda pair: distance(pending[pair[0]][pair[1]]))
            write_path(begin_nearby(pending.pop(index), start), pwm, speed)

    blocks = {}
    for index, piece in enumerate(placed):
        if piece["group_instance"]:
            # Several copies of the same motif are separate physical blocks.
            key = ("group", index)
        elif piece["gcode_source"] is not None:
            key = ("gcode", piece["gcode_source"])
        else:
            key = ("dxf", None)
        block = blocks.setdefault(key, ([], [], []))
        for mark in piece["marks"]:
            if mark["layer"] in chosen:
                if mark["layer"] == INNER:
                    block[1].append(mark["points"])
                elif mark["layer"] != OUTLINE:
                    block[0].append(mark["points"])
        block[2].extend(piece["cut_outlines"])

    pending = list(blocks.values())
    for _, holes, _ in pending:
        holes.sort(key=lambda points: abs(signed_area(points)))

    def block_distance(block):
        marking, holes, outlines = block
        first = marking or holes[:1] or outlines
        return min(distance(points[entry(points)]) for points in first)

    while pending:
        index = min(range(len(pending)), key=lambda index: block_distance(pending[index]))
        marking, holes, outlines = pending.pop(index)
        if marking:
            write_group(marking, engrave, mark_feed)
        for points in holes:
            write_path(begin_nearby(points, entry(points)), cut, feed)
        write_group(outlines, cut, feed)
    if finish:
        write_path(finish, cut, feed)
    return ("\n".join(lines) + "\n").encode("ascii")
