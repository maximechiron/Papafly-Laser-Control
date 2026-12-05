"""Prepare and execute an XY-only dry run; never pass source commands to Marlin."""

import math
import secrets
import threading
import time
from dataclasses import dataclass

from jobs import MOVES, dwell_milliseconds, read_commands
from sd_job import export_name, prepared_file
from workspace import bounded, positive


@dataclass
class Plan:
    commands: list
    final_position: list
    limits: tuple
    peak: tuple
    preview: list
    sd_lines: list
    sd_name: str
    sd_move_lines: list
    cut_speed: int
    travel_speed: int
    nominal_seconds: float
    power_cap: int
    source_power: int
    effective_power: int
    calibration: dict = None
    material: str = None


def arc_geometry(start, target, center, clockwise):
    x, y = center
    radius = math.hypot(start[0] - x, start[1] - y)
    end_radius = math.hypot(target[0] - x, target[1] - y)
    if radius == 0 or abs(end_radius - radius) > .05:
        raise ValueError("Arc incohérent.")
    initial = math.atan2(start[1] - y, start[0] - x)
    final = math.atan2(target[1] - y, target[0] - x)
    direction = -1 if clockwise else 1
    sweep = math.tau if start == target else ((final - initial) * direction) % math.tau
    if sweep <= 1e-10:
        raise ValueError("Arc de balayage nul.")
    return initial, direction, sweep, radius


def arc_points(center, geometry):
    x, y = center
    initial, direction, sweep, radius = geometry
    for angle, point in enumerate(((x + radius, y), (x, y + radius), (x - radius, y), (x, y - radius))):
        if ((angle * math.pi / 2 - initial) * direction) % math.tau <= sweep:
            yield point


def numeric(value):
    return f"{value:.6f}".rstrip("0").rstrip(".")


def arc_sample_count(radius, sweep, tolerance):
    step = 4 * math.asin(min(1, math.sqrt(tolerance / (2 * radius))))
    count = max(4, math.ceil(sweep / step))
    if count > 32768:
        raise ValueError("Arc trop grand pour le placement.")
    return count


def prepare(raw, width, height, speed, cut_speed=None, travel_speed=None, power_cap=None, *, geometry_paths=None):
    if geometry_paths is None and not (1 <= width <= 2500 and 1 <= height <= 1700):
        raise ValueError("Dimensions de table hors plage. Saisis X de 1 à 2500 mm et Y de 1 à 1700 mm.")
    if not 60 <= speed <= 2400:
        raise ValueError("Vitesse d’essai hors plage.")
    if cut_speed is not None:
        positive(cut_speed, "Avance de coupe")
    if travel_speed is not None:
        positive(travel_speed, "Avance à vide")
    if power_cap is not None:
        bounded(power_cap, 1, 100, "Plafond laser (%)")
    max_pwm = 255 if power_cap is None else power_cap * 255 // 100
    source_power = effective_power = 0
    position = [0., 0.]
    relative = False
    feed = speed
    peak = [0., 0.]
    commands = []
    preview = []
    nominal_seconds = 0.
    powered = False
    power_seen = False
    original_feed = None
    sd_valid = True
    sd_lines = ["M5", "G21", "G90"]
    sd_move_lines = []
    stroke, dwell = [], None
    geometry_points = 0

    def close_stroke():
        nonlocal stroke, dwell
        if stroke:
            geometry_paths.append(stroke)
        elif dwell is not None:
            geometry_paths.append([dwell])
        stroke, dwell = [], None

    for line, _, code, args in read_commands(raw):
        if code == "G4":
            duration = dwell_milliseconds(line, args)
            sd_lines.append(f"G4 P{duration}")
            nominal_seconds += duration / 1000
            power_seen |= powered and duration > 0
            if geometry_paths is not None and powered and duration:
                dwell = tuple(position)
            continue
        if code in {"M3", "M5", "G17", "G21", "G90", "G91"}:
            if set(args) - ({"S"} if code == "M3" else set()):
                raise ValueError(f"Ligne {line} : paramètres incompatibles avec {code}.")
            if code == "M3":
                power = args.get("S", 255)
                if not 0 <= power <= 255 or power != int(power):
                    raise ValueError(f"Ligne {line} : puissance S hors plage ou non entière.")
                source_power = max(source_power, int(power))
                power = min(int(power), max_pwm)
                effective_power = max(effective_power, power)
                if geometry_paths is not None and powered and not power:
                    close_stroke()
                powered = power > 0
                sd_lines.append(f"M3 S{power}" if "S" in args or max_pwm < 255 else "M3")
            elif code == "M5":
                if geometry_paths is not None:
                    close_stroke()
                powered = False
                sd_lines.append("M5")
            if code in {"G90", "G91"}:
                relative = code == "G91"
            continue
        if code not in MOVES or set(args) - set(MOVES[code] + "Z"):
            raise ValueError(f"Ligne {line} : {code} ou ses paramètres ne sont pas pris en charge.")
        if "F" in args:
            if args["F"] <= 0 or numeric(args["F"]) == "0":
                raise ValueError(f"Ligne {line} : avance non positive ou trop petite pour être exportée.")
            original_feed = args["F"]
            feed = min(speed, original_feed)
        if not (set(args) & {"X", "Y", "I", "J", "R"}):
            continue
        target = [round(old + args.get(axis, 0), 6) if relative else round(args.get(axis, old), 6)
                  for axis, old in zip("XY", position)]
        command = f"G1 X{numeric(target[0])} Y{numeric(target[1])}"
        points = [target]
        drawing = [position, target]
        distance = math.hypot(target[0] - position[0], target[1] - position[1])
        path_command = command.replace("G1 ", "G0 ", 1) if code == "G0" else command
        if code in {"G2", "G3"}:
            if "R" in args or not set(args) & {"I", "J"}:
                raise ValueError(f"Ligne {line} : seuls les arcs XY à centre I/J sont pris en charge.")
            i, j = round(args.get("I", 0), 6), round(args.get("J", 0), 6)
            center = [position[0] + i, position[1] + j]
            try:
                geometry = arc_geometry(position, target, center, code == "G2")
                points.extend(arc_points(center, geometry))
            except ValueError as error:
                raise ValueError(f"Ligne {line} : {error}") from error
            command = f"{code} X{numeric(target[0])} Y{numeric(target[1])} I{numeric(i)} J{numeric(j)}"
            path_command = command
            initial, direction, sweep, radius = geometry
            distance = sweep * radius
            count = (arc_sample_count(radius, sweep, .02) if geometry_paths is not None and powered
                     else max(2, min(32, math.ceil(sweep / (math.pi / 16)))))
            drawing = [position]
            for sample in range(1, count):
                angle = initial + direction * sweep * sample / count
                drawing.append([round(center[0] + radius * math.cos(angle), 4),
                                round(center[1] + radius * math.sin(angle), 4)])
            drawing.append(target)
        for index, (x, y) in enumerate(points):
            # Rounded I/J exports can put an arc extremum a fraction of a
            # motor step over a boundary. Programmed endpoints stay strict.
            tolerance = .001 if index else 0
            if geometry_paths is not None:
                if not all(math.isfinite(value) and abs(value) <= 10 ** 6 for value in (x, y)):
                    raise ValueError(f"Ligne {line} : coordonnées hors plage.")
            elif not (-tolerance <= x <= width + tolerance and -tolerance <= y <= height + tolerance):
                raise ValueError(
                    f"Ligne {line} : X {numeric(x)} mm, Y {numeric(y)} mm "
                    f"hors de la table configurée ({width} × {height} mm)."
                )
            peak = [max(peak[0], x), max(peak[1], y)]
        commands.append(f"{command} F{numeric(feed)}")
        if len(commands) > 16000:
            raise ValueError("Ce fichier dépasse la limite de 16 000 segments.")
        preview.append([powered, drawing])
        if geometry_paths is not None and powered:
            if code == "G0":
                raise ValueError(f"Ligne {line} : déplacement rapide avec le laser allumé.")
            if not stroke:
                stroke = [tuple(position)]
            for sample in map(tuple, drawing[1:]):
                if sample != stroke[-1]:
                    stroke.append(sample)
            geometry_points += len(drawing)
            if geometry_points > 100000:
                raise ValueError("Le fichier contient trop de points pour le placement.")
            if len(stroke) > 3 and math.dist(stroke[0], stroke[-1]) <= .001:
                stroke[-1] = stroke[0]
                close_stroke()
                # A pause at the start of a completed outline is not a point mark.
                dwell = None

        override = cut_speed if powered else travel_speed
        sd_feed = original_feed if override is None else override
        if powered:
            power_seen = True
            if sd_feed is None or code == "G0":
                sd_valid = False
        sd_lines.append(path_command + (f" F{numeric(sd_feed)}" if sd_feed is not None else ""))
        if sd_feed:
            nominal_seconds += distance * 60 / sd_feed
        sd_move_lines.append(len(sd_lines) - 1)
        position = target
    if geometry_paths is not None:
        if powered:
            raise ValueError("Le fichier laisse le laser allumé en fin de programme.")
        close_stroke()
    if not commands:
        raise ValueError("Aucun déplacement XY trouvé.")
    sd_lines.append("M5")
    exportable = sd_valid and power_seen and not powered
    name = prepared_file(sd_lines)[0] if exportable else None
    return Plan(commands, position, (width, height), tuple(peak), preview,
                sd_lines if exportable else None, name, sd_move_lines, cut_speed, travel_speed, nominal_seconds,
                power_cap, source_power, effective_power)


class DryRun:
    def __init__(self):
        self.guard = threading.Lock()
        self.stop = threading.Event()
        self.gate = threading.Condition(self.guard)
        self.paused = False
        self.revision = secrets.randbits(40)
        self.xy = None
        self.started = None
        self.plan = None
        self.filename = ''
        self.source_id = None
        self.progress = 0
        self.state = "idle"
        self.error = ""

    def load(self, plan, filename, source_id=None):
        with self.guard:
            if self.state in {"running", "paused"}:
                raise ValueError("Un essai réel est déjà en cours.")
            self.plan, self.filename, self.state, self.progress, self.error = plan, filename, "ready", 0, ""
            self.revision += 1
            self.source_id = source_id
            self.xy = None
            self.started = None

    def status(self):
        with self.guard:
            return dict(state=self.state, filename=self.filename, source_id=self.source_id, progress=self.progress, error=self.error,
                        peak=self.plan.peak if self.plan else None,
                        total=len(self.plan.commands) if self.plan else 0,
                        revision=self.revision, xy=self.xy, stopping=self.stop.is_set() and self.state in {"running", "paused"},
                        can_download=self.state in {"ready", "done"} and self.plan.sd_lines is not None,
                        limits=self.plan.limits if self.plan else None,
                        preview_available=bool(self.plan),
                        download_name=export_name(self.filename, self.plan.cut_speed, self.plan.travel_speed, self.plan.power_cap) if self.plan else None,
                        cut_speed=self.plan.cut_speed if self.plan else None,
                        travel_speed=self.plan.travel_speed if self.plan else None,
                        calibration=self.plan.calibration if self.plan else None,
                        material=self.plan.material if self.plan else None,
                        power_cap=self.plan.power_cap if self.plan else None,
                        source_power=self.plan.source_power if self.plan else None,
                        effective_power=self.plan.effective_power if self.plan else None,
                        nominal_seconds=round(self.plan.nominal_seconds) if self.plan else None)

    def preview(self):
        with self.guard:
            return dict(revision=self.revision, segments=self.plan.preview if self.plan else [])

    def download(self):
        return self.download_with_name()[1]

    def download_with_name(self):
        with self.guard:
            if self.state not in {"ready", "done"} or not self.plan or self.plan.sd_lines is None:
                raise ValueError("Charge un fichier de découpe compatible avant l’export SD.")
            name = export_name(self.filename, self.plan.cut_speed, self.plan.travel_speed, self.plan.power_cap)
            return name, ("\n".join(self.plan.sd_lines) + "\n").encode("ascii")

    def change_pause(self, paused):
        with self.gate:
            if self.state not in {"running", "paused"} or self.stop.is_set():
                raise ValueError("Aucun essai à mettre en pause ou reprendre.")
            self.paused = paused
            if not paused:
                self.state = "running"
                self.gate.notify_all()

    def start(self, motion, usb_lock):
        with self.guard:
            if self.plan is None or self.state in {"running", "paused"}:
                raise ValueError("Charge un fichier, puis termine tout essai en cours.")
            if motion.position != [0, 0]:
                raise ValueError("Relance Home auto avant de lancer le fichier.")
            if not usb_lock.acquire(blocking=False):
                raise ValueError("Le port USB est occupé.")
            if motion.position != [0, 0]:
                usb_lock.release()
                raise ValueError("Relance Home auto avant de lancer le fichier.")
            self.state, self.progress, self.error = "running", 0, ""
            self.stop.clear()
            self.paused = False
            self.xy = [0, 0]
            self.started = time.monotonic()
            threading.Thread(target=self.run, args=(self.plan, motion, usb_lock), daemon=True).start()

    def cancel(self):
        with self.gate:
            if self.state in {"running", "paused"}:
                self.stop.set()
                self.gate.notify_all()

    def run(self, plan, motion, usb_lock):
        state, failure = "done", ""
        try:
            if motion.position != [0, 0]:
                raise ValueError("Relance Home auto avant de lancer le fichier.")
            motion.check_idle()
            if motion.read_position() != [0, 0]:
                raise ValueError("Marlin ne se trouve plus à l’origine.")
            for setup in ("M5", "G21", "G90"):
                motion.command(setup)
            last_position = 0.
            for index, command in enumerate(plan.commands, 1):
                with self.gate:
                    if self.paused and not self.stop.is_set():
                        self.state = "paused"
                        self.gate.wait_for(lambda: not self.paused or self.stop.is_set())
                    if self.stop.is_set():
                        state = "cancelled"
                        break
                motion.check_idle()
                motion.command(command, timeout=600)
                motion.command("M400", timeout=3600)
                now = time.monotonic()
                xy = None
                if now - last_position >= .7 or index == len(plan.commands):
                    xy = motion.read_position(wait=False)
                    last_position = now
                with self.guard:
                    self.progress = index
                    if xy is not None:
                        self.xy = xy
            motion.command("M5")
        except (OSError, ValueError) as error:
            state, failure = "error", str(error)
            motion.close()
        finally:
            # Require a fresh homing after a run, including a partial or failed run.
            motion.position = None
            usb_lock.release()
            with self.guard:
                self.state, self.error = state, failure
