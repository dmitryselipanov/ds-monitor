"""Run DS Monitor's actions from MetaGrid, Keyboard Maestro or Terminal.

A tiny web server on this Mac only (127.0.0.1:47291) that takes POST /<action>:
    curl -s -X POST http://127.0.0.1:47291/sort

    sort     open the Sort into Folders panel; if it's already open, sort
    rescan   rebuild an open Sort panel from the saved file
    data     Tracks with Data…
    sound    Find a Sound (again: close it)
    routing  Check Routing
    export   Show Last Export: the newest exported audio, in Finder
    qc       Check Last Export in QC: the newest stem export, in DS QC
    palette  show or hide the palette

POST /last-stems opens nothing: it answers with the export /qc would open, as JSON, or null when
there is none. DS QC shows it on its start screen.

From a MetaGrid button: an AppleScript action with
    do shell script "curl -s -X POST http://127.0.0.1:47291/sort"

Only POST, and only without an Origin header, so a web page open in a browser can't
trigger anything.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 47291
ACTIONS = ("sort", "rescan", "data", "sound", "routing", "fix", "export", "qc", "palette")


def serve(run, log=lambda msg: None, port: int = PORT, ask=None):
    """Start the server in a background thread. run(action) is called for each request (the
    caller hands it to the main thread). ask: {name: function}, whose answer is sent back as JSON."""

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, code, text):
            body = (text + "\n").encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            action = self.path.strip("/").split("?")[0]
            if self.headers.get("Origin"):
                self._answer(403, "not from a web page")
            elif action in (ask or {}):
                try:
                    self._answer(200, json.dumps(ask[action](), ensure_ascii=False))
                except Exception as e:
                    log(f"[trigger] {action} failed: {e}")
                    self._answer(500, "failed")
            elif action not in ACTIONS:
                self._answer(404, "actions: " + ", ".join(ACTIONS))
            else:
                log(f"[trigger] {action}")
                run(action)
                self._answer(200, "ok")

        def do_GET(self):
            self._answer(405, "use POST, e.g. curl -s -X POST http://127.0.0.1:%d/sort" % port)

        def log_message(self, *args):
            pass

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as e:
        log(f"[trigger] couldn't listen on 127.0.0.1:{port}: {e}")
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"[trigger] listening on 127.0.0.1:{port}")
    return server
