"""Local browser interface, shared by installed CLI and standalone desktop apps."""
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .engine import Archive, Options

ACTIVE = {"queued", "running", "rewriting", "packaging"}


def ui_directory():
    bundled = Path(__file__).resolve().parent / "ui"
    return bundled if bundled.is_dir() else Path(__file__).resolve().parent.parent / "web"


def data_directory():
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "Web Copy Lite"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Web Copy Lite"
    return Path.home() / ".local/share/web-copy-lite"


class DesktopServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port=0, data_dir=None):
        super().__init__(("127.0.0.1", port), DesktopHandler)
        self.csrf = secrets.token_hex(32)
        self.jobs = {}
        self.stopping = False
        self.job_lock = threading.RLock()
        self.root = Path(data_dir) if data_dir else data_directory() / "archives"
        self.root.mkdir(parents=True, exist_ok=True)
        self.ui = ui_directory()
        self.last_request = time.monotonic()
        self.url = "http://127.0.0.1:{}/".format(self.server_port)

    def start_job(self, data):
        if data.get("authorized") is not True:
            raise ValueError("Confirm that you have permission to archive this website.")
        if not isinstance(data.get("url"), str) or len(data["url"]) > 2048:
            raise ValueError("Enter a public HTTP or HTTPS URL.")
        ignore_robots = data.get("ignore_robots", False)
        if not isinstance(ignore_robots, bool):
            raise ValueError("ignore_robots must be true or false.")
        options = Options(url=data["url"], depth=data.get("depth", 2),
                          max_resources=data.get("max_resources", 300), delay=data.get("delay", .5),
                          user_agent=data.get("user_agent", Options.user_agent), respect_robots=not ignore_robots).validate()
        if options.depth > 5 or options.max_resources > 1000 or options.delay > 5:
            raise ValueError("Crawl settings exceed desktop limits.")
        with self.job_lock:
            if self.stopping:
                raise BlockingIOError("The app is shutting down.")
            if any(state["status"] in ACTIVE for state in self.jobs.values()):
                raise BlockingIOError("Your archive is already running.")
            job_id = secrets.token_hex(16)
            state = {"status": "queued", "url": options.url, "copied": 0, "failed": 0, "skipped": 0,
                     "bytes": 0, "queued": 1, "discovered": 0, "processed": 0,
                     "progress_percent": 0, "active": [], "logs": [], "respect_robots": options.respect_robots}
            self.jobs[job_id] = state
        thread = threading.Thread(target=self.run_job, args=(job_id, options), daemon=True)
        try:
            thread.start()
        except Exception:
            with self.job_lock:
                self.jobs.pop(job_id, None)
            raise
        return job_id

    def run_job(self, job_id, options):
        archive = None
        def progress(state):
            with self.job_lock:
                self.jobs[job_id] = state
        try:
            archive = Archive(options, self.root / job_id, progress=progress)
            archive.run()
        except Exception as exc:
            state = archive.state() if archive else {"copied": 0, "failed": 0, "logs": []}
            state.update(status="blocked" if state.get("status") == "blocked" else "failed", active=[], error=str(exc))
            progress(state)


class DesktopHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def guard(self):
        self.connection.settimeout(10)
        expected = "127.0.0.1:{}".format(self.server.server_port)
        if self.headers.get("Host") != expected:
            self.respond({"error": "Invalid local host"}, 403)
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin != self.server.url.rstrip("/"):
            self.respond({"error": "Cross-origin requests are blocked"}, 403)
            return False
        self.server.last_request = time.monotonic()
        return True

    def headers_for(self, status, content_type, length):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    def respond(self, data, status=200):
        body = json.dumps(data).encode()
        self.headers_for(status, "application/json; charset=utf-8", len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.guard():
            return
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path in ("/", "/index.php"):
            source = (self.server.ui / "index.php").read_text(encoding="utf-8")
            source = re.sub(r"^<\?php require .*?\?>\s*", "", source)
            source, count = re.subn(r"<\?= htmlspecialchars\(\$_SESSION\['csrf'\].*?\?>", self.server.csrf, source)
            if count != 1 or "<?" in source:
                self.respond({"error": "Desktop interface template is invalid"}, 500)
                return
            source = source.replace("</header>", '<button type="button" id="desktop-stop" class="desktop-stop">Quit app</button></header>', 1)
            body = source.encode("utf-8")
            self.headers_for(200, "text/html; charset=utf-8", len(body))
            self.end_headers()
            self.wfile.write(body)
            return
        assets = {"/assets/app.js": "text/javascript", "/assets/style.css": "text/css"}
        if url.path in assets:
            body = (self.server.ui / url.path.lstrip("/")).read_bytes()
            self.headers_for(200, assets[url.path] + "; charset=utf-8", len(body))
            self.end_headers()
            self.wfile.write(body)
            return
        if url.path not in ("/api.php", "/download.php"):
            self.respond({"error": "Not found"}, 404)
            return
        job_id = query.get("id", [""])[0]
        with self.server.job_lock:
            state = self.server.jobs.get(job_id)
        if not state:
            self.respond({"error": "Job not found. This app may have been restarted."}, 404)
            return
        if url.path == "/api.php" and query.get("action") == ["status"]:
            self.respond(state)
        elif url.path == "/download.php":
            path = self.server.root / job_id / "archive.zip"
            if state["status"] != "complete" or not path.is_file():
                self.respond({"error": "Archive is not ready"}, 409)
                return
            with path.open("rb") as file:
                self.headers_for(200, "application/zip", path.stat().st_size)
                self.send_header("Content-Disposition", 'attachment; filename="web-copy-lite.zip"')
                self.end_headers()
                while True:
                    chunk = file.read(64 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        else:
            self.respond({"error": "Not found"}, 404)

    def do_POST(self):
        if not self.guard():
            return
        try:
            if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
                self.respond({"error": "JSON required"}, 415)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                self.respond({"error": "Request is too large or empty"}, 413)
                return
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected an object")
            token = data.get("csrf")
            if not isinstance(token, str) or not hmac.compare_digest(token, self.server.csrf):
                self.respond({"error": "Session expired. Reload the page."}, 403)
                return
            url = urlsplit(self.path)
            action = parse_qs(url.query).get("action", [""])[0]
            if url.path == "/api.php" and action == "start":
                self.respond({"id": self.server.start_job(data)}, 202)
            elif url.path == "/api.php" and action == "shutdown":
                with self.server.job_lock:
                    if any(state["status"] in ACTIVE for state in self.server.jobs.values()):
                        raise BlockingIOError("Wait for the current archive to finish before quitting.")
                    self.server.stopping = True
                self.respond({"status": "stopped"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self.respond({"error": "Not found"}, 404)
        except BlockingIOError as exc:
            self.respond({"error": str(exc)}, 409)
        except (ValueError, TypeError, UnicodeError) as exc:
            self.respond({"error": str(exc)}, 422)


def serve(port=0, open_browser=True, data_dir=None):
    server = DesktopServer(port, data_dir)
    def idle_monitor():
        while not stop.wait(30):
            with server.job_lock:
                busy = any(state["status"] in ACTIVE for state in server.jobs.values())
            if not busy and time.monotonic() - server.last_request > 1800:
                server.shutdown()
                return
    stop = threading.Event()
    threading.Thread(target=idle_monitor, daemon=True).start()
    if sys.stdout:
        print("Web Copy Lite: {}\nPress Ctrl+C or use Quit app to stop.".format(server.url), flush=True)
    if open_browser:
        webbrowser.open(server.url)
    try:
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0
