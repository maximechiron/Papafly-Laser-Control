"""Convert supported ASCII DXF entities into the console's XY G-code."""

from math import ceil, cos, dist, isfinite, pi, radians, sin, sqrt

from dry_run import arc_geometry, arc_points, numeric
from workspace import bounded, positive


FINISH_LAYER = "PAPAFLY_FINISH"
UNIT_MM = {0: 1, 1: 25.4, 2: 304.8, 4: 1, 5: 10, 6: 1000}


def sections(raw):
    if b"\0" in raw or raw.startswith(b"AutoCAD Binary DXF"):
        raise ValueError("Exporte le dessin en DXF texte (ASCII).")
    lines = raw.decode("latin-1").splitlines()
    if len(lines) % 2:
        raise ValueError("DXF incomplet : groupe sans valeur.")
    pairs = [(int(code), value.strip()) for code, value in zip(lines[::2], lines[1::2])]
    result = {}
    active = None
    for index, (code, value) in enumerate(pairs):
        if (code, value) == (0, "SECTION"):
            if active is not None or index + 1 >= len(pairs) or pairs[index + 1][0] != 2:
                raise ValueError("Section DXF invalide.")
            name = pairs[index + 1][1]
            if name in result:
                raise ValueError("Section DXF dupliquée.")
            active = result[name] = []
        elif (code, value) == (0, "ENDSEC"):
            active = None
        elif active is not None:
            active.append((code, value))
    if active is not None or pairs[-1:] != [(0, "EOF")] or "ENTITIES" not in result:
        raise ValueError("DXF incomplet : section ENTITIES ou fin de fichier manquante.")
    return result


def group_number(fields, code, default=None):
    value = float(fields.get(code, default))
    if not isfinite(value):
        raise ValueError("Coordonnée DXF non finie.")
    return value


def point(fields, x, y):
    return group_number(fields, x), group_number(fields, y)


def arc_edge(start, end, center, clockwise=False):
    return start, end, center, clockwise


def polyline(fields):
    vertices = []
    vertex = None
    for code, value in fields:
        if code == 10:
            vertex = {10: value}
            vertices.append(vertex)
        elif code in (20, 42):
            if vertex is None:
                raise ValueError("Sommet de polyligne DXF invalide.")
            vertex[code] = value
    tags = dict(fields)
    if len(vertices) < 2 or int(tags.get(90, 0)) != len(vertices):
        raise ValueError("Nombre de sommets DXF invalide.")
    return polyline_edges(vertices, bool(int(tags.get(70, 0)) & 1))


def polyline_edges(vertices, closed):
    points = [point(vertex, 10, 20) for vertex in vertices]
    edges = []
    for index in range(len(points) if closed else len(points) - 1):
        start, end = points[index], points[(index + 1) % len(points)]
        bulge = group_number(vertices[index], 42, 0)
        if start == end:
            if bulge:
                raise ValueError("Arc DXF à endpoints identiques avec une courbure.")
            continue
        if not bulge:
            edges.append((start, end, None, False))
            continue
        # The perpendicular offset is chord/2 times cotangent(sweep/2).
        offset = (1 / bulge - bulge) / 4
        x, y = start
        a, b = end
        center = ((x + a) / 2 - (b - y) * offset, (y + b) / 2 + (a - x) * offset)
        edges.append(arc_edge(start, end, center, bulge < 0))
    return edges


def entity_path(kind, fields, vertices=()):
    tags = dict(fields)
    if tuple(group_number(tags, code, default) for code, default in ((210, 0), (220, 0), (230, 1))) != (0, 0, 1):
        raise ValueError(f"{kind} : le DXF doit être dans le plan XY.")
    if any(group_number(tags, code, 0) for code in (30, 31, 38, 39)):
        raise ValueError(f"{kind} : hauteur ou épaisseur DXF non nulle.")
    if int(tags.get(67, 0)):
        raise ValueError("Exporte la géométrie depuis l’espace objet du DXF.")
    if kind == "LINE":
        start, end = point(tags, 10, 20), point(tags, 11, 21)
        return [(start, end, None, False)] if start != end else []
    if kind == "POLYLINE":
        flags = int(tags.get(70, 0))
        if flags & ~129 or any(int(vertex.get(70, 0)) or group_number(vertex, 30, 0) for vertex in vertices):
            raise ValueError("POLYLINE : seules les polylignes 2D simples sont prises en charge.")
        if len(vertices) < 2:
            raise ValueError("POLYLINE : au moins deux sommets sont requis.")
        return polyline_edges(vertices, bool(flags & 1))
    if kind == "LWPOLYLINE":
        return polyline(fields)
    if kind in {"ARC", "CIRCLE"}:
        center = point(tags, 10, 20)
        radius = group_number(tags, 40)
        if radius <= 0:
            raise ValueError("Rayon DXF non positif.")
        x, y = center
        if kind == "CIRCLE":
            start = end = (x + radius, y)
        else:
            start_angle, end_angle = (radians(group_number(tags, code) % 360) for code in (50, 51))
            if start_angle == end_angle:
                raise ValueError("Arc DXF de longueur nulle.")
            start = (x + radius * cos(start_angle), y + radius * sin(start_angle))
            end = (x + radius * cos(end_angle), y + radius * sin(end_angle))
        return [arc_edge(start, end, center)]
    raise ValueError(f"Entité DXF non prise en charge : {kind}.")


def entity_records(pairs):
    kind = None
    fields = []
    for code, value in pairs + [(0, "")]:
        if code == 0:
            if kind:
                yield kind, fields
            kind, fields = value, []
        elif kind:
            fields.append((code, value))


def geometry_records(pairs):
    records = iter(entity_records(pairs))
    for kind, fields in records:
        vertices = []
        if kind == "POLYLINE":
            for next_kind, vertex_fields in records:
                if next_kind == "SEQEND":
                    break
                if next_kind != "VERTEX":
                    raise ValueError("POLYLINE : fin de séquence SEQEND manquante.")
                vertices.append(dict(vertex_fields))
            else:
                raise ValueError("POLYLINE : fin de séquence SEQEND manquante.")
        yield kind, fields, vertices


def classified_paths(raw):
    try:
        split = sections(raw)
        header = split.get("HEADER", [])
        units = next((int(header[index + 1][1]) for index, field in enumerate(header[:-1])
                      if field == (9, "$INSUNITS") and header[index + 1][0] == 70), 0)
        if units not in UNIT_MM:
            raise ValueError("Unité DXF non prise en charge. Exporte le dessin en millimètres.")
        factor = UNIT_MM[units]
        paths, finish = [], []
        for kind, fields, vertices in geometry_records(split["ENTITIES"]):
            path = entity_path(kind, fields, vertices)
            if path:
                (finish if dict(fields).get(8) == FINISH_LAYER else paths).append(path)
        if not paths:
            raise ValueError("Aucun tracé de découpe trouvé dans le DXF.")
        return paths, finish, factor
    except (TypeError, OverflowError) as error:
        raise ValueError("Géométrie DXF invalide.") from error


def paths_from_dxf(raw):
    paths, finish, factor = classified_paths(raw)
    return paths + finish, factor


def route_geometry(path):
    points = [path[0][0]]
    for start, end, center, clockwise in path:
        if center is not None:
            angle, direction, sweep, radius = arc_geometry(start, end, center, clockwise)
            count = ceil(sweep / (pi / 32))
            x, y = center
            points.extend((x + radius * cos(angle + direction * sweep * i / count),
                           y + radius * sin(angle + direction * sweep * i / count))
                          for i in range(1, count))
        points.append(end)
    return points


def inside(point, polygon):
    x, y = point
    contained = False
    for (a, b), (c, d) in zip(polygon, polygon[1:]):
        if (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b):
            contained = not contained
    return contained


def crosses_boundary(path, polygon):
    def orientation(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    for a, b in zip(path, path[1:]):
        for c, d in zip(polygon, polygon[1:]):
            if orientation(a, b, c) * orientation(a, b, d) < 0 and orientation(c, d, a) * orientation(c, d, b) < 0:
                return True
    return False


def optimize_paths(paths, origin):
    geometry = [route_geometry(path) for path in paths]
    areas, sizes, bounds = [], [], []
    for points in geometry:
        x, y = zip(*points)
        bounds.append((min(x), min(y), max(x), max(y)))
        area = abs(sum(a * d - b * c for (a, b), (c, d) in zip(points, points[1:]))) / 2 if points[0] == points[-1] else 0
        areas.append(area)
        sizes.append(sqrt(area) if area else dist((min(x), min(y)), (max(x), max(y))))

    containers = sorted((i for i, area in enumerate(areas) if area > 0), key=areas.__getitem__)
    children = [[] for _ in paths]
    roots = []
    for index, (left, bottom, right, top) in enumerate(bounds):
        for candidate in containers:
            if areas[candidate] <= areas[index]:
                continue
            a, b, c, d = bounds[candidate]
            if not (a <= left and b <= bottom and right <= c and top <= d):
                continue
            polygon = geometry[candidate]
            if all(inside(p, polygon) for p in geometry[index]) and not crosses_boundary(geometry[index], polygon):
                children[candidate].append(index)
                break
        else:
            roots.append(index)

    ordered = []
    cursor = origin
    # Process each piece together. Visit close marks of comparable size
    # before travelling to the next group, then release the parent contour.
    pending = [(roots, None)]
    while pending:
        siblings, parent = pending[-1]
        if not siblings:
            pending.pop()
            if parent is not None:
                ordered.append(paths[parent])
                cursor = paths[parent][-1][1]
            continue
        smallest = min(sizes[i] for i in siblings)
        candidates = (i for i in siblings if sizes[i] <= smallest * 1.05)
        selected = min(candidates, key=lambda i: (dist(cursor, paths[i][0][0]), i))
        siblings.remove(selected)
        pending.append((children[selected], selected))
    return ordered


def convert_dxf(raw, feed, power, travel=None):
    positive(feed, "Vitesse de coupe DXF")
    bounded(power, 1, 100, "Puissance DXF (%)")
    if travel is not None:
        positive(travel, "Avance à vide")
    travel = travel or 3000
    paths, finish, factor = classified_paths(raw)
    if sum(len(path) + 1 for path in paths + finish) > 16000:
        raise ValueError("Le dessin DXF dépasse la capacité de 16 000 segments.")
    min_x = min_y = float("inf")
    for path in paths:
        for start, end, center, clockwise in path:
            bounds = [start, end]
            if center is not None:
                bounds.extend(arc_points(center, arc_geometry(start, end, center, clockwise)))
            min_x = min(min_x, *(x for x, _ in bounds))
            min_y = min(min_y, *(y for _, y in bounds))
    lines = ["G21", "G90", "M5"]
    pwm = power * 255 // 100
    # A Papafly finishing cut is already positioned at the physical roll edges.
    offset_x, offset_y = (0, 0) if finish else (min_x - 5 / factor, min_y - 5 / factor)

    def xy(position):
        x, y = position
        return f"X{numeric((x - offset_x) * factor)} Y{numeric((y - offset_y) * factor)}"

    for path in optimize_paths(paths, (offset_x, offset_y)) + finish:
        start = path[0][0]
        lines.extend((f"G0 {xy(start)} F{travel}", f"M3 S{pwm}"))
        for start, end, center, clockwise in path:
            if center is None:
                lines.append(f"G1 {xy(end)} F{feed}")
            else:
                i, j = ((a-b)*factor for a, b in zip(center, start))
                code = "G2" if clockwise else "G3"
                lines.append(f"{code} {xy(end)} I{numeric(i)} J{numeric(j)} F{feed}")
        lines.append("M5")
    return ("\n".join(lines) + "\n").encode("ascii")
