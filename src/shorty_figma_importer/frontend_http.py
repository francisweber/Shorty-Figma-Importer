"""Private, read-only loopback mount for one validated production build."""
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
import re
from threading import Thread
from urllib.parse import unquote

from .build_result import output_dir
from .regenerate import local_bytes


def public_path(data, page):
    route = page.get("urlPath") or page["filename"]
    return data.get("deploymentPath", "/") + ("" if route == "./" else route)


def local_name(path, mount):
    if not path.startswith(mount) or re.search(r"%(?:2f|5c|00)|%(?![\da-f]{2})", path, re.I):
        raise ValueError("Outside production mount or invalid escape")
    name = unquote(path[len(mount):], errors="strict")
    if "\\" in name or any(ord(c) < 32 for c in name):
        raise ValueError("Unsafe path")
    private = {"node_modules", "bundles", "figma", "mappings", "import-report.json",
               "validation.json", "validation.log", "shorty.config.json", "shorty.figma.json",
               "package.json", "package-lock.json"}
    for part in name.removesuffix("/").split("/") if name else ():
        if not part or part.startswith(".") or part.casefold() in private:
            raise ValueError("Private path")
    if name.lower().endswith((".twig", ".scss", ".sass", ".py", ".php")):
        raise ValueError("Source file")
    return name


class Production:
    def __init__(self, project, data):
        if data["output"] != output_dir(project):
            raise ValueError("Mismatched production directory")
        self.root = project/data["output"]
        self.mount = data.get("deploymentPath", "/")
        self.routes = {public_path(data, p): p for p in data["pages"]}
        if len(self.routes) != len(data["pages"]):
            raise ValueError("Ambiguous production route")
        self.error = next((p for p in data["pages"] if p.get("urlPath", "") is None), None)

    def serve(self, path, destination):
        name = local_name(path, self.mount)
        if path in self.routes:
            name = self.routes[path]["filename"]
        if name and not name.endswith("/"):
            try:
                raw = local_bytes(self.root, name)
                mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                return 200, mime, raw
            except FileNotFoundError:
                pass
        if self.error and destination in ("", "document", "iframe"):
            if path.endswith(("/", ".html")) or "." not in name.split("/")[-1]:
                return 404, "text/html", local_bytes(self.root, self.error["filename"])
        return 404, "text/plain", b""


@contextmanager
def preview(project, data):
    site = Production(project, data)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.headers.get("Host") != site.host or not self.path.startswith("/"):
                self.send_error(400)
                return
            try:
                status, mime, raw = site.serve(self.path.partition("?")[0], self.headers.get("Sec-Fetch-Dest", ""))
            except (OSError, ValueError):
                status, mime, raw = 404, "text/plain", b""
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Security-Policy", "connect-src " + site.origin + " data: blob:; frame-src 'self'; worker-src 'none'; form-action 'none'")
            self.end_headers()
            if self.command == "GET":
                try:
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        do_HEAD = do_GET

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        site.host = f"127.0.0.1:{server.server_port}"
        site.origin = "http://" + site.host
        thread = Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        try:
            yield site
        finally:
            server.shutdown()
            thread.join()


def check_routes(site):
    """Compare HTTP bodies to the build, including the host's simulated error policy."""
    checks = []

    def probe(path, expected, page=None):
        conn = HTTPConnection(site.host, timeout=5)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            body = response.read()
        finally:
            conn.close()
        reference = local_bytes(site.root, page["filename"]) if page else b""
        checks.append({"path": path, "expected": expected, "actual": response.status,
                       "pageId": page["pageId"] if page else None,
                       "bodyMatches": body == reference})

    for path, page in site.routes.items():
        probe(path, 200, page)
    prefix = site.mount + "__shorty_missing__"
    while any(route.startswith(prefix) for route in site.routes):
        prefix += "_"
    for suffix in ("/", "/nested/", ".html"):
        probe(prefix + suffix, 404, site.error)
    probe(prefix + ".svg", 404)
    return checks
