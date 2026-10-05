"""Local live demo server (stdlib only). Starting it starts the design; the browser just watches. No click is needed for the workflow to advance."""

from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .events import EventBus
from .manager import run_with_policy
from .policy import DeterministicManagerPolicy
from .session import DesignSession
from .ui import render_page


def serve_live(root: Path, out_dir: Path, port: int = 8765, open_browser: bool = True, policy=None, session_kwargs: dict | None = None) -> DesignSession:
    out_dir.mkdir(parents=True, exist_ok=True)
    bus = EventBus(None, out_dir / "agent_trace.jsonl")
    session = DesignSession(root, bus, out_dir=out_dir, **(session_kwargs or {}))
    state = {"done": False, "error": None}
    from .replay import write_plotly

    write_plotly(out_dir / "plotly.min.js")

    def worker():
        try:
            if policy is None:
                run_with_policy(session, DeterministicManagerPolicy())
            else:
                policy(session)
        except Exception as exc:  # shown in the activity panel
            state["error"] = str(exc)
            bus.emit("ERROR", "manager", f"workflow failed: {type(exc).__name__}: {exc}")
        state["done"] = True

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                self._send(200, render_page("live").encode(), "text/html; charset=utf-8")
            elif path == "/plotly.min.js":
                self._send(200, (out_dir / "plotly.min.js").read_bytes(), "application/javascript")
            elif path == "/api/events":
                after = int(self.path.split("after=")[1]) if "after=" in self.path else 0
                evs = [e.model_dump(mode="json") for e in bus.since(after)]
                self._send(200, json.dumps({"events": evs, "done": state["done"] and not evs}).encode(), "application/json")
            elif path.startswith("/api/payload/"):
                ref = path.rsplit("/", 1)[1]
                self._send(200, json.dumps(bus.payloads.get(ref)).encode(), "application/json")
            elif path == "/api/final":
                f = out_dir / "final_design.json"
                self._send(200, f.read_bytes() if f.exists() else b"null", "application/json")
            else:
                self._send(404, b"not found", "text/plain")

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=worker, daemon=True).start()
    print(f"demo at http://127.0.0.1:{port}/ (the design starts now; Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(f"http://127.0.0.1:{port}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return session


def serve_live_pipe(root: Path, out_dir: Path, port: int = 8766, open_browser: bool = True):
    """Pipe-support demo mode: same server and page, different session and policy."""
    from .pipe_policy import PipeManagerPolicy
    from .pipe_session import PipeDesignSession
    from .replay import write_plotly

    out_dir.mkdir(parents=True, exist_ok=True)
    bus = EventBus(None, out_dir / "agent_trace.jsonl")
    session = PipeDesignSession(root, bus, out_dir=out_dir)
    state = {"done": False}
    write_plotly(out_dir / "plotly.min.js")

    def worker():
        try:
            run_with_policy(session, PipeManagerPolicy())
        except Exception as exc:
            bus.emit("ERROR", "manager", f"workflow failed: {type(exc).__name__}: {exc}")
        state["done"] = True

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                self._send(200, render_page("live").encode(), "text/html; charset=utf-8")
            elif path == "/plotly.min.js":
                self._send(200, (out_dir / "plotly.min.js").read_bytes(), "application/javascript")
            elif path == "/api/events":
                after = int(self.path.split("after=")[1]) if "after=" in self.path else 0
                evs = [e.model_dump(mode="json") for e in bus.since(after)]
                self._send(200, json.dumps({"events": evs, "done": state["done"] and not evs}).encode(), "application/json")
            elif path.startswith("/api/payload/"):
                self._send(200, json.dumps(bus.payloads.get(path.rsplit("/", 1)[1]), default=str).encode(), "application/json")
            elif path == "/api/final":
                f = out_dir / "final_design.json"
                self._send(200, f.read_bytes() if f.exists() else b"null", "application/json")
            else:
                self._send(404, b"not found", "text/plain")

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=worker, daemon=True).start()
    print(f"pipe-support demo at http://127.0.0.1:{port}/ (the design starts now; Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(f"http://127.0.0.1:{port}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return session
