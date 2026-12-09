import json
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


LISTEN_HOST = os.environ.get("VPS_BRIDGE_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("VPS_BRIDGE_PORT", "8766"))
UPSTREAM_URL = os.environ.get(
    "VPS_BRIDGE_UPSTREAM", "http://127.0.0.1:18765"
).rstrip("/")
MAX_BODY_BYTES = 2 * 1024 * 1024


class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format_string, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), format_string % args))

    def _send_json(self, status, message):
        body = json.dumps({"error": {"message": message}}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send_json(411, "Content-Length is required.")
            return None
        if length < 0:
            self._send_json(400, "Invalid Content-Length.")
            return None
        if length > MAX_BODY_BYTES:
            self._send_json(413, "Request body is too large.")
            return None
        body = self.rfile.read(length)
        if len(body) != length:
            self._send_json(400, "Incomplete request body.")
            return None
        return body

    def _forward(self, method, body=None):
        headers = {}
        for name in ("Authorization", "Content-Type", "Accept"):
            value = self.headers.get(name)
            if value:
                headers[name] = value
        upstream_request = urllib.request.Request(
            UPSTREAM_URL + self.path,
            data=body,
            headers=headers,
            method=method,
        )
        try:
            response = urllib.request.urlopen(upstream_request, timeout=600)
        except urllib.error.HTTPError as error:
            response = error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            self._send_json(502, "Could not reach the local AI gateway: %s" % error)
            return

        with response:
            self.send_response(response.status)
            for name in ("Content-Type", "Cache-Control", "Content-Length"):
                value = response.headers.get(name)
                if value:
                    self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                while True:
                    chunk = response.read1(64 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except BrokenPipeError:
                return

    def do_GET(self):
        if urlsplit(self.path).path != "/v1/models":
            self._send_json(404, "Endpoint not found.")
            return
        self._forward("GET")

    def do_POST(self):
        if urlsplit(self.path).path != "/v1/chat/completions":
            self._send_json(404, "Endpoint not found.")
            return
        body = self._read_body()
        if body is None:
            return
        self._forward("POST", body)

    def _method_not_allowed(self):
        self.send_response(405)
        self.send_header("Allow", "GET, POST")
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    do_HEAD = _method_not_allowed
    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_OPTIONS = _method_not_allowed


def main():
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), BridgeHandler)
    print(
        "VPS bridge listening on %s:%d; upstream is %s"
        % (LISTEN_HOST, LISTEN_PORT, UPSTREAM_URL),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping VPS bridge.", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
