"""Persistent machine settings and source G-code files on the Raspberry Pi."""

from contextlib import contextmanager
import hashlib
import json
import re
from pathlib import Path
import sqlite3
import time
import unicodedata


DEFAULT_TABLE = (1930, 1575)
DEFAULT_TABLE_LIMITS = {"x": 2500, "y": 1700}
JOG_STEPS = (1, 5, 10, 50)
MAX_EXACT_INT = 9007199254740991  # Shared numeric precision with the browser.


def defaults():
    return dict(table=dict(zip(('x', 'y'), DEFAULT_TABLE)),
                motion={"homeX": 2400, "homeY": 2400, "feed": 300, "step": 1},
                materials=[], material="", points=[])


def bounded(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} : saisis une valeur entière de {low} à {high}.")
    return value


def positive(value, label):
    if type(value) is not int or not 1 <= value <= MAX_EXACT_INT:
        raise ValueError(f"{label} : saisis une valeur entière positive.")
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
        "motion": {"homeX": positive(motion.get("homeX"), "Origine X"),
                   "homeY": positive(motion.get("homeY"), "Origine Y"),
                   "feed": positive(motion.get("feed"), "Avance manuelle"),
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
        color = item.get("color")
        if color is not None and (not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
            raise ValueError("Couleur de matière invalide.")
        power_cap = item.get("power_cap")
        if all(item.get(key) is None for key in ("feed", "travel", "color", "power_cap", "mark_feed", "mark_power", "mark_duration")):
            raise ValueError("Renseigne une couleur, une avance ou un plafond laser dans le profil matière.")
        entry = {"name": name, "feed": positive(feed, "Avance de coupe") if feed is not None else None}
        if travel_feed is not None:
            entry["travel"] = positive(travel_feed, "Avance à vide")
        if color is not None:
            entry["color"] = color.lower()
        if power_cap is not None:
            entry["power_cap"] = bounded(power_cap, 1, 100, "Plafond laser (%)")
        if item.get("mark_feed") is not None:
            entry["mark_feed"] = positive(item["mark_feed"], "Avance de marquage")
        for key, maximum, label in (("mark_power", 100, "Puissance de marquage (%)"),
                                    ("mark_duration", 1000, "Impulsion matière (ms)")):
            if item.get(key) is not None:
                entry[key] = bounded(item[key], 1, maximum, label)
        normalized["materials"].append(entry)
    selected = payload.get("material")
    if not isinstance(selected, str) or (selected and selected not in names):
        raise ValueError("Le profil matière sélectionné n’existe plus.")
    normalized["material"] = selected
    points = payload.get("points", [])
    if not isinstance(points, list):
        raise ValueError("Liste de repères invalide.")
    names, normalized["points"] = set(), []
    for item in points:
        if not isinstance(item, dict):
            raise ValueError("Repère invalide.")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 48:
            raise ValueError("Le nom d’un repère doit comporter 1 à 48 caractères.")
        name = name.strip()
        if name in names:
            raise ValueError(f"Le repère « {name} » existe déjà.")
        coords = {axis: item.get(axis) for axis in ("x", "y")}
        if any(type(coords[axis]) not in (int, float)
               or not 0 <= coords[axis] <= DEFAULT_TABLE_LIMITS[axis] for axis in coords):
            raise ValueError("Coordonnées de repère invalides.")
        names.add(name)
        normalized["points"].append({"name": name, **coords})
    return revision, normalized


def clean_filename(name):
    name = unicodedata.normalize("NFC", name.replace("\\", "/").rsplit("/", 1)[-1])
    return "".join(c for c in name if not unicodedata.category(c).startswith("C")).strip()[:160] or "decoupe.gcode"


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
                CREATE TABLE IF NOT EXISTS project (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS nesting_draft (
                    id INTEGER PRIMARY KEY,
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
        name = clean_filename(name)
        key = hashlib.sha256(data).hexdigest()
        with self.connection() as connection:
            connection.execute("INSERT OR IGNORE INTO source VALUES (?, ?, ?, ?)",
                               (key, name, data, int(time.time())))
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
            connection.execute("BEGIN IMMEDIATE")
            if any(sheet["id"] == identifier for project in self.projects(connection) for sheet in project["sheets"]):
                raise ValueError("Ce fichier appartient à un projet. Supprime d’abord le projet.")
            connection.execute("DELETE FROM source WHERE id=?", (identifier,))

    def projects(self, connection=None):
        if connection is None:
            with self.connection() as active:
                return self.projects(active)
        projects = []
        for row in connection.execute("""SELECT project.*, (nesting_draft.id IS NOT NULL) AS editable
                                      FROM project LEFT JOIN nesting_draft USING (id) ORDER BY project.id DESC"""):
            project = json.loads(row["payload"])
            if "done" not in project:
                legacy = project["step"]
                done = []
                for sheet in project["sheets"]:
                    done.append(min(sheet["copies"], max(legacy, 0)))
                    legacy -= sheet["copies"]
                project["done"] = done
            projects.append(dict(id=row["id"], name=row["name"], editable=bool(row["editable"]), **project))
        return projects

    def nesting_draft(self, identifier):
        with self.connection() as connection:
            row = connection.execute("""SELECT project.name, nesting_draft.revision, nesting_draft.payload
                                        FROM nesting_draft JOIN project USING (id) WHERE id=?""", (identifier,)).fetchone()
            if row is None:
                raise ValueError("Ce projet ne contient pas de patron Nesting enregistré.")
            return dict(id=identifier, name=row["name"], revision=row["revision"], **json.loads(row["payload"]))

    def save_project(self, name, sheets, *, draft=None, project_id=None, revision=None):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            raise ValueError("Saisis un nom de projet de 1 à 100 caractères.")
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = None
            if project_id is not None:
                if type(project_id) is not int or type(revision) is not int or draft is None:
                    raise ValueError("Version de projet invalide.")
                row = connection.execute("SELECT revision FROM nesting_draft WHERE id=?", (project_id,)).fetchone()
                previous = next((p for p in self.projects(connection) if p["id"] == project_id), None)
                if row is None or previous is None or row["revision"] != revision:
                    raise ValueError("Le projet a changé depuis son ouverture. Recharge-le avant de l’enregistrer.")

            entries = []
            for sheet, content in sheets:
                identifier = hashlib.sha256(content).hexdigest()
                connection.execute("INSERT OR IGNORE INTO source VALUES (?, ?, ?, ?)",
                                   (identifier, sheet["name"], content, int(time.time())))
                entries.append(dict(sheet, id=identifier))
            if previous is None:
                cursor = connection.execute("INSERT INTO project (name, payload) VALUES (?, ?)",
                                            (name.strip(), json.dumps(dict(sheets=entries, step=0))))
                project_id = cursor.lastrowid
                new_revision = 0
            else:
                counts = {}
                for sheet, done in zip(previous["sheets"], previous["done"]):
                    counts.setdefault(sheet["id"], []).append(done)
                done = []
                step = 0
                contiguous = True
                for sheet in entries:
                    matches = counts.get(sheet["id"], [])
                    completed = min(sheet["copies"], matches.pop(0)) if matches else 0
                    done.append(completed)
                    if contiguous:
                        step += completed
                        contiguous = completed == sheet["copies"]
                connection.execute("UPDATE project SET name=?, payload=? WHERE id=?",
                                   (name.strip(), json.dumps(dict(sheets=entries, step=step, done=done)), project_id))
                new_revision = revision + 1
            if draft is not None:
                connection.execute("INSERT OR REPLACE INTO nesting_draft VALUES (?, ?, ?)",
                                   (project_id, new_revision, json.dumps(draft, ensure_ascii=False)))
            return project_id

    def set_project_material(self, identifier, sheet, material):
        if type(identifier) is not int or type(sheet) is not int or not isinstance(material, str):
            raise ValueError("Planche ou matière invalide.")
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            project = next((p for p in self.projects(connection) if p["id"] == identifier), None)
            if project is None or not 0 <= sheet < len(project["sheets"]):
                raise ValueError("Cette planche n’existe plus.")
            board = project["sheets"][sheet]
            if board.get("source") != "gcode":
                raise ValueError("Cette planche utilise les réglages enregistrés dans Nesting.")
            settings = json.loads(connection.execute("SELECT payload FROM settings WHERE id=1").fetchone()[0])
            if material and not any(entry["name"] == material for entry in settings["materials"]):
                raise ValueError("Ce profil matière n’existe plus.")
            board["material"] = material
            payload = {key: project[key] for key in ("sheets", "step", "done")}
            connection.execute("UPDATE project SET payload=? WHERE id=?", (json.dumps(payload), identifier))

    def change_project(self, identifier, step=None, delete=False, *, sheet=None, expected=None):
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            project = next((p for p in self.projects(connection) if p["id"] == identifier), None)
            if project is None:
                raise ValueError("Ce projet n’existe plus.")
            if delete:
                connection.execute("DELETE FROM nesting_draft WHERE id=?", (identifier,))
                connection.execute("DELETE FROM project WHERE id=?", (identifier,))
                return
            sheets, done = project["sheets"], project["done"]
            counts = [entry["copies"] for entry in sheets]
            if sheet is not None:
                if type(sheet) is not int or not 0 <= sheet < len(sheets):
                    raise ValueError("Planche invalide.")
                if type(expected) is not int or expected != done[sheet] or done[sheet] >= counts[sheet]:
                    raise ValueError("L’avancement de cette planche a changé. Recharge les projets.")
                done[sheet] += 1
            elif type(step) is int and step == 0:
                done = [0] * len(sheets)
            elif type(step) is int and step == project["step"] + 1 and step <= sum(counts):
                index = next(i for i, count in enumerate(counts) if done[i] < count)
                done[index] += 1
            else:
                raise ValueError("L’avancement a changé. Recharge le projet.")

            contiguous = 0
            for count, completed in zip(counts, done):
                contiguous += completed
                if completed < count:
                    break
            payload = dict(sheets=sheets, step=contiguous, done=done)
            connection.execute("UPDATE project SET payload=? WHERE id=?", (json.dumps(payload), identifier))
