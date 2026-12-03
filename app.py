"""Local web simulator for the Papafly controller."""

import base64
import gzip
import hashlib
import hmac
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from jobs import parse_job
from dry_run import DryRun, prepare
from sd_job import SDTrace, SDTransfer, delete_file, list_files, start_file
from workspace import Workspace
from usb_probe import identify_usb
from usb_motion import POSITION, MotionRejected, MotionTest

MAX_UPLOAD = 2 * 1024 * 1024
PAGE = Path(__file__).with_name("index.html")


class Simulator:
    def __init__(self):
        self.lock = threading.Lock()
        self.filename = ""
        self.lines = []
        self.position = [0, 0]
        self.mode = "idle"
        self.elapsed = 0.0
        self.started = 0.0

    def snapshot(self):
        elapsed = self.elapsed
        if self.mode == "running":
            elapsed += time.monotonic() - self.started
        duration = max(4, min(30, len(self.lines) / 10))
        if self.mode == "running" and elapsed >= duration:
            self.elapsed, self.mode = duration, "finished"
        return dict(file=self.filename, lines=len(self.lines), mode=self.mode,
                    xy=list(self.position), progress=min(100, int(100 * elapsed / duration)))

    def action(self, action, step):
        self.snapshot()
        busy = self.mode in {"running", "paused"}
        moves = {"left": (-1, 0), "right": (1, 0), "down": (0, -1), "up": (0, 1)}
        if action in moves and not busy and step in (1, 5, 10, 50):
            for axis, delta in enumerate(moves[action]):
                self.position[axis] += delta * step
        elif action == "home" and not busy:
            self.position[:] = [0, 0]
        elif action == "start" and not busy and self.lines:
            self.elapsed, self.started, self.mode = 0, time.monotonic(), "running"
        elif action == "pause" and self.mode == "running":
            self.elapsed += time.monotonic() - self.started
            self.mode = "paused"
        elif action == "resume" and self.mode == "paused":
            self.started, self.mode = time.monotonic(), "running"
        elif action == "cancel" and busy:
            self.elapsed, self.mode = 0, "cancelled"
        else:
            raise ValueError("Commande indisponible dans cet état.")


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, body, content_type="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        if code == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="Papafly"')
        self.send_header("Content-Type", content_type)
        accepted = self.headers.get("Accept-Encoding", "")
        if content_type == "application/json" and len(data) >= 1024:
            self.send_header("Vary", "Accept-Encoding")
            if re.search(r"(?:^|,)\s*gzip\s*(?:,|$)", accepted, re.IGNORECASE):
                data = gzip.compress(data, compresslevel=3, mtime=0)
                self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        supplied = self.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(supplied, self.server.authorization):
            self.respond(401, {"error": "Connexion requise."})
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        if self.path == "/":
            self.respond(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/settings":
            self.respond(200, self.server.workspace.settings())
        elif self.path == "/api/library":
            self.respond(200, {"files": self.server.workspace.files()})
        elif self.path.startswith("/api/library-file/"):
            identifier = self.path.rsplit("/", 1)[-1]
            try:
                name, data = self.server.workspace.get(identifier)
            except ValueError as error:
                self.respond(404, {"error": str(error)})
                return
            self.respond(200, data, "application/octet-stream",
                         {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="")})
        elif self.path == "/api/transfer":
            snapshot = self.server.transfer.status()
            snapshot["position"] = self.server.motion.position
            snapshot["motion"] = self.server.motion.move_snapshot()
            self.respond(200, snapshot)
        elif self.path == "/api/status":
            with self.server.machine.lock:
                snapshot = self.server.machine.snapshot()
            self.respond(200, snapshot)
        elif self.path == "/api/preview":
            self.respond(200, self.server.dry_run.preview())
        elif self.path == "/api/sd-preview":
            trace = self.server.sd_trace
            if trace is None:
                self.respond(404, {"error": "Aucun parcours SD associé."})
                return
            self.respond(200, {"revision": trace.revision, "segments": trace.preview, "peak": trace.peak, "limits": trace.limits})
        elif self.path == "/api/sd-download":
            try:
                content = self.server.dry_run.download()
            except ValueError as error:
                self.respond(409, {"error": str(error)})
                return
            suffix = hashlib.sha256(content).hexdigest()[:6].upper()
            self.respond(200, content, "application/octet-stream",
                         {"Content-Disposition": f'attachment; filename="PF{suffix}.GCO"'})
        elif self.path == "/api/sd-status":
            self.sd_status()
        elif self.path == "/api/dry-status":
            self.respond(200, self.server.dry_run.status())
        else:
            self.respond(404, {"error": "Page introuvable."})

    def sd_status(self):
        server = self.server
        if not server.sd_monitor:
            cached = server.sd_status_cache
            self.respond(200, cached if cached.get("state") == "error" else {"state": "offline"})
            return
        if time.monotonic() - server.sd_checked >= .85 and server.usb_lock.acquire(blocking=False):
            server.sd_polling = True
            server.sd_poll_started = time.monotonic()
            try:
                threading.Thread(target=self.refresh_sd_status, daemon=True).start()
            except RuntimeError:
                server.sd_polling = False
                server.usb_lock.release()
        snapshot = dict(server.sd_status_cache)
        if server.sd_polling and time.monotonic() - server.sd_poll_started >= 3:
            snapshot["waiting"] = True
        self.respond(200, snapshot)

    def refresh_sd_status(self):
        server = self.server
        try:
            motion = server.motion
            if motion.device is None:
                server.sd_monitor = False
                server.sd_status_cache = {"state": "offline"}
                return
            # Keep ownership of the serial response until it arrives. Marlin
            # can defer host queries behind an SD move; never send a second
            # question or reset the link just because the reply is delayed.
            replies = motion.command("M27", timeout=None)
            match = next((found for reply in replies
                          if (found := re.fullmatch(r"SD printing byte (\d+)/(\d+)", reply))), None)
            if match:
                motion.position = None
                offset, size = int(match[1]), int(match[2])
                snapshot = {"state": "reading", "bytes": offset, "size": size}
                trace = server.sd_trace
                if trace is not None and trace.active:
                    segments = trace.progress(offset, size)
                    if segments is not None:
                        snapshot.update(revision=trace.revision, segments_read=segments, total_segments=len(trace.preview))
                # Show SD progress before requesting the planner's position.
                previous = server.sd_status_cache
                if previous.get("state") == "reading" and previous.get("revision") == snapshot.get("revision"):
                    if "planned_xy" in previous:
                        snapshot["planned_xy"] = previous["planned_xy"]
                server.sd_status_cache = snapshot
                for response in motion.command("M114", timeout=None):
                    position = POSITION.match(response)
                    if position:
                        server.sd_status_cache = dict(snapshot, planned_xy=[float(value) for value in position.groups()])
                        break
            elif "Not SD printing" in replies:
                if server.sd_trace is not None:
                    server.sd_trace.active = False
                previous = server.sd_status_cache
                server.sd_status_cache = {"state": "idle",
                                          "last_read": previous.get("bytes", previous.get("last_read", 0)),
                                          "last_size": previous.get("size", previous.get("last_size", 0))}
            else:
                server.sd_status_cache = {"state": "unknown"}
        except (ValueError, OSError) as error:
            server.sd_monitor = False
            try:
                server.motion.close()
            finally:
                server.sd_status_cache = {"state": "error", "error": str(error)}
        finally:
            server.sd_checked = time.monotonic()
            server.sd_polling = False
            server.usb_lock.release()

    def do_POST(self):
        if not self.authorized():
            return
        if self.headers.get("X-Papafly-Request") != "1":
            self.respond(403, {"error": "Requête refusée."})
            return
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 < size <= MAX_UPLOAD:
                raise ValueError("Taille de requête invalide (maximum 2 Mio).")
            data = self.rfile.read(size)
            if self.path == "/api/file":
                filename = self.headers.get("X-Filename", "decoupe.gcode")
                filename = unquote(filename)
                job = parse_job(data)
                with self.server.machine.lock:
                    machine = self.server.machine
                    if machine.snapshot()["mode"] in {"running", "paused"}:
                        raise ValueError("Termine la découpe en cours avant de charger un fichier.")
                    machine.filename, machine.lines = filename, job
                    machine.elapsed, machine.mode = 0, "idle"
            elif self.path == "/api/settings":
                self.respond(200, self.server.workspace.save_settings(json.loads(data)))
                return
            elif self.path == "/api/library-delete":
                self.server.workspace.delete(data.decode("ascii"))
                self.respond(200, {"files": self.server.workspace.files()})
                return
            elif self.path in {"/api/dry-file", "/api/library-open"}:
                dimensions = [int(self.headers.get(name, "0"))
                              for name in ("X-Width", "X-Height", "X-Speed")]
                selected_feed = self.headers.get("X-Cut-Speed")
                cut_speed = int(selected_feed) if selected_feed else None
                travel_feed = self.headers.get("X-Travel-Speed")
                travel_speed = int(travel_feed) if travel_feed else None
                if self.path == "/api/library-open":
                    source_id = data.decode("ascii")
                    filename, source = self.server.workspace.get(source_id)
                else:
                    source = data
                    filename = unquote(self.headers.get("X-Filename", "decoupe.gcode"))
                plan = prepare(source, *dimensions, cut_speed=cut_speed, travel_speed=travel_speed)
                if self.path == "/api/dry-file":
                    entry = self.server.workspace.add(filename, source)
                    source_id, filename = entry["id"], entry["name"]
                self.server.dry_run.load(plan, filename, source_id)
                self.respond(200, self.server.dry_run.status())
                return
            elif self.path == "/api/sd-upload":
                command = json.loads(data)
                if not isinstance(command, dict) or command.get("confirm") is not True:
                    raise ValueError("Le transfert doit être confirmé avec le laser hors tension.")
                dry = self.server.dry_run
                with dry.guard:
                    revision = command.get("revision")
                    if type(revision) is not int or revision != dry.revision:
                        raise ValueError("Le fichier a changé. Recharge-le avant le transfert.")
                    if dry.plan is None or dry.plan.sd_lines is None:
                        raise ValueError("Le fichier ne peut pas être utilisé pour la découpe SD.")
                    sd_lines = list(dry.plan.sd_lines)
                self.respond(202, self.server.transfer.start(self.server, revision, sd_lines))
                return
            elif self.path == "/api/dry-action":
                if data == b"start-with-laser-power-off":
                    self.server.dry_run.start(self.server.motion, self.server.usb_lock)
                elif data == b"cancel":
                    self.server.dry_run.cancel()
                elif data in {b"pause", b"resume"}:
                    self.server.dry_run.change_pause(data == b"pause")
                else:
                    raise ValueError("Commande d’essai invalide.")
                self.respond(200, self.server.dry_run.status())
                return
            elif self.path in {"/api/sd-files", "/api/sd-delete", "/api/sd-start"}:
                if not self.server.usb_lock.acquire(blocking=False):
                    self.respond(409, {"error": "Une commande USB est déjà en cours."})
                    return
                try:
                    motion = self.server.motion
                    if motion.device is None:
                        raise ValueError("Connecte d’abord Marlin avec le bouton Suivi SD ou Origine USB.")
                    if self.path == "/api/sd-files":
                        motion.check_idle()
                        result = {"files": list_files(motion)}
                    elif self.path == "/api/sd-delete":
                        delete_file(motion, data.decode("ascii"))
                        result = {"files": list_files(motion)}
                    else:
                        command = json.loads(data)
                        if not isinstance(command, dict) or command.get("confirm") is not True:
                            raise ValueError("Le départ de la découpe doit être confirmé.")
                        dry = self.server.dry_run
                        with dry.guard:
                            if type(command.get("revision")) is not int or command["revision"] != dry.revision:
                                raise ValueError("Le fichier a changé. Recharge-le avant de lancer.")
                            if dry.plan is None or dry.plan.sd_lines is None:
                                raise ValueError("Le fichier ne peut pas être utilisé pour la découpe SD.")
                            table = self.server.workspace.settings()["table"]
                            if any(value > table[axis] for value, axis in zip(dry.plan.peak, ("x", "y"))):
                                raise ValueError("Le parcours dépasse les dimensions enregistrées de la table.")
                            sd_lines = list(dry.plan.sd_lines)
                            trace = SDTrace(dry.plan, dry.revision)
                        name = start_file(motion, sd_lines)
                        self.server.sd_trace = trace
                        self.server.sd_status_cache = {"state": "starting"}
                        self.server.sd_monitor = True
                        self.server.sd_checked = 0.
                        result = {"name": name}
                finally:
                    self.server.usb_lock.release()
                self.respond(200, result)
                return
            elif self.path == "/api/sd-link":
                if data != b"confirm-idle":
                    raise ValueError("Confirme que la machine est à l’arrêt.")
                if not self.server.usb_lock.acquire(blocking=False):
                    self.respond(409, {"error": "Le port USB est occupé."})
                    return
                try:
                    self.server.motion.connect()
                    self.server.sd_monitor = True
                    self.server.sd_checked = 0.
                except (ValueError, OSError):
                    self.server.motion.close()
                    raise
                finally:
                    self.server.usb_lock.release()
            elif self.path == "/api/usb":
                if data != b"confirm-idle":
                    raise ValueError("Confirme que la machine est à l’arrêt.")
                with self.server.usb_lock:
                    if self.server.motion.device is not None:
                        raise ValueError("Déconnecte les commandes USB avant de relancer le diagnostic.")
                    result = identify_usb()
                self.respond(200, result)
                return
            elif self.path == "/api/usb-motion":
                command = json.loads(data)
                if not isinstance(command, dict):
                    raise ValueError("Commande USB invalide.")
                motion = self.server.motion
                if not self.server.usb_lock.acquire(blocking=False):
                    self.respond(409, {"error": "Une commande USB est déjà en cours."})
                    return
                try:
                    action = command.get("action")
                    if action == "home" and command.get("confirm") is True:
                        position = motion.home(command.get("homeX", 2400), command.get("homeY", 2400))
                    elif action == "disconnect":
                        self.server.sd_monitor = False
                        motion.close()
                        position = None
                    else:
                        table = self.server.workspace.settings()["table"]
                        bounds = (table["x"], table["y"])
                        feed = command.get("feed", 300)
                        if action == "point":
                            position = motion.move_to(command.get("x"), command.get("y"), feed, bounds=bounds)
                        else:
                            position = motion.jog(action, command.get("step"), feed, bounds=bounds)
                except MotionRejected:
                    raise
                except (ValueError, OSError):
                    motion.close()
                    raise
                finally:
                    self.server.usb_lock.release()
                self.respond(200, {"xy": position})
                return
            elif self.path == "/api/action":
                command = json.loads(data)
                if not isinstance(command, dict):
                    raise ValueError("Commande invalide.")
                with self.server.machine.lock:
                    self.server.machine.action(command.get("action"), command.get("step"))
            else:
                self.respond(404, {"error": "Page introuvable."})
                return
        except (ValueError, TypeError, OSError) as error:
            self.respond(400, {"error": str(error)})
            return
        self.respond(200, {"ok": True})


if __name__ == "__main__":
    password = os.environ.get("PAPAFLY_PASSWORD", "")
    if len(password) < 12:
        raise SystemExit("Définis PAPAFLY_PASSWORD avec au moins 12 caractères.")
    address = os.environ.get("PAPAFLY_BIND", "127.0.0.1")
    port = int(os.environ.get("PAPAFLY_PORT", "8080"))
    with ThreadingHTTPServer((address, port), Handler) as server:
        server.authorization = b"Basic " + base64.b64encode(f"papafly:{password}".encode())
        server.machine = Simulator()
        workspace_path = Path(os.environ.get("PAPAFLY_DATA", Path.home() / ".local/share/papafly"))
        server.workspace = Workspace(workspace_path / "workspace.sqlite")
        server.transfer = SDTransfer()
        server.usb_lock = threading.Lock()
        server.motion = MotionTest()
        server.dry_run = DryRun()
        server.sd_monitor = False
        server.sd_trace = None
        server.sd_checked = 0.
        server.sd_polling = False
        server.sd_poll_started = 0.
        server.sd_status_cache = {"state": "offline"}
        print(f"Papafly Laser Control sur http://{address}:{port}", flush=True)
        server.serve_forever()
