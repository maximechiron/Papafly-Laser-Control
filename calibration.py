"""Generate table-bounded, laser-marked speed samples."""

from math import floor, hypot

from dry_run import numeric
from workspace import bounded, positive


# Single-stroke numerals on a 2 by 3 mm grid. Some need a second stroke.
DIGITS = {
    "0": (((0, 0), (2, 0), (2, 3), (0, 3), (0, 0)),),
    "1": (((0, 2), (1, 3), (1, 0)),),
    "2": (((0, 3), (2, 3), (2, 1.5), (0, 1.5), (0, 0), (2, 0)),),
    "3": (((0, 3), (2, 3), (2, 0), (0, 0)), ((0, 1.5), (2, 1.5))),
    "4": (((0, 3), (0, 1.5), (2, 1.5)), ((2, 3), (2, 0))),
    "5": (((2, 3), (0, 3), (0, 1.5), (2, 1.5), (2, 0), (0, 0)),),
    "6": (((2, 3), (0, 3), (0, 0), (2, 0), (2, 1.5), (0, 1.5)),),
    "7": (((0, 3), (2, 3), (0.5, 0)),),
    "8": (((0, 0), (2, 0), (2, 3), (0, 3), (0, 0)), ((0, 1.5), (2, 1.5))),
    "9": (((2, 0), (2, 3), (0, 3), (0, 1.5), (2, 1.5)),),
}


def broken_stroke(stroke, mark, space):
    segments = []
    length = 0
    for (x, y), (a, b) in zip(stroke, stroke[1:]):
        distance = hypot(a - x, b - y)
        if distance:
            segments.append((length, length + distance, x, y, (a - x) / distance, (b - y) / distance))
            length += distance
    if not segments:
        return
    mark = min(mark, length)
    pitch = mark + space
    available = length if stroke[0] == stroke[-1] else length + space
    count = max(1, floor(available / pitch))
    offset = (length - (count - 1) * pitch - mark) / 2
    for index in range(count):
        start = offset + index * pitch
        end = start + mark
        path = []
        for lo, hi, x, y, dx, dy in segments:
            a, b = max(lo, start), min(hi, end)
            if b - a <= 0.000001:
                continue
            if not path:
                path.append((x + dx * (a - lo), y + dy * (a - lo)))
            path.append((x + dx * (b - lo), y + dy * (b - lo)))
        if len(path) >= 2:
            yield tuple(path)


def sample_paths(speed, dash_length, stroke_spacing=0.9):
    label = str(speed)
    yield ((0, 1.5), (1.2, 1.5))
    yield ((0.6, 0.9), (0.6, 2.1))
    for index, digit in enumerate(label):
        for stroke in DIGITS[digit]:
            placed = tuple((x + 2 + index * 3, y) for x, y in stroke)
            if index == 0:
                yield placed
            elif index == 1:
                yield from broken_stroke(placed, mark=0.65, space=stroke_spacing)
            else:
                yield from broken_stroke(placed, mark=0.12, space=stroke_spacing)
    dash_start = 2 + len(label) * 3
    yield ((dash_start, 1.5), (dash_start + dash_length, 1.5))


def speed_pattern(params, width, height):
    if not isinstance(params, dict):
        raise ValueError("Paramètres d’étalonnage invalides.")
    minimum = positive(params.get("minimum"), "Vitesse minimale")
    maximum = positive(params.get("maximum"), "Vitesse maximale")
    increment = positive(params.get("increment"), "Pas de vitesse")
    dash_length = params.get("dash_length", 5)
    scale_percent = positive(params.get("scale", 30), "Échelle (%)")
    scale = scale_percent / 30
    if type(dash_length) not in (int, float) or not 0.1 <= dash_length <= width:
        raise ValueError("La longueur du tiret doit être d’au moins 0,1 mm et tenir sur la table.")
    gap = positive(params.get("gap"), "Espacement")
    stroke_spacing = params.get("stroke_spacing", 0.9)
    if type(stroke_spacing) not in (int, float) or not 0.1 <= stroke_spacing <= 10:
        raise ValueError("Espacement des pointillés attendu entre 0,1 et 10 mm à l’échelle de référence.")
    startup_delay = bounded(params.get("startup_delay", 0), 0, 1000, "Pause à l’allumage (ms)")
    power = bounded(params.get("power", 100), 1, 100, "Puissance (%)")
    axis = params.get("axis", "Y")
    if axis not in ("X", "Y"):
        raise ValueError("Choisis l’axe X ou Y.")
    if maximum < minimum:
        raise ValueError("La vitesse maximale doit être au moins égale à la vitesse minimale.")

    margin = 5
    sample_width = 2 + len(str(maximum)) * 3 + dash_length
    pitch_x, pitch_y = (sample_width + gap) * scale, (3 + gap) * scale
    scaled_gap = gap * scale
    columns = floor((width - margin + scaled_gap) / pitch_x + 1e-10)
    rows = floor((height - margin + scaled_gap) / pitch_y + 1e-10)
    steps, remainder = divmod(maximum - minimum, increment)
    count = steps + 1 + bool(remainder)
    if columns < 1 or rows < 1 or count > columns * rows:
        raise ValueError("La figure ne tient pas sur la table. Réduis le nombre d’échantillons, le tiret ou l’espacement.")

    per_line = columns if axis == "X" else rows
    speeds = [minimum + index * increment for index in range(steps + 1)]
    if remainder:
        speeds.append(maximum)
    pwm = power * 255 // 100
    lines, samples = ["G21", "G90", "M5"], []
    moves = 1  # Reserve the final return to the origin.
    for index, speed in enumerate(speeds):
        line, along = divmod(index, per_line)
        if line % 2:
            along = min(per_line, count - line * per_line) - 1 - along
        column, row = (along, line) if axis == "X" else (line, along)
        x, y = margin + column * pitch_x, margin + row * pitch_y
        for path in sample_paths(speed, dash_length, stroke_spacing):
            moves += len(path)
            if moves > 16000:
                raise ValueError("La figure dépasse la capacité de 16 000 segments. Augmente le pas de vitesse.")
            first, *rest = [f"X{numeric(x + a * scale)} Y{numeric(y + b * scale)}" for a, b in path]
            lines.extend((f"G0 {first} F3000", f"M3 S{pwm}"))
            if startup_delay:
                lines.append(f"G4 P{startup_delay}")
            lines.extend(f"G1 {point} F{speed}" for point in rest)
            lines.append("M5")
        samples.append({"x": x, "y": y, "speed": speed})
    lines.append("G0 X0 Y0 F3000")
    return ("\n".join(lines) + "\n").encode("ascii"), {
        "minimum": minimum, "maximum": maximum, "increment": increment,
        "dash_length": dash_length, "scale": scale_percent, "gap": gap, "power": power, "axis": axis, "samples": samples,
        "stroke_spacing": stroke_spacing, "startup_delay": startup_delay,
    }


def mark_pattern(params, width, height):
    if not isinstance(params, dict):
        raise ValueError("Réglages d’étalonnage invalides.")
    low = bounded(params.get("minimum"), 1, 1000, "Durée minimale (ms)")
    high = bounded(params.get("maximum"), low, 1000, "Durée maximale (ms)")
    step = bounded(params.get("increment"), 1, 1000, "Pas (ms)")
    power = bounded(params.get("power"), 1, 100, "Puissance (%)")
    gap = positive(params.get("gap", 10), "Espacement (mm)")
    axis = params.get("axis", "Y")
    if axis not in ("X", "Y"):
        raise ValueError("Choisis l’axe X ou Y.")
    durations = list(range(low, high + 1, step))
    if durations[-1] != high:
        durations.append(high)
    extent = width if axis == "X" else height
    if min(width, height) < 5 or 5 + (len(durations) - 1) * gap > extent:
        raise ValueError("La série de points ne tient pas sur la table.")
    lines, samples = ["G21", "G90", "M5"], []
    for index, duration in enumerate(durations):
        along = 5 + index * gap
        x, y = (along, 5) if axis == "X" else (5, along)
        lines.extend((f"G0 X{x} Y{y} F3000", f"M3 S{power * 255 // 100}", f"G4 P{duration}", "M5"))
        samples.append(dict(x=x, y=y, duration=duration))
    lines.append("G0 X0 Y0 F3000")
    return ("\n".join(lines) + "\n").encode("ascii"), {
        "mode": "points", "minimum": low, "maximum": high, "increment": step,
        "power": power, "gap": gap, "axis": axis, "samples": samples,
    }


def motion_pattern(params, width, height):
    """Repeat the same cut at a fixed feed while tuning Marlin externally."""
    if not isinstance(params, dict):
        raise ValueError("Réglages de la mire invalides.")
    speed = positive(params.get("speed"), "Vitesse de coupe")
    x = bounded(params.get("x", 5), 0, width - 1, "Départ X (mm)")
    y = bounded(params.get("y", 5), 0, height - 1, "Départ Y (mm)")
    axis = params.get("axis", "X")
    if axis not in ("X", "Y"):
        raise ValueError("Choisis un axe X ou Y.")
    extent = (100, 19) if axis == "X" else (19, 100)
    if x + extent[0] > width or y + extent[1] > height:
        raise ValueError("La mire dépasse la table. Déplace son départ ou change son orientation.")

    lines = ["G21", "G90", "M5"]
    lines.extend(motion_sample(speed, x, y, axis))
    lines.append("G0 X0 Y0 F3000")
    return ("\n".join(lines) + "\n").encode("ascii"), {
        "mode": "motion", "speed": speed, "x": x, "y": y, "axis": axis,
        "power": 100, "startup_delay": 0, "samples": [],
    }


def motion_sample(speed, x, y, axis="X", *, label=False, point_delay=None):
    def xy(a, b):
        u, v = (a, b) if axis == "X" else (19 - b, a)
        return f"X{numeric(x + u)} Y{numeric(y + v)}"

    lines = []

    def start(a, b):
        lines.extend((f"G0 {xy(a, b)} F3000", "M3 S255"))

    def trace(path):
        start(*path[0])
        lines.extend(f"G1 {xy(*point)} F{speed}" for point in path[1:])
        lines.append("M5")

    if label:
        digits = str(speed)
        left = 35 + (65 - (3 * len(digits) - 1)) / 2
        for index, digit in enumerate(digits):
            for stroke in DIGITS[digit]:
                trace(tuple((left + 3 * index + a, 9.5 + b) for a, b in stroke))
    if point_delay is not None:
        start(31, 11)
        lines.extend((f"G4 P{point_delay}", "M5"))

    start(18, 12)
    for endpoint, offset in [((6, 12), -6), ((18, 12), 6)]:
        center = f"I{offset} J0" if axis == "X" else f"I0 J{offset}"
        lines.append(f"G3 {xy(*endpoint)} {center} F{speed}")
    lines.append("M5")

    trace(((24, 19), (20, 6), (28, 6), (24, 19)))
    trace(((35, 5), (100, 5), (100, 17), (35, 17), (35, 5)))
    return lines


def speed_coupon_pattern(params, width, height):
    minimum = positive(params.get("minimum"), "Vitesse minimale")
    maximum = positive(params.get("maximum"), "Vitesse maximale")
    increment = positive(params.get("increment"), "Pas de vitesse")
    if maximum < minimum:
        raise ValueError("La vitesse maximale doit être au moins égale à la vitesse minimale.")
    x = bounded(params.get("x", 5), 0, width - 1, "Départ X (mm)")
    y = bounded(params.get("y", 5), 0, height - 1, "Départ Y (mm)")
    gap = bounded(params.get("gap", 5), 0, height, "Écart entre rangées (mm)")
    first_delay = bounded(params.get("first_delay", 1), 1, 1000, "Premier délai (ms)")
    delay_step = bounded(params.get("delay_step", 1), 1, 1000, "Incrément du délai (ms)")
    steps, remainder = divmod(maximum - minimum, increment)
    count = steps + 1 + bool(remainder)
    last_delay = first_delay + (count - 1) * delay_step
    if x + 100 > width or y + (count - 1) * (19 + gap) + 19 > height:
        raise ValueError("La série dépasse la table. Réduis le nombre de vitesses ou décale le départ.")
    if last_delay > 1000:
        raise ValueError("Le délai du dernier point dépasse 1 000 ms.")
    speeds = list(range(minimum, maximum + 1, increment))
    if speeds[-1] != maximum:
        speeds.append(maximum)
    lines, samples = ["G21", "G90", "M5"], []
    for index, speed in enumerate(speeds):
        row_y = y + index * (19 + gap)
        delay = first_delay + index * delay_step
        lines.extend(motion_sample(speed, x, row_y, label=True, point_delay=delay))
        samples.append(dict(x=x + 31, y=row_y + 11, speed=speed, duration=delay))
    lines.append("G0 X0 Y0 F3000")
    return ("\n".join(lines) + "\n").encode("ascii"), {
        "mode": "speed-coupons", "minimum": minimum, "maximum": maximum, "increment": increment,
        "x": x, "y": y, "gap": gap, "first_delay": first_delay, "delay_step": delay_step,
        "power": 100, "startup_delay": 0, "samples": samples,
    }
