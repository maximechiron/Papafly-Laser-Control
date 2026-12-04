import tempfile
import unittest
from pathlib import Path

from workspace import Workspace


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "workspace.sqlite"
        self.store = Workspace(self.path)

    def test_preferences_survive_restart_and_detect_a_stale_editor(self):
        settings = self.store.settings()
        settings["table"]["x"] = 1900
        settings["materials"] = [{"name": "Tissu", "feed": 500}]
        updated = self.store.save_settings(settings)
        self.assertEqual(Workspace(self.path).settings(), updated)
        with self.assertRaises(ValueError):
            self.store.save_settings(settings)

    def test_library_deduplicates_and_preserves_original_bytes(self):
        gcode = b"G21\r\nG1 X1\r\n"
        first = self.store.add("découpe.gcode", gcode)
        second = self.store.add("copie.gcode", gcode)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(self.store.files()), 1)
        self.assertEqual(Workspace(self.path).get(first["id"])[1], gcode)
        self.store.delete(first["id"])
        self.assertEqual(self.store.files(), [])

    def test_rejects_out_of_range_machine_settings(self):
        settings = self.store.settings()
        settings["table"]["x"] = 10000
        with self.assertRaises(ValueError):
            self.store.save_settings(settings)
        self.assertEqual(self.store.settings()["table"]["x"], 1930)

    def test_material_saves_cut_and_travel_independently(self):
        values = self.store.settings()
        values["materials"] = [{"name": "Tissu", "feed": 500, "travel": 3000},
                               {"name": "Trajets rapides", "feed": None, "travel": 4000}]
        saved = self.store.save_settings(values)
        self.assertEqual(saved["materials"], values["materials"])

    def test_saves_manual_feed_above_the_old_limit(self):
        values = self.store.settings()
        values["motion"]["feed"] = 12000
        saved = self.store.save_settings(values)
        self.assertEqual(saved["motion"]["feed"], 12000)

    def test_material_can_save_a_color_without_overriding_speeds(self):
        values = self.store.settings()
        values["materials"] = [{"name": "Spi bleu", "color": "#3A80DA"}]
        values["material"] = "Spi bleu"
        saved = self.store.save_settings(values)
        self.assertEqual(saved["materials"], [{"name": "Spi bleu", "feed": None, "color": "#3a80da"}])
        self.assertEqual(Workspace(self.path).settings(), saved)

    def test_rejects_an_invalid_material_color(self):
        values = self.store.settings()
        values["materials"] = [{"name": "Spi", "color": "blue"}]
        with self.assertRaisesRegex(ValueError, "Couleur de matière"):
            self.store.save_settings(values)


    def test_project_keeps_sheets_and_progress_after_restart(self):
        identifier = self.store.save_project("Voile 1", [
            (dict(name="A.gcode", copies=2, used=1300, material="Vert"), b"M5\n"),
        ])
        self.store.change_project(identifier, 1)
        project = Workspace(self.path).projects()[0]
        self.assertEqual(project["step"], 1)
        self.assertEqual(project["sheets"][0]["copies"], 2)
        file_id = project["sheets"][0]["id"]
        with self.assertRaises(ValueError):
            self.store.delete(file_id)
        self.store.change_project(identifier, None, delete=True)
        self.store.delete(file_id)


    def test_project_tracks_out_of_order_copies_and_rejects_duplicate_confirmation(self):
        identifier = self.store.save_project("Voile 2", [
            (dict(name="A.gcode", copies=2, used=1300, material="Vert"), b"M5\n"),
            (dict(name="B.gcode", copies=1, used=550, material="Bleu"), b"M5\nG90\n"),
        ])
        self.store.change_project(identifier, 1)
        self.store.change_project(identifier, sheet=1, expected=0)
        project = Workspace(self.path).projects()[0]
        self.assertEqual(project["done"], [1, 1])
        self.assertEqual(project["step"], 1)
        with self.assertRaises(ValueError):
            self.store.change_project(identifier, sheet=1, expected=0)
        self.store.change_project(identifier, sheet=0, expected=1)
        self.assertEqual(self.store.projects()[0]["step"], 3)
        self.store.change_project(identifier, 0)
        self.assertEqual(self.store.projects()[0]["done"], [0, 0])
