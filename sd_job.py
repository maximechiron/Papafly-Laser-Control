"""Read and manage the SD card through existing Marlin commands."""

from bisect import bisect_right
import hashlib
import re
import secrets
import threading
import unicodedata
from pathlib import PurePath

from usb_motion import MotionRejected

ENTRY = re.compile(r"([A-Z0-9_~-]{1,8}\.(?:GCO|GCODE|G))\s+(\d+)", re.IGNORECASE)


def list_files(motion):
    replies = motion.command("M20")
    if "Begin file list" not in replies or "End file list" not in replies:
        raise ValueError("Marlin ne confirme pas la lecture de la carte SD.")
    files = []
    for line in replies:
        match = ENTRY.fullmatch(line.lstrip("/"))
        if match:
            files.append({"name": match[1].upper(), "size": int(match[2])})
    return sorted(files, key=lambda item: item["name"])


def prepared_file(lines):
    content = ("\n".join(lines) + "\n").encode("ascii")
    name = "PF" + hashlib.sha256(content).hexdigest()[:6].upper() + ".GCO"
    return name, content


def export_name(filename, cut_speed=None, travel_speed=None, power_cap=None):
    if cut_speed is None and travel_speed is None and power_cap is None:
        return filename
    path = PurePath(filename)
    settings = []
    if cut_speed is not None:
        settings.append(f"Coupe {cut_speed}")
    if travel_speed is not None:
        settings.append(f"Vide {travel_speed}")
    if power_cap is not None:
        settings.append(f"Laser max {power_cap}pct")
    return f"{path.stem} - {' - '.join(settings)}{path.suffix or '.gcode'}"


def short_name(filename, modified=False):
    path = PurePath(filename)
    ascii_stem = unicodedata.normalize("NFKD", path.stem).encode("ascii", "ignore").decode()
    stem = re.sub(r"[^A-Z0-9_-]", "", ascii_stem.upper()) or "DECOUPE"
    extension = path.suffix.upper()
    if extension not in {".GCO", ".G"}:
        extension = ".GCO"
    if modified:
        return stem[:6] + "-V" + extension
    return stem[:8] + extension


def unused_name(name, files):
    existing = {item["name"] for item in files}
    if name not in existing:
        return name
    stem, extension = name.split(".")
    for number in range(1, 10000):
        suffix = f"~{number}"
        candidate = stem[:8 - len(suffix)] + suffix + "." + extension
        if candidate not in existing:
            return candidate
    raise ValueError("Aucun nom court disponible pour ce fichier sur la carte SD.")


def numbered(number, command):
    text = f"N{number} {command}"
    checksum = 0
    for byte in text.encode("ascii"):
        checksum ^= byte
    record = f"{text}*{checksum}"
    if len(record) > 95:
        raise ValueError("Le fichier contient une commande trop longue pour le Mega.")
    return record


def upload_file(motion, lines, first=None, on_progress=None, preferred_name=None):
    """Write a numbered text program with the laser power physically isolated."""
    name, data = prepared_file(lines)
    first = first if first is not None else 100000 + secrets.randbelow(900000000)
    packets = [numbered(first + index, line) for index, line in enumerate(lines, 1)]
    motion.check_idle()
    motion.command("M5")
    if preferred_name is not None:
        name = unused_name(preferred_name, list_files(motion))
    motion.command(numbered(first, "M110"))
    reply = motion.command("M28 /" + name)
    if f"Writing to file: {name}" not in reply:
        raise ValueError("Marlin n’a pas ouvert le fichier sur la carte SD.")
    try:
        # Wait for each acknowledgement. If Marlin resets, the large sequence
        # number cannot match the fresh session's next expected line.
        for index, packet in enumerate(packets, 1):
            motion.command(packet)
            if on_progress is not None:
                on_progress(index)
        if "Done saving file." not in motion.command("M29"):
            raise ValueError("La fermeture du fichier sur la carte SD n’a pas été confirmée.")
    except (ValueError, OSError):
        try:
            if "Done saving file." in motion.command("M29", timeout=3):
                motion.check_idle()
                motion.command("M30 /" + name, timeout=3)
        except (ValueError, OSError):
            pass
        raise
    expected_size = len(data) + len(lines)
    if {"name": name, "size": expected_size} not in list_files(motion):
        raise ValueError("La taille du fichier sur la carte SD ne correspond pas. Départ interdit.")
    return name


def start_file(motion, lines, verified_name=None, before_start=None):
    name, data = prepared_file(lines)
    name = verified_name or name
    valid_sizes = {len(data), len(data) + len(lines)}
    if motion.position != [0, 0]:
        raise ValueError("Lance Home auto avant la découpe.")
    motion.check_idle()
    if motion.read_position() != [0, 0]:
        motion.position = None
        raise ValueError("Marlin ne se trouve plus à l’origine.")
    expected_size = next((entry["size"] for entry in list_files(motion)
                          if entry["name"] == name and entry["size"] in valid_sizes), None)
    if expected_size is None:
        raise ValueError("Le fichier préparé manque sur la carte. Clique d’abord sur Envoyer sur la carte SD.")
    motion.command("M5")
    selected = motion.command("M23 /" + name)
    if f"File opened: {name} Size: {expected_size}" not in selected or "File selected" not in selected:
        raise ValueError("La sélection du fichier sur la carte SD a échoué.")
    if before_start is not None:
        before_start()
    try:
        # Keep serial ownership while the controller may be acting on M24.
        # A late acknowledgement must never be treated as a later reply.
        motion.command("M24", timeout=None)
    except (OSError, ValueError) as error:
        raise ValueError("Départ envoyé, confirmation manquante. Vérifie la machine avant toute autre commande.") from error
    finally:
        motion.position = None
    return name


def delete_file(motion, name):
    if not isinstance(name, str) or not any(item["name"] == name for item in list_files(motion)):
        raise ValueError("Fichier G-code introuvable à la racine de la carte.")
    motion.check_idle()
    motion.command("M30 /" + name)
    if any(item["name"] == name for item in list_files(motion)):
        raise ValueError("Marlin ne confirme pas la suppression du fichier.")


class SDTrace:
    """Map Marlin's byte cursor to preview moves, for either SD line ending."""

    def __init__(self, plan, revision):
        self.revision = revision
        self.preview = plan.preview
        self.peak = plan.peak
        self.limits = plan.limits
        self.active = True
        self.offsets_by_size = {}
        for newline in (1, 2):
            ends = []
            offset = 0
            for line in plan.sd_lines:
                offset += len(line.encode("ascii")) + newline
                ends.append(offset)
            self.offsets_by_size[offset] = [ends[index] for index in plan.sd_move_lines]

    def progress(self, offset, size):
        ends = self.offsets_by_size.get(size)
        return bisect_right(ends, offset) if ends is not None else None


class SDTransfer:
    """An SD write outlives the initiating browser request."""

    def __init__(self):
        self.guard = threading.Lock()
        self.generation = 0
        self.session = secrets.token_hex(8)
        self.snapshot = {"state": "idle", "generation": self.generation, "session": self.session}

    def status(self):
        with self.guard:
            return dict(self.snapshot)

    def start(self, server, revision, lines, preferred_name=None):
        if not server.usb_lock.acquire(blocking=False):
            raise ValueError("Une commande USB est déjà en cours.")
        with self.guard:
            self.generation += 1
            self.snapshot = {"state": "writing", "generation": self.generation, "session": self.session,
                             "revision": revision, "total": len(lines), "written": 0}
        try:
            threading.Thread(target=self.write, args=(server, lines, preferred_name), daemon=True).start()
        except RuntimeError as error:
            with self.guard:
                self.snapshot.update(state="error", error="Le transfert n’a pas pu démarrer.")
            server.usb_lock.release()
            raise ValueError("Le transfert n’a pas pu démarrer.") from error
        return self.status()

    def write(self, server, lines, preferred_name=None):
        try:
            server.motion.connect()
            options = {"preferred_name": preferred_name} if preferred_name is not None else {}
            name = upload_file(server.motion, lines, on_progress=self.progress, **options)
            server.sd_monitor = True
            server.sd_checked = 0.
            with self.guard:
                self.snapshot.update(state="done", name=name)
        except MotionRejected as error:
            # Marlin may be running a job started at the machine. Keep
            # monitoring it through the already-open connection.
            server.sd_monitor = True
            server.sd_checked = 0.
            with self.guard:
                self.snapshot.update(state="error", error=str(error))
        except (ValueError, OSError) as error:
            try:
                server.motion.close()
            finally:
                server.sd_monitor = False
                with self.guard:
                    self.snapshot.update(state="error", error=str(error))
        finally:
            server.usb_lock.release()

    def forget(self, name):
        with self.guard:
            if self.snapshot.get("name") == name:
                self.generation += 1
                self.snapshot = {"state": "idle", "generation": self.generation, "session": self.session}

    def progress(self, written):
        with self.guard:
            self.snapshot["written"] = written
