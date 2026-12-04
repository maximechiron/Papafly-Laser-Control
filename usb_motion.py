"""Manual X/Y movement within the configured machine table."""

from dataclasses import dataclass
from math import floor, hypot, sqrt
import re
from time import monotonic

from usb_probe import identify_connection, open_usb
from workspace import DEFAULT_TABLE, JOG_STEPS, MAX_EXACT_INT

NUMBER = r"-?\d+(?:\.\d+)?"
POSITION = re.compile(rf"^X:({NUMBER})\s+Y:({NUMBER})(?:\s|$)")
DIRECTIONS = {"left": (-1, 0), "right": (1, 0), "down": (0, -1), "up": (0, 1)}


@dataclass(frozen=True)
class MoveEstimate:
    speed: float
    acceleration: float
    ramp: float
    duration: float

    @classmethod
    def between(cls, origin, target, requested, feeds, accelerations, travel_acceleration):
        deltas = [abs(end - start) for start, end in zip(origin, target)]
        distance = hypot(*deltas)
        axes = [i for i, delta in enumerate(deltas) if delta]
        speed = min(requested, *(feeds[i] * distance / deltas[i] for i in axes))
        acceleration = min(travel_acceleration,
                           *(accelerations[i] * distance / deltas[i] for i in axes))
        peak = min(speed, sqrt(distance * acceleration))
        ramp = peak / acceleration
        duration = ramp + distance / peak
        return cls(peak, acceleration, ramp, duration)


def setting(replies, code, axis, fallback):
    for reply in replies:
        match = re.search(rf"(?:^|\s){code}\s+.*?\b{axis}({NUMBER})(?=\s|$)", reply)
        # G-code replies put the first axis immediately after the command.
        if match and float(match[1]) > 0:
            return float(match[1])
    return fallback


class MotionRejected(ValueError):
    pass


class MotionTest:
    def __init__(self):
        self.device = None
        self.focus_pulse = 0
        self.position = None
        self.active_move = None

    def close(self):
        device, self.device = self.device, None
        self.focus_pulse = 0
        self.position = None
        self.active_move = None
        if device is not None:
            device.close()

    def connect(self):
        if self.device is not None:
            return
        device = open_usb()
        try:
            firmware = identify_connection(device)
            if not (firmware.startswith("FIRMWARE_NAME:Marlin ")
                    and "MACHINE_TYPE:MarlinLaser " in firmware
                    and "AXIS_COUNT:2 " in firmware):
                raise ValueError("Le firmware détecté ne correspond pas au MarlinLaser XY attendu.")
        except (ValueError, OSError):
            device.close()
            raise
        capabilities = firmware.split()
        self.focus_pulse = 2 if "PAPAFLY_FOCUS:2" in capabilities else int("PAPAFLY_FOCUS:1" in capabilities)
        self.device = device

    def pulse_focus(self, percent, duration=100):
        if not self.focus_pulse:
            raise MotionRejected("Le firmware Arduino ne propose pas le pointage Web.")
        maximum = 100 if self.focus_pulse >= 2 else 5
        if type(percent) is not int or not 1 <= percent <= maximum:
            raise MotionRejected(f"Saisis une puissance d’impulsion entière de 1 à {maximum} %.")
        if self.focus_pulse >= 2:
            if type(duration) is not int or not 10 <= duration <= 1000:
                raise MotionRejected("Saisis une durée d’impulsion entière de 10 à 1 000 ms.")
        elif type(duration) is not int or duration != 100:
            raise MotionRejected("Ce firmware prend en charge les impulsions de 100 ms.")
        self.check_idle()
        command = f"M799 S{percent * 255 // 100}"
        if self.focus_pulse >= 2:
            command += f" P{duration}"
        if "Papafly focus pulse ended" not in self.command(command, timeout=None):
            raise MotionRejected("Marlin n’a pas confirmé la fin de l’impulsion.")

    def command(self, command, timeout=15):
        if self.device is None:
            raise MotionRejected("Connecte d’abord l’Arduino.")
        self.device.write((command + "\n").encode("ascii"))
        deadline = None if timeout is None else monotonic() + timeout
        replies = []
        pending = bytearray()
        while deadline is None or monotonic() < deadline:
            chunk = self.device.readline()
            if not chunk:
                continue
            pending.extend(chunk)
            if not pending.endswith(b"\n"):
                continue
            reply = pending.decode("ascii", errors="replace").strip()
            pending.clear()
            if reply.startswith(("Error:", "echo:Unknown command", "!!")) or reply == "start":
                raise ValueError(f"Marlin a interrompu {command} : {reply}")
            if reply == "ok" or reply.startswith("ok "):
                return replies
            if reply:
                replies.append(reply)
        raise TimeoutError(f"Marlin n’a pas confirmé {command}.")

    def check_idle(self):
        if "Not SD printing" not in self.command("M27"):
            raise MotionRejected("Marlin ne confirme pas que la carte SD est à l’arrêt.")

    def read_position(self, wait=True, timeout=15):
        if wait:
            self.command("M400", timeout=timeout)
        for reply in self.command("M114"):
            match = POSITION.match(reply)
            if match:
                return [float(value) for value in match.groups()]
        raise ValueError("Marlin n’a pas renvoyé la position X/Y.")

    def home(self, speed_x=2400, speed_y=2400):
        if any(type(speed) is not int or not 1 <= speed <= MAX_EXACT_INT for speed in (speed_x, speed_y)):
            raise MotionRejected("Saisis une avance d’origine entière positive.")
        self.connect()
        self.check_idle()
        self.command("M5")
        self.command("G21")
        self.command(f"M210 X{speed_x} Y{speed_y}")
        origin = self.position
        legs = []
        if origin is not None and self.read_position() == origin:
            feeds, accelerations, travel_acceleration = self.movement_limits()
            point = origin.copy()
            # This MarlinLaser build homes X before Y, with a 5 mm
            # switch backoff and a second approach at half speed.
            for axis, speed in enumerate((speed_x, speed_y)):
                for destination, feed in ((0, speed), (5, speed), (0, speed / 2)):
                    target = point.copy()
                    target[axis] = destination
                    if point != target:
                        estimate = MoveEstimate.between(point, target, feed / 60, feeds, accelerations, travel_acceleration)
                        legs.append(self.move_leg(point, target, estimate))
                    point = target
        else:
            origin = None
        self.track_move("home", origin, [0, 0], legs)
        try:
            self.command("G28 X Y", timeout=1200)
            position = self.read_position()
            if position != [0, 0]:
                raise ValueError(f"L’origine rapportée par Marlin est {position}, au lieu de X0 Y0.")
            self.position = position
            return position
        finally:
            self.active_move = None

    def jog(self, direction, step, speed=300, *, bounds=DEFAULT_TABLE):
        if self.position is None:
            raise MotionRejected("Lance d’abord Home auto.")
        if not isinstance(direction, str) or direction not in DIRECTIONS or type(step) is not int or step not in JOG_STEPS:
            raise MotionRejected("Déplacement USB invalide.")
        target = [coordinate + delta * step for coordinate, delta in zip(self.position, DIRECTIONS[direction])]
        return self.move_to(*target, speed, bounds=bounds)

    def movement_limits(self):
        rate_report = self.command("M203")
        accel_report = self.command("M201")
        travel_report = self.command("M204")
        feeds = [setting(rate_report, "M203", axis, 100.) for axis in "XY"]
        accelerations = [setting(accel_report, "M201", axis, 500.) for axis in "XY"]
        travel_acceleration = setting(travel_report, "M204", "T", 300.)
        return feeds, accelerations, travel_acceleration

    @staticmethod
    def move_leg(origin, target, estimate):
        return {"from": origin, "to": target, "ramp": estimate.ramp, "duration": estimate.duration}

    def track_move(self, kind, origin, target, legs, started=None):
        self.active_move = {"kind": kind, "from": origin, "to": target, "legs": legs,
                            "duration": sum(leg["duration"] for leg in legs),
                            "ramp": legs[0]["ramp"] if len(legs) == 1 else 0,
                            "started": monotonic() if started is None else started}

    def move_snapshot(self):
        active = self.active_move
        if active is None:
            return None
        snapshot = dict(active)
        snapshot["elapsed"] = monotonic() - snapshot.pop("started")
        return snapshot

    def move_to(self, x, y, speed=300, *, bounds=DEFAULT_TABLE):
        if self.position is None:
            raise MotionRejected("Lance d’abord Home auto.")
        if type(speed) is not int or not 1 <= speed <= MAX_EXACT_INT:
            raise MotionRejected("Saisis une avance entière positive en mm/min.")
        if not all(type(value) in (int, float) and 0 <= value <= limit for value, limit in zip((x, y), bounds)):
            raise MotionRejected(f"Destination hors table : X0–{bounds[0]} mm, Y0–{bounds[1]} mm.")
        target = [round(x, 2), round(y, 2)]
        self.check_idle()
        position = self.read_position()
        if position != self.position:
            self.position = None
            raise MotionRejected("La position a changé hors de Papafly. Relance Home auto.")
        if position == target:
            return position
        self.command("M5")
        self.command("G21")
        self.command("G90")
        feeds, accelerations, travel_acceleration = self.movement_limits()
        multiplier_report = self.command("M220")
        multiplier = next((int(reply[3:-1]) / 100 for reply in multiplier_report
                           if re.fullmatch(r"FR:-?\d+%", reply)), 1.)
        if multiplier <= 0:
            raise MotionRejected("Le facteur de vitesse de Marlin doit être supérieur à zéro.")
        deltas = [abs(end - start) for start, end in zip(position, target)]
        distance = hypot(*deltas)
        maximum = min(limit * distance / delta for limit, delta in zip(feeds, deltas) if delta)
        effective_feed = min(speed, floor(maximum * 60000 / multiplier) / 1000)
        if effective_feed <= 0:
            raise MotionRejected("Marlin rapporte une limite de déplacement trop basse.")
        estimate = MoveEstimate.between(position, target, effective_feed * multiplier / 60,
                                        feeds, accelerations, travel_acceleration)
        feed_word = f"{effective_feed:.3f}".rstrip("0").rstrip(".")
        started = monotonic()
        self.command(f"G1 X{target[0]:.2f} Y{target[1]:.2f} F{feed_word}")
        self.track_move("manual", position, target, [self.move_leg(position, target, estimate)], started)
        try:
            self.position = self.read_position(timeout=15 + 2 * estimate.duration)
            if self.position != target:
                raise ValueError(f"Position inattendue après déplacement : {self.position}.")
            return self.position
        finally:
            self.active_move = None
