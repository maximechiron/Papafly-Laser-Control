"""Persistent machine settings and source G-code files on the Raspberry Pi."""

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import unicodedata


DEFAULT_TABLE = (1930, 1575)
JOG_STEPS = (1, 5, 10, 50)
MAX_EXACT_INT = 9007199254740991  # Shared numeric precision with the browser.


def defaults():
    return dict(table=dict(zip(('x', 'y'), DEFAULT_TABLE)),
                motion={"homeX": 2400, "homeY": 2400, "feed": 300, "step": 1},
                materials=[], material="")


def bounded(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} : saisis une valeur entière de {low} à {high}.")
    return value


def validate_settings(payload):
    if not isinstance(payload, dict):
        raise ValueError("Réglages invalides.")
    table, motion = payload.get("table"), payload.get("motion")
    if not isinstance(table, dict) or not isinstance(motion, dict):
        raise ValueError("Les dimensions et vitesses de la machine sont requises.")
    revision = bounded(payload.get("revision"), 0, 2147483647, "Version des réglages")
    normalized = {
        "table": {"x": bounded(table.get("x"), 1, 2500, "Table X"),
                  "y": bounded(table.get("y"), 1, 1700, "Table Y")},
        "motion": {"homeX": bounded(motion.get("homeX"), 300, 2400, "Origine X"),
                   "homeY": bounded(motion.get("homeY"), 300, 2400, "Origine Y"),
                   "feed": bounded(motion.get("feed"), 1, MAX_EXACT_INT, "Avance manuelle"),
                   "step": bounded(motion.get("step"), min(JOG_STEPS), max(JOG_STEPS), "Pas manuel")},
    }
    if normalized["motion"]["step"] not in JOG_STEPS:
        raise ValueError("Le pas manuel doit être de 1, 5, 10 ou 50 mm.")
    materials = payload.get("materials")
    if not isinstance(materials, list):
        raise ValueError("Liste de matières invalide.")
    names, normalized["materials"] = set(), []
    for item in materials:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 48:
            raise ValueError("Le nom d’une matière doit comporter 1 à 48 caractères.")
        name = name.strip()
        if name in names:
            raise ValueError(f"Le profil matière « {name} » existe déjà.")
        names.add(name)
        feed, travel_feed = item.get("feed"), item.get("travel")
        if feed is None and travel_feed is None:
            raise ValueError("Renseigne au moins une avance dans le profil matière.")
        entry = {"name": name, "feed": bounded(feed, 60, 6000, "Avance de coupe") if feed is not None else None}
        if travel_feed is not None:
            entry["travel"] = bounded(travel_feed, 60, 6000, "Avance à vide")
        normalized["materials"].append(entry)
    selected = payload.get("material")
    if not isinstance(selected, str) or (selected and selected not in names):
        raise ValueError("Le profil matière sélectionné n’existe plus.")
    normalized["material"] = selected
    return revision, normalized


class Workspace:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with self.connection() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    revision INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    data BLOB NOT NULL,
                    created INTEGER NOT NULL
                );
            """)
            connection.execute("INSERT OR IGNORE INTO settings VALUES (1, 0, ?)", (json.dumps(defaults()),))

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def settings(self):
        with self.connection() as connection:
            row = connection.execute("SELECT revision, payload FROM settings WHERE id=1").fetchone()
            return dict(json.loads(row["payload"]), revision=row["revision"])

    def save_settings(self, payload):
        revision, normalized = validate_settings(payload)
        with self.connection() as connection:
            updated = connection.execute(
                "UPDATE settings SET revision=revision+1, payload=? WHERE id=1 AND revision=?",
                (json.dumps(normalized, ensure_ascii=False), revision),
            )
            if updated.rowcount != 1:
                raise ValueError("Les réglages ont changé ailleurs. Recharge la page avant de les modifier.")
        return dict(normalized, revision=revision + 1)

    def add(self, name, data):
        name = unicodedata.normalize("NFC", name.replace("\\", "/").rsplit("/", 1)[-1])
        name = "".join(c for c in name if not unicodedata.category(c).startswith("C")).strip()[:160]
        key = hashlib.sha256(data).hexdigest()
        with self.connection() as connection:
            connection.execute("INSERT OR IGNORE INTO source VALUES (?, ?, ?, ?)",
                               (key, name or "decoupe.gcode", data, int(time.time())))
            row = connection.execute("SELECT id, name, length(data) AS size, created FROM source WHERE id=?", (key,)).fetchone()
            return dict(row)

    def files(self):
        with self.connection() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT id, name, length(data) AS size, created FROM source ORDER BY created DESC, name"
            )]

    def get(self, identifier):
        with self.connection() as connection:
            row = connection.execute("SELECT name, data FROM source WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise ValueError("Ce fichier a été retiré de la bibliothèque.")
            return row["name"], row["data"]

    def delete(self, identifier):
        with self.connection() as connection:
            connection.execute("DELETE FROM source WHERE id=?", (identifier,))
