"""Prepare and execute an XY-only dry run; never pass source commands to Marlin."""

import math
import threading
from dataclasses import dataclass

from jobs import MOVES, read_commands


@dataclass
class Plan:
    commands: list
    final_position: list
    limits: tuple
    peak: tuple


def arc_points(start, target, center, clockwise):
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
    for angle, point in enumerate(((x + radius, y), (x, y + radius), (x - radius, y), (x, y - radius))):
        if ((angle * math.pi / 2 - initial) * direction) % math.tau <= sweep:
            yield point


def numeric(value):
    return f"{value:.6f}".rstrip("0").rstrip(".")


def prepare(raw, width, height, speed):
    if not (1 <= width <= 2500 and 1 <= height <= 1700 and 60 <= speed <= 2400):
        raise ValueError("Dimensions ou vitesse hors plage.")
    position = [0., 0.]
    relative = False
    feed = speed
    peak = [0., 0.]
    commands = []
    for line, _, code, args in read_commands(raw):
        code = code[0] + str(int(code[1:]))
        if code in {"M3", "M5", "G17", "G21", "G90", "G91"}:
            if set(args) - ({"S"} if code == "M3" else set()):
                raise ValueError(f"Ligne {line} : paramètres incompatibles avec {code}.")
            if code in {"G90", "G91"}:
                relative = code == "G91"
            continue
        if code not in MOVES or set(args) - set(MOVES[code] + "Z"):
            raise ValueError(f"Ligne {line} : {code} ou ses paramètres ne sont pas pris en charge.")
        if "F" in args:
            if args["F"] < 60:
                raise ValueError(f"Ligne {line} : avance inférieure à 60 mm/min.")
            feed = min(speed, args["F"])
        if not (set(args) & {"X", "Y", "I", "J", "R"}):
            continue
        target = [round(old + args.get(axis, 0), 6) if relative else round(args.get(axis, old), 6)
                  for axis, old in zip("XY", position)]
        command = f"G1 X{numeric(target[0])} Y{numeric(target[1])}"
        points = [target]
        if code in {"G2", "G3"}:
            if "R" in args or not set(args) & {"I", "J"}:
                raise ValueError(f"Ligne {line} : seuls les arcs XY à centre I/J sont pris en charge.")
            i, j = round(args.get("I", 0), 6), round(args.get("J", 0), 6)
            center = [position[0] + i, position[1] + j]
            try:
                points.extend(arc_points(position, target, center, code == "G2"))
            except ValueError as error:
                raise ValueError(f"Ligne {line} : {error}") from error
            command = f"{code} X{numeric(target[0])} Y{numeric(target[1])} I{numeric(i)} J{numeric(j)}"
        for x, y in points:
            if not (0 <= x <= width and 0 <= y <= height):
                raise ValueError(f"Ligne {line} : le trajet sort de la zone de test.")
            peak = [max(peak[0], x), max(peak[1], y)]
        commands.append(f"{command} F{numeric(feed)}")
        position = target
    if not commands:
        raise ValueError("Aucun déplacement XY trouvé.")
    return Plan(commands, position, (width, height), tuple(peak))


class DryRun:
    def __init__(self):
        self.guard = threading.Lock()
        self.stop = threading.Event()
        self.plan = None
        self.filename = ''
        self.progress = 0
        self.state = "idle"
        self.error = ""

    def load(self, plan, filename):
        with self.guard:
            if self.state == "running":
                raise ValueError("Un essai réel est déjà en cours.")
            self.plan, self.filename, self.state, self.progress, self.error = plan, filename, "ready", 0, ""

    def status(self):
        with self.guard:
            return dict(state=self.state, filename=self.filename, progress=self.progress, error=self.error,
                        peak=self.plan.peak if self.plan else None,
                        total=len(self.plan.commands) if self.plan else 0)

    def start(self, motion, usb_lock):
        with self.guard:
            if self.plan is None or self.state == "running":
                raise ValueError("Charge un fichier, puis termine tout essai en cours.")
            if motion.position != [0, 0]:
                raise ValueError("Refais la prise d’origine USB avant de lancer le fichier.")
            if not usb_lock.acquire(blocking=False):
                raise ValueError("Le port USB est occupé.")
            if motion.position != [0, 0]:
                usb_lock.release()
                raise ValueError("Refais la prise d’origine USB avant de lancer le fichier.")
            self.state, self.progress, self.error = "running", 0, ""
            self.stop.clear()
            threading.Thread(target=self.run, args=(self.plan, motion, usb_lock), daemon=True).start()

    def cancel(self):
        with self.guard:
            if self.state == "running":
                self.stop.set()

    def run(self, plan, motion, usb_lock):
        state, failure = "done", ""
        try:
            if motion.position != [0, 0]:
                raise ValueError("Refais la prise d’origine USB avant de lancer le fichier.")
            motion.check_idle()
            if motion.read_position() != [0, 0]:
                raise ValueError("Marlin ne se trouve plus à l’origine.")
            for setup in ("M5", "G21", "G90"):
                motion.command(setup)
            for index, command in enumerate(plan.commands, 1):
                if self.stop.is_set():
                    state = "cancelled"
                    break
                motion.check_idle()
                motion.command(command, timeout=600)
                motion.command("M400", timeout=3600)
                with self.guard:
                    self.progress = index
            motion.command("M5")
        except (OSError, ValueError) as error:
            state, failure = "error", str(error)
        finally:
            # Require a fresh homing after a run, including a partial or failed run.
            motion.position = None
            usb_lock.release()
            with self.guard:
                self.state, self.error = state, failure
