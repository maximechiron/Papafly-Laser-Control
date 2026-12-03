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
        self.position = None
        self.active_move = None

    def close(self):
        device, self.device = self.device, None
        self.position = None
        self.active_move = None
        if device is not None:
            device.close()

    def connect(self):
        if self.device is None:
            self.device = open_usb()
            firmware = identify_connection(self.device)
            if not (firmware.startswith("FIRMWARE_NAME:Marlin ")
                    and "MACHINE_TYPE:MarlinLaser " in firmware
                    and "AXIS_COUNT:2 " in firmware):
                raise ValueError("Le firmware détecté ne correspond pas au MarlinLaser XY attendu.")

    def command(self, command, timeout=15):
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
            raise ValueError("Marlin ne confirme pas que la carte SD est à l’arrêt.")

    def read_position(self, wait=True, timeout=15):
        if wait:
            self.command("M400", timeout=timeout)
        for reply in self.command("M114"):
            match = POSITION.match(reply)
            if match:
                return [float(value) for value in match.groups()]
        raise ValueError("Marlin n’a pas renvoyé la position X/Y.")

    def home(self, speed_x=2400, speed_y=2400):
        if any(type(speed) is not int or not 300 <= speed <= 2400 for speed in (speed_x, speed_y)):
            raise MotionRejected("Choisis des vitesses d’origine entre 300 et 2400 mm/min.")
        self.connect()
        self.check_idle()
        self.command("M5")
        self.command("G21")
        self.command(f"M210 X{speed_x} Y{speed_y}")
        self.command("G28 X Y", timeout=1200)
        position = self.read_position()
        if position != [0, 0]:
            raise ValueError(f"L’origine rapportée par Marlin est {position}, au lieu de X0 Y0.")
        self.position = position
        return position

    def jog(self, direction, step, speed=300, *, bounds=DEFAULT_TABLE):
        if self.position is None:
            raise MotionRejected("Lance d’abord Home auto.")
        if not isinstance(direction, str) or direction not in DIRECTIONS or type(step) is not int or step not in JOG_STEPS:
            raise MotionRejected("Déplacement USB invalide.")
        target = [coordinate + delta * step for coordinate, delta in zip(self.position, DIRECTIONS[direction])]
        return self.move_to(*target, speed, bounds=bounds)

    def move_snapshot(self):
        active = self.active_move
        if active is None:
            return None
        origin, target, estimate, started = active
        return {"from": origin, "to": target, "ramp": estimate.ramp,
                "duration": estimate.duration, "elapsed": monotonic() - started}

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
            raise ValueError("La position a changé hors de Papafly. Relance Home auto.")
        if position == target:
            return position
        self.command("M5")
        self.command("G21")
        self.command("G90")
        rate_report = self.command("M203")
        accel_report = self.command("M201")
        travel_report = self.command("M204")
        multiplier_report = self.command("M220")
        feeds = [setting(rate_report, "M203", axis, 100.) for axis in "XY"]
        accelerations = [setting(accel_report, "M201", axis, 500.) for axis in "XY"]
        travel_acceleration = setting(travel_report, "M204", "T", 300.)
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
        self.active_move = (position, target, estimate, started)
        try:
            self.position = self.read_position(timeout=15 + 2 * estimate.duration)
            if self.position != target:
                raise ValueError(f"Position inattendue après déplacement : {self.position}.")
            return self.position
        finally:
            self.active_move = None
