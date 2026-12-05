"""Integration tests for the HTTP handler using an in-memory connection."""

import base64
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from app import Handler
from dry_run import DryRun
from test_dxf_import import dxf
from workspace import Workspace


class MemoryConnection:
    def __init__(self, request):
        self.input = io.BytesIO(request)
        self.output = bytearray()

    def makefile(self, mode, buffering):
        return self.input

    def sendall(self, data):
        self.output.extend(data)


class ApplicationHTTPTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = SimpleNamespace(authorization=b"Basic " + base64.b64encode(b"papafly:test-password"),
                                      workspace=Workspace(Path(directory.name) / "workspace.sqlite"),
                                      dry_run=DryRun(), sd_status_cache={"state":"offline"})

    def request(self, method, path, body=b"", headers=None, authenticated=True):
        request_headers = {"Content-Length": str(len(body)), **(headers or {})}
        if authenticated:
            request_headers["Authorization"] = self.server.authorization.decode("ascii")
        wire = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{key}: {value}\r\n" for key, value in request_headers.items())
        connection = MemoryConnection(wire.encode("ascii") + b"\r\n" + body)
        class QuietHandler(Handler):
            def log_message(self, format, *args):
                pass

        QuietHandler(connection, ("127.0.0.1", 1), self.server)
        header, _, payload = bytes(connection.output).partition(b"\r\n\r\n")
        return int(header.split(b" ", 2)[1]), header, payload

    def test_authentication_and_write_header(self):
        self.assertEqual(self.request("GET", "/", authenticated=False)[0], 401)
        self.assertEqual(self.request("POST", "/api/dry-file", b"G0 X1")[0], 403)

    def test_dxf_ingress_preview_library_and_export(self):
        drawing = dxf((0, "CIRCLE"), (10, 5), (20, 5), (40, 4))
        status, _, body = self.request("POST", "/api/dry-file", drawing, {
            "X-Papafly-Request": "1", "X-Width": "1930", "X-Height": "1575", "X-Speed": "600",
            "X-Filename": "audit.dxf", "X-Cut-Speed": "1000", "X-DXF-Power": "30",
        })
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(data["can_download"])
        self.assertEqual(data["filename"], "audit.gcode")
        library = json.loads(self.request("GET", "/api/library")[2])
        self.assertEqual(library["files"][0]["id"], data["source_id"])
        self.assertEqual(json.loads(self.request("GET", "/api/preview")[2])["revision"], data["revision"])
        status, _, program = self.request("GET", "/api/sd-download")
        self.assertEqual(status, 200)
        self.assertIn(b"M3 S76", program)
        self.assertEqual(program.splitlines()[-1], b"M5")


    def test_local_vector_fonts_are_available_to_authenticated_console(self):
        self.assertEqual(self.request("GET", "/text-fonts.json", authenticated=False)[0], 401)
        for asset in ("/navigation.css", "/opentype.min.js"):
            self.assertEqual(self.request("GET", asset)[0], 200)
        for asset in ("/text-fonts.json", "/text-fonts-light.json", "/text-fonts-bold.json"):
            status, _, body = self.request("GET", asset)
            self.assertEqual(status, 200)
            fonts = json.loads(body)
            self.assertEqual(set(fonts), {"sans-serif", "serif", "monospace"})
            self.assertTrue(all(font["É"][1] for font in fonts.values()))


    def test_fredoka_exposes_only_named_styles_with_curves(self):
        for style in ("light", "regular", "medium", "semibold", "bold"):
            status, _, body = self.request("GET", f"/text-fonts-fredoka-{style}.json")
            self.assertEqual(status, 200)
            face = json.loads(body)
            self.assertTrue(face["glyphs"]["é"][1])
            self.assertIn("AV", face["kerning"])
        self.assertEqual(self.request("GET", "/text-fonts-fredoka-random.json")[0], 404)

    def test_prepared_material_is_returned_after_navigation(self):
        headers = {"X-Papafly-Request": "1", "X-Width": "100", "X-Height": "100",
                   "X-Speed": "600", "X-Material": "Bleu%20fonc%C3%A9"}
        program = b"G21\nG90\nM3 S70\nG1 X10 F800\nM5\n"
        status, _, reply = self.request("POST", "/api/dry-file", program, headers)
        self.assertEqual(status, 200)
        source = json.loads(reply)["source_id"]
        self.assertEqual(json.loads(self.request("GET", "/api/dry-status")[2])["material"], "Bleu foncé")
        status, _, reply = self.request("POST", "/api/library-open", source.encode(), dict(headers, **{"X-Material": ""}))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(reply)["material"], "")

    def test_console_and_nesting_embed_the_same_sidebar_styles(self):
        for path in ("/", "/nesting"):
            status, _, page = self.request("GET", path)
            self.assertEqual(status, 200)
            stylesheet = page.split(b'<style id="navigation-style">\n', 1)[1].split(b"</style>", 1)[0]
            self.assertEqual(stylesheet, Path(__file__).with_name("navigation.css").read_bytes())
            self.assertNotIn(b'href="/navigation.css"', page)

    def test_nesting_page_and_assets_remain_authenticated(self):
        for path in ("/nesting", "/nesting.js", "/nesting-worker.js"):
            self.assertEqual(self.request("GET", path, authenticated=False)[0], 401)
            status, headers, _ = self.request("GET", path)
            self.assertEqual(status, 200)
            self.assertIn(b"worker-src 'self'", headers)

    def test_nesting_import_export_and_prepare_share_validated_placements(self):
        points = [(10, 0), (20, 0), (10, 10), (20, 0), (10, 10), (20, 10), (10, 0), (20, 10)]
        drawing = dxf((0, "LWPOLYLINE"), (8, "CUT_OUTLINE"), (90, 4), (70, 1), *points)
        headers = {"X-Papafly-Request": "1"}
        status, _, reply = self.request("POST", "/api/nesting-import", drawing, headers)
        self.assertEqual(status, 200)
        piece_id = json.loads(reply)["pieces"][0]["id"]
        payload = {"source": base64.b64encode(drawing).decode(), "placements": [
            {"id": piece_id, "x": 5, "y": 5, "angle": 0}],
            "width": 100, "length": 100, "margin": 5, "gap": 5, "layers": [],
            "feed": 800, "power": 30, "travel": 3000}
        status, _, result = self.request("POST", "/api/nesting-export", json.dumps(payload).encode(), headers)
        self.assertEqual(status, 200)
        self.assertIn(b"CUT_OUTLINE", result)
        status, _, result = self.request("POST", "/api/nesting-prepare", json.dumps(payload).encode(), headers)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(result)["can_download"])
        payload["finish"] = "roll"
        status, _, result = self.request("POST", "/api/nesting-export", json.dumps(payload).encode(), headers)
        self.assertEqual(status, 200)
        self.assertIn(b"PAPAFLY_FINISH", result)
        status, _, result = self.request("POST", "/api/nesting-prepare", json.dumps(payload).encode(), headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(result)["peak"], [20, self.server.workspace.settings()["table"]["y"]])
        payload["length"] = 1700
        self.assertEqual(self.request("POST", "/api/nesting-prepare", json.dumps(payload).encode(), headers)[0], 400)
        payload["length"] = 100
        payload["placements"].append(dict(payload["placements"][0]))
        self.assertEqual(self.request("POST", "/api/nesting-export", json.dumps(payload).encode(), headers)[0], 400)

    def test_nesting_uses_compiled_material_limits_and_names_sheets(self):
        settings = self.server.workspace.settings()
        settings["materials"] = [{"name": "Spi bleu", "feed": 810, "travel": 3100, "power_cap": 18}]
        self.server.workspace.save_settings(settings)
        points = [(10, 0), (20, 0), (10, 10), (20, 0), (10, 10), (20, 10), (10, 0), (20, 10)]
        drawing = dxf((0, "LWPOLYLINE"), (8, "CUT_OUTLINE"), (90, 4), (70, 1), *points,
                      (0, "POINT"), (8, "MARK_LASER"), (10, 5), (20, 5))
        headers = {"X-Papafly-Request": "1"}
        payload = {"source": base64.b64encode(drawing).decode(),
                   "placements": [{"id": "p1", "x": 5, "y": 5, "angle": 0}],
                   "width": 100, "length": 100, "margin": 5, "gap": 5, "layers": ["MARK_LASER"],
                   "material": "Spi bleu", "sheet": 2, "power": 90, "mark_power": 80, "mark_feed": 600}
        status, response_headers, _ = self.request("POST", "/api/nesting-export", json.dumps(payload).encode(), headers)
        self.assertEqual(status, 200)
        self.assertIn(b"Papafly%20-%20Spi%20bleu%20-%20Planche%202.dxf", response_headers)
        status, _, body = self.request("POST", "/api/nesting-prepare", json.dumps(payload).encode(), headers)
        self.assertEqual(status, 200)
        prepared = json.loads(body)
        self.assertEqual(prepared["filename"], "Papafly - Spi bleu - Planche 2.gcode")
        for path in ("/api/library-file/" + prepared["source_id"], "/api/sd-download"):
            status, _, program = self.request("GET", path)
            self.assertEqual(status, 200)
            self.assertEqual([line for line in program.splitlines() if line.startswith(b"M3")],
                             [b"M3 S45", b"M3 S45"])
            self.assertIn(b"G0 X10 Y10 F3100", program)
            self.assertIn(b"G1 X15 Y5 F810", program)

        payload["material"] = "Profil supprimé"
        self.assertEqual(self.request("POST", "/api/nesting-prepare", json.dumps(payload).encode(), headers)[0], 400)


    def test_mixed_nesting_sources_keep_distinct_pieces_through_export(self):
        points = [(10, 0), (20, 0), (10, 10), (20, 0), (10, 10), (20, 10), (10, 0), (20, 10)]
        drawing = dxf((0, "LWPOLYLINE"), (8, "CUT_OUTLINE"), (90, 4), (70, 1), *points)
        gcode = b"G90\nG0 X0 Y0 F3000\nM3 S30\nG1 X10 F800\nG1 Y10\nG1 X0\nG1 Y0\nM5\n"
        sources = [{"name": name, "content": base64.b64encode(raw).decode()}
                   for name, raw in (("A.dxf", drawing), ("B.nc", gcode))]
        headers = {"X-Papafly-Request": "1", "Content-Type": "application/json"}
        status, _, reply = self.request("POST", "/api/nesting-import", json.dumps(dict(sources=sources)).encode(), headers)
        self.assertEqual(status, 200, reply)
        model = json.loads(reply)
        self.assertEqual([piece["id"] for piece in model["pieces"]], ["p1", "s2-p1"])
        self.assertGreater(model["pieces"][1]["origin"][0], 10)
        job = dict(sources=sources, placements=[{"id": piece["id"], "x": 5+i*20, "y": 5, "angle": 0}
                   for i, piece in enumerate(model["pieces"])], layers=[], width=100, length=100, margin=5, gap=5,
                   feed=900, power=30, travel=3000)
        status, _, reply = self.request("POST", "/api/nesting-prepare", json.dumps(job).encode(), headers)
        self.assertEqual(status, 200, reply)
        self.assertTrue(json.loads(reply)["can_download"])
        self.assertEqual(self.request("GET", "/api/sd-download")[2].count(b"M3 S76"), 2)

    def test_project_uses_saved_profile_and_freezes_generated_programs(self):
        points = [(10, 0), (20, 0), (10, 10), (20, 0), (10, 10), (20, 10), (10, 0), (20, 10)]
        drawing = dxf((0, "LWPOLYLINE"), (8, "CUT_OUTLINE"), (90, 4), (70, 1), *points)
        settings = self.server.workspace.settings()
        settings["materials"] = [dict(name="Voile", feed=650, travel=2400, mark_duration=2)]
        self.server.workspace.save_settings(settings)
        board = dict(material="Voile", sheet=1, copies=2, width=100, length=100, gap=5,
                     margin=5, layers=[], power=30, finish="roll",
                     placements=[dict(id="p1", x=5, y=5, angle=0)])
        data = dict(name="Voile A", sheets=[board], source=base64.b64encode(drawing).decode())
        headers = {"X-Papafly-Request": "1"}
        status, _, reply = self.request("POST", "/api/nesting-project", json.dumps(data).encode(), headers)
        self.assertEqual(status, 200, reply)
        project = json.loads(self.request("GET", "/api/projects")[2])["projects"][0]
        self.assertEqual(project["sheets"][0]["used"], 20)
        identifier = project["sheets"][0]["id"]
        program = self.request("GET", "/api/library-file/" + identifier)[2]
        self.assertEqual(program.count(b"G4 P2\n"), 2)
        self.assertIn(b"F650", program)
        self.assertIn(b"F2400", program)
        update = dict(id=project["id"], sheet=0, expected=0)
        status, _, reply = self.request("POST", "/api/project", json.dumps(update).encode(), headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(reply)["projects"][0]["done"], [1])
        self.assertEqual(self.request("POST", "/api/project", json.dumps(update).encode(), headers)[0], 400)

    def test_reopen_nesting_project_and_update_same_project(self):
        points = [(10, 0), (20, 0), (10, 10), (20, 0), (10, 10), (20, 10), (10, 0), (20, 10)]
        drawing = dxf((0, "LWPOLYLINE"), (8, "CUT_OUTLINE"), (90, 4), (70, 1), *points)
        sources = [dict(name="patron.dxf", content=base64.b64encode(drawing).decode())]
        board = dict(sheet=1, copies=2, width=100, length=100, gap=5,
                     margin=5, layers=[], power=30, feed=900, travel=3000,
                     placements=[dict(id="p1", x=5, y=5, angle=0)])
        data = dict(name="Voile", sheets=[board], sources=sources,
                    editor=dict(quantities=[["p1", 1]], angles="0,90", mirrorCopies=False))
        headers = {"X-Papafly-Request": "1"}

        def save():
            status, _, reply = self.request("POST", "/api/nesting-project", json.dumps(data).encode(), headers)
            return status, json.loads(reply)

        status, saved = save()
        self.assertEqual(status, 200, saved)
        identifier = saved["id"]
        draft_path = f"/api/nesting-drafts/{identifier}"
        status, _, reply = self.request("GET", draft_path)
        self.assertEqual(status, 200)
        draft = json.loads(reply)
        self.assertEqual(draft["sources"], sources)
        self.assertEqual(draft["editor"], data["editor"])
        self.assertEqual(draft["sheets"], [board])
        self.assertEqual(draft["model"]["pieces"][0]["id"], "p1")

        workspace = self.server.workspace
        workspace.change_project(identifier, sheet=0, expected=0)
        data.update(project_id=identifier, revision=saved["revision"], name="Voile client")
        status, updated = save()
        self.assertEqual(status, 200, updated)
        self.assertEqual(updated["id"], identifier)
        self.assertEqual(workspace.projects()[0]["done"], [1])
        self.assertTrue(workspace.projects()[0]["editable"])
        self.assertEqual(save()[0], 400)

        board["placements"][0]["x"] = 15
        data["revision"] = updated["revision"]
        self.assertEqual(save()[0], 200)
        self.assertEqual(workspace.projects()[0]["done"], [0])
        workspace.change_project(identifier, delete=True)
        self.assertEqual(self.request("GET", draft_path)[0], 404)

    def test_create_gcode_project_from_upload_and_library(self):
        headers = {"X-Papafly-Request": "1"}
        workspace = self.server.workspace
        raw = b"G21\nG90\nG0 X4 F1200\nM3 S200\nG1 X20 F800\nM5\n"
        source = workspace.add("Existant.gcode", raw)["id"]
        upload = raw.replace(b"X20", b"X30")
        data = {"name": "Voile client", "sheets": [
            {"id": source, "copies": 2, "material": ""},
            {"name": "Nouveau.nc", "content": base64.b64encode(upload).decode(), "copies": 1},
        ]}
        create = lambda: self.request("POST", "/api/project-create", json.dumps(data).encode(), headers)
        status, _, reply = create()
        self.assertEqual(status, 200, reply)
        project = json.loads(reply)["projects"][0]
        self.assertEqual([sheet["used"] for sheet in project["sheets"]], [20, 30])
        self.assertEqual(project["sheets"][0]["id"], source)
        self.assertEqual(workspace.get(project["sheets"][1]["id"])[1], upload)
        status, _, _ = self.request("POST", "/api/library-open", source.encode(), {
            **headers, "X-Width": "100", "X-Height": "100", "X-Speed": "600",
            "X-Cut-Speed": "600", "X-Travel-Speed": "2500", "X-Power-Cap": "30",
            "X-Material": "Rouge",
        })
        self.assertEqual(status, 200)
        program = self.request("GET", "/api/sd-download")[2]
        self.assertIn(b"G0 X4 Y0 F2500", program)
        self.assertIn(b"M3 S76", program)
        self.assertIn(b"G1 X20 Y0 F600", program)
        self.assertEqual(workspace.get(source)[1], raw)
        data["sheets"][1]["content"] = base64.b64encode(b"G1 X9000\n").decode()
        self.assertEqual(create()[0], 400)
        self.assertEqual(len(workspace.projects()), 1)

    def test_change_material_for_one_gcode_project_sheet(self):
        workspace = self.server.workspace
        settings = workspace.settings()
        settings["materials"] = [{"name": "Bleu", "feed": 1200}, {"name": "Rouge", "feed": 2400}]
        workspace.save_settings(settings)
        board = dict(name="Planche.gcode", copies=2, used=1300, material="Bleu", source="gcode")
        project_id = workspace.save_project("Commande", [(board, b"M5\n"), (board, b"M5\nG90\n")])
        workspace.change_project(project_id, sheet=1, expected=0)
        headers = {"X-Papafly-Request": "1"}
        body = json.dumps(dict(id=project_id, sheet=1, material="Rouge")).encode()
        status, _, reply = self.request("POST", "/api/project-material", body, headers)
        self.assertEqual(status, 200, reply)
        project = Workspace(workspace.path).projects()[0]
        self.assertEqual([sheet["material"] for sheet in project["sheets"]], ["Bleu", "Rouge"])
        self.assertEqual(project["done"], [0, 1])
        self.assertEqual(workspace.get(project["sheets"][1]["id"])[1], b"M5\nG90\n")
        body = json.dumps(dict(id=project_id, sheet=1, material="Inconnu")).encode()
        self.assertEqual(self.request("POST", "/api/project-material", body, headers)[0], 400)

    def test_motion_calibration_has_fixed_power_and_uses_requested_speed(self):
        headers = {"X-Papafly-Request": "1", "X-Width": "200", "X-Height": "150",
                   "X-Speed": "600", "X-Cut-Speed": "750", "X-Power-Cap": "30", "X-Travel-Speed": "4200"}
        body = json.dumps(dict(mode="motion", speed=2400, x=20, y=30)).encode()
        status, _, reply = self.request("POST", "/api/calibration", body, headers)
        self.assertEqual(status, 200, reply)
        state = json.loads(reply)
        self.assertEqual(state["calibration"]["mode"], "motion")
        self.assertEqual(state["effective_power"], 255)
        program = self.request("GET", "/api/sd-download")[2]
        self.assertIn(b"F2400", program)
        self.assertIn(b"F3000", program)
        self.assertNotIn(b"G4", program)
