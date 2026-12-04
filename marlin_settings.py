"""Read and update the XY motion settings exposed by Marlin."""

from decimal import Decimal
import re

FIELDS = {
    "M92": ("Pas par mm", "XY"),
    "M203": ("Vitesse maximale (mm/s)", "XY"),
    "M201": ("Accélération maximale (mm/s²)", "XY"),
    "M204": ("Accélération (P coupe, T trajet, mm/s²)", "PT"),
    "M205": ("Paramètres avancés (S/T mm/s, B µs, J mm, X/Y mm/s)", "STBJXY"),
    "M210": ("Vitesse Home auto (mm/min)", "XY"),
}
NUMBER = r"[+-]?[0-9]{1,10}(?:\.[0-9]{1,8})?"


def read_settings(motion):
    motion.check_idle()
    reported = {}
    for reply in motion.command("M503"):
        line = reply.removeprefix("echo:").split(";", 1)[0].strip()
        command, _, params = line.partition(" ")
        if command in FIELDS:
            label, axes = FIELDS[command]
            values = {axis: value for axis, value in re.findall(rf"([A-Z])({NUMBER})(?=\s|$)", params)
                      if axis in axes}
            if values:
                reported[command] = {"label": label, "values": values}
    return reported


def apply_settings(motion, updates, save=False):
    reported = read_settings(motion)
    if not isinstance(updates, dict) or type(save) is not bool:
        raise ValueError("Réglages Marlin invalides.")
    commands = []
    for command, updates_by_axis in updates.items():
        values = reported.get(command, {}).get("values", {})
        if not isinstance(updates_by_axis, dict) or not updates_by_axis or updates_by_axis.keys() - values.keys():
            raise ValueError("Ce paramètre n’est pas exposé par Marlin.")
        params = []
        for axis, value in updates_by_axis.items():
            if not isinstance(value, str) or not re.fullmatch(NUMBER, value):
                raise ValueError(f"{command} {axis} doit être un nombre décimal.")
            number = Decimal(value)
            if number < 0 or (command in {"M92", "M201", "M203", "M210"} and number == 0):
                raise ValueError(f"{command} {axis} doit être positif.")
            if command == "M210" and number != number.to_integral_value():
                raise ValueError("Home auto attend une avance entière en mm/min.")
            if command == "M201" and (number != number.to_integral_value() or number > 4294967295):
                raise ValueError("M201 attend un entier dans le format Arduino.")
            if command == "M205" and axis == "B" and (number != number.to_integral_value() or number > 4294967295):
                raise ValueError("M205 B attend un entier dans le format Arduino.")
            params.append(axis + format(number, "f"))
        commands.append(f"{command} {' '.join(params)}")
    if commands:
        motion.command("M5")
        motion.position = None
        for command in commands:
            motion.command(command)
    if save:
        motion.command("M500")
    return read_settings(motion)
