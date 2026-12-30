"""Synthetic HTTP only. Python 3.11 intentionally acts as the broken candidate."""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        code = 200
        body = {}
        if self.path == "/api/operations":
            code = 401
        elif self.path == "/internal/operations":
            body = dict(paused=True, drained=True, coach_loss=False, budget=False, capacity=False, ai_restricted=False)
        elif self.path == "/readyz" and sys.version_info.minor == 11:
            code = 503
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())


if __name__ == "__main__":
    ThreadingHTTPServer(("", int(sys.argv[1])), Fixture).serve_forever()
