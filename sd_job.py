"""Read and manage the SD card through existing Marlin commands."""

import hashlib
import re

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


def start_file(motion, lines):
    name, data = prepared_file(lines)
    expected_size = len(data)
    if motion.position != [0, 0]:
        raise ValueError("Fais la prise d’origine USB avant de lancer la découpe.")
    motion.check_idle()
    if motion.read_position() != [0, 0]:
        raise ValueError("Marlin ne se trouve plus à l’origine.")
    if {"name": name, "size": expected_size} not in list_files(motion):
        raise ValueError(f"Copie {name} sur la carte SD sans modifier son contenu ni son nom.")
    motion.command("M5")
    selected = motion.command("M23 /" + name)
    if f"File opened: {name} Size: {expected_size}" not in selected or "File selected" not in selected:
        raise ValueError("La sélection du fichier sur la carte SD a échoué.")
    try:
        motion.command("M24")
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
