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
                                      dry_run=DryRun())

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
