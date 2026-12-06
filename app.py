"""Serve the Papafly control console and coordinate Marlin over USB."""

import base64
import gzip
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
from calibration import mark_pattern, motion_pattern, speed_coupon_pattern, speed_pattern
from dxf_import import convert_dxf
from marlin_settings import apply_settings, read_settings
from dry_run import DryRun, prepare
from sd_job import SDTrace, SDTransfer, delete_file, list_files, short_name, start_file
from workspace import Workspace, clean_filename, positive
from usb_probe import identify_usb
from usb_motion import POSITION, MotionRejected, MotionTest

MAX_UPLOAD = 2 * 1024 * 1024
PAGE = Path(__file__).with_name("index.html")
NESTING_LIMIT = 12 * 1024 * 1024
NESTING_ROUTES = {"/api/nesting-import", "/api/nesting-export", "/api/nesting-prepare", "/api/nesting-project"}
WEB_ASSETS = {
    "/navigation.css": ("navigation.css", "text/css; charset=utf-8"),
    "/opentype.min.js": ("opentype.min.js", "text/javascript; charset=utf-8"),
    "/nesting": ("nesting.html", "text/html; charset=utf-8"),
    "/nesting.js": ("nesting.js", "text/javascript; charset=utf-8"),
    "/nesting-worker.js": ("nesting-worker.js", "text/javascript; charset=utf-8"),
}
TEXT_FONT_ROUTES = {"/text-fonts.json", "/text-fonts-light.json", "/text-fonts-bold.json"} | {
    f"/text-fonts-fredoka-{style}.json" for style in ("light", "regular", "medium", "semibold", "bold")
}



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
                         "default-src 'self'; style-src 'unsafe-inline'; script-src 'self' 'unsafe-inline'; worker-src 'self'; frame-ancestors 'none'")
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
        elif self.path in TEXT_FONT_ROUTES:
            font_data = PAGE.with_name(self.path[1:] + ".gz")
            self.respond(200, gzip.decompress(font_data.read_bytes()))
        elif self.path in WEB_ASSETS:
            filename, content_type = WEB_ASSETS[self.path]
            self.respond(200, PAGE.with_name(filename).read_bytes(), content_type)
        elif self.path == "/api/settings":
            self.respond(200, self.server.workspace.settings())
        elif self.path == "/api/projects":
            self.respond(200, {"projects": self.server.workspace.projects()})
        elif self.path.startswith("/api/nesting-drafts/"):
            try:
                identifier = int(self.path.rsplit("/", 1)[-1])
                draft = self.server.workspace.nesting_draft(identifier)
                draft["model"] = self.nesting_sources(draft)
            except ValueError as error:
                self.respond(404, {"error": str(error)})
                return
            self.respond(200, draft)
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
            snapshot["connected"] = self.server.motion.device is not None
            snapshot["focus_pulse"] = self.server.motion.focus_pulse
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
                name, content = self.server.dry_run.download_with_name()
            except ValueError as error:
                self.respond(409, {"error": str(error)})
                return
            self.respond(200, content, "application/octet-stream",
                         {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="")})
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
        if not server.sd_stopping and time.monotonic() - server.sd_checked >= .85 and server.usb_lock.acquire(blocking=False):
            server.sd_polling = True
            server.sd_poll_started = time.monotonic()
            try:
                threading.Thread(target=self.refresh_sd_status, daemon=True).start()
            except RuntimeError:
                server.sd_polling = False
                server.usb_lock.release()
        snapshot = dict(server.sd_status_cache, stopping=server.sd_stopping, stop_message=server.sd_stop_message)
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
                    if "planned_xy" in previous and previous.get("bytes") == offset:
                        snapshot["planned_xy"] = previous["planned_xy"]
                server.sd_status_cache = snapshot
                for response in ([] if server.sd_stopping else motion.command("M114", timeout=None)):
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

    def stop_sd(self):
        server = self.server
        with server.usb_lock:
            try:
                server.motion.command("M524", timeout=None)
                if "Not SD printing" not in server.motion.command("M27", timeout=None):
                    raise ValueError("Marlin n’a pas confirmé l’arrêt de la lecture SD.")
                # On a paused job Marlin can close the SD file without
                # taking its full abort path. Explicitly turn the cutter off.
                server.motion.command("M5", timeout=None)
                server.sd_status_cache = {"state": "idle"}
                if server.sd_trace is not None:
                    server.sd_trace.active = False
                server.sd_stop_message = "Lecture SD arrêtée et commande M5 confirmée."
            except (ValueError, OSError) as error:
                server.sd_stop_message = str(error)
            finally:
                server.motion.position = None
                server.sd_checked = time.monotonic()
                server.sd_stopping = False

    def do_POST(self):
        if not self.authorized():
            return
        if self.headers.get("X-Papafly-Request") != "1":
            self.respond(403, {"error": "Requête refusée."})
            return
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            limit = NESTING_LIMIT if self.path in NESTING_ROUTES or self.path == "/api/project-create" else MAX_UPLOAD
            if not 0 < size <= limit:
                raise ValueError(f"Taille de requête invalide (maximum {limit // (1024*1024)} Mio).")
            data = self.rfile.read(size)
            if len(data) != size:
                raise ValueError("Requête incomplète.")
            if self.path in NESTING_ROUTES:
                self.handle_nesting(data)
                return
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
            elif self.path == "/api/project-create":
                self.create_gcode_project(json.loads(data))
                return
            elif self.path == "/api/project-material":
                change = json.loads(data)
                if not isinstance(change, dict):
                    raise ValueError("Planche invalide.")
                self.server.workspace.set_project_material(change.get("id"), change.get("sheet"), change.get("material"))
                self.respond(200, {"projects": self.server.workspace.projects()})
                return
            elif self.path == "/api/project":
                change = json.loads(data)
                if not isinstance(change, dict) or type(change.get("id")) is not int:
                    raise ValueError("Projet invalide.")
                self.server.workspace.change_project(change["id"], change.get("step"), change.get("delete") is True,
                                                     sheet=change.get("sheet"), expected=change.get("expected"))
                self.respond(200, {"projects": self.server.workspace.projects()})
                return
            elif self.path == "/api/library-delete":
                self.server.workspace.delete(data.decode("ascii"))
                self.respond(200, {"files": self.server.workspace.files()})
                return
            elif self.path in {"/api/dry-file", "/api/library-open", "/api/calibration"}:
                dimensions = [int(self.headers.get(name, "0"))
                              for name in ("X-Width", "X-Height", "X-Speed")]
                selected_feed = self.headers.get("X-Cut-Speed")
                cut_speed = int(selected_feed) if selected_feed else None
                travel_feed = self.headers.get("X-Travel-Speed")
                travel_speed = int(travel_feed) if travel_feed else None
                power_header = self.headers.get("X-Power-Cap")
                power_cap = int(power_header) if power_header else None
                calibration = None
                if self.path == "/api/calibration":
                    if not (1 <= dimensions[0] <= 2500 and 1 <= dimensions[1] <= 1700):
                        raise ValueError("Dimensions de table hors plage.")
                    parameters = json.loads(data)
                    if not isinstance(parameters, dict):
                        raise ValueError("Réglages d’étalonnage invalides.")
                    mode = parameters.get("mode")
                    if mode is not None and not isinstance(mode, str):
                        raise ValueError("Mode d’étalonnage invalide.")
                    generators = {"points": (mark_pattern, "Etalonnage-points.gcode"),
                                  "motion": (motion_pattern, "Etalonnage-acceleration-angles.gcode"),
                                  "speed-coupons": (speed_coupon_pattern, "Etalonnage-vitesses-mires.gcode")}
                    generator, filename = generators.get(mode, (speed_pattern, "Etalonnage-vitesses.gcode"))
                    source, calibration = generator(parameters, *dimensions[:2])
                    source_id, cut_speed = None, None
                    if mode in {"motion", "speed-coupons"}:
                        travel_speed = power_cap = None
                elif self.path == "/api/library-open":
                    source_id = data.decode("ascii")
                    filename, source = self.server.workspace.get(source_id)
                else:
                    source = data
                    filename = clean_filename(unquote(self.headers.get("X-Filename", "decoupe.gcode")))
                    if Path(filename).suffix.lower() == ".dxf":
                        requested = self.headers.get("X-DXF-Power")
                        if cut_speed is None or requested is None:
                            raise ValueError("Renseigne la vitesse de coupe et la puissance du DXF.")
                        source = convert_dxf(source, cut_speed, int(requested), travel_speed)
                        filename = Path(filename).stem + ".gcode"
                        cut_speed = travel_speed = None
                plan = prepare(source, *dimensions, cut_speed=cut_speed, travel_speed=travel_speed, power_cap=power_cap)
                plan.calibration = calibration
                material = self.headers.get("X-Material")
                if material is not None:
                    plan.material = unquote(material)[:48]
                if self.path == "/api/dry-file":
                    entry = self.server.workspace.add(filename, source)
                    source_id = entry["id"]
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
                    modified = any(value is not None for value in
                                   (dry.plan.cut_speed, dry.plan.travel_speed, dry.plan.power_cap))
                    preferred_name = short_name(dry.filename, modified)
                self.respond(202, self.server.transfer.start(self.server, revision, sd_lines, preferred_name))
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
            elif self.path == "/api/sd-stop":
                server = self.server
                with server.sd_stop_lock:
                    if data != b"confirm-stop" or server.sd_stopping or server.sd_status_cache.get("state") not in {"starting", "reading"}:
                        raise ValueError("Aucune découpe SD à arrêter.")
                    server.sd_stop_message = ""
                    server.sd_stopping = True
                    try:
                        threading.Thread(target=self.stop_sd, daemon=True).start()
                    except RuntimeError as error:
                        server.sd_stopping = False
                        raise ValueError("La demande d’arrêt n’a pas pu démarrer.") from error
                self.respond(202, {"stopping": True})
                return
            elif self.path in {"/api/marlin-settings", "/api/laser-off", "/api/laser-focus"}:
                server = self.server
                if server.sd_stopping or not server.usb_lock.acquire(blocking=False):
                    raise ValueError("Une commande USB est déjà en cours.")
                try:
                    motion = server.motion
                    if motion.device is None:
                        raise ValueError("Connecte d’abord Marlin.")
                    if self.path == "/api/laser-off":
                        motion.check_idle()
                        motion.command("M5")
                        result = {"ok": True}
                    elif self.path == "/api/laser-focus":
                        command = json.loads(data)
                        if not isinstance(command, dict) or command.get("confirm") is not True:
                            raise ValueError("Confirme la demande d’impulsion.")
                        motion.pulse_focus(command.get("power"), command.get("duration", 100))
                        result = {"ok": True}
                    elif data == b"read":
                        result = read_settings(motion)
                    else:
                        command = json.loads(data)
                        if not isinstance(command, dict):
                            raise ValueError("Réglages Marlin invalides.")
                        result = apply_settings(motion, command.get("updates"), command.get("save", False))
                finally:
                    server.usb_lock.release()
                self.respond(200, result)
                return
            elif self.path in {"/api/sd-files", "/api/sd-delete", "/api/sd-start"}:
                if not self.server.usb_lock.acquire(blocking=False):
                    self.respond(409, {"error": "Une commande USB est déjà en cours."})
                    return
                try:
                    motion = self.server.motion
                    if motion.device is None:
                        raise ValueError("Connecte d’abord l’Arduino dans le bloc Positionnement.")
                    if self.path == "/api/sd-files":
                        motion.check_idle()
                        result = {"files": list_files(motion)}
                    elif self.path == "/api/sd-delete":
                        deleted = data.decode("ascii")
                        delete_file(motion, deleted)
                        self.server.transfer.forget(deleted)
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
                        transfer = self.server.transfer.status()
                        if transfer["state"] != "done" or transfer.get("revision") != trace.revision:
                            raise ValueError("Envoie cette version du fichier sur la carte SD avant de lancer.")
                        def begin_monitoring():
                            self.server.sd_trace = trace
                            self.server.sd_stop_message = ""
                            self.server.sd_status_cache = {"state": "starting"}
                            self.server.sd_monitor = True
                            self.server.sd_checked = 0.

                        name = start_file(motion, sd_lines, transfer["name"], before_start=begin_monitoring)
                        result = {"name": name}
                finally:
                    self.server.usb_lock.release()
                self.respond(200, result)
                return
            elif self.path in {"/api/usb-connect", "/api/sd-link"}:
                if data != b"confirm-idle":
                    raise ValueError("Confirme que la machine est à l’arrêt.")
                if not self.server.usb_lock.acquire(blocking=False):
                    self.respond(409, {"error": "Le port USB est occupé."})
                    return
                try:
                    motion = self.server.motion
                    already_connected = motion.device is not None
                    motion.connect()
                    self.server.sd_monitor = True
                    if not already_connected:
                        self.server.sd_status_cache = {"state": "unknown"}
                    self.server.sd_checked = 0.
                    result = {"connected": True, "port": getattr(motion.device, "port", None),
                              "focus_pulse": motion.focus_pulse}
                except (ValueError, OSError):
                    self.server.motion.close()
                    raise
                finally:
                    self.server.usb_lock.release()
                self.respond(200, result)
                return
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
                        if motion.device is not None:
                            try:
                                motion.check_idle()
                            except (ValueError, OSError) as error:
                                raise MotionRejected(str(error)) from error
                        self.server.sd_monitor = False
                        self.server.sd_status_cache = {"state": "offline"}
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
                self.respond(200, {"xy": position, "connected": action != "disconnect"})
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

    def create_gcode_project(self, data):
        sheets = data.get("sheets") if isinstance(data, dict) else None
        if not isinstance(sheets, list) or not 1 <= len(sheets) <= 100:
            raise ValueError("Ajoute de 1 à 100 fichiers G-code.")
        workspace = self.server.workspace
        settings = workspace.settings()
        table = settings["table"]
        materials = {entry["name"] for entry in settings["materials"]}
        prepared = []
        for sheet in sheets:
            if not isinstance(sheet, dict):
                raise ValueError("Fichier de projet invalide.")
            material = sheet.get("material", "")
            if not isinstance(material, str) or (material and material not in materials):
                raise ValueError("Ce profil matière n’existe plus.")
            copies = positive(sheet.get("copies"), "Nombre de coupes")
            if copies > 99:
                raise ValueError("Indique au plus 99 coupes par planche.")
            if isinstance(sheet.get("id"), str):
                name, content = workspace.get(sheet["id"])
            elif isinstance(sheet.get("name"), str) and isinstance(sheet.get("content"), str):
                name = clean_filename(sheet["name"])
                content = base64.b64decode(sheet["content"], validate=True)
            else:
                raise ValueError("Fichier de projet manquant.")
            if Path(name).suffix.lower() not in {".gcode", ".gco", ".g", ".nc"} or not 0 < len(content) <= MAX_UPLOAD:
                raise ValueError(f"{name} · choisis un fichier G-code de 2 Mio maximum.")
            try:
                plan = prepare(content, table["x"], table["y"], 600)
                if plan.sd_lines is None:
                    raise ValueError("ce G-code ne peut pas être préparé pour la découpe SD.")
            except ValueError as error:
                raise ValueError(f"{name} · {error}") from error
            prepared.append((dict(name=name, material=material, copies=copies, used=plan.peak[0],
                                  source="gcode"), content))
        identifier = workspace.save_project(data.get("name"), prepared)
        self.respond(200, {"id": identifier, "projects": workspace.projects()})

    @staticmethod
    def nesting_sources(job):
        from nesting import combine_nesting, group_nesting, parse_gcode_nesting, parse_nesting

        sources = job.get("sources") if isinstance(job, dict) else None
        if sources is None and isinstance(job, dict) and isinstance(job.get("source"), str):
            return group_nesting(parse_nesting(base64.b64decode(job["source"], validate=True)), job.get("groups", []))
        if not isinstance(sources, list) or not 1 <= len(sources) <= 24:
            raise ValueError("Ajoute de 1 à 24 fichiers DXF ou G-code.")
        models = []
        for source in sources:
            if not isinstance(source, dict) or not isinstance(source.get("name"), str) or not isinstance(source.get("content"), str):
                raise ValueError("Fichier de projet incomplet.")
            name = clean_filename(source["name"])
            suffix = Path(name).suffix.lower()
            if suffix not in {".dxf", ".gcode", ".gco", ".g", ".nc"}:
                raise ValueError(f"{name} · format de fichier non pris en charge.")
            try:
                content = base64.b64decode(source["content"], validate=True)
                parse = parse_nesting if suffix == ".dxf" else parse_gcode_nesting
                models.append((name, parse(content)))
            except ValueError as error:
                raise ValueError(f"{name} · {error}") from error
        return group_nesting(combine_nesting(models), job.get("groups", []))

    def handle_nesting(self, data):
        from nesting import parse_nesting

        if self.path == "/api/nesting-import":
            model = (self.nesting_sources(json.loads(data)) if self.headers.get("Content-Type") == "application/json"
                     else parse_nesting(data))
            self.respond(200, model)
            return
        job = json.loads(data)
        settings = self.server.workspace.settings()
        model = self.nesting_sources(job)
        if self.path == "/api/nesting-project":
            project_id = job.get("project_id")
            if project_id is not None and self.server.sd_status_cache.get("state") in {"starting", "reading", "unknown"}:
                raise ValueError("Attends la fin du travail SD avant de mettre à jour le projet.")
            sheets = job.get("sheets")
            if not isinstance(sheets, list) or not 1 <= len(sheets) <= 100:
                raise ValueError("Un projet doit comporter de 1 à 100 planches.")
            prepared = []
            for sheet in sheets:
                if not isinstance(sheet, dict):
                    raise ValueError("Planche invalide.")
                name, content, _, used = self.prepare_nesting_sheet(model, sheet, settings)
                copies = positive(sheet.get("copies"), "Nombre de coupes")
                if copies > 99:
                    raise ValueError("Indique au plus 99 coupes par planche.")
                prepared.append((dict(name=name, material=sheet.get("material", ""), copies=copies, used=used), content))
            draft = {key: job[key] for key in ("source", "sources", "groups", "editor", "sheets") if key in job}
            identifier = self.server.workspace.save_project(job.get("name"), prepared, draft=draft,
                                                            project_id=project_id, revision=job.get("revision"))
            self.respond(200, {"id": identifier, "revision": 0 if project_id is None else job["revision"] + 1})
            return
        if self.path != "/api/nesting-export" and self.server.sd_status_cache.get("state") in {"starting", "reading", "unknown"}:
            raise ValueError("Attends la fin du travail SD avant de remplacer la préparation.")
        name, content, plan, _ = self.prepare_nesting_sheet(model, job, settings, dxf=self.path == "/api/nesting-export")
        if plan is None:
            self.respond(200, content, "application/octet-stream",
                         {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="")})
            return
        plan.material = job.get("material", "")
        source = self.server.workspace.add(name, content)
        self.server.dry_run.load(plan, name, source["id"])
        self.respond(200, self.server.dry_run.status())

    @staticmethod
    def prepare_nesting_sheet(model, job, settings, *, dxf=False):
        from nesting import finishing_path, nesting_dxf, nesting_gcode, validate_nesting

        material = job.get("material", "")
        if not isinstance(material, str):
            raise ValueError("Le profil matière est invalide.")
        profile = next((entry for entry in settings["materials"] if entry["name"] == material), None)
        if material and profile is None:
            raise ValueError("Ce profil matière n’existe plus. Recharge Nesting pour actualiser les profils.")
        sheet = job.get("sheet")
        filename = "Papafly-nesting"
        if material or sheet is not None:
            index = positive(1 if sheet is None else sheet, "Numéro de planche")
            label = clean_filename(re.sub(r'[\\/:*?"<>|]', "_", material or "Sans matière"))
            filename = f"Papafly - {label} - Planche {index}"
        placements, layers = job.get("placements"), job.get("layers")
        if not isinstance(layers, list) or not all(isinstance(layer, str) for layer in layers):
            raise ValueError("La liste des calques est invalide.")
        if not isinstance(placements, list) or not placements:
            raise ValueError("Place au moins une pièce avant de continuer.")
        width, length, margin = (job.get(key) for key in ("width", "length", "margin"))
        dimensions = validate_nesting(model, placements, width, length, margin, job.get("gap"))
        table = settings["table"]
        mode = job.get("finish", "none")
        if mode == "roll" and length > table["y"]:
            raise ValueError("Le tissu est plus large que le Y maximal de la table.")
        finish = finishing_path(mode, used_x=dimensions["used_x"],
                                length=table["y"] if mode == "roll" else length, margin=margin)
        if dxf:
            return filename + ".dxf", nesting_dxf(model, placements, layers, finish=finish), None, dimensions["used_x"]
        profile = profile or {}
        def setting(key):
            value = job.get(key)
            return profile.get(key) if value is None else value

        feed, travel = setting("feed"), setting("travel")
        content = nesting_gcode(model, placements, layers, feed,
                                job.get("power"), setting("mark_feed"), setting("mark_power"), travel,
                                power_cap=profile.get("power_cap"), mark_duration=setting("mark_duration"), finish=finish)
        name = filename + ".gcode"
        if material or sheet is not None:
            # Keep separately named sheets distinct when their cutting instructions coincide.
            content = f"; {name}\n".encode() + content
        plan = prepare(content, table["x"], table["y"], 600)
        if plan.sd_lines is None:
            raise ValueError("La planche ne peut pas être préparée pour la découpe SD.")
        used = max(dimensions["used_x"], max((x for x, _ in finish), default=0))
        return name, content, plan, used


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
        server.sd_stop_lock = threading.Lock()
        server.sd_stopping = False
        server.sd_stop_message = ""
        server.sd_poll_started = 0.
        server.sd_status_cache = {"state": "offline"}
        print(f"Papafly Laser Control sur http://{address}:{port}", flush=True)
        server.serve_forever()
