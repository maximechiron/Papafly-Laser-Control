"""Validate the limited Marlin dialect used for Papafly cutting files."""

import re

MOVES = {"G0": "XYF", "G1": "XYF", "G2": "XYIJRF", "G3": "XYIJRF"}
MODES = {"G17", "G21", "G90", "G91", "M5"}
WORD = re.compile(r"([A-Z])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))")


def read_commands(raw):
    for number, line in enumerate(raw.decode("utf-8-sig").split("\n"), 1):
        command = line.partition(";")[0].strip(" \t\r").upper()
        if not command:
            continue
        match = re.fullmatch(r"([GM][0-9]+)(.*)", command, re.ASCII)
        if not match or len(command) > 95:
            raise ValueError(f"Ligne {number} : commande incorrecte ou trop longue.")
        code, rest = match.groups()
        args = {}
        while rest.strip(" \t"):
            word = WORD.match(rest.lstrip(" \t"))
            if not word or word[1] in args:
                raise ValueError(f"Ligne {number} : paramètre incorrect.")
            args[word[1]] = float(word[2])
            rest = rest.lstrip(" \t")[word.end():]
        yield number, command, code[0] + str(int(code[1:])), args


def dwell_milliseconds(number, args):
    """Validate the millisecond dwell used by the Papafly G-code exporter."""
    value = args.get("P", -1)
    if set(args) != {"P"} or not 0 <= value <= 2147483647 or not value.is_integer():
        raise ValueError(f"Ligne {number} : G4 attend P suivi d’une durée entière positive ou nulle en millisecondes.")
    return int(value)


def parse_job(raw):
    """Load a job for simulation, including Z words emitted by 2-axis exports."""
    lines = []
    laser_on = False
    for number, command, code, args in read_commands(raw):
        if code == "G4":
            dwell_milliseconds(number, args)
            lines.append(command)
            continue
        allowed = MOVES[code] + "Z" if code in MOVES else "S" if code == "M3" else ""
        if code not in MOVES and code not in MODES and code != "M3":
            raise ValueError(f"Ligne {number} : {code} non pris en charge.")
        if set(args) - set(allowed) or (code == "M3" and not 0 <= args.get("S", 255) <= 255):
            raise ValueError(f"Ligne {number} : paramètre incompatible avec {code}.")
        if code in {"M3", "M5"}:
            laser_on = code == "M3" and args.get("S", 255) > 0
        lines.append(command)
    if not lines or laser_on:
        raise ValueError("Le fichier est vide ou laisse le laser activé en fin de programme.")
    return lines
