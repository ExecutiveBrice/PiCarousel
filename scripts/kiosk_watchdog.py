"""Supervise Chromium grâce à un battement local indépendant de l’API."""

import hmac
import secrets
import signal
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlencode


HEARTBEAT_TIMEOUT = 90


class PulseServer(HTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(1.0)
        return connection, address


class Pulse(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if hmac.compare_digest(self.path, "/" + self.server.token):
            self.server.last = time.monotonic()
            self.send_response(204)
        else:
            self.send_response(404)
        self.end_headers()


def expired(last, now):
    return now - last >= HEARTBEAT_TIMEOUT


def supervise(command):
    with PulseServer(("127.0.0.1", 0), Pulse) as server:
        server.token = secrets.token_urlsafe(24)
        server.last = time.monotonic()
        server.timeout = 1
        fragment = urlencode({"pulse": server.server_port, "token": server.token})
        child = subprocess.Popen([*command, "http://127.0.0.1/player#" + fragment])
        stopping = False

        def stop(*_):
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            while child.poll() is None and not stopping:
                server.handle_request()
                if expired(server.last, time.monotonic()):
                    print("Le kiosque ne répond plus. Redémarrage de Chromium.", file=sys.stderr)
                    return 1
            return 0 if stopping else (child.returncode or 1)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == "__main__":
    sys.exit(supervise(sys.argv[1:]))
